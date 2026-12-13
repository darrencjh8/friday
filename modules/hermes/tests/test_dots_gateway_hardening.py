"""Dots gateway hardening for publishing it beyond the tailnet (Tailscale Funnel).

Runs inside the Hermes image (the adapter imports gateway internals):
    python3 -m unittest /path/to/test_dots_gateway_hardening.py
"""

import asyncio
import logging
import sys
import unittest
from types import SimpleNamespace

sys.path.append("/opt/hermes")
import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402
from plugins.platforms.dots.adapter import DotsAdapter, _GatewayRunner  # noqa: E402
from plugins.platforms.dots.pair_relay import PairRelay  # noqa: E402

LOGGER = "plugins.platforms.dots.adapter"

def gateway():
    adapter = object.__new__(DotsAdapter)
    adapter._enabled = True
    adapter._agent_id = "b7dd404ef0fcd08f"
    adapter._web_origins = {"http://tauri.localhost"}
    adapter._pair_relay = PairRelay()
    adapter._update_repo = "owner/repo"
    adapter._web_tokens = SimpleNamespace(check=lambda _token: None)
    adapter.platform = SimpleNamespace(value="dots")
    return adapter


def serve(path, headers=None):
    """GET ``path`` from the gateway as connect() serves it (its runner, on a local port).
    Returns (status, Server header, body text, the adapter's log records)."""
    async def run():
        runner = _GatewayRunner(gateway()._app(), access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"http://127.0.0.1:{port}{path}", headers=headers or {}) as response:
                    return response.status, response.headers.get("Server"), await response.text()
        finally:
            await runner.cleanup()

    with unittest.TestCase().assertLogs(LOGGER, "WARNING") as logs:
        result = asyncio.run(run())
        # assertLogs needs at least one record; a quiet request leaves only this one.
        logging.getLogger(LOGGER).warning("end")
    return (*result, [r for r in logs.records if r.getMessage() != "end"])


def call(path, headers=None):
    """Status, JSON body and refusal log lines of a request the routes answer."""
    status, _, text, records = serve(path, headers)
    return status, __import__("json").loads(text), [r.getMessage() for r in records if "Refused" in r.getMessage()]


class Health(unittest.TestCase):
    def test_anyone_learns_only_that_it_is_up(self):
        status, body, refused = call("/dots/health")
        self.assertEqual((200, {"ok": True}), (status, body))
        self.assertEqual([], refused)

    def test_a_caller_inside_the_container_does_not_learn_which_profile_answers(self):
        # The test client connects over loopback, as the agent's own tools would.
        _, body, _ = call("/dots/health", {"Authorization": "Bearer anything"})
        self.assertEqual({"ok": True}, body)


class Caller(unittest.TestCase):
    @staticmethod
    def request(remote, local):
        transport = SimpleNamespace(get_extra_info=lambda name: (local, 8788) if name == "sockname" else None)
        return SimpleNamespace(remote=remote, transport=transport)

    def test_the_tunnel_through_the_docker_gateway_is_the_phone(self):
        self.assertTrue(DotsAdapter._authorized(self.request("172.18.0.1", "172.18.0.2")))

    def test_the_container_itself_is_not(self):
        self.assertFalse(DotsAdapter._authorized(self.request("127.0.0.1", "127.0.0.1")))
        self.assertFalse(DotsAdapter._authorized(self.request("::1", "::1")))
        self.assertFalse(DotsAdapter._authorized(self.request("172.18.0.2", "172.18.0.2")))
        self.assertFalse(DotsAdapter._authorized(self.request(None, "172.18.0.2")))


class Refusals(unittest.TestCase):
    def test_a_caller_inside_the_container_is_refused_and_logged_with_the_forwarded_address(self):
        # A client can send its own X-Forwarded-For; Tailscale appends the real address last.
        status, _, refused = call("/dots/releases/latest?repo=owner/repo",
                                  {"Authorization": "Bearer guess", "X-Forwarded-For": "1.2.3.4, 203.0.113.9"})
        self.assertEqual(401, status)
        self.assertEqual(1, len(refused))
        self.assertIn("GET /dots/releases/latest from 203.0.113.9 (401)", refused[0])
        self.assertNotIn("guess", refused[0])


class NothingAboutTheServer(unittest.TestCase):
    def test_a_crashing_handler_keeps_its_traceback_but_not_in_the_reply(self):
        adapter = gateway()
        adapter._web_tokens = None  # check() now raises inside the handler
        records = []
        status, server, text = asyncio.run(self.fetch(adapter, "/dots/ws", {"Sec-WebSocket-Protocol": "dots.token.x"}, records))
        self.assertEqual((500, "dots", "500: Internal Server Error"), (status, server, text))
        self.assertTrue([r for r in records if r.exc_info], "the crash is logged with its traceback")

    @staticmethod
    async def fetch(adapter, path, headers, records):
        handler = logging.Handler()
        handler.emit = records.append
        logging.getLogger(LOGGER).addHandler(handler)
        runner = _GatewayRunner(adapter._app(), access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        try:
            async with aiohttp.ClientSession() as client:
                url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}{path}"
                async with client.get(url, headers=headers) as response:
                    return response.status, response.headers.get("Server"), await response.text()
        finally:
            await runner.cleanup()
            logging.getLogger(LOGGER).removeHandler(handler)

    def test_no_reply_names_the_server_software(self):
        for path in ("/dots/health", "/dots/ws", "/nowhere"):
            self.assertEqual("dots", serve(path)[1], path)

    def test_a_broken_websocket_handshake_does_not_echo_the_request(self):
        # A web token without the upgrade headers (Funnel over HTTP/2 drops them) fails in ws.prepare.
        status, server, text, _ = serve("/dots/ws", {"Sec-WebSocket-Protocol": "dots.v1, dots.token.guess"})
        self.assertEqual((400, "dots", "400: Bad Request"), (status, server, text))

    def test_an_oversized_header_is_one_log_line_and_a_bare_reply(self):
        status, server, text, records = serve("/dots/health", {"X-Big": "a" * 20000})
        self.assertEqual((400, "dots", "400: Bad Request"), (status, server, text))
        self.assertNotIn("aaaa", text)
        rejected = [r for r in records if "unparsable" in r.getMessage()]
        self.assertEqual(1, len(rejected))
        self.assertIsNone(rejected[0].exc_info, "no traceback")



class PairingRelay(unittest.TestCase):
    """The relay the desktop app pairs through, at ``<relay address>/api/pair``."""

    def exchange(self, origin):
        path = "/api/pair?id=" + "A" * 22
        deposit = {"v": 1, "epk": "abc", "iv": "def", "ct": "ghi"}

        async def run():
            runner = _GatewayRunner(gateway()._app(), access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}{path}"
            try:
                async with aiohttp.ClientSession() as client:
                    async with client.post(url, json=deposit) as posted:
                        post_status = posted.status
                    async with client.get(url, headers={"Origin": origin}) as got:
                        return post_status, got.status, got.headers.get("Access-Control-Allow-Origin"), await got.json()
            finally:
                await runner.cleanup()

        return deposit, asyncio.run(run())

    def test_the_phone_deposits_and_the_desktop_app_reads_it_across_origins(self):
        deposit, (posted, status, allow, body) = self.exchange("http://tauri.localhost")
        self.assertEqual((201, 200, "http://tauri.localhost", deposit), (posted, status, allow, body))

    def test_an_unlisted_origin_gets_no_cors_grant(self):
        _, (_, status, allow, _) = self.exchange("https://evil.example")
        self.assertEqual((200, None), (status, allow))


if __name__ == "__main__":
    unittest.main()
