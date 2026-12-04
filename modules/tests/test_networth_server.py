"""Unit tests for networth-server.py (stdlib only, synthetic data)."""

import datetime as dt
import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

SERVER = Path(__file__).parents[1] / "hermes" / "scripts" / "networth-server.py"


def load_module():
    spec = importlib.util.spec_from_file_location("networth_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TODAY = dt.date(2026, 3, 15)

ACCOUNTS = [
    {"id": "a1", "name": "Bank", "offbudget": False, "closed": False},
    {"id": "a2", "name": "Card", "offbudget": False, "closed": False},
    {"id": "a3", "name": "Loan", "offbudget": True, "closed": False},
    {"id": "a4", "name": "Old", "offbudget": False, "closed": True},
    {"id": "a5", "name": "Mirror", "offbudget": True, "closed": False},
]


def tx(account, date, amount, reconciled=False, **extra):
    row = {"account": account, "date": date, "amount": amount,
           "reconciled": reconciled, "tombstone": False, "is_child": False}
    row.update(extra)
    return row


TXNS = [
    tx("a1", "2026-01-10", 100000, reconciled=True),
    tx("a1", "2026-02-20", 50000, reconciled=True),
    tx("a1", "2026-03-01", -20000, payee="p1"),
    tx("a1", "2026-04-01", 999999),            # future: ignored
    tx("a1", "2026-02-21", 777777, tombstone=True),
    tx("a1", "2026-02-22", 123, is_child=True),
    tx("a2", "2026-03-05", -3000),
    tx("a3", "2025-06-01", -500000, reconciled=True),
    tx("a4", "2026-01-01", 100),
    tx("a5", "2026-03-01", 10000, reconciled=True),
]

PP_STATUS = {
    "summary": {"fx_rates_used": {"USD": 1.3, "MYR": 0.3, "SGD": 1}},
    "holdings": [
        {"ticker": "AAA", "currency": "USD", "market_value": 300.0,
         "price_date": "2026-03-14",
         "by_portfolio": [
             {"portfolio_name": "Broker A", "shares": 2,
              "market_value": 200.0},
             {"portfolio_name": "Broker B", "shares": 1,
              "market_value": 100.0}]},
        {"ticker": "BBB", "currency": "MYR", "market_value": 1000.0,
         "price_date": "2025-11-01",
         "by_portfolio": [
             {"portfolio_name": "Broker B", "shares": 10,
              "market_value": 1000.0}]},
    ],
    "portfolios": [
        {"name": "Broker A", "last_transaction_date": "2026-02-01"},
        {"name": "Broker B", "last_transaction_date": "2026-03-01"},
    ],
    "accounts": [
        {"name": "Pension", "currency": "SGD", "balance": 5000.0,
         "last_transaction_date": "2026-03-10"},
        {"name": "Empty", "currency": "SGD", "balance": 0.0,
         "last_transaction_date": None},
        {"name": "Cash mirror", "currency": "SGD", "balance": 1300.0,
         "last_transaction_date": "2026-03-01"},
    ],
}

CONFIG = {
    "budgets": [{"id": "Main", "currency": "SGD"}],
    "exclude": ["pp:Cash mirror", "actual:Main:Mirror"],
    "groups": {"pp:Pension": "Retirement"},
    "min_refresh_sgd": 10,
    "checks": [{"label": "Bank vs mirror", "a": ["actual:Main:Bank"],
                "b": ["pp:Cash mirror"]}],
}


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_freshness_levels(self):
        f = self.m.freshness
        self.assertEqual(f("2026-03-01", TODAY)["level"], "fresh")
        self.assertEqual(f("2026-03-01", TODAY)["days"], 14)
        self.assertEqual(f("2026-01-14", TODAY)["level"], "aging")
        self.assertEqual(f("2025-12-15", TODAY)["level"], "stale")
        self.assertEqual(f(None, TODAY)["level"], "never")

    def test_month_ends(self):
        ends = self.m.month_ends(TODAY, 3)
        self.assertEqual(ends, [dt.date(2026, 1, 31), dt.date(2026, 2, 28),
                                TODAY])
        self.assertEqual(self.m.month_ends(dt.date(2026, 1, 5), 2)[0],
                         dt.date(2025, 12, 31))

    def test_last_statement_close(self):
        close = self.m.last_statement_close
        self.assertEqual(close(10, TODAY, 3), dt.date(2026, 3, 10))
        self.assertEqual(close(14, TODAY, 3), dt.date(2026, 2, 14))
        # Day 31 clamps to the month end; February's close is not out yet.
        self.assertEqual(close(31, dt.date(2026, 3, 2), 3),
                         dt.date(2026, 1, 31))
        self.assertEqual(close(31, dt.date(2026, 3, 3), 3),
                         dt.date(2026, 2, 28))

    def test_actual_rows(self):
        rows, details, labels = self.m.actual_rows(
            "Main", "SGD", ACCOUNTS, TXNS, TODAY, 3, {"p1": "Grocer"})
        by = {r["name"]: r for r in rows}
        self.assertNotIn("Old", by)
        bank = by["Bank"]
        self.assertEqual(bank["balance"], 1300.0)
        self.assertEqual(bank["reconciled"], "2026-02-20")
        self.assertEqual(bank["last_activity"], "2026-03-01")
        self.assertEqual(bank["unreconciled"], 1)
        self.assertEqual(by["Card"]["reconciled"], None)
        self.assertEqual(labels[-1], "2026-03-15")
        self.assertEqual(bank["key"], "actual:Main:Bank")
        d = details["actual:Main:Bank"]
        self.assertEqual(d["history"]["values"], [1000.0, 1500.0, 1300.0])
        self.assertEqual(d["transaction_count"], 3)
        first, second = d["transactions"][:2]
        self.assertEqual((first["date"], first["amount"], first["balance"],
                          first["reconciled"]),
                         ("2026-03-01", -200.0, 1300.0, False))
        self.assertEqual(first["payee"], "Grocer")
        self.assertEqual((second["date"], second["balance"],
                          second["reconciled"]),
                         ("2026-02-20", 1500.0, True))

    def test_pp_rows(self):
        rows, details = self.m.pp_rows(PP_STATUS)
        rows = {r["key"]: r for r in rows}
        b = rows["pp-portfolio:Broker B"]
        self.assertEqual(b["values"], {"USD": 100.0, "MYR": 1000.0})
        self.assertEqual(b["price_date"], "2025-11-01")
        self.assertEqual(b["last_activity"], "2026-03-01")
        self.assertNotIn("pp:Empty", rows)
        self.assertEqual(rows["pp:Pension"]["values"], {"SGD": 5000.0})
        held = details["pp-portfolio:Broker B"]["holdings"]
        self.assertEqual(sorted(h["ticker"] for h in held), ["AAA", "BBB"])

    def test_pp_rows_without_split(self):
        status = {"holdings": [{"currency": "USD", "market_value": 50.0}],
                  "accounts": []}
        rows, _ = self.m.pp_rows(status)
        self.assertEqual(rows[0]["key"], "pp-portfolio:All securities")
        self.assertEqual(rows[0]["values"], {"USD": 50.0})


def actual_data():
    return [("Main", "SGD", ACCOUNTS, TXNS, {"p1": "Grocer"})]


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.model, self.details = self.m.build_model(
            CONFIG, actual_data(), PP_STATUS, TODAY)
        self.rows = {r["key"]: r for r in self.model["rows"]}

    def test_total_excludes_mirrors(self):
        # Bank 1300 + Card -30 + Loan -5000 + Broker A 260 + Broker B 430
        # + Pension 5000; mirrors (Actual 100, PP 1300) not counted.
        self.assertAlmostEqual(self.model["total"], 1960.0, places=2)
        g = self.model["groups"]
        self.assertAlmostEqual(g["Cash"], 1300.0)
        self.assertAlmostEqual(g["Credit cards"], -30.0)
        self.assertAlmostEqual(g["Loans"], -5000.0)
        self.assertAlmostEqual(g["Investments"], 690.0)
        self.assertAlmostEqual(g["Retirement"], 5000.0)
        self.assertNotIn("Other assets", g)

    def test_rows_keep_not_counted_with_freshness(self):
        rows = self.rows
        self.assertFalse(rows["pp:Cash mirror"]["counted"])
        self.assertEqual(rows["actual:Main:Bank"]["fresh"]["level"], "fresh")
        self.assertEqual(rows["actual:Main:Loan"]["fresh"]["level"], "stale")
        self.assertEqual(rows["actual:Main:Card"]["fresh"]["level"], "never")
        self.assertEqual(rows["pp-portfolio:Broker B"]["fresh"]["level"],
                         "stale")
        self.assertEqual(rows["pp:Pension"]["fresh"]["level"], "fresh")

    def test_refresh_actions(self):
        rows = self.rows
        bank = rows["actual:Main:Bank"]["action"]
        self.assertFalse(bank["due"])
        self.assertEqual(bank["steps"], [self.m.STEP_STATEMENT])
        card = rows["actual:Main:Card"]["action"]
        self.assertTrue(card["due"])
        self.assertEqual(card["reason"], "Never reconciled.")
        loan = rows["actual:Main:Loan"]["action"]
        self.assertTrue(loan["due"])
        self.assertEqual(loan["steps"], [self.m.STEP_STATEMENT])
        broker = rows["pp-portfolio:Broker B"]["action"]
        self.assertTrue(broker["due"])
        self.assertEqual(broker["steps"],
                         [self.m.STEP_PRICES, self.m.STEP_TRADES])
        self.assertFalse(rows["pp-portfolio:Broker A"]["action"]["due"])
        # Not-counted mirrors never ask for a refresh.
        self.assertFalse(rows["pp:Cash mirror"]["action"]["due"])

    def test_small_accounts_never_due(self):
        cfg = dict(CONFIG, min_refresh_sgd=5000)
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        self.assertFalse(rows["actual:Main:Card"]["action"]["due"])
        self.assertTrue(rows["actual:Main:Loan"]["action"]["due"])

    def test_statement_day_and_custom_step(self):
        cfg = dict(CONFIG, statement_day={"actual:Main:Bank": 10},
                   refresh={"pp:Pension": "Upload the pension letter."})
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        bank = rows["actual:Main:Bank"]["action"]
        self.assertTrue(bank["due"])
        self.assertIn("2026-03-10", bank["reason"])
        self.assertEqual(rows["pp:Pension"]["action"]["steps"],
                         ["Upload the pension letter."])
        cfg["statement_day"] = {"actual:Main:Bank": 14}
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        self.assertFalse(rows["actual:Main:Bank"]["action"]["due"])

    def test_details_in_sgd(self):
        hist = self.details["actual:Main:Bank"]["history"]
        self.assertEqual(hist["values_sgd"][-1], 1300.0)
        held = {h["ticker"]: h for h in
                self.details["pp-portfolio:Broker B"]["holdings"]}
        self.assertAlmostEqual(held["AAA"]["value_sgd"], 130.0)
        self.assertAlmostEqual(held["BBB"]["value_sgd"], 300.0)

    def test_checks(self):
        c = self.model["checks"][0]
        self.assertTrue(c["ok"])
        self.assertAlmostEqual(c["diff"], 0.0)
        cfg = dict(CONFIG, checks=[{"label": "x", "a": ["actual:Main:Bank"],
                                    "b": ["pp:Nope"]}])
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        self.assertFalse(model["checks"][0]["ok"])
        self.assertEqual(model["checks"][0]["missing"], ["pp:Nope"])

    def test_actual_trend(self):
        t = self.model["trend_actual"]
        self.assertEqual(len(t["labels"]), self.m.TREND_MONTHS)
        # Bank + Card + Loan, mirror excluded.
        self.assertAlmostEqual(t["values"][-1], 1300 - 30 - 5000)

    def test_missing_fx_reported_and_incomplete(self):
        status = json.loads(json.dumps(PP_STATUS))
        status["summary"]["fx_rates_used"].pop("MYR")
        model, _ = self.m.build_model(CONFIG, actual_data(), status, TODAY)
        self.assertTrue(any("MYR" in e for e in model["errors"]))
        self.assertFalse(model["complete"])

    def test_pp_unavailable_is_incomplete(self):
        model, _ = self.m.build_model(CONFIG, actual_data(), None, TODAY,
                                      ["pp down"])
        self.assertFalse(model["complete"])
        self.assertAlmostEqual(model["total"], 1300 - 30 - 5000)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "history.json")

    def tearDown(self):
        self.dir.cleanup()

    def model(self, date, total, complete=True):
        return {"as_of": date, "total": total, "groups": {"Cash": total},
                "complete": complete}

    def test_one_snapshot_per_day_latest_wins(self):
        self.m.record_snapshot(self.path, self.model("2026-03-14", 10))
        self.m.record_snapshot(self.path, self.model("2026-03-15", 20))
        h = self.m.record_snapshot(self.path, self.model("2026-03-15", 25))
        self.assertEqual([(x["date"], x["total"]) for x in h],
                         [("2026-03-14", 10), ("2026-03-15", 25)])
        self.assertEqual(self.m.load_history(self.path), h)

    def test_incomplete_model_not_recorded(self):
        h = self.m.record_snapshot(self.path,
                                   self.model("2026-03-15", 5, False))
        self.assertEqual(h, [])
        self.assertFalse(os.path.exists(self.path))

    def test_corrupt_history_reads_empty(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write("{nope")
        self.assertEqual(self.m.load_history(self.path), [])


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_client_allowed(self):
        ok = self.m.client_allowed
        self.assertTrue(ok("203.0.113.9", set(), None))
        allowed = {"198.51.100.10"}
        self.assertTrue(ok("198.51.100.10", allowed, None))
        self.assertTrue(ok("::ffff:198.51.100.10", allowed, None))
        self.assertTrue(ok("127.0.0.1", allowed, None))
        self.assertTrue(ok("172.18.0.1", allowed, "172.18.0.1"))
        self.assertFalse(ok("198.51.100.99", allowed, "172.18.0.1"))

    def test_default_gateway(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("Iface\tDestination\tGateway\tFlags\n"
                    "eth0\t0000FEA9\t00000000\t0001\n"
                    "eth0\t00000000\t010012AC\t0003\n")
        try:
            self.assertEqual(self.m.default_gateway(f.name), "172.18.0.1")
        finally:
            os.unlink(f.name)
        self.assertIsNone(self.m.default_gateway("/nonexistent/route"))


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.m.current_model = lambda refresh=False: json.dumps(
            {"ok": True, "refresh": refresh})
        self.m.account_detail = lambda key: (
            None if key == "missing" else json.dumps({"key": key}))
        self.server = HTTPServer(("127.0.0.1", 0), self.m.Handler)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read().decode()

    def test_routes(self):
        status, ctype, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn('BASE+"/api/networth"', body)
        self.assertEqual(json.loads(self.get("/api/networth")[2]),
                         {"ok": True, "refresh": False})
        self.assertEqual(json.loads(self.get("/api/networth?refresh=1")[2]),
                         {"ok": True, "refresh": True})
        self.assertEqual(json.loads(self.get("/health")[2]), {"ok": True})
        self.assertEqual(json.loads(self.get("/api/account?key=a%3Ab")[2]),
                         {"key": "a:b"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/account?key=missing")
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_disallowed_client_gets_403(self):
        self.m.ALLOWED_CLIENTS = {"198.51.100.10"}
        self.m.default_gateway = lambda: None
        self.m.client_allowed = lambda ip, allowed, gw: False
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/networth")
        self.assertEqual(ctx.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
