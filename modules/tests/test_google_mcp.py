"""The cron scripts reach Google only through its MCP servers (scripts/google_mcp.py)."""

import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).parents[1] / "hermes" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import google_mcp  # noqa: E402

GRANTED = " ".join(sorted(google_mcp.SCOPES))


class Response(io.BytesIO):
    status = 200


def ok(content):
    return 200, {"result": {"structuredContent": content}}


class GoogleMcpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name, "GOOGLE_MCP_CLIENT_ID": "cid",
                                           "GOOGLE_MCP_CLIENT_SECRET": "csec"})
        env.start()
        self.addCleanup(env.stop)
        self.requests = []

    def save(self, expiry=9e12):
        google_mcp._save_token({"access_token": "old", "refresh_token": "r", "expiry": expiry,
                                "client_id": "cid", "client_secret": "csec"})

    def google(self, *replies, token=None):
        """Answer each request in turn; token requests get `token`."""
        replies = list(replies)

        def urlopen(request, timeout=None):
            self.requests.append(request)
            if request.full_url == google_mcp.TOKEN_URL:
                status, reply = 200, token or {"access_token": "new", "expires_in": 3600}
            else:
                status, reply = replies.pop(0)
            body = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
            if status != 200 or (isinstance(reply, dict) and isinstance(reply.get("error"), str)):
                raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(body))
            return Response(body)
        return mock.patch("urllib.request.urlopen", urlopen)

    def sent(self, index=-1):
        return json.loads(self.requests[index].data)["params"]

    def test_call_posts_the_tool_to_googles_unattended_endpoint(self):
        self.save()
        with self.google(ok({"a": 1})):
            self.assertEqual(google_mcp.call("gmail", "get_message", {"messageId": "m"}), {"a": 1})
        request = self.requests[0]
        self.assertEqual(request.full_url, "https://gmailmcp.googleapis.com/mcp/v1self")
        self.assertEqual(request.get_header("Authorization"), "Bearer old")
        self.assertEqual(request.get_header("Mcp-name"), "get_message")
        self.assertEqual(self.sent()["arguments"], {"messageId": "m"})
        # Declaring elicitation would promise a person who can answer Google's prompts.
        self.assertEqual(self.sent()["_meta"]["io.modelcontextprotocol/clientCapabilities"], {})

    def test_text_result_and_event_stream_are_read(self):
        self.save()
        stream = b'event: message\ndata: {"result": {"content": [{"type": "text", "text": "{\\"a\\": 2}"}]}}\n\n'
        with self.google((200, stream)):
            self.assertEqual(google_mcp.call("tasks", "x"), {"a": 2})

    def test_expired_token_is_refreshed_and_a_rejected_one_retried_once(self):
        self.save(expiry=time.time())
        with self.google(ok({})):
            google_mcp.call("tasks", "x")
        self.assertEqual(self.requests[-1].get_header("Authorization"), "Bearer new")
        self.save()
        denied = (401, {"result": {"isError": True, "content": [{"text": "bad credential"}]}})
        with self.google(denied, denied), self.assertRaisesRegex(RuntimeError, "bad credential"):
            google_mcp.call("tasks", "x")

    def test_no_login_or_a_revoked_one_is_auth_expired(self):
        with self.assertRaises(google_mcp.AuthExpired):
            google_mcp.call("tasks", "x")
        self.save(expiry=0)
        with self.google(token={"error": "invalid_grant"}), self.assertRaises(google_mcp.AuthExpired):
            google_mcp.call("tasks", "x")

    def test_approval_request_is_never_answered(self):
        self.save()
        for reply in ({"error": {"code": -32021, "message": "needs confirmation"}},
                      {"result": {"resultType": "input_required", "requestState": "s"}}):
            self.requests.clear()
            with self.google((200, reply)), self.assertRaises(google_mcp.NeedsApproval):
                google_mcp.call("tasks", "delete_task", {"taskId": "t"}, endpoint="v1")
            self.assertEqual(len(self.requests), 1)
        self.assertNotIn("ALLOW_", (SCRIPTS / "google_mcp.py").read_text(encoding="utf-8"))

    def test_tool_errors_raise_and_rate_limits_wait(self):
        self.save()
        with self.google((200, {"result": {"isError": True, "content": [{"text": "boom"}]}})), \
                self.assertRaisesRegex(RuntimeError, "boom"):
            google_mcp.call("tasks", "x")
        with self.google((429, {}), ok({"a": 1})), mock.patch.object(google_mcp.time, "sleep") as sleep:
            self.assertEqual(google_mcp.call("tasks", "x"), {"a": 1})
        sleep.assert_called_once_with(5)

    def login(self, scope):
        def paste(_prompt):
            url = printed.call_args_list[0].args[0].split("\n")[1]
            self.query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            return "http://127.0.0.1:8299/callback?code=c&state=" + self.query["state"]
        token = {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": scope}
        with self.google(token=token), mock.patch("builtins.input", paste), mock.patch("builtins.print") as printed:
            google_mcp.main(["login"])

    def test_login_saves_a_private_token_for_exactly_the_scripts_scopes(self):
        self.login(GRANTED)
        self.assertEqual({s.rsplit("/", 1)[1] for s in self.query["scope"].split()},
                         {"gmail.readonly", "calendar.events.readonly", "calendar.calendarlist.readonly", "tasks"})
        self.assertEqual(google_mcp._load_token()["client_id"], "cid")
        self.assertEqual(os.stat(google_mcp._token_path()).st_mode & 0o777, 0o600)

    def test_login_refuses_more_or_less_access_and_a_foreign_callback(self):
        for scope in (GRANTED + " https://www.googleapis.com/auth/gmail.send", GRANTED.split()[0]):
            with self.assertRaises(SystemExit):
                self.login(scope)
        self.assertFalse(os.path.exists(google_mcp._token_path()))
        with self.assertRaises(SystemExit):
            google_mcp.parse_pasted_callback("http://127.0.0.1:8299/callback?code=c&state=other", "mine")

    def test_inbox_keeps_only_new_inbox_messages_of_the_matching_threads(self):
        self.save()

        def message(mid, ms, *labels):
            return {"id": mid, "internalDate": str(ms), "labelIds": list(labels), "sender": "a@example.com",
                    "subject": mid, "addressDisplayNames": [{"emailAddress": "a@example.com", "displayName": "A"}]}
        base = 1_800_000_000_000
        pages = [ok({"threads": [{"id": "t1", "messageCount": 4, "messages": [
            message("late", base + 9, "INBOX"), message("old", base, "INBOX"),
            message("reply", base + 5, "SENT"), message("ad", base + 6, "INBOX", "CATEGORY_PROMOTIONS")]}],
            "nextPageToken": "p"}),
            ok({"threads": [{"id": "t2", "messageCount": 6, "messages": []}]}),
            ok({"messages": [message("early", base + 1, "INBOX")]}), ]
        with self.google(*pages):
            found = google_mcp.inbox_since(base, 20)
        self.assertEqual([m["id"] for m in found], ["early", "late"])
        self.assertEqual(found[0]["from"], "A <a@example.com>")
        self.assertIn("after:2027/01/14", self.sent(0)["arguments"]["query"])
        self.assertEqual(self.sent(1)["arguments"]["pageToken"], "p")
        self.assertEqual(self.sent(2)["name"], "get_thread")

    def test_events_always_carry_an_offset(self):
        self.save()
        with self.google(ok({"events": [
                {"id": "1", "start": {"date": "2026-12-25"}, "end": {"date": "2026-12-26"}},
                {"id": "2", "start": {"dateTime": "2026-12-25T10:00:00", "timeZone": "Asia/Tokyo"},
                 "end": {"dateTime": "2026-12-25T03:00:00Z"}}]})):
            found = google_mcp.events(14)
        self.assertEqual([e["start"] for e in found], ["2026-12-25", "2026-12-25T10:00:00+09:00"])
        self.assertEqual(found[1]["end"], "2026-12-25T03:00:00+00:00")
        self.assertNotRegex(self.sent()["arguments"]["startTime"], r"[Z+]")

    def test_tasks_are_mapped_and_empty_replies_are_empty(self):
        self.save()
        with self.google(ok({"tasks": [{"id": "1", "title": "t", "description": "n", "scheduledDate": "2026-12-25"},
                                       {"id": "2", "completed": True}]}), ok({})):
            found = google_mcp.tasks("L", completed=True)
            self.assertEqual(google_mcp.tasks("L"), [])
        self.assertEqual([(t["status"], t["due"], t["notes"]) for t in found],
                         [("needsAction", "2026-12-25", "n"), ("completed", "", "")])
        self.assertEqual(self.sent(0)["arguments"]["filter"], {"taskListId": "L", "state": "ALL"})
        self.assertEqual(self.sent(1)["arguments"]["filter"]["state"], "UNCOMPLETED")


class NoRestTest(unittest.TestCase):
    def test_no_script_calls_a_google_rest_api(self):
        rest = re.compile(r"(gmail|tasks|sheets|www)\.googleapis\.com/(gmail|tasks|calendar|v4)")
        for script in SCRIPTS.glob("*.py"):
            self.assertNotRegex(script.read_text(encoding="utf-8"), rest, script.name)


if __name__ == "__main__":
    unittest.main()
