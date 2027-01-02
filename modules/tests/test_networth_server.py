"""Unit tests for networth-server.py (stdlib only, synthetic data)."""

import copy
import datetime as dt
import http.client
import importlib.util
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path

SERVER = Path(__file__).parents[1] / "hermes" / "scripts" / "networth-server.py"


def load_module():
    spec = importlib.util.spec_from_file_location("networth_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # Never touch the real data dir from a test.
    mod.LAST_FETCH = os.path.join(tempfile.gettempdir(),
                                  "networth-test-%d-last-fetch.json" % id(mod))
    mod.EVENTS = os.path.join(tempfile.gettempdir(),
                              "networth-test-%d-events.json" % id(mod))
    mod.DIV_CACHE_DIR = tempfile.mkdtemp(prefix="networth-test-divcache-")
    return mod


def tol(m):
    """Mirror tolerance parsed from a fixture wiki bullet (friday-os#93):
    the server reads these values from the wiki at runtime."""
    return m.parse_mirror_tolerance(
        "- **Mirror tolerance:** differences within max(S$50, 1%) are fine; "
        "a copy kept in another currency may drift by up to 3% with the "
        "exchange rate before it flags beyond expected FX drift.\n")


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
        {"name": "CPF OA", "currency": "SGD", "balance": 20000.0,
         "last_transaction_date": "2026-03-10"},
        {"name": "CPF SA", "currency": "SGD", "balance": 10000.0,
         "last_transaction_date": "2026-03-10"},
        {"name": "CPF Investment Account", "currency": "SGD",
         "balance": 5000.0, "last_transaction_date": "2026-03-10"},
        {"name": "Empty", "currency": "SGD", "balance": 0.0,
         "last_transaction_date": None},
        {"name": "Cash mirror", "currency": "SGD", "balance": 1300.0,
         "last_transaction_date": "2026-03-01"},
    ],
}

CONFIG = {
    "budgets": [{"id": "Main", "currency": "SGD"}],
    "exclude": ["pp:Cash mirror", "actual:Main:Mirror"],
    "groups": {"pp:Pension": "Retirement", "pp:CPF OA": "Retirement",
               "pp:CPF SA": "Retirement",
               "pp:CPF Investment Account": "Retirement"},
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
        # + Pension 5000 + CPF OA 20000 + CPF SA 10000 + CPF IA 5000;
        # mirrors (Actual 100, PP 1300) not counted.
        self.assertAlmostEqual(self.model["total"], 36960.0, places=2)
        g = self.model["groups"]
        self.assertAlmostEqual(g["Cash"], 1300.0)
        self.assertAlmostEqual(g["Credit cards"], -30.0)
        self.assertAlmostEqual(g["Loans"], -5000.0)
        self.assertAlmostEqual(g["Investments"], 690.0)
        self.assertAlmostEqual(g["Retirement"], 40000.0)
        self.assertNotIn("Other assets", g)

    def test_loans_check_derives_sources_490(self):
        # Config check + mirror both stale-listed; derivation makes one
        # green Loans check (dedupe), no configuration edit needed (#490).
        import copy
        status = copy.deepcopy(PP_STATUS)
        status["accounts"] = status["accounts"] + [
            {"name": "Loan", "currency": "SGD", "balance": -5000.0,
             "last_transaction_date": "2026-03-10"}]
        cfg = dict(CONFIG,
                   checks=[{"label": "Loans (Actual vs PP Loan)",
                            "a": ["actual:Main:Nope"], "b": ["pp:Loan"]}],
                   mirrors={"pp:Loan": {"of": ["actual:Main:Nope"]}})
        model, _ = self.m.build_model(cfg, actual_data(), status, TODAY)
        loans = [c for c in model["checks"] if "Loan" in c["label"]]
        self.assertEqual(len(loans), 1, model["checks"])
        self.assertTrue(loans[0]["ok"], loans)
        self.assertEqual(loans[0]["diff"], 0.0)

    def test_loans_check_reversed_orientation_490(self):
        import copy
        status = copy.deepcopy(PP_STATUS)
        status["accounts"] = status["accounts"] + [
            {"name": "Loan", "currency": "SGD", "balance": -5000.0,
             "last_transaction_date": "2026-03-10"}]
        cfg = dict(CONFIG,
                   checks=[{"label": "Loans reversed", "a": ["pp:Loan"],
                            "b": ["actual:Main:Nope"]}],
                   mirrors={})
        model, _ = self.m.build_model(cfg, actual_data(), status, TODAY)
        loans = [c for c in model["checks"] if "Loans" in c["label"]]
        self.assertEqual(len(loans), 1, model["checks"])
        self.assertTrue(loans[0]["ok"], loans)
        self.assertIn("actual:Main:Loan", loans[0]["b_keys"])

    def test_loans_check_companions_preserved_490(self):
        import copy
        status = copy.deepcopy(PP_STATUS)
        status["accounts"] = status["accounts"] + [
            {"name": "Loan", "currency": "SGD", "balance": -5000.0,
             "last_transaction_date": "2026-03-10"}]
        cfg = dict(CONFIG,
                   checks=[{"label": "Loans+Bank", "a": ["actual:Main:Loan", "actual:Main:Bank"],
                            "b": ["pp:Loan", "pp:Cash mirror"]}],
                   mirrors={})
        model, _ = self.m.build_model(cfg, actual_data(), status, TODAY)
        loans = [c for c in model["checks"] if c["label"] == "Loans+Bank"]
        self.assertEqual(len(loans), 1, model["checks"])
        self.assertIn("actual:Main:Bank", loans[0]["a_keys"])
        self.assertTrue(loans[0]["ok"], loans)
        self.assertEqual(loans[0]["diff"], 0.0)

    def test_loans_check_empty_derived_stays_red_490(self):
        import copy
        status = copy.deepcopy(PP_STATUS)
        status["accounts"] = status["accounts"] + [
            {"name": "Loan", "currency": "SGD", "balance": -5000.0,
             "last_transaction_date": "2026-03-10"}]
        accounts = [a for a in ACCOUNTS if a.get("name") != "Loan"]
        data = [("Main", "SGD", accounts, TXNS, {"p1": "Grocer"})]
        cfg = dict(CONFIG,
                   checks=[{"label": "Loans (Actual vs PP Loan)",
                            "a": ["actual:Main:Nope"], "b": ["pp:Loan"]}],
                   mirrors={"pp:Loan": {"of": ["actual:Main:Nope"]}})
        model, _ = self.m.build_model(cfg, data, status, TODAY)
        loans = [c for c in model["checks"] if "Loan" in c["label"]]
        self.assertEqual(len(loans), 1, model["checks"])
        self.assertFalse(loans[0]["ok"], loans)
        self.assertIsNone(loans[0]["expected"])
        self.assertFalse(loans[0]["drift"])

    def test_rows_keep_not_counted_with_freshness(self):
        rows = self.rows
        self.assertFalse(rows["pp:Cash mirror"]["counted"])
        self.assertEqual(rows["actual:Main:Bank"]["fresh"]["level"], "fresh")
        self.assertEqual(rows["actual:Main:Loan"]["fresh"]["level"], "stale")
        # Recent charges, but never reconciled or checked.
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
        self.assertEqual(card["reason"], "Never reconciled or checked.")
        loan = rows["actual:Main:Loan"]["action"]
        self.assertTrue(loan["due"])
        self.assertEqual(loan["steps"], [self.m.STEP_MANUAL])
        self.assertIn("last checked", loan["reason"])
        broker = rows["pp-portfolio:Broker B"]["action"]
        self.assertTrue(broker["due"])
        self.assertEqual(broker["steps"],
                         [self.m.STEP_PRICES, self.m.STEP_TRADES])
        self.assertFalse(rows["pp-portfolio:Broker A"]["action"]["due"])
        # Not-counted mirrors never ask for a refresh.
        self.assertFalse(rows["pp:Cash mirror"]["action"]["due"])

    def test_broker_cash_check_keeps_a_quiet_account_fresh(self):
        def row(check, config=CONFIG):
            status = {"accounts": [{"name": "Broker cash", "currency": "SGD", "balance": 200.0,
                                    "last_transaction_date": "2025-01-01", "cash_check": check}]}
            model, _ = self.m.build_model(config, actual_data(), status, TODAY)
            return {r["key"]: r for r in model["rows"]}["pp:Broker cash"]
        day = TODAY.isoformat()
        good = {"currency": "SGD", "date": day, "broker": 200.0, "recorded": 200.0,
                "matches": True, "matched_on": day}
        self.assertTrue(row(None)["action"]["due"])
        self.assertFalse(row(good)["action"]["due"])
        self.assertEqual(row(good)["fresh"]["level"], "fresh")
        bad = dict(good, broker=1234.5, matches=False)
        self.assertTrue(row(bad)["action"]["due"])
        self.assertEqual(row(bad)["action"]["reason"],
                         "The broker has SGD 1,234.50, Portfolio Performance has 200.00.")
        # The owner said the balance is right on or after that day.
        self.assertFalse(row(bad, dict(CONFIG, checked={"pp:Broker cash": day}))["action"]["due"])

    def test_small_accounts_never_due(self):
        cfg = dict(CONFIG, min_refresh_sgd=5000)
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        self.assertFalse(rows["actual:Main:Card"]["action"]["due"])
        self.assertTrue(rows["actual:Main:Loan"]["action"]["due"])
        cfg = dict(CONFIG, min_refresh_sgd=5001)
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        self.assertFalse(rows["actual:Main:Loan"]["action"]["due"])

    def test_statement_day_and_custom_step(self):
        cfg = dict(CONFIG, statement_day={"actual:Main:Bank": 10},
                   refresh={"pp:Pension": "Upload the pension letter."})
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        bank = rows["actual:Main:Bank"]["action"]
        self.assertTrue(bank["due"])
        self.assertIn("10 Mar statement", bank["reason"])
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
        self.assertIn('/app.js', body)
        for asset, kind in (("/app.js", "javascript"), ("/app.css", "css")):
            st, ct, _ = self.get(asset)
            self.assertEqual((st, kind in ct), (200, True), asset)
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
        # Unknown screens get the app (it shows its own not-found page);
        # unknown files and APIs are a real 404.
        self.assertIn("text/html", self.get("/some/screen")[1])
        for missing in ("/nope.txt", "/api/nope"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.get(missing)
            self.assertEqual(ctx.exception.code, 404, missing)

    def test_disallowed_client_gets_403(self):
        self.m.ALLOWED_CLIENTS = {"198.51.100.10"}
        self.m.default_gateway = lambda: None
        self.m.client_allowed = lambda ip, allowed, gw: False
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/networth")
        self.assertEqual(ctx.exception.code, 403)


def rich_config():
    cfg = dict(CONFIG)
    cfg.update({
        "group_labels": {"Cash": "Bank accounts"},
        "retirement": {"cpf": ["pp:Pension", "pp:CPF OA", "pp:CPF SA",
                               "pp:CPF Investment Account"],
                       "epf": [], "srs": []},
        "cpf_accounts": {"oa": ["pp:CPF OA"], "sa": ["pp:CPF SA"],
                         "medisave": [],
                         "ia": ["pp:CPF Investment Account"]},
        "bills": [{"name": "Insurance", "amount": 1200,
                   "due": "2026-04-15"}],
        "pay_from": "actual:Main:Bank",
        "pay_day": 25,
        "friday_app_url": "friday://open?account={key}&reason={reason}",
        "friday_web_url": "https://example.invalid/friday",
        "app_links": {"actual:Main:Card": "https://example.invalid/card"},
        "statement_day": {"actual:Main:Card": 25},
    })
    return cfg


SPX = [{"date": "2026-01-15", "close": 5000.0},
       {"date": "2026-02-15", "close": 5100.0},
       {"date": "2026-03-15", "close": 5200.0}]


def bench_model():
    return {
        "as_of": "2026-03-15",
        "total": 1000.0,
        "groups": {"Investments": 1000.0},
        "history": [
            {"date": "2026-01-15", "total": 900.0,
             "groups": {"Investments": 900.0}},
            {"date": "2026-02-15", "total": 950.0,
             "groups": {"Investments": 950.0}},
            {"date": "2026-03-15", "total": 1000.0,
             "groups": {"Investments": 1000.0}},
        ],
        "fx": {"USD": 1.3, "SGD": 1},
    }


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.model, self.details = self.m.build_model(
            rich_config(), actual_data(), PP_STATUS, TODAY)
        self.rows = {r["key"]: r for r in self.model["rows"]}

    def test_summary_shape(self):
        s = self.m.summary_projection(self.model, self.details)
        self.assertEqual(s["total"], self.model["total"])
        self.assertAlmostEqual(s["have"], 1300 + 690 + 40000, places=2)
        self.assertAlmostEqual(s["owe"], 30 + 5000, places=2)
        self.assertEqual(s["groups"], self.model["groups"])
        self.assertEqual(s["group_display"]["Cash"], "Bank accounts")
        self.assertIn("notes", s)
        self.assertIn("plan", s)
        self.assertIn("due_refresh_count", s)
        self.assertIn("movers", s)
        self.assertIn("group_movers", s)
        self.assertEqual(s["trend_monthly"], self.model["trend_actual"])
        self.assertEqual(s["trend_daily"], [])

    def test_retirement_scheme_tags(self):
        self.assertEqual(self.rows["pp:Pension"]["scheme"], "cpf")
        self.assertIsNone(self.rows["actual:Main:Bank"]["scheme"])
        # An unmapped Retirement row stays null, never invented.
        cfg = dict(rich_config(), retirement={"cpf": [], "epf": [],
                                              "srs": []})
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        self.assertIsNone(rows["pp:Pension"]["scheme"])

    def test_cpf_sub_tags(self):
        self.assertEqual(self.rows["pp:CPF OA"]["cpf_sub"], "oa")
        self.assertEqual(self.rows["pp:CPF SA"]["cpf_sub"], "sa")
        self.assertEqual(self.rows["pp:CPF Investment Account"]["cpf_sub"],
                         "ia")
        # A CPF row not in cpf_accounts stays null, never guessed.
        self.assertIsNone(self.rows["pp:Pension"]["cpf_sub"])
        self.assertIsNone(self.rows["actual:Main:Bank"]["cpf_sub"])
        # A key in cpf_accounts whose scheme is not cpf gets no sub-tag.
        cfg = dict(rich_config(),
                   cpf_accounts={"oa": ["actual:Main:Bank"], "sa": [],
                                 "medisave": [], "ia": []})
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        rows = {r["key"]: r for r in model["rows"]}
        self.assertIsNone(rows["actual:Main:Bank"]["cpf_sub"])

    def test_liquid_cash_and_housing_budget(self):
        s = self.m.summary_projection(self.model, self.details)
        # Liquid cash is the Cash group total; Retirement is separate.
        self.assertAlmostEqual(s["liquid_cash"], 1300.0, places=2)
        # Housing budget = OA + IA + liquid cash, with the parts shown.
        self.assertAlmostEqual(s["housing_budget"], 20000 + 5000 + 1300,
                               places=2)
        self.assertAlmostEqual(s["housing_parts"]["oa"], 20000.0, places=2)
        self.assertAlmostEqual(s["housing_parts"]["ia"], 5000.0, places=2)
        self.assertAlmostEqual(s["housing_parts"]["liquid_cash"], 1300.0,
                               places=2)
        self.assertEqual(s["housing_missing"], [])

    def test_housing_budget_names_unmapped_parts(self):
        # IA unmapped: the budget is only OA + liquid cash, and IA is named.
        cfg = dict(rich_config(), cpf_accounts={"oa": ["pp:CPF OA"],
                                                "sa": ["pp:CPF SA"],
                                                "medisave": [], "ia": []})
        model, details = self.m.build_model(cfg, actual_data(), PP_STATUS,
                                            TODAY)
        s = self.m.summary_projection(model, details)
        self.assertAlmostEqual(s["housing_budget"], 20000 + 1300, places=2)
        self.assertEqual(s["housing_missing"], ["ia"])
        # Nothing mapped: the budget is just liquid cash.
        cfg = dict(rich_config(), cpf_accounts={"oa": [], "sa": [],
                                                "medisave": [], "ia": []})
        model, details = self.m.build_model(cfg, actual_data(), PP_STATUS,
                                            TODAY)
        s = self.m.summary_projection(model, details)
        self.assertAlmostEqual(s["housing_budget"], 1300.0, places=2)
        self.assertEqual(s["housing_missing"], ["oa", "ia"])

    def test_affordability(self):
        s = self.m.summary_projection(self.model, self.details)
        a = s["affordability"]
        # Housing budget 26300; max price = budget / (0.25 + 0.06).
        max_price = 26300 / 0.31
        self.assertAlmostEqual(a["max_price"], max_price, places=2)
        self.assertAlmostEqual(a["downpayment"], max_price * 0.25, places=2)
        self.assertAlmostEqual(a["costs"], max_price * 0.06, places=2)
        self.assertAlmostEqual(a["loan"], max_price * 0.75, places=2)
        self.assertAlmostEqual(a["downpayment_pct"], 0.25, places=2)
        self.assertAlmostEqual(a["costs_pct"], 0.06, places=2)
        # Debt/asset ratio = (cards + loans) / assets.
        self.assertAlmostEqual(a["debt_asset_ratio"], 5030 / 41990,
                               places=4)
        self.assertAlmostEqual(a["debts"], 5030.0, places=2)
        self.assertAlmostEqual(a["assets"], 41990.0, places=2)

    def test_affordability_without_budget_has_no_max_price(self):
        cfg = dict(rich_config(), cpf_accounts={"oa": [], "sa": [],
                                                "medisave": [], "ia": []},
                   exclude=["pp:Cash mirror", "actual:Main:Mirror",
                            "actual:Main:Bank"])
        model, details = self.m.build_model(cfg, actual_data(), PP_STATUS,
                                            TODAY)
        s = self.m.summary_projection(model, details)
        self.assertAlmostEqual(s["housing_budget"], 0.0, places=2)
        self.assertNotIn("max_price", s["affordability"])
        self.assertIn("reason", s["affordability"])

    def test_affordability_ratio_omitted_when_no_assets(self):
        cfg = dict(rich_config(),
                   exclude=["pp:Cash mirror", "actual:Main:Mirror",
                            "actual:Main:Bank", "pp:Pension",
                            "pp:CPF OA", "pp:CPF SA",
                            "pp:CPF Investment Account",
                            "pp-portfolio:Broker A",
                            "pp-portfolio:Broker B"])
        model, details = self.m.build_model(cfg, actual_data(), PP_STATUS,
                                            TODAY)
        s = self.m.summary_projection(model, details)
        self.assertNotIn("debt_asset_ratio", s["affordability"])

    def test_forecast_formula(self):
        # Hand-computed: total 100000, r=0.04, C=0 -> 5y = 100000*1.04^5.
        model = {"total": 100000.0, "history": []}
        cfg = {"forecast": {"annual_contribution": 0,
                            "expected_return": 0.04}}
        f = self.m.forecast_projection(model, cfg)
        self.assertEqual(f["current"], 100000.0)
        self.assertEqual([h["years"] for h in f["horizons"]], [5, 10, 20])
        self.assertAlmostEqual(f["horizons"][0]["total"],
                               100000 * 1.04 ** 5, places=2)
        self.assertAlmostEqual(f["horizons"][1]["total"],
                               100000 * 1.04 ** 10, places=2)
        self.assertAlmostEqual(f["horizons"][2]["total"],
                               100000 * 1.04 ** 20, places=2)
        self.assertEqual(f["assumptions"]["expected_return"], 0.04)
        self.assertEqual(f["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f["assumptions"]["contribution_source"], "config")
        self.assertEqual(f["assumptions"]["return_source"], "config")

    def test_forecast_linear_when_return_zero(self):
        model = {"total": 100000.0, "history": []}
        cfg = {"forecast": {"annual_contribution": 12000,
                            "expected_return": 0}}
        f = self.m.forecast_projection(model, cfg)
        self.assertAlmostEqual(f["horizons"][0]["total"],
                               100000 + 12000 * 5, places=2)
        self.assertAlmostEqual(f["horizons"][1]["total"],
                               100000 + 12000 * 10, places=2)
        self.assertAlmostEqual(f["horizons"][2]["total"],
                               100000 + 12000 * 20, places=2)

    def test_forecast_defaults(self):
        # No forecast config: 4% return; contribution from savings when
        # known, else a half-year (or longer) history.
        model = {"total": 100000.0,
                 "history": [{"date": "2025-09-16", "total": 90000.0},
                             {"date": "2026-03-15", "total": 100000.0}]}
        f = self.m.forecast_projection(model, {})
        self.assertEqual(f["assumptions"]["expected_return"], 0.04)
        self.assertAlmostEqual(
            f["assumptions"]["annual_contribution"],
            10000 * 365 / 180, places=2)
        s = self.m.forecast_projection(model, {}, savings_per_year=24000.0)
        self.assertEqual(s["assumptions"]["annual_contribution"], 24000.0)
        self.assertEqual(s["assumptions"]["contribution_source"], "savings")
        # Days of snapshots are not extrapolated to a year.
        short = {"total": 100000.0,
                 "history": [{"date": "2026-03-14", "total": 100439.0},
                             {"date": "2026-03-15", "total": 100000.0}]}
        self.assertEqual(self.m.forecast_projection(short, {})
                         ["assumptions"]["contribution_source"], "unset")
        # Too-short history: contribution defaults to 0, source "unset".
        f2 = self.m.forecast_projection({"total": 100000.0, "history": []},
                                        {})
        self.assertEqual(f2["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f2["assumptions"]["contribution_source"], "unset")
        self.assertEqual(f2["assumptions"]["expected_return"], 0.04)
        self.assertEqual(f2["assumptions"]["return_source"], "default")
        f3 = self.m.forecast_projection(
            {"total": 100000.0,
             "history": [{"date": "2026-03-15", "total": 100000.0}]}, {})
        self.assertEqual(f3["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f3["assumptions"]["contribution_source"], "unset")

    def test_friday_url_not_read(self):
        cfg = dict(rich_config(), friday_url="https://t.me/example")
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        self.assertNotIn("friday_url", model)
        self.assertEqual(model["friday_app_url"],
                         "friday://open?account={key}&reason={reason}")
        self.assertEqual(model["friday_web_url"],
                         "https://example.invalid/friday")

    def test_refresh_steps_never_mention_telegram(self):
        for r in self.model["rows"]:
            for step in r["action"]["steps"]:
                self.assertNotIn("telegram", step.lower())
            self.assertNotIn("telegram",
                             (r["action"]["reason"] or "").lower())
        for name in ("STEP_STATEMENT", "STEP_BALANCE", "STEP_PRICES",
                     "STEP_TRADES", "STEP_PP_ACCOUNT"):
            self.assertNotIn("telegram",
                             getattr(self.m, name).lower())

    def test_compute_bills(self):
        plan = self.model["plan"]
        self.assertEqual(plan["next_pay_day"], "2026-03-25")
        self.assertEqual(plan["horizon_label"], "pay day")
        kinds = [b["kind"] for b in plan["bills"]]
        self.assertIn("card", kinds)
        self.assertIn("annual", kinds)
        # Card bill: the Card balance (30) due at the next statement close.
        card = next(b for b in plan["bills"] if b["kind"] == "card")
        self.assertAlmostEqual(card["amount"], 30.0)
        self.assertEqual(card["due"], "2026-03-25")
        annual = next(b for b in plan["bills"] if b["kind"] == "annual")
        self.assertEqual(annual["amount"], 1200)
        self.assertEqual(annual["due"], "2026-04-15")
        # Config bill carries no occurrences field (passthrough is wiki-only).
        self.assertIsNone(annual.get("occurrences"))
        # Due before pay day: the card bill only; the annual one is later.
        self.assertAlmostEqual(plan["due_total"], 30.0)
        self.assertTrue(plan["covered"])
        self.assertEqual([p["name"] for p in plan["pots"]], ["Bank"])

    def cash_check(self, wiki, config=None):
        def row(name, group, sgd, currency="SGD"):
            return {"key": "actual:%s:%s" % (currency, name), "name": name,
                    "source": "Actual", "group": group, "counted": True,
                    "sgd": sgd, "currency": currency}
        rows = [row("demo one", "Cash", 900.0),
                row("demo wallet", "Cash", 50.0, "MYR"),
                row("demo privimiles", "Credit cards", -300.0, "MYR"),
                row("sample rewards", "Credit cards", -100.0)]
        cfg = {"pay_day": 25, "statement_day": {
            "actual:SGD:sample rewards": 20}, **(config or {})}
        bills = [{"name": n, "amount_native": a, "currency": c,
                  "due": "2026-03-18", "cadence": "monthly",
                  "approx_date": False, "paid_by_cpf": False,
                  "payer": payer, "handling": handling}
                 for n, a, c, payer, handling in wiki]
        return self.m.compute_bills(rows, cfg, TODAY, wiki_bills=bills,
                                    rates={"MYR": 0.3})

    def test_bills_are_checked_against_cash_in_their_own_currency(self):
        plan = self.cash_check([
            ("Fibre", 200.0, "MYR", "manual", "manual-pay"),
            ("Tax", 400.0, "SGD", "GIRO demo one", "auto-charge-no-action")])
        # Plenty of cash in total, but not in ringgit: 200 x 0.3 > 50.
        self.assertEqual(
            [(p["currency"], p["due"], p["have"], p["covered"])
             for p in plan["pots"]],
            [("SGD", 500.0, 900.0, True), ("MYR", 60.0, 50.0, False)])
        self.assertFalse(plan["covered"])
        self.assertAlmostEqual(plan["due_total"], 560.0)

    def test_a_bill_charged_to_a_card_needs_no_cash_of_its_own(self):
        plan = self.cash_check([
            ("Gym", 90.0, "SGD", "sample rewards card", "auto-charge-watch"),
            ("Cover", 90.0, "MYR", "demo prvi miles elite (my)",
             "auto-charge-watch"),
            ("Toll", 7.0, "SGD", "Debit card", "auto-charge-watch"),
            ("Phone", 10.0, "SGD", "Card", "auto-charge-watch"),
            ("Power", 40.0, "SGD", "GIRO demo one", "auto-charge-no-action"),
            ("Other", 5.0, "SGD", "demo one", "auto-charge-watch")])
        # The card's own bill (100) is in; what will be charged to it is not.
        self.assertEqual([(p["currency"], p["due"]) for p in plan["pots"]],
                         [("SGD", 152.0)])

    def test_bills_without_an_amount_are_named(self):
        plan = self.cash_check([
            ("water", None, "MYR", "manual", "manual-pay"),
            ("Someone else's", None, "MYR", "not owner's", "not-mine"),
            ("Tram pass", 9.0, "EUR", "manual", "manual-pay")])
        pots = {p["currency"]: p for p in plan["pots"]}
        self.assertEqual(pots["MYR"]["unknown"], ["water"])
        self.assertTrue(pots["MYR"]["covered"])
        # No euro account and no euro rate: the SGD cash has to pay it.
        self.assertEqual(pots["SGD"]["unknown"], ["Tram pass"])

    def test_pay_from_account_answers_for_its_own_currency(self):
        plan = self.cash_check(
            [("Fibre", 100.0, "MYR", "manual", "manual-pay")],
            {"pay_from": "actual:SGD:demo one"})
        self.assertEqual([(p["name"], p["have"]) for p in plan["pots"]],
                         [("demo one", 900.0), ("Cash", 50.0)])

    def paid_check(self, lines, next_due="2026-04-18", **bill):
        ledger = [{"date": d, "payee": p, "amount": a, "currency": c,
                   "kind": k, "category": "Fun"} for d, p, a, c, k in lines]
        wiki = [{"name": "demo radio premium", "amount_native": 20.0,
                 "currency": "MYR", "due": "2026-03-18", "payer": "manual",
                 "next_due": next_due, "cadence": "monthly",
                 "approx_date": False, "paid_by_cpf": False, **bill}]
        return self.m.compute_bills([], {"pay_day": 25},
                                    dt.date(2026, 3, 18), wiki,
                                    rates={"MYR": 0.3}, ledger=ledger)

    def test_a_paid_bill_moves_on_to_its_next_date(self):
        plan = self.paid_check([("2026-03-18", "demo radio", -20.4, "MYR",
                                 "expense")])
        self.assertEqual([(b["due"], b["paid_due"]) for b in plan["bills"]],
                         [("2026-04-18", "2026-03-18")])
        self.assertEqual(plan["due_total"], 0)
        # Paid from an account in another currency.
        plan = self.paid_check([("2026-03-12", "demo radio", -6.0, "SGD",
                                 "uncategorised")])
        self.assertEqual(plan["bills"][0]["due"], "2026-04-18")
        # The last payment of a bill that ends.
        plan = self.paid_check([("2026-03-18", "demo radio", -20.0, "MYR",
                                 "expense")], next_due=None)
        self.assertEqual(plan["bills"], [])

    def test_a_bill_stays_until_its_own_payment_is_seen(self):
        for line in (("2026-02-18", "demo radio", -20.0, "MYR", "expense"),
                     ("2026-03-17", "demo radio", -35.0, "MYR", "expense"),
                     ("2026-03-17", "demo radio", 20.0, "MYR", "expense"),
                     ("2026-03-17", "other shop", -20.0, "MYR", "expense"),
                     ("2026-03-17", "demo radio", -20.0, "MYR", "to_budget"),
                     ("2026-03-17", "demo radio", -20.0, "EUR", "expense")):
            plan = self.paid_check([line])
            self.assertEqual(plan["bills"][0]["due"], "2026-03-18", line)
            self.assertAlmostEqual(plan["due_total"], 6.0)
        # An amount that varies cannot be confirmed.
        plan = self.paid_check([("2026-03-17", "demo radio", -20.0, "MYR",
                                 "expense")], amount_native=None)
        self.assertEqual(plan["bills"][0]["due"], "2026-03-18")

    def test_one_payment_settles_one_bill(self):
        def bill(name):
            return {"name": name, "amount_native": 20.0, "currency": "SGD",
                    "due": "2026-03-18", "next_due": "2026-04-18",
                    "cadence": "monthly", "approx_date": False,
                    "paid_by_cpf": False, "payer": "manual"}
        plan = self.m.compute_bills(
            [], {"pay_day": 25}, dt.date(2026, 3, 18),
            [bill("demo cover one"), bill("demo cover two")],
            ledger=[{"date": "2026-03-17", "payee": "demo cover",
                     "amount": -20.0, "currency": "SGD", "kind": "expense"}])
        self.assertEqual(sorted(b["due"] for b in plan["bills"]),
                         ["2026-03-18", "2026-04-18"])

    def test_rent_bill_takes_share_from_actual_ledger(self):
        # Wiki lists rent without an amount; the share is the median
        # monthly net in the (shared) Rent category of the AB ledger:
        # full rent out, partner repayments back in.
        def line(month, amount):
            return {"date": month + "-20", "budget": "Darren SGD",
                    "currency": "SGD", "category": "Rent",
                    "kind": "expense", "amount": amount}
        ledger = []
        for month, repay in (("2026-01", 2141.37), ("2026-02", 1983.38),
                             ("2026-03", 2050.71)):
            ledger.append(line(month, -3006.0))
            ledger.append(line(month, repay))
        # Current month is ignored (incomplete).
        ledger.append(line("2026-04", -3006.0))
        wiki = [{"name": "Rent via Rently", "amount_native": None,
                 "currency": "SGD", "due": "2026-04-20",
                 "cadence": "monthly", "approx_date": False,
                 "paid_by_cpf": False, "payer": "GIRO", "occurrences": None}]
        plan = self.m.compute_bills([], {"pay_day": 25},
                                    dt.date(2026, 4, 14), wiki,
                                    rates={"SGD": 1.0}, ledger=ledger)
        rent = next(b for b in plan["bills"] if "Rent" in b["name"])
        # Nets: Jan 864.63, Feb 1022.62, Mar 955.29 -> median 955.29.
        self.assertAlmostEqual(rent["amount"], 955.29)
        self.assertEqual(rent["currency"], "SGD")

    def test_shared_repaid_bill_takes_net_share_from_ledger(self):
        # A `shared-repaid` wiki row is billed gross then repaid in full
        # (like rent): the Plan amount is the median monthly net of the
        # matched bill lines minus repayments near them, not the gross.
        def line(month, amount, payee):
            return {"date": month + "-16", "budget": "Darren SGD",
                    "currency": "SGD", "category": "Utilities",
                    "kind": "expense", "amount": amount, "payee": payee}
        ledger = []
        for month, repay in (("2026-01", 29.99), ("2026-02", 20.0)):
            ledger.append(line(month, -29.99, "WhizComms"))
            ledger.append(line(month, repay, "Flatmate"))
        # March's repayment lands on 2 April: it still nets against the
        # March bill (nearest-bill-month attribution, like rent).
        ledger.append(line("2026-03", -29.99, "WhizComms"))
        ledger.append(dict(line("2026-04", 29.99, "Flatmate"),
                           date="2026-04-02"))
        # Current month is ignored (incomplete); its bill (28th) is
        # nearer the March bill than the 2 April repayment is to it,
        # so the repayment still attributes to March.
        ledger.append(dict(line("2026-04", -29.99, "WhizComms"),
                           date="2026-04-28"))
        wiki = [{"name": "WhizComms broadband", "amount_native": 29.99,
                 "currency": "SGD", "due": "2026-04-16",
                 "cadence": "monthly", "approx_date": False,
                 "paid_by_cpf": False, "payer": "Card",
                 "occurrences": None, "group": "Phone & internet",
                 "shared_repaid": True}]
        plan = self.m.compute_bills([], {"pay_day": 25},
                                    dt.date(2026, 4, 14), wiki,
                                    rates={"SGD": 1.0}, ledger=ledger)
        bill = next(b for b in plan["bills"] if "WhizComms" in b["name"])
        # Nets: Jan 0.00, Feb 9.99, Mar 0.00 -> median 0.00.
        self.assertAlmostEqual(bill["amount"], 0.0)
        self.assertEqual(bill["group"], "Phone & internet")
        self.assertTrue(bill["shared_repaid"])

    def test_dividends_ytd_sgd_conversion(self):
        rates = {"USD": 1.3}
        st = {"dividends_ytd": {"SGD": 100.0, "USD": 50.0}}
        self.assertAlmostEqual(self.m._dividends_ytd_sgd(st, rates), 165.0)
        st = {"dividends_ytd": {"EUR": 10.0}}
        self.assertIsNone(self.m._dividends_ytd_sgd(st, rates))
        self.assertIsNone(self.m._dividends_ytd_sgd(None, rates))

    def test_insight_note_amounts_have_thousands_separators(self):
        key = self.model["rows"][0]["key"]
        details = {key: {"history": {"values_sgd": [0, -12345.0]}}}
        notes = self.m.insight_notes(self.model, details, [])
        self.assertTrue(any("-S$12,345 " in n["text"] for n in notes), notes)

    def spending_note(self, *lines):
        ledger = [{"date": d, "budget": "Main", "currency": "SGD",
                   "category": c, "group": g, "payee": "", "notes": "",
                   "kind": "expense", "amount": -a} for d, c, a, g in lines]
        details = {"__spending__": {"ledger": ledger, "budgets": [],
                                    "rates": {}}}
        self.m.load_config = lambda: {}
        return [n["text"] for n in self.m.insight_notes(
            self.model, details, []) if n["route"] == "/spending"][0]

    def test_spending_note_names_what_caused_the_change(self):
        # Down overall because of travel; food went up and is not the reason.
        # Spending after this day last month (900) is not compared.
        text = self.spending_note(
            ("2026-03-02", "Food", 80.0, "Lifestyle"),
            ("2026-02-02", "Food", 50.0, "Lifestyle"),
            ("2026-02-10", "Travel", 400.0, "Lifestyle"),
            ("2026-02-27", "Travel", 900.0, "Lifestyle"))
        self.assertEqual(text, (
            "Spending is down so far this month: S$80 against S$450 by this "
            "day last month, mostly Travel (S$0 vs S$400)."))

    def test_spending_note_when_up_or_level(self):
        self.assertIn("up so far this month: S$90 against S$50 by this day "
                      "last month, mostly Food (S$90 vs S$50).",
                      self.spending_note(
                          ("2026-03-02", "Food", 90.0, "Lifestyle"),
                          ("2026-02-02", "Food", 50.0, "Lifestyle")))
        self.assertEqual(
            self.spending_note(("2026-03-02", "Food", 50.2, "Lifestyle"),
                               ("2026-02-02", "Food", 50.0, "Lifestyle")),
            "Spending is level with last month so far: S$50.")

    def test_insight_notes_have_routes_and_no_recommendations(self):
        notes = self.m.insight_notes(self.model, self.details, [])
        self.assertTrue(notes)
        for n in notes:
            self.assertIn("text", n)
            self.assertIn("route", n)
            self.assertNotIn("should", n["text"].lower())
            self.assertNotIn("recommend", n["text"].lower())
        # The annual bill due next month is noted.
        self.assertTrue(any("Insurance" in n["text"] for n in notes))
        # The largest mover (Bank, +500 this month) is noted.
        self.assertTrue(any("Bank" in n["text"] for n in notes))

    def test_benchmark_rebased_to_100(self):
        b = self.m.benchmark_projection("1Y", bench_model(), SPX)
        self.assertTrue(b["available"])
        self.assertEqual(b["currency"], "SGD")
        self.assertEqual(b["return_type"], "value change, including money added")
        self.assertEqual(b["source"], "Yahoo ^GSPC (Stooq fallback)")
        with_index = dict(bench_model(), trend_investments={
            "labels": [h["date"] for h in bench_model()["history"]],
            "values": [1.0] * len(bench_model()["history"]),
            "index": [100.0 + i for i in range(len(bench_model()["history"]))]})
        bi = self.m.benchmark_projection("All", with_index, SPX)
        self.assertIn("time-weighted", bi["return_type"])
        self.assertEqual(b["portfolio"]["values"][0], 100.0)
        self.assertEqual(b["spx"]["values"][0], 100.0)
        self.assertAlmostEqual(b["portfolio_return"], 1000 / 900 - 1,
                               places=4)
        self.assertAlmostEqual(b["spx_return"], 5200 / 5000 - 1, places=4)
        self.assertAlmostEqual(b["gap"],
                               b["portfolio_return"] - b["spx_return"],
                               places=4)

    def test_benchmark_ytd_starts_at_year_start(self):
        model = dict(bench_model(), history=[{"date": "2025-12-15",
                                              "total": 800.0,
                                              "groups": {"Investments": 800.0}}]
                     + bench_model()["history"])
        spx = [{"date": "2025-12-15", "close": 4800.0}] + SPX
        b = self.m.benchmark_projection("YTD", model, spx)
        self.assertTrue(b["available"])
        self.assertEqual(b["period"], "YTD")
        self.assertEqual(b["coverage_start"], "2026-01-01")
        # Base is the first 2026 point (900), not the Dec 2025 point.
        self.assertAlmostEqual(b["portfolio_return"], 1000 / 900 - 1,
                               places=4)

    def test_benchmark_unavailable_reasons(self):
        self.m.fetch_spx = lambda: None  # feed down
        self.assertFalse(self.m.benchmark_projection(
            "1Y", bench_model(), None)["available"])
        short = dict(bench_model(), history=bench_model()["history"][:1])
        b = self.m.benchmark_projection("1Y", short, SPX)
        self.assertFalse(b["available"])
        self.assertIn("short", b["reason"])
        nofx = dict(bench_model(), fx={})
        b = self.m.benchmark_projection("1Y", nofx, SPX)
        self.assertFalse(b["available"])
        self.assertIn("USD", b["reason"])

    def test_spx_csv_parsing(self):
        text = ("Date,Open,High,Low,Close,Volume\n"
                "2026-03-15,5200,5210,5190,5200,100\n"
                "bad-row\n"
                "2026-03-14,5100,5110,5090,5100,100\n"
                "2026-03-13,, , ,,\n")
        rows = self.m._parse_spx_csv(text)
        self.assertEqual(rows, [{"date": "2026-03-14", "close": 5100.0},
                                {"date": "2026-03-15", "close": 5200.0}])

    def test_spx_cache_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "spx.json")
            self.m.SPX_CACHE = path
            self.m._spx_cache = {"at": 0.0, "closes": None}
            self.assertIsNone(self.m.load_spx_cache())
            now = dt.datetime.now().isoformat(timespec="seconds")
            with open(path, "w") as f:
                json.dump({"fetched_at": now, "closes": SPX}, f)
            self.assertEqual(self.m.load_spx_cache(), SPX)
            # Stale file (older than the TTL) is ignored.
            old = (dt.datetime.now() - dt.timedelta(days=2)).isoformat(
                timespec="seconds")
            with open(path, "w") as f:
                json.dump({"fetched_at": old, "closes": SPX}, f)
            self.m._spx_cache = {"at": 0.0, "closes": None}
            self.assertIsNone(self.m.load_spx_cache())


class ForecastUpdateTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_old_edit_tokens_are_ignored(self):
        # One password everywhere (friday-os#97): only the owner's password,
        # by hash. The old reminders token and router key hash are ignored.
        import hashlib
        names = ("CODEX_ROUTER_AUTH_PASSWORD", "REMINDERS_EDIT_TOKEN",
                 "NETWORTH_EDIT_TOKEN", "ROUTER_KEY_SHA256", "FRIDAY_PASSWORD_SHA256")
        saved = {k: os.environ.pop(k, None) for k in names}

        def restore():
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        self.addCleanup(restore)
        os.environ["CODEX_ROUTER_AUTH_PASSWORD"] = "router-key"
        os.environ["REMINDERS_EDIT_TOKEN"] = "old-token"
        os.environ["ROUTER_KEY_SHA256"] = hashlib.sha256(b"old-token").hexdigest()
        m = load_module()
        self.assertFalse(m.editing_enabled())
        self.assertFalse(m.edit_key_ok("old-token"))
        os.environ["FRIDAY_PASSWORD_SHA256"] = hashlib.sha256(b"owner-password").hexdigest()
        self.assertTrue(load_module().edit_key_ok("owner-password"))

    def test_owner_password_by_hash(self):
        import hashlib
        m = load_module()
        m.FRIDAY_PASSWORD_SHA256 = hashlib.sha256(b"owner-password").hexdigest()
        self.assertTrue(m.editing_enabled())
        self.assertTrue(m.edit_key_ok("owner-password"))
        self.assertFalse(m.edit_key_ok("owner-password "))
        self.assertFalse(m.edit_key_ok(m.FRIDAY_PASSWORD_SHA256))
        self.assertFalse(m.edit_key_ok(""))
        self.assertFalse(m.edit_key_ok("kéy"))
        m.FRIDAY_PASSWORD_SHA256 = "not-a-hash"
        self.assertFalse(m.editing_enabled())
        self.assertFalse(m.edit_key_ok("owner-password"))
        m.FRIDAY_PASSWORD_SHA256 = ""
        self.assertFalse(m.editing_enabled())

    def test_apply_update_sets_only_supplied_keys(self):
        cfg = {"budgets": [{"id": "My SGD"}],
               "cpf_accounts": {"oa": ["actual:Main:CPF"]},
               "retirement": {"cpf": ["actual:Main:CPF"]},
               "forecast": {"annual_contribution": 6000,
                            "expected_return": 0.03}}
        new = self.m.apply_forecast_update(
            cfg, {"annual_contribution": 12000})
        self.assertEqual(new["forecast"]["annual_contribution"], 12000)
        self.assertEqual(new["forecast"]["expected_return"], 0.03)
        self.assertEqual(new["budgets"], cfg["budgets"])
        self.assertEqual(new["cpf_accounts"], cfg["cpf_accounts"])
        self.assertEqual(new["retirement"], cfg["retirement"])
        # The input is untouched; a missing forecast key is created.
        self.assertEqual(cfg["forecast"]["annual_contribution"], 6000)
        new2 = self.m.apply_forecast_update(
            {"budgets": []}, {"expected_return": 0.05})
        self.assertEqual(new2["forecast"], {"expected_return": 0.05})
        # A non-dict forecast value is replaced, not merged into.
        new3 = self.m.apply_forecast_update(
            {"forecast": "garbage"}, {"annual_contribution": 1000})
        self.assertEqual(new3["forecast"], {"annual_contribution": 1000})

    def test_apply_update_rejects_bad_payloads(self):
        cfg = {"forecast": {"annual_contribution": 6000}}
        bad = ({"annual_contribution": 1, "bogus": 2},
               {},
               {"annual_contribution": -1},
               {"annual_contribution": "12000"},
               {"annual_contribution": True},
               {"annual_contribution": float("nan")},
               {"annual_contribution": float("inf")},
               {"expected_return": 4},
               {"expected_return": "0.04"},
               {"expected_return": True})
        for payload in bad:
            with self.assertRaises(ValueError, msg=repr(payload)):
                self.m.apply_forecast_update(cfg, payload)

    def test_apply_update_accepts_edges(self):
        cfg = {}
        new = self.m.apply_forecast_update(
            cfg, {"annual_contribution": 0, "expected_return": 0})
        self.assertEqual(new["forecast"]["annual_contribution"], 0)
        self.assertEqual(new["forecast"]["expected_return"], 0)
        for r in (-0.1, 1, -1):
            new = self.m.apply_forecast_update(cfg, {"expected_return": r})
            self.assertEqual(new["forecast"]["expected_return"], r)

    def test_forecast_unset_sources(self):
        model = {"total": 100000.0, "history": []}
        f = self.m.forecast_projection(model, {})
        self.assertEqual(f["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f["assumptions"]["contribution_source"], "unset")
        self.assertEqual(f["assumptions"]["expected_return"], 0.04)
        self.assertEqual(f["assumptions"]["return_source"], "default")

    def test_forecast_history_source(self):
        model = {"total": 100000.0,
                 "history": [{"date": "2025-09-16", "total": 90000.0},
                             {"date": "2026-03-15", "total": 100000.0}]}
        f = self.m.forecast_projection(model, {})
        self.assertAlmostEqual(
            f["assumptions"]["annual_contribution"],
            10000 * 365 / 180, places=2)
        self.assertEqual(f["assumptions"]["contribution_source"], "history")

    def test_forecast_config_zero_is_config(self):
        # The owner-set-0 case: 0 appears only when the owner set 0.
        model = {"total": 100000.0, "history": []}
        f = self.m.forecast_projection(
            model, {"forecast": {"annual_contribution": 0}})
        self.assertEqual(f["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f["assumptions"]["contribution_source"], "config")

    def test_forecast_garbage_config_falls_through(self):
        model = {"total": 100000.0, "history": []}
        f = self.m.forecast_projection(
            model, {"forecast": {"annual_contribution": "abc",
                                 "expected_return": "high"}})
        self.assertEqual(f["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f["assumptions"]["contribution_source"], "unset")
        self.assertEqual(f["assumptions"]["expected_return"], 0.04)
        self.assertEqual(f["assumptions"]["return_source"], "default")
        # Garbage contribution falls through to the history pace.
        model2 = {"total": 100000.0,
                  "history": [{"date": "2025-09-16", "total": 90000.0},
                              {"date": "2026-03-15", "total": 100000.0}]}
        f2 = self.m.forecast_projection(
            model2, {"forecast": {"annual_contribution": "abc"}})
        self.assertEqual(f2["assumptions"]["contribution_source"], "history")

    def test_forecast_sources_are_independent(self):
        model = {"total": 100000.0, "history": []}
        f = self.m.forecast_projection(
            model, {"forecast": {"annual_contribution": 12000}})
        self.assertEqual(f["assumptions"]["contribution_source"], "config")
        self.assertEqual(f["assumptions"]["return_source"], "default")
        # A non-dict forecast value falls through instead of crashing.
        f2 = self.m.forecast_projection(model, {"forecast": "garbage"})
        self.assertEqual(f2["assumptions"]["contribution_source"], "unset")
        self.assertEqual(f2["assumptions"]["return_source"], "default")


class NewRoutesTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        model, details = self.m.build_model(
            rich_config(), actual_data(), PP_STATUS, TODAY)
        model["history"] = [
            {"date": "2026-02-15", "total": 36900.0,
             "groups": {"Cash": 1300.0, "Investments": 600.0,
                        "Retirement": 40000.0}},
            {"date": "2026-03-01", "total": 36930.0,
             "groups": {"Cash": 1300.0, "Investments": 630.0,
                        "Retirement": 40000.0}},
            {"date": "2026-03-15", "total": 36960.0,
             "groups": {"Cash": 1300.0, "Investments": 690.0,
                        "Retirement": 40000.0}},
        ]
        self.model = model
        self.details = details
        self.m.current_model = lambda refresh=False: json.dumps(model)
        self.m._cache["body"] = json.dumps(model)
        self.m._cache["details"] = details
        self.m.fetch_spx = lambda: SPX
        self.server = HTTPServer(("127.0.0.1", 0), self.m.Handler)
        threading.Thread(target=self.server.serve_forever,
                         daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read()

    def use_config(self, content):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "config.json")
        with open(path, "w") as f:
            if isinstance(content, str):
                f.write(content)
            else:
                json.dump(content, f)
        self.m.CONFIG = path
        self.m.FRIDAY_PASSWORD_SHA256 = hashlib.sha256(b"test-token").hexdigest()
        return path

    def post(self, path, body=None, token="test-token", raw=None):
        data = raw if raw is not None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            text = exc.read().decode()
            try:
                return exc.code, json.loads(text)
            except ValueError:
                return exc.code, {}

    def test_no_stale_caching_and_client_log(self):
        for path in ("/", "/app.js", "/app.css", "/sw.js"):
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                self.assertEqual(r.headers.get("Cache-Control"), "no-cache",
                                 path)
        with urllib.request.urlopen(self.base + "/api/client-log?m=boom",
                                    timeout=5) as r:
            self.assertEqual(r.status, 204)
        status, _, body = self.get("/")
        self.assertIn(b"nwFail", body)
        self.assertNotIn(b"document.write", body)

    def test_settings_post(self):
        path = self.use_config({"groups": {}})
        key = self.model["rows"][0]["key"]
        status, body = self.post("/api/settings", {
            "action": "account", "key": key, "group": "Other assets"})
        self.assertEqual((status, body), (200, {"ok": True}))
        with open(path) as f:
            self.assertEqual(json.load(f)["groups"], {key: "Other assets"})
        status, _ = self.post("/api/settings", {
            "action": "account", "key": key, "group": "Other assets"},
            token="wrong")
        self.assertEqual(status, 403)
        status, body = self.post("/api/settings", {
            "action": "account", "key": "no-such", "group": "Cash"})
        self.assertEqual(status, 400)

    def test_settings_get(self):
        chosen = {
            "groups": {"actual:Main:Bank": "Cash"},
            "exclude": ["pp:Cash mirror"],
            "retirement": {"cpf": ["actual:Main:CPF"]},
            "cpf_accounts": {"oa": ["actual:Main:CPF"]},
            "refresh_mode": {"actual:Main:Bank": "manual"},
            "checked": {"actual:Main:Bank": "2026-03-01"},
            "loan_instalments": {"actual:Main:Loan": 500},
            "loan_ends": {"actual:Main:Loan": "2030-01-01"},
            "funding_accounts": ["actual:Main:Bank"],
            "mirrors": {"pp:Cash mirror": {"of": ["actual:Main:Bank"]}},
            "shared_categories": ["Rent"],
            "group_kinds": {"Essential": "commitment"},
            "category_kinds": {"Food": "variable"},
            "category_merge": {"Lunch": "Food"},
            "emergency_months": 0,
            "statement_day": {"actual:Main:Card": 25},
            "pay_day": 25, "pay_from": "actual:Main:Bank"}
        path = self.use_config({
            **chosen,
            "forecast": {"annual_contribution": 0, "expected_return": 0.04,
                         "note": "not for the app"},
            "budgets": [{"id": "Main", "currency": "SGD"}],
            "wiki_bills": "/private/page.md", "app_links": {"k": "https://x"},
            "a name from tomorrow": "secret"})
        before = Path(path).read_bytes()
        status, ctype, body = self.get("/api/settings")
        self.assertEqual((status, ctype), (200, "application/json"))
        self.assertEqual(json.loads(body), {
            "settings": {**chosen, "forecast": {"annual_contribution": 0,
                                                "expected_return": 0.04}},
            "bills": [], "separate_bills": [], "card_fees": []})
        self.assertEqual(Path(path).read_bytes(), before)
        # The reminders proxy may keep the prefix, and nothing is set yet.
        self.use_config({})
        self.assertEqual(json.loads(self.get("/networth/api/settings")[2]),
                         {"settings": {}, "bills": [], "separate_bills": [],
                          "card_fees": []})
        # Only for the addresses that may read the rest.
        self.m.client_allowed = lambda *a: False
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.get("/api/settings")
        self.assertEqual(err.exception.code, 403)

    def test_settings_get_tells_what_the_wiki_says(self):
        pages = tempfile.TemporaryDirectory()
        self.addCleanup(pages.cleanup)
        bills, cards = (os.path.join(pages.name, n) for n in ("b.md", "c.md"))
        with open(bills, "w") as f:
            f.write("""Pay day: 1st of the month.

## Bills

| id | name | amount | currency | cadence | due | payer | handling | group | notes | actual |
|---|---|---|---|---|---|---|---|---|---|---|
| gym | Gym | 90 | SGD | monthly | 2025-12-31 | Card | manual-pay | Health | a private note; ends 2027-02-01 | |
| suite | Suite | 540 | MYR | annual | 2026-11-06 | Card | not-mine | | own share RM90; shared-repaid | |
| power | Power | actual | SGD | monthly | actual | Bank | manual-pay | | | grid |

## Confirmed separate

- Suite / Gym — confirmed separate 2026-01-01: two contracts
""")
        with open(cards, "w") as f:
            f.write(CardFeeTests.PAGE)
        self.use_config({"pay_day": 25, "wiki_bills": bills,
                         "wiki_cards": cards})
        self.m.HISTORY = os.path.join(pages.name, "history.json")
        self.m.today_local = lambda: TODAY
        self.m.get_ecb_rates = lambda today: ({"MYR": 0.3}, None)
        self.m.fetch_schedules = lambda config: []
        self.m.bill_in_actual = lambda *a: {"amount": 42.5,
                                            "date": "2026-02-20"}
        self.m._do_rebuild(time.time(), (actual_data(), PP_STATUS, []))
        out = json.loads(self.get("/api/settings")[2])
        self.assertEqual(out["settings"], {"pay_day": 1})
        gym, suite, power = out["bills"]
        self.assertEqual(gym, {
            "id": "gym", "name": "Gym", "cadence": "monthly",
            "due": "2026-03-31", "first_due": "2025-12-31",
            "ends": "2027-02-01", "amount_native": 90.0, "currency": "SGD",
            "amount_from_actual": False, "due_from_actual": False,
            "actual": "", "payer": "Card", "handling": "manual-pay",
            "group": "Health", "shared_repaid": False, "own_share": False})
        self.assertEqual(
            (suite["amount_native"], suite["amount_gross_native"],
             suite["own_share"], suite["shared_repaid"], suite["ends"]),
            (90.0, 540.0, True, True, None))
        self.assertEqual(
            (power["amount_from_actual"], power["due_from_actual"],
             power["actual"], power["amount_native"], power["first_due"]),
            (True, True, "grid", 42.5, "2026-02-20"))
        self.assertEqual(out["separate_bills"], [["gym", "suite"]])
        self.assertIn("Alpha Card annual fee",
                      [f["name"] for f in out["card_fees"]])
        # It is no account, and the other answers do not have it.
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.get("/api/account?key=__settings__")
        self.assertEqual(err.exception.code, 404)
        self.assertNotIn("__settings__", self.m._cache["details"])
        self.assertNotIn("first_due", self.m._cache["body"])

    def test_all_shell_routes_serve_html(self):
        for path in ("/", "/accounts", "/accounts/actual%3AMain%3ABank",
                     "/activity", "/plan", "/insights", "/refresh",
                     "/settings", "/retirement", "/portfolio",
                     "/allocation", "/forecast"):
            status, ctype, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("text/html", ctype, path)
            self.assertIn(b'id="view"', body, path)

    def test_manifest(self):
        status, ctype, body = self.get("/manifest.json")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", ctype)
        man = json.loads(body)
        self.assertEqual(man["name"], "Nett")
        # Android paints the start-up screen and the strip behind the system
        # buttons in this colour, so a dark page asks for the dark one.
        dark = json.loads(self.get("/manifest.json?theme=dark")[2])
        self.assertEqual(man["background_color"], "#f3f3f1")
        self.assertEqual(dark["background_color"], "#111113")
        self.assertEqual(dark["start_url"], man["start_url"])
        self.assertEqual(man["display"], "standalone")
        self.assertTrue(man["start_url"])
        self.assertTrue(any(i["sizes"] == "192x192"
                            for i in man["icons"]))
        self.assertTrue(any(i["sizes"] == "512x512"
                            for i in man["icons"]))

    def test_font_is_served(self):
        status, ctype, body = self.get("/inter.woff2")
        self.assertEqual((status, ctype), (200, "font/woff2"))
        self.assertTrue(body.startswith(b"wOF2"))

    def use_art(self, *names):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in names:
            path = os.path.join(tmp.name, "art", name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"image")
        with open(os.path.join(tmp.name, "secret.png"), "wb") as f:
            f.write(b"secret")
        self.m.ART_DIR = os.path.join(tmp.name, "art")

    def test_art_is_served_from_the_private_folder_only(self):
        self.use_art("cards/demo.webp", "cards/notes.txt")
        self.assertEqual(self.get("/art/cards/demo.webp?v=1"),
                         (200, "image/webp", b"image"))
        self.assertEqual(self.get("/networth/art/cards/demo.webp")[0], 200)
        for path in ("/art/cards/missing.webp", "/art/cards/notes.txt",
                     "/art/../secret.png", "/art/cards/../../secret.png",
                     "/art/cards/%2e%2e/%2e%2e/secret.png", "/art/other/x.png"):
            with self.assertRaises(urllib.error.HTTPError, msg=path) as err:
                self.get(path)
            self.assertEqual(err.exception.code, 404, path)

    def test_art_matches_accounts_by_file_name(self):
        self.use_art("cards/demo.webp", "cards/demo-duo.webp",
                     "cards/demo-duo-plus.png", "logos/demo.png")
        rows = [{"name": n} for n in (
            "Demo card", "Demo duo visa", "Demo duo+ visa", "demolition",
            "other")]
        self.m.attach_art(rows)
        cards = [r["art"].get("card", "").split("?")[0] for r in rows]
        self.assertEqual(cards, ["cards/demo.webp", "cards/demo-duo.webp",
                                 "cards/demo-duo-plus.png", "", ""])
        self.assertEqual(rows[0]["art"]["logo"].split("?")[0],
                         "logos/demo.png")
        self.assertEqual(rows[4]["art"], {})

    def test_art_tolerates_a_typo_but_not_another_name(self):
        self.use_art("logos/demobank.png", "logos/provident-fund.png",
                     "logos/abc.png")
        rows = [{"name": n} for n in (
            "Provdent fund", "demo's provident", "debank", "abd one",
            "Demobanks")]
        self.m.attach_art(rows)
        logos = [r["art"].get("logo", "").split("?")[0] for r in rows]
        self.assertEqual(logos, ["logos/provident-fund.png", "", "", "",
                                 "logos/demobank.png"])

    def test_art_can_differ_by_currency(self):
        self.use_art("cards/demo-pay.png", "cards/demo-pay-myr.png")
        rows = [{"name": "Demo pay", "currency": c} for c in ("SGD", "MYR")]
        self.m.attach_art(rows)
        self.assertEqual([r["art"]["card"].split("?")[0] for r in rows],
                         ["cards/demo-pay.png", "cards/demo-pay-myr.png"])

    def test_art_folder_is_optional(self):
        self.m.ART_DIR = "/nonexistent"
        rows = [{"name": "Demo card"}]
        self.m.attach_art(rows)
        self.assertEqual(rows[0]["art"], {})

    def test_service_worker_and_icons(self):
        status, ctype, body = self.get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", ctype)
        self.assertIn(b"withTimeout", body)
        # Versioned by the front-end files, so any change is a new worker,
        # and it waits for the page to say when to switch.
        version = json.loads(self.get("/api/version")[2])["version"]
        self.assertRegex(version, r"^[0-9a-f]{12}$")
        self.assertIn(("networth-" + version).encode(), body)
        self.assertIn(b"SKIP_WAITING", body)
        self.assertNotIn(b"self.skipWaiting()));", body)
        for path, size in (("/icons/icon-192.png", 192),
                           ("/icons/icon-512.png", 512)):
            status, ctype, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("image/png", ctype, path)
            self.assertTrue(body.startswith(b"\x89PNG\r\n\x1a\n"), path)
            # IHDR width/height are the requested size.
            self.assertEqual(int.from_bytes(body[16:20], "big"), size, path)
            self.assertEqual(int.from_bytes(body[20:24], "big"), size, path)

    def test_api_summary(self):
        status, ctype, body = self.get("/api/summary")
        self.assertEqual(status, 200)
        s = json.loads(body)
        self.assertAlmostEqual(s["total"], 36960.0, places=2)
        self.assertEqual(s["group_display"]["Cash"], "Bank accounts")
        self.assertEqual(s["plan"]["next_pay_day"], "2026-03-25")

    def test_api_benchmark(self):
        status, _, body = self.get("/api/benchmark?period=1Y")
        b = json.loads(body)
        self.assertTrue(b["available"])
        self.assertEqual(b["portfolio"]["values"][0], 100.0)
        self.assertEqual(b["return_type"], "value change, including money added")

    def test_api_benchmark_unavailable(self):
        self.m.fetch_spx = lambda: None
        status, _, body = self.get("/api/benchmark?period=1Y")
        b = json.loads(body)
        self.assertFalse(b["available"])
        self.assertIn("reason", b)

    def test_api_forecast(self):
        self.m.load_config = lambda: {}
        status, _, body = self.get("/api/forecast")
        self.assertEqual(status, 200)
        f = json.loads(body)
        self.assertEqual(f["current"], 36960.0)
        self.assertEqual([h["years"] for h in f["horizons"]], [5, 10, 20])
        self.assertEqual(f["assumptions"]["expected_return"], 0.04)
        # 28 days of snapshots are too short to extrapolate, and the
        # fixture has no spending ledger, so nothing is assumed.
        self.assertEqual(f["assumptions"]["contribution_source"], "unset")

    def test_post_forecast_needs_token(self):
        path = self.use_config({"budgets": []})
        status, body = self.post("/api/forecast",
                                 {"annual_contribution": 12000},
                                 token=None)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"], "token required")
        status, body = self.post("/api/forecast",
                                 {"annual_contribution": 12000},
                                 token="wrong")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "wrong token")
        self.m.FRIDAY_PASSWORD_SHA256 = ""
        status, body = self.post("/api/forecast",
                                 {"annual_contribution": 12000})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "editing disabled")
        with open(path) as f:
            self.assertEqual(json.load(f), {"budgets": []})

    def test_post_other_path_is_405(self):
        self.use_config({"budgets": []})
        status, _ = self.post("/api/networth", {"annual_contribution": 1})
        self.assertEqual(status, 405)

    def test_post_error_paths_drain_body_looped(self):
        # Regression (#497): error returns before the body is read must
        # drain it, or closing the socket with unread data sends RST
        # and the client intermittently loses the response. Looping
        # with a body makes the race likely if draining regresses.
        self.use_config({"budgets": []})
        # Peer-stage body is already buffered server-side: oversize the
        # 8 KiB rfile buffer so unread bytes sit in the kernel at close.
        body = json.dumps({"x": "y" * 12000}).encode()
        cases = [
            ("/api/networth", "test-token", 405),
            ("/api/forecast", None, 401),
            ("/api/forecast", "wrong", 403),
        ]
        for path, token, expected in cases:
            for _ in range(25):
                status, _ = self.post(path, token=token, raw=body)
                self.assertEqual(status, expected, path)
        # Body read, then parse blows past ValueError (RecursionError):
        # the 500 path must not re-drain the consumed stream (it would
        # block waiting for bytes the client will never send).
        status, _ = self.post("/api/forecast", raw=b"[" * 16000)
        self.assertEqual(status, 500)
        self.m.FRIDAY_PASSWORD_SHA256 = ""
        for _ in range(25):
            status, _ = self.post("/api/forecast", token="test-token",
                                  raw=body)
            self.assertEqual(status, 403)
        # Forbidden-client 403 is the remaining pre-auth drain site.
        self.m.FRIDAY_PASSWORD_SHA256 = hashlib.sha256(b"test-token").hexdigest()
        allowed = self.m.client_allowed
        self.m.client_allowed = lambda *a, **kw: False
        try:
            for _ in range(10):
                status, _ = self.post("/api/forecast", raw=body)
                self.assertEqual(status, 403)
        finally:
            self.m.client_allowed = allowed

    def test_post_error_path_stalled_body_does_not_hang(self):
        # Drain is deadline-bounded: a client that sends headers with a
        # large Content-Length but no body must still get the error
        # response promptly, not pin the handler.
        self.use_config({"budgets": []})
        with socket.create_connection(
                ("127.0.0.1", self.server.server_port), timeout=10) as s:
            s.sendall(b"POST /api/networth HTTP/1.1\r\nHost: x\r\n"
                      b"Content-Length: 16384\r\n"
                      b"Content-Type: application/json\r\n"
                      b"Connection: close\r\n\r\n")
            start = time.monotonic()
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = s.recv(4096)
                self.assertTrue(chunk, "connection closed without response")
                data += chunk
            elapsed = time.monotonic() - start
        self.assertIn(b" 405 ", data.split(b"\r\n", 1)[0])
        self.assertLess(elapsed, 8)

    def test_post_forecast_round_trip(self):
        path = self.use_config(
            {"budgets": [{"id": "My SGD"}],
             "forecast": {"annual_contribution": 6000}})
        status, body = self.post(
            "/api/forecast",
            {"annual_contribution": 12000, "expected_return": 0.05})
        self.assertEqual(status, 200)
        self.assertEqual(body["assumptions"]["annual_contribution"], 12000)
        self.assertEqual(body["assumptions"]["contribution_source"],
                         "config")
        self.assertEqual(body["assumptions"]["expected_return"], 0.05)
        self.assertEqual(body["assumptions"]["return_source"], "config")
        with open(path) as f:
            saved = json.load(f)
        self.assertEqual(saved["forecast"],
                         {"annual_contribution": 12000,
                          "expected_return": 0.05})
        self.assertEqual(saved["budgets"], [{"id": "My SGD"}])
        # A following GET reflects the saved values.
        status, _, get_body = self.get("/api/forecast")
        self.assertEqual(status, 200)
        got = json.loads(get_body)
        self.assertEqual(got["assumptions"]["annual_contribution"], 12000)
        self.assertEqual(got["assumptions"]["expected_return"], 0.05)

    def test_post_forecast_partial_update_keeps_other_key(self):
        path = self.use_config(
            {"forecast": {"annual_contribution": 6000,
                          "expected_return": 0.03}})
        status, _ = self.post("/api/forecast", {"expected_return": 0.06})
        self.assertEqual(status, 200)
        with open(path) as f:
            saved = json.load(f)
        self.assertEqual(saved["forecast"],
                         {"annual_contribution": 6000,
                          "expected_return": 0.06})

    def test_post_forecast_invalid_leaves_config_unchanged(self):
        path = self.use_config({"budgets": [],
                                "forecast": {"annual_contribution": 6000}})
        with open(path, "rb") as f:
            before = f.read()
        bad = ({"bogus": 1}, {},
               {"annual_contribution": -1},
               {"expected_return": 4},
               {"annual_contribution": True})
        for payload in bad:
            status, body = self.post("/api/forecast", payload)
            self.assertEqual(status, 400, repr(payload))
            self.assertIn("error", body)
        status, _ = self.post("/api/forecast", None, raw=b"{not json")
        self.assertEqual(status, 400)
        status, _ = self.post("/api/forecast", None, raw=b"[1, 2]")
        self.assertEqual(status, 400)
        status, _ = self.post("/api/forecast", None,
                              raw=b" " * (self.m.MAX_BODY + 1))
        self.assertEqual(status, 413)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_post_forecast_unreadable_config_never_written(self):
        path = self.use_config("{not valid json")
        with open(path, "rb") as f:
            before = f.read()
        status, body = self.post("/api/forecast",
                                 {"annual_contribution": 12000})
        self.assertEqual(status, 500)
        self.assertEqual(body["error"], "config unreadable")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_wrong_token_then_get_on_same_connection(self):
        # A rejected POST leaves its body unread; the server must close
        # the keep-alive connection instead of parsing that body as the
        # next request line (which answered 501). The next request on
        # the connection therefore gets a clean close, never a 501.
        self.use_config({"budgets": []})
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=5)
        conn.request("POST", "/api/forecast",
                     body=json.dumps({"annual_contribution": 1}),
                     headers={"Content-Type": "application/json",
                              "Authorization": "Bearer wrong"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 403)
        resp.read()
        try:
            conn.request("GET", "/health")
            resp = conn.getresponse()
        except (http.client.RemoteDisconnected, BrokenPipeError,
                ConnectionResetError):
            # Server closed the connection: correct. Closing with the
            # rejected body unread can surface as an RST, so the client
            # may see a broken pipe or reset instead of a clean EOF.
            return
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(resp.read()), {"ok": True})
        conn.close()


class PpPullOnRefreshTests(unittest.TestCase):
    """Manual refresh pulls the PP file first; background rebuilds do not."""

    def setUp(self):
        self.m = load_module()
        self.dir = tempfile.TemporaryDirectory()
        self.m.HISTORY = os.path.join(self.dir.name, "history.json")
        self.m.LAST_FETCH = os.path.join(self.dir.name, "last.json")
        self.m.PP_PULL_URL = "http://pp.test/tools/pp-pull"
        self.m.load_config = lambda: rich_config()
        self.order = []

    def tearDown(self):
        self.dir.cleanup()

    def _stub_fetch(self, pp=PP_STATUS):
        def fetch(config):
            self.order.append("status")
            return actual_data(), pp, []
        self.m.fetch_sources = fetch

    # -- helper layer: stub _get_json only -------------------------------

    def test_pull_fresh_ok_and_skipped(self):
        for status in ("ok", "skipped"):
            seen = []
            self.m._get_json = lambda url, data=None: (
                seen.append((url, data)), {"status": status})[1]
            self.assertIsNone(self.m.pp_pull_fresh())
            self.assertEqual(seen[0][0], "http://pp.test/tools/pp-pull")

    def test_pull_fresh_error_status(self):
        self.m._get_json = lambda url, data=None: {
            "status": "error", "detail": "Token expired"}
        err = self.m.pp_pull_fresh()
        self.assertIsNotNone(err)
        self.assertIn("Token expired", err)

    def test_pull_fresh_error_payload(self):
        self.m._get_json = lambda url, data=None: {"error": "boom"}
        err = self.m.pp_pull_fresh()
        self.assertIsNotNone(err)
        self.assertIn("boom", err)

    def test_pull_fresh_exception_fails_open(self):
        def boom(url, data=None):
            raise urllib.error.URLError("down")
        self.m._get_json = boom
        err = self.m.pp_pull_fresh()
        self.assertIsNotNone(err)
        self.assertIn("URLError", err)

    def test_pull_fresh_malformed_payloads(self):
        for payload in (["x"], "ok", {}, {"status": "weird"},
                        {"status": None}):
            self.m._get_json = lambda url, data=None, p=payload: p
            self.assertIsNotNone(self.m.pp_pull_fresh(), repr(payload))

    # -- wiring layer: stub pp_pull_fresh + fetch_sources ----------------

    def test_refresh_pulls_pp_before_status(self):
        self._stub_fetch()
        self.m.pp_pull_fresh = lambda: (self.order.append("pull"), None)[1]
        self.m._cache.update(at=0.0, body=None, details={}, raw=None,
                             rebuilding=False)
        self.m.current_model(refresh=True)
        self.assertEqual(self.order, ["pull", "status"])

    def test_background_rebuild_does_not_pull(self):
        self._stub_fetch()
        self.m.pp_pull_fresh = lambda: (self.order.append("pull"), None)[1]
        old = json.dumps({"stale": True})
        self.m._cache.update(at=time.time() - 10000, body=old, details={},
                             raw=None, rebuilding=False)
        self.m.current_model()
        deadline = time.time() + 5
        while time.time() < deadline and self.m._cache["body"] == old:
            time.sleep(0.05)
        self.assertNotEqual(self.m._cache["body"], old)
        self.assertEqual(self.order, ["status"])

    def test_pull_failure_marks_build_incomplete(self):
        self._stub_fetch()
        self.m.pp_pull_fresh = (
            lambda: "Portfolio Performance pull failed: boom")
        hist_bytes = b'{"history": "before"}'
        last_bytes = b'{"last": "before"}'
        with open(self.m.HISTORY, "wb") as f:
            f.write(hist_bytes)
        with open(self.m.LAST_FETCH, "wb") as f:
            f.write(last_bytes)
        self.m._cache.update(at=0.0, body=None, details={}, raw=None,
                             rebuilding=False)
        self.m.current_model(refresh=True)
        body = json.loads(self.m._cache["body"])
        self.assertFalse(body["complete"])
        self.assertTrue(any("pull failed" in e for e in body["errors"]))
        self.assertTrue(any(r["source"] == "Portfolio Performance"
                            for r in body["rows"]))
        with open(self.m.HISTORY, "rb") as f:
            self.assertEqual(f.read(), hist_bytes)
        with open(self.m.LAST_FETCH, "rb") as f:
            self.assertEqual(f.read(), last_bytes)

    def test_pull_skipped_dirty_is_not_an_error(self):
        self._stub_fetch()
        self.m.pp_pull_fresh = lambda: None
        self.m._cache.update(at=0.0, body=None, details={}, raw=None,
                             rebuilding=False)
        self.m.current_model(refresh=True)
        body = json.loads(self.m._cache["body"])
        self.assertTrue(body["complete"])
        self.assertEqual(body["errors"], [])

    def test_refresh_not_overwritten_by_background(self):
        pp2 = dict(PP_STATUS)
        pp2["accounts"] = [dict(a) for a in PP_STATUS["accounts"]]
        for a in pp2["accounts"]:
            if a["name"] == "Pension":
                a["balance"] = 15000.0
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def fetch(config):
            calls.append(1)
            if len(calls) == 1:
                entered.set()
                release.wait(10)
                return actual_data(), PP_STATUS, []
            return actual_data(), pp2, []

        self.m.fetch_sources = fetch
        pulls = []
        self.m.pp_pull_fresh = lambda: (pulls.append(1), None)[1]
        old = json.dumps({"stale": True})
        self.m._cache.update(at=time.time() - 10000, body=old, details={},
                             raw=None, rebuilding=False)
        bg = threading.Thread(target=self.m._rebuild_background)
        bg.start()
        self.assertTrue(entered.wait(5))
        refresh_done = []
        rt = threading.Thread(
            target=lambda: refresh_done.append(
                self.m.current_model(refresh=True)))
        rt.start()
        time.sleep(0.3)
        self.assertTrue(rt.is_alive())  # serialized behind the background
        release.set()
        bg.join(10)
        rt.join(10)
        self.assertFalse(rt.is_alive())
        self.assertEqual(len(pulls), 1)
        self.assertEqual(len(calls), 2)
        body = json.loads(self.m._cache["body"])
        self.assertIs(self.m._cache["raw"][1], pp2)
        self.assertGreater(body["total"], 40000.0)

    def test_settings_rebuild_uses_latest_raw(self):
        pp2 = dict(PP_STATUS)
        pp2["accounts"] = [dict(a) for a in PP_STATUS["accounts"]]
        for a in pp2["accounts"]:
            if a["name"] == "Pension":
                a["balance"] = 15000.0
        raw_a = (actual_data(), PP_STATUS, [])
        raw_b = (actual_data(), pp2, [])
        self.m._cache.update(at=0.0, body=None, details={}, raw=raw_b,
                             rebuilding=False)
        self.m._do_rebuild(time.time(), raw_a)
        self.assertIs(self.m._cache["raw"][1], pp2)


class AutoRefreshTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.order = []
        self.m._cache.update(at=0.0, body=None, details={
            "actual:x:PP": {"holdings": [
                {"ticker": "ES3", "currency": "SGD"},
                {"ticker": "AAPL", "currency": "USD"},
                {"ticker": None, "currency": "SGD"}]},
        }, raw=None, rebuilding=False)
        self.m.fetch_dividend_events = (
            lambda s: self.order.append(("events", s)) or [])
        self.m.fetch_dividend_pay_dates = (
            lambda syms: self.order.append(("pay", tuple(syms))) or {})
        self.m.current_model = (
            lambda **kw: self.order.append(("rebuild", kw)) or "{}")

    def test_auto_refresh_warms_caches_then_rebuilds(self):
        self.m._auto_refresh()
        self.assertEqual(self.order, [
            ("events", "AAPL"), ("events", "ES3.SI"),
            ("pay", ("AAPL", "ES3.SI")), ("rebuild", {})])

    def test_auto_refresh_swallows_fetch_failure(self):
        def boom(sym):
            raise RuntimeError("yahoo down")
        self.m.fetch_dividend_events = boom
        self.m._auto_refresh()  # must not raise
        self.assertEqual(self.order[-1], ("rebuild", {}))


class SWRTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.dir = tempfile.TemporaryDirectory()
        self.m.HISTORY = os.path.join(self.dir.name, "history.json")
        self.m.load_config = lambda: rich_config()
        self.m.pp_pull_fresh = lambda: None
        self.calls = []
        orig_fetch = self.m.fetch_sources

        def counting(config):
            self.calls.append(time.time())
            return actual_data(), PP_STATUS, []
        self.m.fetch_sources = counting
        self.orig_fetch = orig_fetch

    def tearDown(self):
        self.dir.cleanup()

    def test_stale_cache_served_without_blocking(self):
        old = json.dumps({"stale": True})
        self.m._cache.update(at=time.time() - 10000, body=old,
                             details={}, rebuilding=False)
        got = self.m.current_model()
        self.assertEqual(got, old)
        # Background rebuild runs and refreshes the cache.
        deadline = time.time() + 5
        while time.time() < deadline and self.m._cache["body"] == old:
            time.sleep(0.05)
        self.assertNotEqual(self.m._cache["body"], old)
        self.assertTrue(self.calls)
        body = json.loads(self.m._cache["body"])
        self.assertIn("total", body)

    def test_refresh_blocks_and_rebuilds(self):
        old = json.dumps({"stale": True})
        self.m._cache.update(at=time.time(), body=old,
                             details={}, rebuilding=False)
        got = self.m.current_model(refresh=True)
        self.assertNotEqual(got, old)
        self.assertTrue(self.calls)
        self.assertEqual(json.loads(got)["total"],
                         json.loads(self.m._cache["body"])["total"])

    def test_restart_serves_saved_fetch(self):
        self.m.LAST_FETCH = os.path.join(self.dir.name, "last.json")
        self.m._cache.update(at=0.0, body=None, details={}, raw=None,
                             rebuilding=False)
        self.m.current_model(refresh=True)
        self.assertTrue(os.path.exists(self.m.LAST_FETCH))
        total = json.loads(self.m._cache["body"])["total"]
        # A restart: empty cache, then warm start from the saved file.
        self.m._cache.update(at=0.0, body=None, details={}, raw=None,
                             rebuilding=True)
        self.calls.clear()
        self.assertTrue(self.m.warm_start())
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(self.m._cache["body"])["total"], total)
        self.assertEqual(self.m._cache["at"], 0.0)

    def test_no_saved_fetch_or_failed_fetch(self):
        self.m.LAST_FETCH = os.path.join(self.dir.name, "last.json")
        self.assertFalse(self.m.warm_start())
        self.m.fetch_sources = lambda config: (actual_data(), PP_STATUS,
                                               ["PP unavailable"])
        self.m.current_model(refresh=True)
        self.assertFalse(os.path.exists(self.m.LAST_FETCH))

    def test_cold_requests_share_one_fetch(self):
        self.m._cache.update(at=0.0, body=None, details={}, raw=None,
                             rebuilding=False)
        slow = self.m.fetch_sources

        def slower(config):
            time.sleep(0.3)
            return slow(config)
        self.m.fetch_sources = slower
        threads = [threading.Thread(target=self.m.current_model)
                   for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()



class SpendingTests(unittest.TestCase):
    """Real spending: transfers, cross-budget money and splits."""

    def setUp(self):
        self.m = load_module()
        self.today = dt.date(2026, 3, 20)
        cat = lambda i, n, g, inc=False: {"id": i, "name": n,
                                          "is_income": inc, "hidden": False,
                                          "budgeted": 0}
        self.sgd_months = {"2026-03": {"categoryGroups": [
            {"name": "Living", "is_income": False, "categories": [
                dict(cat("food", "Food", "Living"), budgeted=50000),
                dict(cat("fam", "Family", "Living"), budgeted=60000)]},
            {"name": "Income", "is_income": True, "categories": [
                cat("sal", "Salary", "Income", True)]}]}}
        self.sgd_months["2026-02"] = self.sgd_months["2026-03"]
        self.myr_months = {"2026-03": {"categoryGroups": [
            {"name": "MY", "is_income": False, "categories": [
                dict(cat("mfam", "Family", "MY"), budgeted=180000)]}]}}
        accts = [{"id": "bank", "name": "Bank"}, {"id": "card", "name": "Card"},
                 {"id": "off", "name": "Broker", "offbudget": True}]
        payees = {"p1": "Shop", "p2": "MY Bank (My MYR)", "p3": "Employer",
                  "p4": "Card"}
        t = lambda **k: dict({"tombstone": False, "is_child": False}, **k)
        txns = [
            t(account="card", date="2026-03-02", amount=-2000, payee="p1",
              category="food"),
            t(account="card", date="2026-03-03", amount=500, payee="p1",
              category="food"),                      # refund
            t(account="bank", date="2026-03-05", amount=-20000, payee="p4",
              transfer_id="x"),                      # card bill: transfer
            t(account="off", date="2026-03-06", amount=-9999, payee="p1",
              category="food"),                      # off budget
            t(account="bank", date="2026-03-07", amount=-1234, payee="p1"),
            t(account="bank", date="2026-03-10", amount=700000, payee="p3",
              category="sal"),
            t(account="bank", date="2026-02-28", amount=-60000, payee="p2",
              subtransactions=[
                  {"amount": -55000, "category": "fam", "payee": "p2"},
                  {"amount": -5000, "category": "food", "payee": "p2"}]),
            t(account="card", date="2026-02-10", amount=-3000, payee="p1",
              category="food"),
            t(account="card", date="2026-02-25", amount=-4000, payee="p1",
              category="food"),
            t(account="card", date="2026-03-25", amount=-100, payee="p1",
              category="food"),                      # future
        ]
        meta = self.m.category_meta(self.sgd_months)
        self.ledger = self.m.spending_lines(
            "My SGD", "SGD", accts, txns, payees, meta, ["My MYR"],
            self.today)
        mmeta = self.m.category_meta(self.myr_months)
        self.ledger += self.m.spending_lines(
            "My MYR", "MYR", [{"id": "mb", "name": "MY Bank"}],
            [t(account="mb", date="2026-03-04", amount=-150000, payee="q",
               category="mfam")], {"q": "Parents"}, mmeta, ["My SGD"],
            self.today)
        self.budgets = [
            ("SGD", self.m.budgeted_by_month(self.sgd_months, meta)),
            ("MYR", self.m.budgeted_by_month(self.myr_months, mmeta))]
        self.rates = {"MYR": 0.3}

    def proj(self, month="2026-03", **kw):
        return self.m.spending_projection(self.ledger, self.budgets,
                                          self.rates, month, self.today, **kw)

    def test_lines_skip_transfers_offbudget_and_future(self):
        kinds = sorted((l["kind"], l["amount"]) for l in self.ledger)
        self.assertNotIn(("expense", -99.99), kinds)
        self.assertNotIn(("expense", -1.0), kinds)
        self.assertNotIn(-200.0, [a for _, a in kinds])
        self.assertIn(("uncategorised", -12.34), kinds)
        self.assertIn(("to_budget", -550.0), kinds)
        self.assertIn(("to_budget", -50.0), kinds)

    def test_month_totals_in_sgd(self):
        p = self.proj()
        cats = {c["name"]: c for c in p["categories"]}
        self.assertAlmostEqual(cats["Food"]["spent"], 15.0)   # 20 - 5 refund
        self.assertAlmostEqual(cats["Family"]["spent"], 450.0)  # RM1500 x .3
        self.assertAlmostEqual(p["spent"], 465.0)
        self.assertAlmostEqual(p["income"], 7000.0)
        self.assertEqual(p["uncategorised"], {"count": 1, "total": 12.34})

    def test_money_sent_to_other_budget_is_not_budgeted_twice(self):
        p = self.proj()
        cats = {c["name"]: c for c in p["categories"]}
        # SGD Family budget 600 minus last month's 550 sent (no transfer
        # yet this month), plus MYR 1800 x 0.3.
        self.assertAlmostEqual(cats["Family"]["budgeted"], 50 + 540)
        self.assertAlmostEqual(cats["Food"]["budgeted"], 500 - 50)

    def test_previous_month_and_same_day_comparison(self):
        p = self.proj()
        self.assertAlmostEqual(p["prev_spent"], 70.0)
        self.assertAlmostEqual(p["prev_spent_to_date"], 30.0)
        feb = self.proj("2026-02")
        self.assertFalse(feb["month_running"])
        self.assertAlmostEqual(feb["spent"], 70.0)

    def test_transactions_paginate_twenty_per_page(self):
        tpl = next(l for l in self.ledger if l["category"] == "Food"
                   and l["kind"] == "expense" and l["currency"] == "SGD")
        extra = [dict(tpl, date=f"2026-03-{d:02d}", payee=f"Shop{d:02d}")
                 for d in range(1, 26)]
        ledger = self.ledger + extra
        p1 = self.m.spending_projection(ledger, self.budgets, self.rates,
                                        "2026-03", self.today, page=1)
        p2 = self.m.spending_projection(ledger, self.budgets, self.rates,
                                        "2026-03", self.today, page=2)
        self.assertEqual(p1["total_count"], 30)
        self.assertEqual((len(p1["transactions"]), p1["pages"]), (20, 2))
        self.assertEqual(len(p2["transactions"]), 10)

    def test_filters_and_unknown_month(self):
        self.assertEqual(self.proj(category="Food")["total_count"], 2)
        self.assertEqual(self.proj(category="__uncategorised__")
                         ["total_count"], 1)
        self.assertEqual(self.proj(query="employ")["total_count"], 1)
        self.assertEqual(self.proj("1999-01")["month"], "2026-03")
        line = self.proj(category="Family")["transactions"][0]
        self.assertEqual((line["currency"], line["sgd"]), ("MYR", -450.0))


class WikiBillTests(unittest.TestCase):
    PAGE = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| fibre | Fibre | 94.35 | MYR | monthly | 2026-03-07 | Card | manual-pay | |
| water | Water |  | SGD | monthly | 2026-03-01 | Bank | manual-pay | variable |
| suite | Office suite | 540 | MYR | annual | 2026-11-06 | Card | auto-charge-watch | |
| phone-plan | Phone plan | 110 | MYR | annual | 2026-03-01 | Card | manual-pay | |
| gym | Gym | 90 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
| tax-1 | Income tax instalment | 462.12 | SGD | monthly | 2026-02-19 | GIRO | auto-charge-no-action | |
| tax-2 | Income tax instalment | 462.12 | SGD | monthly | 2026-03-17 | GIRO | auto-charge-no-action | |
| tax-3 | Income tax instalment | 462.12 | SGD | monthly | 2026-04-17 | GIRO | auto-charge-no-action | |
| critical-plan | Critical illness plan | 4712 | MYR | annual | 2026-09-29 | Card | auto-charge-watch | |
| term-life | Term life | 764.73 | SGD | quarterly | 2025-10-31 | Card | auto-charge-watch | |
| care-top-up | Long-term care top-up | 591.22 | SGD | annual | 2026-06-21 | CPF Medisave | auto-charge-record | record in CPF |
| jan-bill | January bill | 50 | SGD | monthly | 2026-01-31 | Card | manual-pay | |
| shared-plan | Shared plan cost sharing | 90 | MYR | annual | 2026-01-01 | Card | manual-pay | collect from others |
| sister-reminder | Sister reminder | 230 | SGD | monthly | 2026-03-01 | Card | manual-pay | |

## Old list

| Service | Amount | Cadence | Notes |
|---|---|---|---|
| Fibre (home) | RM94.35 | Monthly; pay on the first weekend of the month | x |
| Suite | RM540 | Annual, charged 6 Nov | x |
"""

    BAD_PAGE = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| good | Good bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
| no-currency | No currency bill | 10 |  | monthly | 2026-03-01 | Card | manual-pay | |
| bad-currency | Bad currency bill | 10 | EUR | monthly | 2026-03-01 | Card | manual-pay | |
| GOOD | Duplicate of good | 20 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
| bad-cadence | Bad cadence bill | 10 | SGD | weekly | 2026-03-01 | Card | manual-pay | |
| bad-due | Bad due bill | 10 | SGD | monthly | 15 March | Card | manual-pay | |
| symbol-amount | Symbol amount bill | S$90 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
| bad-handling | Bad handling bill | 10 | SGD | monthly | 2026-03-01 | Card | mystery | |
| !!! | No id bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
"""

    def setUp(self):
        self.m = load_module()
        self.bills, self.errors = self.m.parse_structured_bills(
            self.PAGE, dt.date(2026, 3, 15), skip=["Sister"])
        self.by_id = {b["id"]: b for b in self.bills}

    def test_structured_happy_path(self):
        b = self.by_id
        self.assertEqual(len(self.bills), 12)
        self.assertEqual(self.errors, [])  # header row skipped, not an error
        self.assertEqual(b["fibre"]["due"], "2026-04-07")
        self.assertEqual(b["fibre"]["currency"], "MYR")
        self.assertEqual(b["fibre"]["amount_native"], 94.35)
        self.assertEqual(b["water"]["amount_native"], None)
        self.assertEqual(b["water"]["due"], "2026-04-01")
        self.assertEqual(b["suite"]["due"], "2026-11-06")
        self.assertEqual(b["suite"]["amount_native"], 540.0)
        self.assertEqual(b["phone-plan"]["due"], "2027-03-01")
        self.assertFalse(b["phone-plan"]["approx_date"])
        self.assertEqual(b["gym"]["due"], "2026-04-01")
        self.assertEqual(b["tax-1"]["due"], "2026-03-19")
        self.assertEqual(b["tax-2"]["due"], "2026-03-17")
        self.assertEqual(b["tax-3"]["due"], "2026-04-17")
        self.assertEqual(b["critical-plan"]["due"], "2026-09-29")
        self.assertEqual(b["critical-plan"]["amount_native"], 4712.0)
        self.assertEqual(b["term-life"]["due"], "2026-04-30")  # quarterly
        self.assertTrue(b["care-top-up"]["paid_by_cpf"])
        self.assertEqual(b["care-top-up"]["handling"], "auto-charge-record")
        self.assertEqual(b["care-top-up"]["notes"], "record in CPF")
        # Anchor day survives short months: Jan 31 -> Feb 28 -> Mar 31.
        self.assertEqual(b["jan-bill"]["due"], "2026-03-31")
        self.assertEqual(b["fibre"]["payer"], "Card")
        self.assertEqual(b["fibre"]["section"], "Bills")

    def test_quarterly_occurrences_anchor_day_preserved(self):
        self.assertEqual(self.by_id["term-life"]["occurrences"],
                         ["2026-04-30", "2026-07-31", "2026-10-31",
                          "2027-01-31"])

    def test_annual_bill_has_one_occurrence(self):
        self.assertEqual(self.by_id["suite"]["occurrences"], ["2026-11-06"])
        self.assertEqual(self.by_id["phone-plan"]["occurrences"],
                         ["2027-03-01"])

    def test_monthly_row_has_no_occurrences(self):
        self.assertNotIn("occurrences", self.by_id["fibre"])

    def test_window_edge_and_cpf_quarterly_occurrences(self):
        page = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| edge | Edge quarterly | 100 | SGD | quarterly | 2027-02-28 | Card | manual-pay | |
| cpf-q | CPF quarterly | 100 | SGD | quarterly | 2025-12-31 | CPF Medisave | manual-pay | |
"""
        bills, errors = self.m.parse_structured_bills(
            page, dt.date(2026, 3, 15))
        self.assertEqual(errors, [])
        by_id = {b["id"]: b for b in bills}
        # Next due ~350 days out: only that date falls in the window.
        self.assertEqual(by_id["edge"]["due"], "2027-02-28")
        self.assertEqual(by_id["edge"]["occurrences"], ["2027-02-28"])
        # CPF-paid quarterly still gets occurrences; exclusion is at sum time.
        self.assertTrue(by_id["cpf-q"]["paid_by_cpf"])
        self.assertEqual(by_id["cpf-q"]["occurrences"],
                         ["2026-03-31", "2026-06-30", "2026-09-30",
                          "2026-12-31"])

    def test_rejections(self):
        bills, errors = self.m.parse_structured_bills(
            self.BAD_PAGE, dt.date(2026, 3, 15))
        self.assertEqual({b["id"] for b in bills},
                         {"good", "bad-handling"})
        self.assertEqual(bills[1]["handling"], "manual-pay")
        self.assertEqual(len(errors), 8)
        joined = " | ".join(errors)
        for bad in ("no-currency", "bad-currency", "good", "bad-cadence",
                    "bad-due", "symbol-amount", "bad-handling",
                    "No id bill"):
            self.assertIn(bad, joined)

    def test_skips(self):
        for bid in ("shared-plan", "sister-reminder"):
            self.assertNotIn(bid, self.by_id)
        # bill_skip also matches the notes column, not just the name.
        page = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| memo-bill | Memo bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay | per memo from bank |
"""
        bills, _ = self.m.parse_structured_bills(
            page, dt.date(2026, 3, 15), skip=["memo"])
        self.assertEqual(bills, [])

    def test_tables_outside_bills_are_ignored(self):
        names = {b["name"] for b in self.bills}
        self.assertNotIn("Fibre (home)", names)
        self.assertNotIn("Suite", names)

    def test_group_shared_repaid_and_own_share_parse(self):
        page = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | group | notes |
|---|---|---|---|---|---|---|---|---|---|
| fam-plan | Parent plan | 100 | SGD | monthly | 2026-03-01 | Card | manual-pay | Family support | |
| fibre-shared | Fibre broadband | 30 | SGD | monthly | 2026-03-01 | Card | manual-pay | Phone & internet | shared-repaid; always repaid |
| suite | Office suite | 540 | MYR | annual | 2026-11-06 | Card | auto-charge-watch | Subscriptions | Owner's own share RM90 |
| plain | Plain bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay |  | |
"""
        bills, errors = self.m.parse_structured_bills(
            page, dt.date(2026, 3, 15))
        self.assertEqual(errors, [])
        by_id = {b["id"]: b for b in bills}
        self.assertEqual(by_id["fam-plan"]["group"], "Family support")
        self.assertFalse(by_id["fam-plan"]["shared_repaid"])
        self.assertTrue(by_id["fibre-shared"]["shared_repaid"])
        self.assertEqual(by_id["fibre-shared"]["group"], "Phone & internet")
        # Own share replaces the gross amount for the owner's totals.
        self.assertEqual(by_id["suite"]["amount_native"], 90.0)
        self.assertEqual(by_id["suite"]["amount_gross_native"], 540.0)
        self.assertTrue(by_id["suite"]["own_share"])
        self.assertEqual(by_id["suite"]["group"], "Subscriptions")
        self.assertEqual(by_id["plain"]["group"], "Other")
        self.assertFalse(by_id["plain"]["own_share"])

    def test_bills_join_the_plan_in_sgd(self):
        plan = self.m.compute_bills([], {}, dt.date(2026, 3, 15),
                                    list(self.bills), {"MYR": 0.3})
        names = {b["name"]: b for b in plan["bills"]}
        self.assertAlmostEqual(names["Office suite"]["amount"], 162.0)
        self.assertEqual(names["Office suite"]["kind"], "annual")
        self.assertEqual(names["Fibre"]["kind"], "monthly")
        self.assertEqual(names["Long-term care top-up"]["payer"],
                         "CPF Medisave")
        # Passthrough: the quarterly wiki bill carries the parser's list;
        # a monthly wiki bill carries none.
        self.assertEqual(names["Term life"]["occurrences"],
                         ["2026-04-30", "2026-07-31", "2026-10-31",
                          "2027-01-31"])
        self.assertIsNone(names["Fibre"].get("occurrences"))

    def test_not_mine_handling_reaches_the_plan(self):
        page = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| utility | Utility bill | | MYR | monthly | 2026-03-01 | not owner's | not-mine | someone else pays |
| phone | Phone bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
"""
        bills, errors = self.m.parse_structured_bills(
            page, dt.date(2026, 3, 15))
        self.assertEqual(errors, [])
        plan = self.m.compute_bills([], {}, dt.date(2026, 3, 15), bills, {})
        by_name = {b["name"]: b for b in plan["bills"]}
        self.assertEqual(by_name["Utility bill"]["handling"], "not-mine")
        self.assertEqual(by_name["Phone bill"]["handling"], "manual-pay")

    # The mirrors page shape (entities/accounts/networth-mirrors.md): a
    # rules list carrying the Mirror tolerance bullet, no Bills table.
    MIRRORS_PAGE = """# Net worth mirrors

## Rules the owner has confirmed

- **Mirror tolerance:** differences within max(S$50, 1%) are fine; a copy kept in another currency may drift by up to 3% with the exchange rate before it flags beyond expected FX drift.
"""

    def test_bill_errors_leave_model_complete(self):
        page = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| good | Good bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
| bad | Bad bill | 10 |  | monthly | 2026-03-01 | Card | manual-pay | |
"""
        model, _ = self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                      TODAY, wiki_text=page,
                                      wiki_mirrors_text=self.MIRRORS_PAGE)
        self.assertTrue(model["complete"])
        self.assertEqual(len(model["bill_errors"]), 1)
        self.assertIn("bad", model["bill_errors"][0])
        names = {b["name"] for b in model["plan"]["bills"]}
        self.assertIn("Good bill", names)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "history.json")
            history = self.m.record_snapshot(path, model)
            self.assertEqual([h["date"] for h in history], ["2026-03-15"])

    def test_mirror_tolerance_read_from_mirrors_page_not_bills_page(self):
        # friday-os#113: production feeds parse_mirror_tolerance() the
        # mirrors page, never the bills page. The two real page shapes are
        # passed separately; each parser must read only its own page.
        bills = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| good | Good bill | 10 | SGD | monthly | 2026-03-01 | Card | manual-pay | |
"""
        pp = copy.deepcopy(PP_STATUS)
        for acc in pp["accounts"]:
            if acc["name"] == "Cash mirror":
                acc["balance"] = 1310.0  # Bank 1300 vs mirror: diff 10
        # $10 sits inside max(S$50, 1%), so the check passes with the
        # tolerance read from the mirrors page.
        model, _ = self.m.build_model(CONFIG, actual_data(), pp, TODAY,
                                      wiki_text=bills,
                                      wiki_mirrors_text=self.MIRRORS_PAGE)
        self.assertNotIn("Could not read the mirror tolerance from the wiki page.",
                         model["errors"])
        check = {c["label"]: c for c in model["checks"]}["Bank vs mirror"]
        self.assertAlmostEqual(check["diff"], -10.0)
        self.assertTrue(check["ok"])
        self.assertIn("Good bill", {b["name"] for b in model["plan"]["bills"]})
        # The old wiring (tolerance bullet on the bills page) must not
        # supply the tolerance: a bullet-less mirrors page errors and the
        # $10 diff is judged against zero tolerance.
        model, _ = self.m.build_model(
            CONFIG, actual_data(), pp, TODAY,
            wiki_text=bills + "\n" + self.MIRRORS_PAGE,
            wiki_mirrors_text="# Net worth mirrors\n\nNo tolerance bullet.\n")
        self.assertIn("Could not read the mirror tolerance from the wiki page.",
                      model["errors"])
        check = {c["label"]: c for c in model["checks"]}["Bank vs mirror"]
        self.assertFalse(check["ok"])

    def test_confirmed_separate_pair_leaves_the_duplicates_card(self):
        bills = """## Bills

| id | name | amount | currency | cadence | due | payer | handling | notes |
|---|---|---|---|---|---|---|---|---|
| hs-cash | HealthShield Cash Portion | 100 | SGD | annual | 2026-02-07 | Card | manual-pay | |
| hs-medisave | HealthShield Medisave Portion | 200 | SGD | annual | 2026-02-07 | CPF Medisave | manual-pay | |
"""
        bullet = ("\n## Confirmed separate\n\n- HealthShield Cash Portion / "
                  "HealthShield Medisave Portion — confirmed separate "
                  "2026-12-06: one policy, two rows\n")
        model, _ = self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                      TODAY, wiki_text=bills + bullet)
        self.assertEqual(model["plan"]["duplicates"], [])
        model, _ = self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                      TODAY, wiki_text=bills)
        self.assertEqual(len(model["plan"]["duplicates"]), 1)


class CardFeeTests(unittest.TestCase):
    PAGE = """## Annual-fee and statement-cycle card facts

| Card | Statement close | Annual-fee fact |
|---|---|---|
| Alpha Card | 28th monthly; card opened 2024-07-24 | Live Notion Charge Date 2027-07-28; annual fee S$196.20, expected on the anniversary-month statement. Previous 2026-11-02 date corrected. |
| Beta Card | 25th monthly | Live Notion Charge Date 2027-02-01; annual fee S$100; status Active. |
| Gamma Card (MY) | 28th monthly | Live Notion Charge Date 2027-05-01; RM625 incl. SST; RM50,000 trailing-12-month waiver. |
| Delta Amex (MY) | Calendar month-end | RM50; anniversary month June (user-stated); Notion Charge Date empty, exact fee day unknown. |
| Epsilon Card (MY) | 19th monthly | RM25; anniversary month March (user-stated); Notion Charge Date empty, exact fee day unknown. |
| Zeta Card | 30th monthly (month-end when no 30th) | Live Notion Charge Date 2027-02-01; S$196.20; Notion says auto waivable. |
| NoFee Card | User-stated; no annual-fee reminder | No annual fee (user-stated); excluded from waiver-call list. |

## Cash + banks

| Stray Card | 28th monthly | Live Notion Charge Date 2027-01-28; annual fee S$9. |
"""

    def setUp(self):
        self.m = load_module()
        self.fees = self.m.parse_card_fees(
            self.PAGE, dt.date(2026, 12, 15), rates={"MYR": 0.3})
        self.by_name = {f["name"]: f for f in self.fees}

    def test_fee_dates_are_statement_out_in_charge_month(self):
        self.assertEqual(self.by_name["Alpha Card annual fee"]["due"],
                         "2027-07-28")
        self.assertEqual(self.by_name["Beta Card annual fee"]["due"],
                         "2027-02-25")
        self.assertEqual(self.by_name["Gamma Card (MY) annual fee"]["due"],
                         "2027-05-28")

    def test_anniversary_month_used_when_no_charge_date(self):
        self.assertEqual(self.by_name["Delta Amex (MY) annual fee"]["due"],
                         "2027-06-30")
        self.assertEqual(self.by_name["Epsilon Card (MY) annual fee"]["due"],
                         "2027-03-19")

    def test_statement_day_clamps_to_month_end(self):
        self.assertEqual(self.by_name["Zeta Card annual fee"]["due"],
                         "2027-02-28")

    def test_amounts_parsed_and_converted(self):
        alpha = self.by_name["Alpha Card annual fee"]
        self.assertEqual(alpha["amount"], 196.2)
        self.assertEqual(alpha["amount_native"], 196.2)
        self.assertEqual(alpha["currency"], "SGD")
        self.assertEqual(alpha["statement_day"], 28)
        gamma = self.by_name["Gamma Card (MY) annual fee"]
        self.assertEqual(gamma["amount_native"], 625)
        self.assertEqual(gamma["currency"], "MYR")
        self.assertEqual(gamma["amount"], 187.5)

    def test_no_fee_and_out_of_section_rows_skipped(self):
        names = {f["name"] for f in self.fees}
        self.assertNotIn("NoFee Card annual fee", names)
        self.assertNotIn("Stray Card annual fee", names)

    def test_occurrences_stay_in_next_twelve_months(self):
        for f in self.fees:
            self.assertEqual(f["occurrences"], [f["due"]])

    def test_fees_join_plan_separately_from_bills(self):
        model, _ = self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                      TODAY, wiki_cards_text=self.PAGE)
        fees = model["plan"]["card_fees"]
        self.assertTrue(any(f["name"] == "Beta Card annual fee"
                            and f["due"] == "2027-02-25" for f in fees))
        self.assertTrue(all("annual fee" not in b["name"]
                            for b in model["plan"]["bills"]))


class WikiPayDayTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_parse_pay_day_from_wiki_phrasing(self):
        self.assertEqual(self.m.parse_pay_day(
            "Pay day (bills paid date): 1st of the month (owner confirmed)."), 1)
        self.assertEqual(self.m.parse_pay_day("pay-day is the 25th"), 25)
        self.assertEqual(self.m.parse_pay_day("Salary lands on the 1st."), None)

    def test_parse_pay_day_absent_or_invalid(self):
        self.assertIsNone(self.m.parse_pay_day(""))
        self.assertIsNone(self.m.parse_pay_day(None))
        self.assertIsNone(self.m.parse_pay_day("Pay day: 32nd"))

    def test_wiki_pay_day_sets_plan_horizon(self):
        model, _ = self.m.build_model(
            CONFIG, actual_data(), PP_STATUS, TODAY,
            wiki_text="Pay day (bills paid date): 1st of the month.")
        self.assertEqual(model["plan"]["next_pay_day"], "2026-04-01")
        self.assertEqual(model["plan"]["horizon_label"], "pay day")

    def test_wiki_pay_day_overrides_config(self):
        cfg = dict(CONFIG, pay_day=25)
        model, _ = self.m.build_model(
            cfg, actual_data(), PP_STATUS, TODAY,
            wiki_text="Pay day (bills paid date): 1st of the month.")
        self.assertEqual(model["plan"]["next_pay_day"], "2026-04-01")

    def test_config_pay_day_still_used_without_wiki(self):
        cfg = dict(CONFIG, pay_day=25)
        model, _ = self.m.build_model(cfg, actual_data(), PP_STATUS, TODAY)
        self.assertEqual(model["plan"]["next_pay_day"], "2026-03-25")


class DuplicateBillTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def bill(self, name, due, amount=None, source="wiki"):
        return {"name": name, "due": due, "amount_native": amount,
                "source": source}

    def pairs(self, *bills, confirmed=()):
        return [(d["a"], d["b"], d["reasons"])
                for d in self.m.possible_duplicate_bills(list(bills),
                                                        confirmed)]

    def test_same_bill_same_due_date(self):
        got = self.pairs(self.bill("Acme Power", "2026-12-08"),
                         self.bill("Acme Power utilities", "2026-12-08"))
        self.assertEqual(got, [("Acme Power", "Acme Power utilities",
                                ["same due date"])])

    def test_amount_in_another_currency_shows_as_a_multiple(self):
        got = self.pairs(self.bill("Acme Accident Cover", "2027-04-01", 200.0),
                         self.bill("Accident Cover", "2027-04-01", 610.0))
        self.assertEqual(got[0][2], ["same due date", "amounts about 3x apart"])

    def test_monthly_and_yearly_figure_twelve_times_apart(self):
        got = self.pairs(self.bill("Acme Term Cover", "2027-01-31", 700.0),
                         self.bill("Term Cover", "2027-02-28", 8400.0))
        self.assertEqual(got[0][2], ["amounts about 12x apart"])

    def test_same_amount_on_different_dates(self):
        got = self.pairs(self.bill("Care Cover", "2027-06-21", 500.0),
                         self.bill("Acme Care Cover", "2027-07-19", 500.0))
        self.assertEqual(got[0][2], ["same amount"])

    def test_different_bills_are_not_flagged(self):
        self.assertEqual(self.pairs(
            self.bill("Water", "2027-01-01", 30.0),
            self.bill("Fibre", "2027-01-01", 30.0),
            self.bill("Great Legacy", "2027-06-26", 100.0),
            self.bill("Great Critical Care", "2027-11-26", 150.0)), [])

    def test_similar_names_with_nothing_else_in_common_are_not_flagged(self):
        self.assertEqual(self.pairs(
            self.bill("Gym", "2027-01-01", 10.0),
            self.bill("Gym locker", "2027-05-01", 77.0)), [])

    def test_a_multiple_alone_needs_a_close_name_match(self):
        self.assertEqual(self.pairs(
            self.bill("Beyond Critical Care", "2027-09-29", 450.0),
            self.bill("Great Critical Care Relief", "2027-11-26", 1350.0)), [])

    def test_non_wiki_bills_are_ignored(self):
        self.assertEqual(self.pairs(
            self.bill("Card", "2026-12-16", None, source=None),
            self.bill("Card", "2026-12-16", None, source=None)), [])

    def test_plan_exposes_the_list(self):
        plan = self.m.compute_bills([], {}, dt.date(2026, 12, 6), [
            {"name": "Acme Power", "cadence": "monthly", "due": "2026-12-08",
             "approx_date": False, "amount_native": None, "currency": None,
             "paid_by_cpf": False},
            {"name": "Acme Power utilities", "cadence": "monthly",
             "due": "2026-12-08", "approx_date": False,
             "amount_native": None, "currency": None,
             "paid_by_cpf": False}])
        self.assertEqual(len(plan["duplicates"]), 1)

    BULLET = ("- HealthShield Cash Portion / HealthShield Medisave "
              "Portion — confirmed separate 2026-12-06: one policy, "
              "two rows\n")

    def confirmed_page(self, bullet=BULLET):
        return "## Confirmed separate\n\n" + bullet

    def confirmed_pair(self):
        return self.m.parse_confirmed_separate(
            self.confirmed_page())

    def test_parse_full_bullet_yields_exact_pair(self):
        self.assertEqual(
            self.confirmed_pair(),
            {frozenset({"healthshield cash portion",
                        "healthshield medisave portion"})})

    def test_parse_normalizes_names(self):
        got = self.m.parse_confirmed_separate(self.confirmed_page(
            "-  HealthShield   Cash  Portion / HEALTHSHIELD Medisave "
            "Portion — confirmed separate 2026-12-06: one policy\n"))
        self.assertEqual(got, self.confirmed_pair())

    def test_parse_is_order_insensitive(self):
        got = self.m.parse_confirmed_separate(self.confirmed_page(
            "- HealthShield Medisave Portion / HealthShield Cash Portion "
            "— confirmed separate 2026-12-06: one policy, two rows\n"))
        self.assertEqual(got, self.confirmed_pair())

    def test_parse_ignores_bullets_under_other_headings(self):
        page = ("## Bills\n\n" + self.BULLET
                + "\n## Confirmed separate\n\n- Other One / Other Two "
                "— confirmed separate 2026-12-06: other pair\n")
        self.assertEqual(self.m.parse_confirmed_separate(page),
                         {frozenset({"other one", "other two"})})

    def test_parse_ignores_bullet_without_separator(self):
        self.assertEqual(self.m.parse_confirmed_separate(
            self.confirmed_page(
                "- HealthShield Cash Portion — confirmed separate "
                "2026-12-06: one policy\n")), set())

    def test_parse_ignores_bullet_without_marker(self):
        self.assertEqual(self.m.parse_confirmed_separate(
            self.confirmed_page(
                "- HealthShield Cash Portion / HealthShield Medisave "
                "Portion — one policy, two rows\n")), set())

    def test_parse_two_bullets_and_dedup(self):
        page = self.confirmed_page(self.BULLET + self.BULLET
                                   + "- Other One / Other Two — confirmed "
                                   "separate 2026-12-06: other pair\n")
        self.assertEqual(self.m.parse_confirmed_separate(page),
                         {frozenset({"healthshield cash portion",
                                     "healthshield medisave portion"}),
                          frozenset({"other one", "other two"})})

    def test_parse_en_dash_separator(self):
        got = self.m.parse_confirmed_separate(self.confirmed_page(
            "- HealthShield Cash Portion / HealthShield Medisave Portion "
            "– confirmed separate 2026-12-06: one policy, two rows\n"))
        self.assertEqual(got, self.confirmed_pair())

    def test_confirmed_pair_is_suppressed(self):
        a = self.bill("HealthShield Cash Portion", "2027-02-07")
        b = self.bill("HealthShield Medisave Portion", "2027-02-07")
        self.assertEqual(len(self.pairs(a, b)), 1)
        self.assertEqual(self.pairs(a, b, confirmed=self.confirmed_pair()),
                         [])

    def test_pair_sharing_one_confirmed_name_is_still_flagged(self):
        got = self.pairs(
            self.bill("HealthShield Cash Portion", "2027-02-07"),
            self.bill("HealthShield Cash Extra", "2027-02-07"),
            confirmed=self.confirmed_pair())
        self.assertEqual(len(got), 1)

    def test_suppression_holds_with_same_due_date_and_amount(self):
        a = self.bill("HealthShield Cash Portion", "2027-02-07", 100.0)
        b = self.bill("HealthShield Medisave Portion", "2027-02-07", 100.0)
        self.assertEqual(self.pairs(a, b)[0][2],
                         ["same due date", "same amount"])
        self.assertEqual(self.pairs(a, b, confirmed=self.confirmed_pair()),
                         [])


class MonthEndHistoryTests(unittest.TestCase):
    def test_actual_plus_pp_with_exclusions(self):
        m = load_module()
        labels = ["2026-01-31", "2026-02-28", "2026-03-15"]
        rows = [{"key": "actual:B:Bank", "source": "Actual", "counted": True},
                {"key": "actual:B:Mirror", "source": "Actual",
                 "counted": False}]
        details = {"actual:B:Bank": {"history": {"values_sgd": [10, 20, 30]}},
                   "actual:B:Mirror": {"history": {"values_sgd": [5, 5, 5]}}}
        pp = [{"date": "2026-01-31", "portfolios": {"Brk": {"USD": 100}},
               "accounts": {"Cash mirror": {"SGD": 7}}},
              {"date": "2026-03-15", "portfolios": {"Brk": {"USD": 200}},
               "accounts": {}}]
        out = m.month_end_networth(rows, details, labels, pp,
                                   {"pp:Cash mirror"}, {"USD": 1.5})
        self.assertEqual(out["values"], [160.0, 20.0, 330.0])
        self.assertEqual(details["pp-portfolio:Brk"]["history"]["values_sgd"],
                         [150.0, 0.0, 300.0])
        self.assertIsNone(m.month_end_networth(rows, details, labels, None,
                                               set(), {}))



class ReconcileRulesTests(unittest.TestCase):
    """A reconciled statement is not flagged again for late-posting charges."""

    def setUp(self):
        self.m = load_module()
        self.today = dt.date(2026, 12, 4)

    def row(self, txns, offbudget=False):
        accts = [{"id": "c", "name": "Card", "offbudget": offbudget}]
        rows, _, _ = self.m.actual_rows("B", "SGD", accts, txns, self.today, 2)
        r = rows[0]
        r.update(sgd=-100.0, counted=True, group="Credit cards", values={})
        return r

    def action(self, r, cfg):
        r["fresh"] = self.m.actual_freshness(r, cfg, self.today, 30, 90)
        return self.m.refresh_action(r, cfg, self.today)

    def tx(self, date, rec):
        return {"account": "c", "date": date, "amount": -100,
                "reconciled": rec, "tombstone": False, "is_child": False}

    def test_charges_after_the_grace_cutoff_do_not_reopen_it(self):
        r = self.row([self.tx("2026-11-20", True), self.tx("2026-11-25", True),
                      self.tx("2026-11-26", False), self.tx("2026-11-30", False)])
        a = self.action(r, {"statement_day": {r["key"]: 30}})
        self.assertFalse(a["due"])
        self.assertEqual(r["fresh"]["level"], "fresh")

    def test_an_old_unreconciled_charge_keeps_it_open(self):
        r = self.row([self.tx("2026-11-10", False), self.tx("2026-11-25", True)])
        a = self.action(r, {"statement_day": {r["key"]: 30}})
        self.assertTrue(a["due"])
        self.assertIn("30 Nov statement", a["reason"])

    def fresh(self, r, cfg=None):
        return self.m.actual_freshness(r, cfg or {}, self.today, 31, 31)

    def test_no_statement_for_the_limit_is_stale_with_nothing_waiting(self):
        for date, level in (("2026-11-04", "fresh"), ("2026-11-03", "stale")):
            with self.subTest(date=date):
                self.assertEqual(self.fresh(self.row([self.tx(date, True)]))["level"], level)
        r = self.row([self.tx("2026-03-01", True)])
        r["fresh"] = self.fresh(r)
        a = self.m.refresh_action(r, {}, self.today)
        self.assertTrue(a["due"])
        self.assertIn("278 days", a["reason"])

    def test_marking_a_statement_account_ok_makes_it_fresh(self):
        r = self.row([self.tx("2026-03-01", True), self.tx("2026-10-01", False)])
        cfg = {"checked": {r["key"]: "2026-12-01"}, "statement_day": {r["key"]: 30}}
        r["fresh"] = self.fresh(r, cfg)
        self.assertEqual((r["fresh"]["level"], r["fresh"]["days"]), ("fresh", 3))
        self.assertFalse(self.m.refresh_action(r, cfg, self.today)["due"])

    def test_never_confirmed_is_never_even_with_new_transactions(self):
        r = self.row([self.tx("2026-12-01", False)])
        r["fresh"] = self.fresh(r)
        self.assertEqual(r["fresh"]["level"], "never")
        self.assertTrue(self.m.refresh_action(r, {}, self.today)["due"])

    def test_a_cleared_repayment_does_not_confirm_a_manual_account(self):
        r = self.row([self.tx("2026-08-01", True),
                      dict(self.tx("2026-12-01", False), cleared=True)], offbudget=True)
        self.assertEqual(self.fresh(r)["date"], "2026-08-01")

    def closed(self, r, end, today=None):
        """The row once a statement ending on `end` is in the journal."""
        r["statement_end"] = end
        if today:
            self.today = today
        r["fresh"] = self.fresh(r)
        return self.m.refresh_action(r, {}, self.today)

    def test_a_reconciled_statement_counts_to_its_end_date(self):
        # The last charge is weeks before the end, and new ones wait after it.
        r = self.row([self.tx("2026-10-20", True), self.tx("2026-11-28", False)])
        self.assertFalse(self.closed(r, "2026-11-27")["due"])
        self.assertEqual((r["fresh"]["date"], r["fresh"]["days"]), ("2026-11-27", 7))

    def test_the_next_statement_missing_is_still_flagged(self):
        r = self.row([self.tx("2026-10-20", True), self.tx("2026-11-28", False)])
        a = self.closed(r, "2026-11-27", dt.date(2026, 12, 29))
        self.assertTrue(a["due"])
        self.assertIn("32 days", a["reason"])

    def test_an_old_unsettled_line_inside_a_closed_statement_is_flagged(self):
        r = self.row([self.tx("2026-10-20", True), self.tx("2026-11-02", False)])
        a = self.closed(r, "2026-11-27")
        self.assertTrue(a["due"])
        self.assertIn("waiting since", a["reason"])

    def test_a_charge_that_posts_after_the_statement_closed_waits_for_the_next(self):
        r = self.row([self.tx("2026-11-15", True), self.tx("2026-11-22", False)])
        self.assertFalse(self.closed(r, "2026-11-25", dt.date(2026, 12, 23))["due"])
        self.assertEqual(r["fresh"]["days"], 28)
        # Still unsettled once the next statement is in: flagged again.
        self.assertTrue(self.closed(r, "2026-12-25", dt.date(2026, 12, 28))["due"])

    def test_a_statement_end_does_not_confirm_a_manual_account(self):
        r = self.row([self.tx("2026-08-01", True)], offbudget=True)
        self.assertTrue(self.closed(r, "2026-11-27")["due"])
        self.assertEqual(r["fresh"]["date"], "2026-08-01")

    def test_statement_ends_come_from_the_expense_tracker_journal(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "statement.db")
            self.assertEqual(self.m.statement_ends(path, self.today), {})
            self.assertFalse(os.path.exists(path))
            db = sqlite3.connect(path)
            db.execute("create table statement_journal (account_id TEXT, period_end TEXT)")
            db.executemany("INSERT INTO statement_journal VALUES (?, ?)", [
                ("c", "2026-10-27"), ("c", "2026-11-27"), ("c", "2027-11-27"),
                ("c", "27 Nov"), ("d", "2026-11-01")])
            db.commit()
            db.close()
            ends = self.m.statement_ends(path, self.today)
        self.assertEqual(ends, {"c": "2026-11-27", "d": "2026-11-01"})
        accts = [{"id": "c", "name": "Card", "offbudget": False}]
        data = [("B", "SGD", accts, [self.tx("2026-10-20", True)], {})]
        model, _ = self.m.build_model({}, data, None, self.today, statement_ends=ends)
        self.assertEqual(model["rows"][0]["fresh"]["date"], "2026-11-27")

    def test_the_limit_comes_from_the_wiki(self):
        parse = self.m.parse_stale_after
        self.assertEqual(parse("- **Stale after:** 45 days without a statement."), 45)
        self.assertIsNone(parse("no such rule"))
        self.assertIsNone(parse(None))
        accts = [{"id": "c", "name": "Card", "offbudget": False}]
        data = [("B", "SGD", accts, [self.tx("2026-10-25", True)], {})]
        for text, level in (("**Stale after:** 45 days", "fresh"), ("**Stale after:** 40 days", "stale")):
            model, _ = self.m.build_model({}, data, None, self.today, wiki_mirrors_text=text)
            self.assertEqual(model["rows"][0]["fresh"]["level"], level)

    def test_a_statement_friday_cleared_is_reconciled(self):
        # Friday marks matched lines cleared; Actual's own lock stays off.
        r = self.row([self.tx("2026-10-30", True),
                      dict(self.tx("2026-11-10", False), cleared=True),
                      dict(self.tx("2026-11-25", False), cleared=True)])
        a = self.action(r, {"statement_day": {r["key"]: 30}})
        self.assertFalse(a["due"])
        self.assertIsNone(a["reason"])
        self.assertEqual((r["reconciled"], r["unreconciled"], r["fresh"]["basis"]),
                         ("2026-11-25", 0, "all_reconciled"))

    def test_a_line_friday_left_uncleared_keeps_the_statement_open(self):
        r = self.row([dict(self.tx("2026-11-01", False), cleared=True),
                      dict(self.tx("2026-11-10", False), cleared=False)])
        a = self.action(r, {"statement_day": {r["key"]: 30}})
        self.assertTrue(a["due"])
        self.assertEqual((r["unreconciled"], r["oldest_unreconciled"]), (1, "2026-11-10"))

    def test_manual_mode_ages_from_last_reconcile(self):
        r = self.row([self.tx("2026-08-01", True)])
        cfg = {"refresh_mode": {r["key"]: "manual"}}
        a = self.action(r, cfg)
        self.assertTrue(a["due"])
        self.assertEqual(a["steps"], [self.m.STEP_MANUAL])
        self.assertEqual(r["fresh"]["level"], "stale")


class SettingsUpdateTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.cfg = {"groups": {"a": "Cash"}, "exclude": ["b"], "keep": 1}

    def test_account_changes(self):
        new = self.m.apply_settings_update(
            self.cfg, {"action": "account", "key": "b", "group": "Investments",
                       "counted": True, "refresh_mode": "manual"}, {"a", "b"})
        self.assertEqual(new["groups"], {"a": "Cash", "b": "Investments"})
        self.assertEqual(new["exclude"], [])
        self.assertEqual(new["refresh_mode"], {"b": "manual"})
        self.assertEqual(new["keep"], 1)
        self.assertEqual(self.cfg["exclude"], ["b"])  # input untouched
        back = self.m.apply_settings_update(
            new, {"action": "account", "key": "b", "group": None,
                  "counted": False, "refresh_mode": None})
        self.assertEqual(back["groups"], {"a": "Cash"})
        self.assertEqual(back["exclude"], ["b"])
        self.assertEqual(back["refresh_mode"], {})

    def test_shared_and_insights(self):
        new = self.m.apply_settings_update(
            self.cfg, {"action": "shared_category", "name": "Rent",
                       "shared": True})
        self.assertEqual(new["shared_categories"], ["Rent"])
        new = self.m.apply_settings_update(
            new, {"action": "insights", "emergency_months": 4})
        self.assertEqual(new["emergency_months"], 4)

    def test_rejects(self):
        bad = [{"action": "account", "key": "zz"},
               {"action": "account", "key": "a", "group": "Yachts"},
               {"action": "account", "key": "a", "counted": "yes"},
               {"action": "account", "key": "a", "refresh_mode": "psychic"},
               {"action": "account", "key": "a", "evil": 1},
               {"action": "shared_category", "name": "", "shared": True},
               {"action": "insights", "emergency_months": 99},
               {"action": "nope"}, []]
        for p in bad:
            with self.assertRaises(ValueError, msg=str(p)):
                self.m.apply_settings_update(self.cfg, p, {"a", "b"})


class SharedCostTests(unittest.TestCase):
    def test_repayment_counts_in_the_month_of_the_bill(self):
        m = load_module()
        line = lambda d, a: {"date": d, "amount": a, "kind": "expense",
                             "category": "Rent", "budget": "B",
                             "currency": "SGD", "payee": "", "notes": "",
                             "account": "x", "group": ""}
        ledger = [line("2026-10-20", -3000), line("2026-10-18", 900),
                  line("2026-11-20", -3000), line("2026-12-01", 900),
                  line("2026-12-01", 900)]
        moved = m.attribute_shared(ledger, {"Rent"})
        self.assertEqual(sorted(moved.values()), ["2026-11", "2026-11"])
        today = dt.date(2026, 12, 4)
        nov = m.spending_projection(ledger, [], {}, "2026-11", today,
                                    shared=["Rent"])
        dec = m.spending_projection(ledger, [], {}, "2026-12", today,
                                    shared=["Rent"])
        self.assertAlmostEqual(nov["spent"], 1200.0)
        self.assertAlmostEqual(dec["spent"], 0.0)
        plain = m.spending_projection(ledger, [], {}, "2026-11", today)
        self.assertAlmostEqual(plain["spent"], 3000.0)


class YahooTests(unittest.TestCase):
    def test_parse_chart(self):
        m = load_module()
        data = {"chart": {"result": [{
            "timestamp": [1764547200, 1764633600, 1764720000],
            "indicators": {"quote": [{"close": [6800.5, None, 6850.25]}]}}]}}
        self.assertEqual(m._parse_yahoo_chart(data), [
            {"date": "2025-12-01", "close": 6800.5},
            {"date": "2025-12-03", "close": 6850.25}])
        self.assertEqual(m._parse_yahoo_chart({}), [])


class InsightsTests(unittest.TestCase):
    def test_figures(self):
        m = load_module()
        model = {"as_of": "2026-03-15",
                 "groups": {"Cash": 30000.0, "Investments": 50000.0,
                            "Retirement": 70000.0, "Loans": -10000.0},
                 "plan": {"due_total": 2000.0},
                 "trend_networth": {"values": [100.0] * 12 + [150.0, 160.0]}}
        line = lambda d, a, kind: {"date": d, "amount": a, "kind": kind,
                                   "category": "Food" if kind == "expense"
                                   else "Salary", "budget": "B",
                                   "currency": "SGD", "payee": "",
                                   "notes": "", "account": "x", "group": ""}
        ledger = []
        for mth in ("2025-12", "2026-01", "2026-02"):
            ledger += [line(mth + "-05", -3000, "expense"),
                       line(mth + "-25", 6000, "income")]
        spending = {"ledger": ledger, "budgets": [], "rates": {}}
        ins = m.insights_projection(model, spending, {"emergency_months": 6},
                                    150000.0, 10000.0)
        self.assertAlmostEqual(ins["avg_spend"], 3000.0)
        self.assertAlmostEqual(ins["savings_rate"], 0.5)
        self.assertAlmostEqual(ins["runway_months"], 10.0)
        self.assertAlmostEqual(ins["emergency_target"], 18000.0)
        self.assertAlmostEqual(ins["investable_cash"], 10000.0)
        self.assertAlmostEqual(ins["liquid_assets"], 80000.0)
        self.assertAlmostEqual(ins["debt_asset_ratio"], 10000 / 150000, 4)
        self.assertAlmostEqual(ins["growth_12m"], 60.0)



class VersionTests(unittest.TestCase):
    def test_version_follows_the_front_end_files(self):
        m = load_module()
        a = m.web_version()
        self.assertEqual(a, m.web_version())
        real = m._web_file
        m._web_file = lambda name: (real(name) or b"") + (
            b"/* changed */" if name == "app.js" else b"")
        self.assertNotEqual(a, m.web_version())



class ReturnIndexTests(unittest.TestCase):
    def test_money_added_is_not_a_gain(self):
        m = load_module()
        # 10k grows 10% (to 11k), then 9k is added and the whole 20k grows 5%.
        idx = m.return_index([10000.0, 11000.0, 21000.0], [0.0, 0.0, 9000.0])
        self.assertAlmostEqual(idx[1], 110.0)
        # Modified Dietz month 2: (21000-11000-9000)/(11000+4500) = 6.45%.
        self.assertAlmostEqual(idx[2], 110 * (1 + 1000 / 15500), places=3)
        # Plain value change would have said +110%.
        self.assertLess(idx[2], 120)
        # A month starting from nothing has no return.
        self.assertEqual(m.return_index([0.0, 5000.0], [0.0, 5000.0]),
                         [100.0, 100.0])

class SpendingKindTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_default_kinds_from_group_names(self):
        k = self.m.group_kind
        self.assertEqual(k("Financial Goals"), "investment")
        self.assertEqual(k("Insurance"), "commitment")
        self.assertEqual(k("Fixed"), "commitment")
        self.assertEqual(k("Debt"), "commitment")
        self.assertEqual(k("Essential"), "variable")
        self.assertEqual(k("Wants"), "variable")
        self.assertEqual(k("Fixed", {"Fixed": "variable"}), "variable")

    def test_investments_left_out_commitments_apart(self):
        line = lambda c, g, a: {"date": "2026-03-05", "amount": a,
                                "kind": "expense", "category": c,
                                "group": g, "budget": "B", "currency": "SGD",
                                "payee": "", "notes": "", "account": "x"}
        ledger = [line("Food", "Essential", -300),
                  line("Life cover", "Insurance", -700),
                  line("General Investment", "Financial Goals", -5000),
                  line("General Investment", "Financial Goals", 1000)]
        budgets = [("SGD", {"2026-03": {"Food": 500, "Life cover": 700,
                                        "General Investment": 2000}},
                    {"Food": "Essential", "Life cover": "Insurance",
                     "General Investment": "Financial Goals"})]
        p = self.m.spending_projection(ledger, budgets, {}, "2026-03",
                                       dt.date(2026, 3, 20))
        self.assertAlmostEqual(p["spent"], 300.0)
        self.assertAlmostEqual(p["commitments"], 700.0)
        self.assertAlmostEqual(p["total_spent"], 1000.0)
        self.assertAlmostEqual(p["invested"], 4000.0)
        self.assertAlmostEqual(p["budgeted"], 500.0)
        self.assertAlmostEqual(p["budgeted_commitments"], 700.0)
        names = {c["name"]: c["kind"] for c in p["categories"]}
        self.assertEqual(names, {"Food": "variable",
                                 "Life cover": "commitment"})
        self.assertEqual(p["trend"][-1]["commitments"], 700.0)
        kinds = {g["name"]: g["kind"] for g in p["groups"]}
        self.assertEqual(kinds["Financial Goals"], "investment")
        moved = self.m.spending_projection(
            ledger, budgets, {}, "2026-03", dt.date(2026, 3, 20),
            kinds={"Insurance": "variable"})
        self.assertAlmostEqual(moved["spent"], 1000.0)
        self.assertAlmostEqual(moved["commitments"], 0.0)

    def test_spending_year_sums_its_months(self):
        line = lambda d, c, g, a: {"date": d, "amount": a, "kind": "expense",
                                   "category": c, "group": g, "budget": "B",
                                   "currency": "SGD", "payee": "",
                                   "notes": "", "account": "x"}
        ledger = [line("2025-12-20", "Food", "Essential", -999),  # last year
                  line("2026-01-05", "Food", "Essential", -100),
                  line("2026-02-05", "Food", "Essential", -200),
                  line("2026-02-06", "Fun", "Wants", -50),
                  line("2026-03-05", "Life cover", "Insurance", -700),
                  line("2026-03-07", "Food", "Essential", -30)]
        budgets = [("SGD", {"2026-02": {"Food": 250, "Fun": 100},
                            "2026-03": {"Food": 250, "Life cover": 700}},
                    {"Food": "Essential", "Fun": "Wants",
                     "Life cover": "Insurance"})]
        year = lambda y, **kw: self.m.spending_projection(
            ledger, budgets, {}, y, dt.date(2026, 3, 20), **kw)
        y = year("2026")
        self.assertEqual((y["month"], y["months"]), ("2026", ["2026", "2025"]))
        self.assertAlmostEqual(y["commitments"], 700.0)
        # The payments of a kind add up to that kind's total.
        for show, key in (("variable", "spent"), ("commitment", "commitments")):
            self.assertAlmostEqual(year("2026", show=show)["listed_total"],
                                   -y[key])
        self.assertEqual(y["total_count"], 5)
        self.assertEqual(year("2026", query="food")["total_count"], 3)
        last = year("2025")
        self.assertAlmostEqual(last["spent"], 999.0)
        self.assertFalse(last["month_running"])
        self.assertEqual(last["avg_months"], 1)  # only December has records
        self.assertEqual(year("1999")["month"], "2026")
        self.assertAlmostEqual(y["spent"], 380.0)  # commitments left out
        self.assertAlmostEqual(y["budgeted"], 600.0)
        self.assertEqual(y["budget_months"], 2)
        self.assertEqual([mo["spent"] for mo in y["trend"]],
                         [100.0, 250.0, 30.0])
        cats = {c["name"]: (c["spent"], c["budgeted"])
                for c in y["categories"] if c["kind"] == "variable"}
        self.assertEqual(cats, {"Food": (330.0, 500.0), "Fun": (50.0, 100.0)})
        # Averages leave out the running month (March): Jan + Feb only.
        self.assertEqual(y["avg_basis"], "completed")
        self.assertEqual((y["avg_months"], y["avg_from"], y["avg_to"]),
                         (2, "2026-01", "2026-02"))
        self.assertAlmostEqual(y["avg_month"], 175.0)
        self.assertAlmostEqual(y["avg_budget_month"], 350.0)  # Feb only
        avgs = {c["name"]: c["avg"] for c in y["categories"]}
        self.assertEqual(avgs, {"Food": 150.0, "Fun": 25.0, "Life cover": 0.0})

    def test_payments_are_listed_in_the_month_they_count_in(self):
        line = lambda d, k, c, a: {"date": d, "amount": a, "kind": k,
                                   "category": c, "group": "", "budget": "B",
                                   "currency": "SGD", "payee": c, "notes": "",
                                   "account": "x"}
        ledger = [line("2024-06-10", "expense", "Food", -10),
                  line("2026-02-20", "expense", "Rent", -1000),
                  line("2026-03-01", "expense", "Rent", 400),
                  line("2026-03-05", "invest", "", -300),
                  line("2026-03-06", "expense", "Food", -50)]
        proj = lambda m, **kw: self.m.spending_projection(
            ledger, [], {}, m, dt.date(2026, 3, 20), shared=["Rent"], **kw)
        feb, mar = proj("2026-02", show="variable"), proj("2026-03",
                                                          show="variable")
        self.assertAlmostEqual(feb["spent"], 600.0)
        self.assertAlmostEqual(feb["listed_total"], -600.0)
        self.assertEqual([t["date"] for t in feb["transactions"]],
                         ["2026-03-01", "2026-02-20"])
        self.assertAlmostEqual(mar["listed_total"], -mar["spent"])
        self.assertAlmostEqual(
            proj("2026-03", show="investment")["listed_total"],
            -mar["invested"])
        # An older month opens, with its own year in the chart.
        old = proj("2024-06")
        self.assertEqual((old["month"], old["spent"]), ("2024-06", 10.0))
        self.assertEqual(old["trend"][0]["month"], "2024-01")
        self.assertEqual(old["months"][-1], "2024-06")

    def test_spending_year_average_in_january_uses_month_so_far(self):
        ledger = [{"date": "2026-01-05", "amount": -120, "kind": "expense",
                   "category": "Food", "group": "Essential", "budget": "B",
                   "currency": "SGD", "payee": "", "notes": "",
                   "account": "x"}]
        y = self.m.spending_projection(ledger, [], {}, "2026",
                                       dt.date(2026, 1, 10))
        self.assertEqual(y["avg_basis"], "running")
        self.assertEqual(y["avg_months"], 1)
        self.assertAlmostEqual(y["avg_month"], 120.0)
        self.assertIsNone(y["avg_budget_month"])

    def test_group_kind_setting(self):
        new = self.m.apply_settings_update(
            {}, {"action": "group_kind", "group": "Fixed",
                 "kind": "variable"})
        self.assertEqual(new["group_kinds"], {"Fixed": "variable"})
        back = self.m.apply_settings_update(
            new, {"action": "group_kind", "group": "Fixed", "kind": None})
        self.assertEqual(back["group_kinds"], {})
        with self.assertRaises(ValueError):
            self.m.apply_settings_update(
                {}, {"action": "group_kind", "group": "Fixed",
                     "kind": "luxury"})


class AccountTransferTests(unittest.TestCase):
    """Moves to off-budget accounts get their meaning from the account."""

    def test_invest_loan_and_plain_transfers(self):
        m = load_module()
        accts = [{"id": "bank", "name": "Bank"},
                 {"id": "brk", "name": "Broker", "offbudget": True},
                 {"id": "loan", "name": "Car Loan", "offbudget": True},
                 {"id": "dep", "name": "Deposit", "offbudget": True},
                 {"id": "card", "name": "Card"}]
        payees = {"p-brk": "Broker", "p-loan": "Car Loan",
                  "p-dep": "Deposit", "p-card": "Card"}
        t = lambda d, a, p: {"account": "bank", "date": d, "amount": a,
                             "payee": p, "transfer_id": "x", "category": "inv",
                             "tombstone": False, "is_child": False}
        txns = [t("2026-03-02", -500000, "p-brk"),
                t("2026-03-05", 100000, "p-brk"),
                t("2026-03-10", -80000, "p-loan"),
                t("2026-03-11", 4000000, "p-loan"),
                t("2026-03-12", -30000, "p-dep"),
                t("2026-03-13", -20000, "p-card")]
        meta = {"inv": {"name": "General Investment",
                        "group": "Financial Goals", "is_income": False}}
        ledger = m.spending_lines("B", "SGD", accts, txns, payees, meta, [],
                                  dt.date(2026, 3, 20))
        self.assertEqual(len(ledger), 5)  # the card bill is not kept
        rows = [{"source": "Actual", "budget": "B", "name": "Broker",
                 "group": "Other assets", "counted": False},
                {"source": "Actual", "budget": "B", "name": "Car Loan",
                 "group": "Loans", "counted": True},
                {"source": "Actual", "budget": "B", "name": "Deposit",
                 "group": "Other assets", "counted": True}]
        m.classify_account_transfers(ledger, rows)
        kinds = [(l["kind"], l["amount"]) for l in ledger]
        self.assertEqual(kinds, [("invest", -5000.0), ("invest", 1000.0),
                                 ("expense", -800.0), ("borrow", 40000.0),
                                 ("transfer", -300.0)])
        p = m.spending_projection(ledger, [], {}, "2026-03",
                                  dt.date(2026, 3, 20))
        self.assertAlmostEqual(p["invested"], 4000.0)
        self.assertAlmostEqual(p["commitments"], 800.0)
        self.assertAlmostEqual(p["spent"], 0.0)
        self.assertAlmostEqual(p["income"], 0.0)
        self.assertEqual([c["name"] for c in p["categories"]],
                         ["Loan repayments"])



class CategoryKindTests(unittest.TestCase):
    """One category can count differently from the rest of its group."""

    def test_category_override_beats_group(self):
        m = load_module()
        line = lambda c, a: {"date": "2026-03-05", "amount": a,
                             "kind": "expense", "category": c,
                             "group": "Essential", "budget": "B",
                             "currency": "SGD", "payee": "", "notes": "",
                             "account": "x"}
        ledger = [line("Food", -300), line("Gym", -90)]
        budgets = [("SGD", {"2026-03": {"Food": 400, "Gym": 90}},
                    {"Food": "Essential", "Gym": "Essential"})]
        p = m.spending_projection(ledger, budgets, {}, "2026-03",
                                  dt.date(2026, 3, 20),
                                  category_kinds={"Gym": "commitment"})
        self.assertAlmostEqual(p["spent"], 300.0)
        self.assertAlmostEqual(p["commitments"], 90.0)
        self.assertAlmostEqual(p["budgeted_commitments"], 90.0)
        gym = next(c for c in p["categories"] if c["name"] == "Gym")
        self.assertEqual(gym["kind"], "commitment")
        self.assertTrue(gym["kind_set"])

    def test_category_kind_setting(self):
        m = load_module()
        new = m.apply_settings_update(
            {}, {"action": "category_kind", "name": "Gym",
                 "kind": "commitment"})
        self.assertEqual(new["category_kinds"], {"Gym": "commitment"})
        back = m.apply_settings_update(
            new, {"action": "category_kind", "name": "Gym", "kind": None})
        self.assertEqual(back["category_kinds"], {})
        with self.assertRaises(ValueError):
            m.apply_settings_update(
                {}, {"action": "category_kind", "name": "Gym",
                     "kind": "hobby"})

    def test_shared_name_takes_the_first_budgets_group(self):
        m = load_module()
        budgets = [("SGD", {"2026-03": {"Food": 400}}, {"Food": "Essential"}),
                   ("MYR", {"2026-03": {"Food": 100}}, {"Food": "Malaysia"})]
        p = m.spending_projection([], budgets, {"MYR": 0.3}, "2026-03",
                                  dt.date(2026, 3, 20))
        self.assertEqual(p["categories"][0]["group"], "Essential")



class LoanRepaymentInsightTests(unittest.TestCase):
    """Paying down a loan is saving, not living costs."""

    def setUp(self):
        self.m = load_module()
        line = lambda d, a, kind, cat, grp: {
            "date": d, "amount": a, "kind": kind, "category": cat,
            "group": grp, "budget": "B", "currency": "SGD", "payee": "",
            "notes": "", "account": "x"}
        self.ledger = []
        for mth in ("2025-12", "2026-01", "2026-02"):
            self.ledger += [
                line(mth + "-05", -3000, "expense", "Food", "Essential"),
                line(mth + "-06", -1000, "expense", "Life cover", "Insurance"),
                line(mth + "-07", -6000, "expense",
                     self.m.LOAN_REPAYMENTS, self.m.LOAN_REPAYMENTS),
                line(mth + "-25", 10000, "income", "Salary", "Income")]
        self.model = {"as_of": "2026-03-15",
                      "groups": {"Cash": 40000.0, "Loans": -20000.0},
                      "plan": {"due_total": 0.0}}
        self.spending = {"ledger": self.ledger, "budgets": [], "rates": {}}

    def test_savings_rate_and_emergency_leave_paydowns_out(self):
        cfg = {"emergency_months": 6,
               "loan_instalments": {"actual:B:Car Loan": 500}}
        ins = self.m.insights_projection(self.model, self.spending, cfg,
                                         40000.0, 20000.0)
        self.assertAlmostEqual(ins["avg_spend"], 4000.0)
        self.assertAlmostEqual(ins["avg_loan_repayments"], 6000.0)
        self.assertAlmostEqual(ins["loan_instalments"], 500.0)
        # (10000 - 4000) / 10000: loan repayments count as saving.
        self.assertAlmostEqual(ins["savings_rate"], 0.6)
        self.assertAlmostEqual(ins["emergency_target"], 6 * 4500.0)
        self.assertAlmostEqual(ins["runway_months"], round(40000 / 4500, 1))

    def test_spending_reports_loan_repayments(self):
        p = self.m.spending_projection(self.ledger, [], {}, "2026-01",
                                       dt.date(2026, 3, 15))
        self.assertAlmostEqual(p["loan_repayments"], 6000.0)
        self.assertAlmostEqual(p["commitments"], 7000.0)

    def test_instalment_setting(self):
        new = self.m.apply_settings_update(
            {}, {"action": "account", "key": "L", "instalment": 850.5}, {"L"})
        self.assertEqual(new["loan_instalments"], {"L": 850.5})
        back = self.m.apply_settings_update(
            new, {"action": "account", "key": "L", "instalment": None})
        self.assertEqual(back["loan_instalments"], {})
        with self.assertRaises(ValueError):
            self.m.apply_settings_update(
                {}, {"action": "account", "key": "L", "instalment": -5})



class CheckedAndLoanTermTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.today = dt.date(2026, 12, 6)

    def manual_row(self):
        accts = [{"id": "s", "name": "Savings", "offbudget": True}]
        txns = [{"account": "s", "date": "2026-06-01", "amount": 100000,
                 "reconciled": True, "tombstone": False, "is_child": False}]
        rows, _, _ = self.m.actual_rows("B", "SGD", accts, txns, self.today, 2)
        r = rows[0]
        r.update(sgd=1000.0, counted=True, group="Other assets", values={})
        return r

    def test_marking_checked_makes_a_manual_account_fresh(self):
        r = self.manual_row()
        stale = self.m.actual_freshness(r, {}, self.today, 30, 90)
        self.assertEqual(stale["level"], "stale")
        cfg = {"checked": {r["key"]: "2026-12-05"}}
        fresh = self.m.actual_freshness(r, cfg, self.today, 30, 90)
        self.assertEqual(fresh["level"], "fresh")
        self.assertEqual(fresh["date"], "2026-12-05")
        # An older check does not beat a newer reconcile.
        cfg = {"checked": {r["key"]: "2026-01-01"}}
        self.assertEqual(self.m.actual_freshness(r, cfg, self.today, 30, 90)
                         ["date"], "2026-06-01")

    def test_settings_checked_and_ends_on(self):
        new = self.m.apply_settings_update(
            {}, {"action": "account", "key": "L", "checked": "2026-12-06",
                 "ends_on": "2027-01-05"}, {"L"})
        self.assertEqual(new["checked"], {"L": "2026-12-06"})
        self.assertEqual(new["loan_ends"], {"L": "2027-01-05"})
        back = self.m.apply_settings_update(
            new, {"action": "account", "key": "L", "ends_on": None})
        self.assertEqual(back["loan_ends"], {})
        for bad in ({"checked": "yesterday"}, {"ends_on": "2027-13-40"}):
            with self.assertRaises(ValueError):
                self.m.apply_settings_update(
                    {}, dict({"action": "account", "key": "L"}, **bad), {"L"})

    def test_loan_payoff_bill_and_instalments_end(self):
        rows = [{"key": "actual:B:Short Loan", "source": "Actual",
                 "name": "Short Loan", "group": "Loans", "counted": True,
                 "sgd": -44000.0},
                {"key": "actual:B:Long Loan", "source": "Actual",
                 "name": "Long Loan", "group": "Loans", "counted": True,
                 "sgd": -9000.0}]
        cfg = {"loan_ends": {"actual:B:Short Loan": "2027-01-05",
                             "actual:B:Long Loan": "2026-11-30"},
               "loan_instalments": {"actual:B:Long Loan": 500}}
        plan = self.m.compute_bills(rows, cfg, self.today)
        payoff = [b for b in plan["bills"] if b["kind"] == "loan"]
        self.assertEqual(
            [(b["name"], b["amount"], b["due"], b["overdue"]) for b in payoff],
            [("Long Loan payoff", 9000.0, "2026-11-30", True),
             ("Short Loan payoff", 44000.0, "2027-01-05", False)])
        model = {"as_of": "2026-12-06", "groups": {"Cash": 100000.0},
                 "plan": plan}
        ins = self.m.insights_projection(model, None, cfg, 100000.0, 53000.0)
        # The long loan ended in November: its instalment no longer counts.
        self.assertEqual(ins["loan_instalments"], 0.0)
        # The short loan's payoff falls before the next pay day, so it is
        # already in due_total and is not taken a second time; the overdue
        # long loan is not in due_total and is taken once as a payoff.
        self.assertAlmostEqual(plan["due_total"], 44000.0)
        self.assertAlmostEqual(ins["loan_payoffs_soon"], 9000.0)
        self.assertAlmostEqual(ins["investable_cash"], 47000.0)


    def test_payoff_after_pay_day_counts_once(self):
        rows = [{"key": "L", "source": "Actual", "name": "Loan",
                 "group": "Loans", "counted": True, "sgd": -10000.0}]
        cfg = {"loan_ends": {"L": "2027-02-15"}, "pay_day": 26}
        plan = self.m.compute_bills(rows, cfg, self.today)
        self.assertEqual(plan["due_total"], 0.0)
        model = {"as_of": "2026-12-06", "groups": {"Cash": 50000.0},
                 "plan": plan}
        ins = self.m.insights_projection(model, None, cfg, 50000.0, 10000.0)
        self.assertAlmostEqual(ins["loan_payoffs_soon"], 10000.0)
        self.assertAlmostEqual(ins["investable_cash"], 40000.0)

    def test_overdue_uncounted_and_paid_off_loans(self):
        rows = [{"key": "Over", "source": "Actual", "name": "Over",
                 "group": "Loans", "counted": True, "sgd": -3000.0},
                {"key": "Mirror", "source": "Actual", "name": "Mirror",
                 "group": "Loans", "counted": False, "sgd": -3000.0},
                {"key": "Done", "source": "Actual", "name": "Done",
                 "group": "Loans", "counted": True, "sgd": 0.0}]
        cfg = {"loan_ends": {"Over": "2026-11-01", "Mirror": "2027-01-05",
                             "Done": "2027-01-05"}}
        plan = self.m.compute_bills(rows, cfg, self.today)
        loans = [b for b in plan["bills"] if b["kind"] == "loan"]
        self.assertEqual([(b["name"], b["overdue"]) for b in loans],
                         [("Over payoff", True)])
        self.assertEqual(plan["due_total"], 0.0)
        model = {"as_of": "2026-12-06", "groups": {"Cash": 9000.0},
                 "plan": plan}
        ins = self.m.insights_projection(model, None, cfg, 9000.0, 3000.0)
        self.assertAlmostEqual(ins["loan_payoffs_soon"], 3000.0)

    def test_bad_stored_dates_do_not_crash(self):
        r = self.manual_row()
        cfg = {"checked": {r["key"]: 12345}, "loan_ends": {"L": "soon"},
               "loan_instalments": {"L": 500}}
        self.assertEqual(self.m.actual_freshness(r, cfg, self.today, 30, 90)
                         ["date"], "2026-06-01")
        rows = [{"key": "L", "source": "Actual", "name": "L",
                 "group": "Loans", "counted": True, "sgd": -100.0}]
        plan = self.m.compute_bills(rows, cfg, self.today)
        self.assertFalse([b for b in plan["bills"] if b["kind"] == "loan"])
        model = {"as_of": "2026-12-06", "groups": {}, "plan": plan}
        ins = self.m.insights_projection(model, None, cfg, 0.0, 0.0)
        self.assertEqual(ins["loan_instalments"], 500.0)

    def test_checked_confirms_a_statement_account(self):
        accts = [{"id": "c", "name": "Card"}]
        txns = [{"account": "c", "date": "2026-08-01", "amount": -100,
                 "reconciled": False, "tombstone": False, "is_child": False}]
        rows, _, _ = self.m.actual_rows("B", "SGD", accts, txns, self.today, 2)
        r = rows[0]
        r.update(sgd=-1.0, counted=True, group="Credit cards", values={})
        cfg = {"checked": {r["key"]: "2026-12-05"}}
        f = self.m.actual_freshness(r, cfg, self.today, 30, 90)
        self.assertEqual(f["date"], "2026-12-05")


class MergeAndExcludedTests(unittest.TestCase):
    """Two names for one bill count once; funding categories not at all."""

    @staticmethod
    def line(c, a, budget="B", cur="SGD", group="Essential"):
        return {"date": "2026-03-05", "amount": a, "kind": "expense",
                "category": c, "group": group, "budget": budget,
                "currency": cur, "payee": "", "notes": "", "account": "x"}

    def test_merged_category_counts_under_its_target(self):
        m = load_module()
        ledger = [self.line("Utilities", -100),
                  self.line("SG Utilities", -200, "M", "MYR")]
        budgets = [("SGD", {"2026-03": {"Utilities": 100}},
                    {"Utilities": "Essential"}),
                   ("MYR", {"2026-03": {"SG Utilities": 200}},
                    {"SG Utilities": "Essential"})]
        p = m.spending_projection(ledger, budgets, {"MYR": 0.5}, "2026-03",
                                  dt.date(2026, 3, 20),
                                  merge={"SG Utilities": "Utilities"})
        self.assertEqual([c["name"] for c in p["categories"]], ["Utilities"])
        u = p["categories"][0]
        self.assertAlmostEqual(u["spent"], 200.0)
        self.assertAlmostEqual(u["budgeted"], 200.0)
        self.assertEqual(u["count"], 2)
        self.assertAlmostEqual(p["spent"], 200.0)
        self.assertEqual(p["merged"], {"SG Utilities": "Utilities"})
        # the ledger passed in is left as it was
        self.assertEqual(ledger[1]["category"], "SG Utilities")
        q = m.spending_projection(ledger, budgets, {"MYR": 0.5}, "2026-03",
                                  dt.date(2026, 3, 20), category="Utilities",
                                  merge={"SG Utilities": "Utilities"})
        self.assertEqual(q["total_count"], 2)

    def test_excluded_category_is_not_spending(self):
        m = load_module()
        ledger = [self.line("Food", -300),
                  self.line("MY Insurances", -480, group="Insurance")]
        budgets = [("SGD", {"2026-03": {"Food": 300, "MY Insurances": 480}},
                    {"Food": "Essential", "MY Insurances": "Insurance"})]
        p = m.spending_projection(ledger, budgets, {}, "2026-03",
                                  dt.date(2026, 3, 20),
                                  category_kinds={"MY Insurances": "excluded"})
        self.assertAlmostEqual(p["spent"], 300.0)
        self.assertAlmostEqual(p["commitments"], 0.0)
        self.assertAlmostEqual(p["budgeted_commitments"], 0.0)
        self.assertAlmostEqual(p["invested"], 0.0)
        self.assertEqual([c["name"] for c in p["categories"]], ["Food"])
        self.assertEqual(p["excluded_categories"],
                         [{"name": "MY Insurances", "amount": 480.0,
                           "kind": "excluded", "group": "Insurance",
                           "kind_set": True}])
        self.assertEqual(sum(x["commitments"] for x in p["trend"]), 0.0)

    def test_merge_setting(self):
        m = load_module()
        new = m.apply_settings_update(
            {}, {"action": "category_merge", "name": "A", "into": "B"})
        self.assertEqual(new["category_merge"], {"A": "B"})
        for bad in ({"name": "A", "into": "A"}, {"name": "", "into": "B"},
                    {"name": "A", "into": 3}):
            with self.assertRaises(ValueError):
                m.apply_settings_update({}, dict(bad, action="category_merge"))
        with self.assertRaises(ValueError):  # no chains
            m.apply_settings_update(
                new, {"action": "category_merge", "name": "C", "into": "A"})
        with self.assertRaises(ValueError):
            m.apply_settings_update(
                new, {"action": "category_merge", "name": "B", "into": "C"})
        back = m.apply_settings_update(
            new, {"action": "category_merge", "name": "A", "into": None})
        self.assertEqual(back["category_merge"], {})
        ok = m.apply_settings_update(
            {}, {"action": "category_kind", "name": "X", "kind": "excluded"})
        self.assertEqual(ok["category_kinds"], {"X": "excluded"})


class FundingTransferTests(unittest.TestCase):
    """Money for the other budget is not spent twice."""

    def setUp(self):
        self.m = load_module()
        self.today = dt.date(2026, 3, 20)
        groups = [{"name": "Living", "categories": [
            {"id": "fam", "name": "Family"}, {"id": "food", "name": "Food"}]}]
        self.meta = self.m.category_meta(
            {"2026-03": {"categoryGroups": groups}})
        self.accts = [{"id": "bank", "name": "Bank"},
                      {"id": "mb", "name": "MY Backup"}]
        self.payees = {"to": "Ryt (My MYR)", "fam": "Family", "shop": "Shop"}

    def lines(self, txns, funding=()):
        return self.m.spending_lines("My SGD", "SGD", self.accts, txns,
                                     self.payees, self.meta, ["My MYR"],
                                     self.today, funding)

    def test_split_to_other_budget_counts_whole_split(self):
        txn = {"id": "s", "account": "bank", "date": "2026-03-01",
               "amount": -700, "payee": "to", "subtransactions": [
                   {"amount": -500, "category": "fam", "payee": "fam"},
                   {"amount": -200, "category": "food", "payee": "shop"}]}
        kinds = [(l["kind"], l["amount"]) for l in self.lines([txn])]
        self.assertEqual(kinds, [("to_budget", -5.0), ("to_budget", -2.0)])
        # Without the other budget as parent payee the lines are spending.
        txn["payee"] = "shop"
        kinds = [l["kind"] for l in self.lines([txn])]
        self.assertEqual(kinds, ["expense", "expense"])

    def test_funding_account_lines_are_not_spending(self):
        txns = [{"id": "a", "account": "mb", "date": "2026-03-02",
                 "amount": -165, "payee": "fam", "category": "fam"},
                {"id": "b", "account": "bank", "date": "2026-03-02",
                 "amount": -100, "payee": "fam", "category": "fam"}]
        got = {(l["account"], l["kind"]) for l in self.lines(
            txns, ["actual:My SGD:MY Backup"])}
        self.assertEqual(got, {("MY Backup", "to_budget"),
                               ("Bank", "expense")})

    def test_funding_setting(self):
        new = self.m.apply_settings_update(
            {}, {"action": "funding_account", "key": "actual:B:MY Backup",
                 "funding": True})
        self.assertEqual(new["funding_accounts"], ["actual:B:MY Backup"])
        back = self.m.apply_settings_update(
            new, {"action": "funding_account", "key": "actual:B:MY Backup",
                  "funding": False})
        self.assertEqual(back["funding_accounts"], [])
        for bad in ({"key": "pp:x", "funding": True},
                    {"key": "actual:B:x", "funding": "yes"}):
            with self.assertRaises(ValueError):
                self.m.apply_settings_update(
                    {}, dict(bad, action="funding_account"))


class CategorySettingsTests(unittest.TestCase):

    def test_mirror_setting(self):
        m = load_module()
        new = m.apply_settings_update(
            {}, {"action": "mirror", "key": "actual:B:CPF",
                 "of": ["pp:CPF OA", "pp:CPF SA"]})
        self.assertEqual(new["mirrors"],
                         {"actual:B:CPF": {"of": ["pp:CPF OA", "pp:CPF SA"]}})
        why = m.apply_settings_update(
            new, {"action": "mirror", "key": "actual:B:CPF",
                  "why": "PP splits it by OA and SA"})
        self.assertEqual(why["mirrors"]["actual:B:CPF"],
                         {"of": ["pp:CPF OA", "pp:CPF SA"],
                          "why": "PP splits it by OA and SA"})
        note = m.apply_settings_update(
            new, {"action": "mirror", "key": "pp:Warchest",
                  "of": "Actual budget envelopes"})
        self.assertEqual(note["mirrors"]["pp:Warchest"],
                         {"note": "Actual budget envelopes"})
        back = m.apply_settings_update(
            note, {"action": "mirror", "key": "actual:B:CPF", "of": None})
        self.assertEqual(list(back["mirrors"]), ["pp:Warchest"])
        for bad in ({"key": "a", "of": []}, {"key": "a", "of": ["a"]},
                    {"key": "a", "of": 3}, {"key": "", "of": "x"},
                    {"key": "a", "of": "x" * 201},
                    {"key": "a", "why": "x" * 301},
                    {"key": "a", "of": ["b"], "extra": 1}):
            with self.assertRaises(ValueError):
                m.apply_settings_update({}, dict(bad, action="mirror"))

    def test_pp_loan_mirror_of_edits_rejected_490(self):
        m = load_module()
        for payload in ({"key": "pp:Loan", "of": ["actual:Main:Loan"]},
                        {"key": "pp:Loan", "of": None},
                        {"key": "pp:Loan", "of": "a note"}):
            with self.assertRaises(ValueError):
                m.apply_settings_update({}, dict(payload, action="mirror"))
        new = m.apply_settings_update(
            {}, {"action": "mirror", "key": "pp:Loan", "note": "derived"})
        self.assertEqual(new["mirrors"]["pp:Loan"], {"note": "derived"})


class MirrorCompareTests(unittest.TestCase):
    """Mirrors are compared with the accounts they copy."""

    def row(self, key, values, sgd, counted=True):
        return {"key": key, "name": key.split(":")[-1], "values": values,
                "sgd": sgd, "counted": counted}

    def test_native_currency_and_flags(self):
        m = load_module()
        rows = [self.row("actual:S:Bursa", {"SGD": 2000.0}, 2000.0, False),
                self.row("actual:M:Bursa", {"MYR": 6000.0}, 1860.0, False),
                self.row("pp-portfolio:Bursa", {"MYR": 7000.0}, 2170.0),
                self.row("actual:M:EPF", {"MYR": 100.0}, 31.0),
                self.row("pp:EPF", {"MYR": 100.0}, 31.0, False)]
        checks = m.compare_mirrors(rows, {
            "actual:S:Bursa": ["pp-portfolio:Bursa"],
            "actual:M:Bursa": {"of": ["pp-portfolio:Bursa"], "why": "same"},
            "pp:EPF": {"of": ["actual:M:EPF"]},
            "pp:Gone": ["actual:M:EPF"]}, tol(m))
        by = {r["key"]: r for r in rows}
        mb = by["actual:M:Bursa"]["mirror"]
        self.assertEqual((mb["currency"], mb["diff"], mb["ok"], mb["why"]),
                         ("MYR", -1000.0, False, "same"))
        sb = by["actual:S:Bursa"]["mirror"]
        self.assertEqual((sb["currency"], sb["diff"]), ("SGD", -170.0))
        self.assertTrue(by["pp:EPF"]["mirror"]["ok"])
        self.assertEqual(sorted(by["pp-portfolio:Bursa"]["mirrored_by"]),
                         ["actual:M:Bursa", "actual:S:Bursa"])
        self.assertEqual(by["actual:M:EPF"]["mirrored_by"], ["pp:EPF"])
        self.assertEqual(len(checks), 3)
        self.assertEqual([c["ok"] for c in checks], [False, False, True])

    def test_networth_loan_490_dynamic_pp_loan_sources(self):
        # pp:Loan mirror sources derive from SGD off-budget negative Actual
        # rows at compare time; the stale config list is ignored (#490).
        # Synthetic names/amounts only (#487 control).
        m = load_module()

        def loan(key, sgd, currency="SGD", offbudget=True):
            r = self.row(key, {currency: sgd}, sgd)
            r.update({"source": "Actual", "currency": currency,
                      "offbudget": offbudget, "balance": sgd})
            return r

        rows = [self.row("pp:Loan", {"SGD": -60000.0}, -60000.0, False),
                loan("actual:Main SGD:New Loan", -44000.0),
                loan("actual:Main SGD:Bank Loan", -7000.0),
                loan("actual:Main SGD:Flexi Loan", -2000.0),
                loan("actual:Main SGD:Mirror Debts", -7000.0),
                loan("actual:Main MYR:Study Loan", -20000.0, "MYR"),
                loan("actual:Main SGD:Positive Pot", 500.0),
                loan("actual:Main SGD:On Budget Card", -900.0, offbudget=False),
                dict(loan("pp:Fake Loan", -999.0), source="PP")]
        checks = m.compare_mirrors(rows, {"pp:Loan": {"of": [
            "actual:Main SGD:Flexi Loan", "actual:Main SGD:Bank Loan",
            "actual:Main MYR:Study Loan"]}}, tol(m))
        self.assertEqual(len(checks), 1)
        self.assertTrue(checks[0]["ok"], checks)
        self.assertEqual(checks[0]["diff"], 0.0)
        self.assertIn("actual:Main SGD:New Loan", checks[0]["b_keys"])
        for excluded in ("actual:Main MYR:Study Loan",
                         "actual:Main SGD:Positive Pot",
                         "actual:Main SGD:On Budget Card", "pp:Fake Loan"):
            self.assertNotIn(excluded, checks[0]["b_keys"])

    def test_networth_loan_490_empty_sources_stays_red(self):
        m = load_module()
        rows = [self.row("pp:Loan", {"SGD": -60000.0}, -60000.0, False)]
        checks = m.compare_mirrors(rows, {"pp:Loan": {"of": ["actual:Main SGD:Gone"]}}, tol(m))
        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]["ok"])
        self.assertEqual(checks[0]["b_keys"], [])
        self.assertEqual(checks[0]["diff"], -60000.0)
        self.assertIsNone(checks[0]["expected"])
        self.assertFalse(checks[0]["drift"])
        self.assertIsNone(rows[0]["mirror"]["expected"])

    def test_networth_loan_490_empty_zero_sgd_stays_red(self):
        m = load_module()
        rows = [self.row("pp:Loan", {"XXX": -60000.0}, 0.0, False)]
        checks = m.compare_mirrors(rows, {"pp:Loan": {"of": ["actual:Main SGD:Gone"]}}, tol(m))
        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0]["ok"])
        self.assertEqual(checks[0]["b_keys"], [])
        self.assertFalse(rows[0]["mirror"]["ok"])

    def test_missing_target_is_flagged(self):
        m = load_module()
        rows = [self.row("pp:Old", {"SGD": 5.0}, 5.0, False)]
        checks = m.compare_mirrors(rows, {"pp:Old": ["pp:Nope"]}, tol(m))
        self.assertFalse(rows[0]["mirror"]["ok"])
        self.assertFalse(rows[0]["mirror"]["drift"])
        self.assertIsNone(rows[0]["mirror"]["expected"])
        self.assertEqual([(c["ok"], c["missing"], c["drift"]) for c in checks],
                         [(False, ["pp:Nope"], False)])
        self.assertIsNone(checks[0]["expected"])

    def test_pp_portfolio_mirror_out_of_tolerance_is_drift(self):
        m = load_module()
        rows = [self.row("actual:S:Broker", {"SGD": 10000.0}, 10000.0,
                         False),
                self.row("pp-portfolio:Broker", {"SGD": 10250.0}, 10250.0)]
        checks = m.compare_mirrors(rows, {"actual:S:Broker":
                                          ["pp-portfolio:Broker"]}, tol(m))
        self.assertFalse(rows[0]["mirror"]["ok"])   # 250 of 10250 is 2.4%
        self.assertTrue(rows[0]["mirror"]["drift"])
        self.assertEqual(rows[0]["mirror"]["expected"], "market")
        self.assertEqual([(c["ok"], c["drift"]) for c in checks],
                         [(False, True)])
        self.assertEqual(checks[0]["expected"], "market")

    def test_pp_portfolio_mirror_in_tolerance_is_not_drift(self):
        m = load_module()
        rows = [self.row("actual:S:Broker", {"SGD": 10000.0}, 10000.0,
                         False),
                self.row("pp-portfolio:Broker", {"SGD": 10050.0}, 10050.0)]
        checks = m.compare_mirrors(rows, {"actual:S:Broker":
                                          ["pp-portfolio:Broker"]}, tol(m))
        self.assertTrue(rows[0]["mirror"]["ok"])    # 50 of 10050 is 0.5%
        self.assertFalse(rows[0]["mirror"]["drift"])
        self.assertIsNone(rows[0]["mirror"]["expected"])
        self.assertEqual([(c["ok"], c["drift"]) for c in checks],
                         [(True, False)])
        self.assertIsNone(checks[0]["expected"])

    def test_mixed_portfolio_and_deposit_mirror_stays_hard(self):
        m = load_module()
        rows = [self.row("actual:S:Broker", {"SGD": 10000.0}, 10000.0,
                         False),
                self.row("pp-portfolio:Broker", {"SGD": 9000.0}, 9000.0),
                self.row("pp:Cash", {"SGD": 500.0}, 500.0, False)]
        checks = m.compare_mirrors(
            rows, {"actual:S:Broker": ["pp-portfolio:Broker", "pp:Cash"]}, tol(m))
        self.assertFalse(rows[0]["mirror"]["ok"])   # 500 of 10000 is 5%
        self.assertFalse(rows[0]["mirror"]["drift"])
        self.assertEqual(rows[0]["mirror"]["expected"], "market")
        self.assertEqual([(c["ok"], c["drift"]) for c in checks],
                         [(False, False)])
        self.assertEqual(checks[0]["expected"], "market")

    def test_fx_only_mirror_expected_fx(self):
        m = load_module()
        rows = [self.row("actual:S:Debts", {"SGD": -7500.0}, -7500.0, False),
                self.row("actual:M:Loan", {"MYR": -26000.0}, -7150.0)]
        checks = m.compare_mirrors(rows, {"actual:S:Debts": ["actual:M:Loan"]}, tol(m))
        self.assertFalse(rows[0]["mirror"]["ok"])   # 350 on 7150: 4.9%, beyond 3% fx tolerance
        self.assertTrue(rows[0]["mirror"]["fx"])
        self.assertEqual(rows[0]["mirror"]["expected"], "fx")
        self.assertFalse(rows[0]["mirror"]["drift"])
        self.assertEqual(checks[0]["expected"], "fx")

    def test_same_currency_cash_expected_none(self):
        m = load_module()
        rows = [self.row("actual:S:Cash", {"SGD": 10000.0}, 10000.0, False),
                self.row("pp:Cash", {"SGD": 9000.0}, 9000.0)]
        checks = m.compare_mirrors(rows, {"actual:S:Cash": ["pp:Cash"]}, tol(m))
        self.assertFalse(rows[0]["mirror"]["ok"])
        self.assertIsNone(rows[0]["mirror"]["expected"])
        self.assertFalse(rows[0]["mirror"]["drift"])
        self.assertIsNone(checks[0]["expected"])

    def test_scheme_setting(self):
        m = load_module()
        cfg = {"retirement": {"epf": ["pp:EPF"], "cpf": ["pp:CPF"]}}
        new = m.apply_settings_update(
            cfg, {"action": "account", "key": "actual:M:EPF",
                  "scheme": "epf"})
        new = m.apply_settings_update(
            new, {"action": "account", "key": "pp:EPF", "scheme": None})
        self.assertEqual(new["retirement"],
                         {"epf": ["actual:M:EPF"], "cpf": ["pp:CPF"]})
        with self.assertRaises(ValueError):
            m.apply_settings_update(
                cfg, {"action": "account", "key": "a", "scheme": "401k"})


class MirrorFxToleranceTests(unittest.TestCase):
    """A copy kept in another currency allows exchange-rate drift."""

    def row(self, key, values, sgd, counted=True):
        return {"key": key, "name": key.split(":")[-1], "values": values,
                "sgd": sgd, "counted": counted}

    def test_currency_copy_allows_three_percent(self):
        m = load_module()
        rows = [self.row("actual:S:Debts", {"SGD": -7230.0}, -7230.0, False),
                self.row("actual:M:Loan", {"MYR": -23100.0}, -7150.0),
                self.row("actual:S:Far", {"SGD": -7500.0}, -7500.0, False)]
        m.compare_mirrors(rows, {"actual:S:Debts": ["actual:M:Loan"],
                                 "actual:S:Far": ["actual:M:Loan"]}, tol(m))
        near, far = rows[0]["mirror"], rows[2]["mirror"]
        self.assertTrue(near["fx"])
        self.assertTrue(near["ok"])          # 80 on 7150: 1.1%, rate drift
        self.assertFalse(far["ok"])          # 350 on 7150: 4.9%

    def test_mixed_currency_target_keeps_one_percent(self):
        m = load_module()
        rows = [self.row("actual:S:Broker", {"SGD": 10000.0}, 10000.0,
                         False),
                self.row("pp-portfolio:Broker",
                         {"USD": 6000.0, "SGD": 2500.0}, 10250.0)]
        m.compare_mirrors(rows, {"actual:S:Broker": ["pp-portfolio:Broker"]}, tol(m))
        self.assertFalse(rows[0]["mirror"]["fx"])
        self.assertFalse(rows[0]["mirror"]["ok"])   # 250 of 10250 is 2.4%
        self.assertTrue(rows[0]["mirror"]["drift"])

    def test_fx_holdings_mirror_is_drift(self):
        m = load_module()
        rows = [self.row("actual:S:Broker", {"SGD": 10000.0}, 10000.0,
                         False),
                self.row("pp-portfolio:Broker", {"MYR": 35000.0}, 11000.0)]
        m.compare_mirrors(rows, {"actual:S:Broker": ["pp-portfolio:Broker"]}, tol(m))
        self.assertTrue(rows[0]["mirror"]["fx"])
        self.assertFalse(rows[0]["mirror"]["ok"])   # 1000 of 11000 is 9.1%
        self.assertTrue(rows[0]["mirror"]["drift"])


ECB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
    xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube>
    <Cube time="2026-12-04">
      <Cube currency="USD" rate="1.0800"/>
      <Cube currency="MYR" rate="4.5000"/>
      <Cube currency="SGD" rate="1.4000"/>
    </Cube>
  </Cube>
</gesmes:Envelope>"""


class EcbFxTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()

    def test_ecb_cross_rate_maths(self):
        rates, as_of = self.m._parse_ecb_rates(ECB_XML)
        self.assertEqual(as_of, "2026-12-04")
        self.assertAlmostEqual(rates["USD"], 1.4000 / 1.0800, places=4)
        self.assertAlmostEqual(rates["MYR"], 1.4000 / 4.5000, places=4)
        self.assertAlmostEqual(rates["EUR"], 1.4000, places=4)
        self.assertAlmostEqual(rates["SGD"], 1.0, places=4)

    def test_ecb_rates_used_in_model(self):
        ecb = self.m._parse_ecb_rates(ECB_XML)
        model, _ = self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                      TODAY, ecb=ecb)
        self.assertEqual(model["fx_as_of"], "2026-12-04")
        # ECB wins over fx_rates_used (USD 1.3 / MYR 0.3).
        self.assertAlmostEqual(model["fx"]["USD"], 1.4000 / 1.0800,
                               places=4)
        self.assertAlmostEqual(model["fx"]["MYR"], 1.4000 / 4.5000,
                               places=4)
        held = {h["ticker"]: h for h in
                self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                   TODAY, ecb=ecb)[1]
                ["pp-portfolio:Broker B"]["holdings"]}
        self.assertAlmostEqual(held["AAA"]["value_sgd"],
                               100.0 * 1.4000 / 1.0800, places=2)
        self.assertAlmostEqual(held["BBB"]["value_sgd"],
                               1000.0 * 1.4000 / 4.5000, places=2)

    def test_ecb_missing_currency_falls_back(self):
        status = json.loads(json.dumps(PP_STATUS))
        status["summary"]["fx_rates_used"]["ZZZ"] = 2.0
        status["holdings"].append(
            {"ticker": "CCC", "currency": "ZZZ", "market_value": 50.0,
             "price_date": "2026-03-14",
             "by_portfolio": [{"portfolio_name": "Broker B", "shares": 1,
                               "market_value": 50.0}]})
        status["holdings"].append(
            {"ticker": "DDD", "currency": "QQQ", "market_value": 10.0,
             "price_date": "2026-03-14",
             "by_portfolio": [{"portfolio_name": "Broker B", "shares": 1,
                               "market_value": 10.0}]})
        ecb = self.m._parse_ecb_rates(ECB_XML)
        model, _ = self.m.build_model(CONFIG, actual_data(), status,
                                      TODAY, ecb=ecb)
        self.assertEqual(model["fx_as_of"], "2026-12-04")
        self.assertAlmostEqual(model["fx"]["ZZZ"], 2.0, places=4)
        held = {h["ticker"]: h for h in
                self.m.build_model(CONFIG, actual_data(), status,
                                   TODAY, ecb=ecb)[1]
                ["pp-portfolio:Broker B"]["holdings"]}
        self.assertAlmostEqual(held["CCC"]["value_sgd"], 100.0, places=2)
        self.assertTrue(any("QQQ" in e for e in model["errors"]))

    def test_ecb_down_falls_back(self):
        model, _ = self.m.build_model(CONFIG, actual_data(), PP_STATUS,
                                      TODAY, ecb=None)
        self.assertIsNone(model["fx_as_of"])
        self.assertAlmostEqual(model["fx"]["USD"], 1.3, places=4)
        self.assertAlmostEqual(model["fx"]["MYR"], 0.3, places=4)
        with unittest.mock.patch(
                "urllib.request.urlopen",
                side_effect=urllib.error.URLError("down")):
            self.assertIsNone(self.m.fetch_ecb_rates())

    def test_ecb_malformed_feed_returns_none(self):
        self.assertIsNone(self.m._parse_ecb_rates("not xml at all"))
        no_sgd = ECB_XML.replace(
            '      <Cube currency="SGD" rate="1.4000"/>\n', "")
        self.assertIsNone(self.m._parse_ecb_rates(no_sgd))

    def test_ecb_cache(self):
        calls = []

        def fake_fetch():
            calls.append(1)
            return ({"USD": 1.29}, "2026-12-04")

        self.m.fetch_ecb_rates = fake_fetch
        day = dt.date(2026, 12, 7)
        first = self.m.get_ecb_rates(day)
        second = self.m.get_ecb_rates(day)
        self.assertEqual(first, ({"USD": 1.29}, "2026-12-04"))
        self.assertEqual(second, first)
        self.assertEqual(len(calls), 1)  # success cached per day

        def failing_fetch():
            calls.append(1)
            return None

        self.m.fetch_ecb_rates = failing_fetch
        self.assertIsNone(self.m.get_ecb_rates(dt.date(2026, 12, 8)))
        self.assertIsNone(self.m.get_ecb_rates(dt.date(2026, 12, 8)))
        self.assertEqual(len(calls), 3)  # failure not cached: retried


class ExpectedDriftConfigTests(unittest.TestCase):
    """build_model config checks carry the same expected category."""

    def setUp(self):
        self.m = load_module()

    def check(self, a, b, status=None):
        cfg = dict(CONFIG, checks=[{"label": "x", "a": a, "b": b}])
        model, _ = self.m.build_model(cfg, actual_data(),
                                      status or PP_STATUS, TODAY)
        return model["checks"][0]

    def test_config_check_pp_portfolio_expected_market(self):
        c = self.check(["actual:Main:Bank"], ["pp-portfolio:Broker A"])
        self.assertFalse(c["ok"])
        self.assertEqual(c["expected"], "market")
        self.assertTrue(c["drift"])

    def test_config_check_fx_expected_fx(self):
        status = json.loads(json.dumps(PP_STATUS))
        status["accounts"].append(
            {"name": "Dollar", "currency": "USD", "balance": 500.0,
             "last_transaction_date": "2026-03-10"})
        c = self.check(["actual:Main:Bank"], ["pp:Dollar"], status)
        self.assertFalse(c["ok"])   # SGD 1300 vs USD 500 (S$650)
        self.assertEqual(c["expected"], "fx")
        self.assertFalse(c["drift"])

    def test_config_check_ok_pp_expected_none(self):
        c = self.check(["pp-portfolio:Broker A"], ["pp-portfolio:Broker A"])
        self.assertTrue(c["ok"])
        self.assertIsNone(c["expected"])
        self.assertFalse(c["drift"])

    def test_config_check_missing_pp_expected_none(self):
        c = self.check(["actual:Main:Bank"], ["pp-portfolio:Gone"])
        self.assertFalse(c["ok"])
        self.assertEqual(c["missing"], ["pp-portfolio:Gone"])
        self.assertIsNone(c["expected"])
        self.assertFalse(c["drift"])

    def test_config_check_same_currency_cash_expected_none(self):
        c = self.check(["actual:Main:Bank"], ["pp:Pension"])
        self.assertFalse(c["ok"])
        self.assertIsNone(c["expected"])
        self.assertFalse(c["drift"])

    def test_loans_mismatch_stays_real_expected_none(self):
        # #495 round-3 L1: mismatched SGD Loans (config + mirror) must stay
        # real mismatches — never expected fx/market.
        status = json.loads(json.dumps(PP_STATUS))
        status["accounts"].append(
            {"name": "Loan", "currency": "SGD", "balance": -6000.0,
             "last_transaction_date": "2026-03-10"})
        c = self.check(["actual:Main:Loan"], ["pp:Loan"], status)
        self.assertFalse(c["ok"])   # Actual -5000 vs PP Loan -6000
        self.assertIsNone(c["expected"])
        self.assertFalse(c["drift"])
        def row(key, values, sgd, counted=True):
            return {"key": key, "name": key.split(":")[-1], "values": values,
                    "sgd": sgd, "counted": counted}
        rows = [row("actual:Main:Loan", {"SGD": -5000.0}, -5000.0, False),
                row("pp:Loan", {"SGD": -6000.0}, -6000.0)]
        checks = load_module().compare_mirrors(
            rows, {"actual:Main:Loan": ["pp:Loan"]}, tol(load_module()))
        self.assertFalse(rows[0]["mirror"]["ok"])
        self.assertIsNone(rows[0]["mirror"]["expected"])
        self.assertIsNone(checks[0]["expected"])
        self.assertFalse(checks[0]["drift"])


APP_JS = Path(__file__).parents[1] / "hermes" / "webui" / "networth" / "app.js"


def js_function(src, start_marker, end_marker):
    start = src.index(start_marker)
    return src[start:src.index(end_marker, start)]


class ExpectedDriftJsTests(unittest.TestCase):
    """Gateable static checks on app.js (no JS harness in repo)."""

    @classmethod
    def setUpClass(cls):
        cls.src = APP_JS.read_text(encoding="utf-8")

    def test_js_mismatches_excludes_expected_and_keeps_covered_narrow(self):
        fn = js_function(self.src, "function mismatches(",
                         "function mismatchItem")
        self.assertIn("function expectedOf", self.src)
        self.assertIn("!expectedOf(r.mirror)", fn)
        self.assertIn("!expectedOf(c)", fn)
        covered_line = [ln for ln in fn.splitlines()
                        if "const covered" in ln][0]
        self.assertIn("bad.map", covered_line)
        self.assertNotIn("expected", covered_line)

    def test_js_row_sites_use_expected(self):
        notice = js_function(self.src, "function mirrorNotice(",
                             "function accountItem")
        self.assertIn("expectedOf(m)", notice)
        self.assertIn("m.ok === false && !expectedOf(m)", notice)
        item = js_function(self.src, "function accountItem(",
                           "async function viewAccount")
        self.assertIn("expectedOf(r.mirror)", item)
        self.assertNotIn("!r.mirror.drift", item)

    def test_js_checks_page_groups_expected(self):
        self.assertIn("Expected drift (FX / market movement)", self.src)
        self.assertIn("expectedOf(c)", self.src)
        self.assertIn('"exchange-rate drift"', self.src)

    def test_group_stamp_uses_counted_rows_only(self):
        fn = js_function(self.src, "function groupStamp(",
                         "function lineChart")
        self.assertIn("r.counted", fn)

    def test_js_template_backticks_balance(self):
        # Ungated structural guard (round-1 M1/C1): an odd count of
        # unescaped backticks means a template literal closed early and
        # markup landed in JS code context — node --check territory, but
        # this runs even where node is absent.
        import re
        unescaped = len(re.findall(r"(?<!\\)`", self.src))
        self.assertEqual(unescaped % 2, 0,
                         "unbalanced template literals in app.js")

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_js_syntax_parses(self):
        result = subprocess.run(["node", "--check", str(APP_JS)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class DividendTests(unittest.TestCase):
    """Dividend forecast: Yahoo symbol mapping, event parsing, projection.

    Pure functions only — the network fetch (fetch_dividend_events) is
    exercised through the same cache helpers as the S&P 500 series.
    """

    def test_yahoo_symbol_mapping(self):
        m = load_module()
        self.assertEqual(m.yahoo_symbol("ES3", "SGD"), "ES3.SI")
        self.assertEqual(m.yahoo_symbol("1155.KL", "MYR"), "1155.KL")
        self.assertEqual(m.yahoo_symbol("6947", "MYR"), "6947.KL")
        self.assertEqual(m.yahoo_symbol("AAA", "USD"), "AAA")
        self.assertIsNone(m.yahoo_symbol("BBB", "EUR"))
        self.assertIsNone(m.yahoo_symbol("", "SGD"))

    def test_parse_dividend_events_uses_exchange_offset(self):
        m = load_module()
        # 2026-11-13 00:00 at +08:00 is 2026-11-12 in UTC; the chart
        # meta carries gmtoffset so the ex-date stays the 13th.
        ts = int(dt.datetime(2026, 11, 13, tzinfo=dt.timezone(
            dt.timedelta(hours=8))).timestamp())
        data = {"chart": {"result": [{
            "meta": {"gmtoffset": 28800},
            "events": {"dividends": {"0": {"amount": 0.81, "date": ts}}}}]}}
        self.assertEqual(m._parse_yahoo_dividends(data),
                         [{"date": "2026-11-13", "amount": 0.81}])
        self.assertEqual(m._parse_yahoo_dividends({}), [])

    def test_parse_yahoo_pay_dates_batch(self):
        m = load_module()
        ex_ts = int(dt.datetime(2027, 1, 20, tzinfo=dt.timezone.utc).timestamp())
        pay_ts = int(dt.datetime(2027, 2, 10, tzinfo=dt.timezone.utc).timestamp())
        data = {"quoteResponse": {"result": [
            {"symbol": "AAA", "exDividendDate": ex_ts, "dividendDate": pay_ts},
            {"symbol": "BBB", "exDividendDate": ex_ts},
            {"symbol": "CCC",
             "exDividendDate": {"raw": ex_ts, "fmt": "2027-01-20"},
             "dividendDate": {"raw": pay_ts, "fmt": "2027-02-10"}},
        ]}}
        pairs = m._parse_yahoo_pay_dates(data)
        self.assertEqual(pairs["AAA"],
                         {"ex_date": "2027-01-20", "pay_date": "2027-02-10"})
        self.assertEqual(pairs["CCC"],
                         {"ex_date": "2027-01-20", "pay_date": "2027-02-10"})
        self.assertNotIn("BBB", pairs)
        self.assertEqual(m._parse_yahoo_pay_dates({}), {})

    def test_announced_pay_date_reaches_projection_payment(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-10-15", "amount": 0.10},
            {"date": "2027-01-20", "amount": 0.12,
             "pay_date": "2027-02-10"}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        held = out["holdings"][0]
        by_date = {p["date"]: p for p in held["payments"]}
        self.assertEqual(by_date["2027-01-20"].get("pay_date"),
                         "2027-02-10")
        # Forecast repeats have no announced pay date: nothing invented.
        self.assertIsNone(by_date["2027-10-15"].get("pay_date"))

    def _details(self, shares=100, ticker="AAA", currency="SGD"):
        return {"pp-portfolio:X": {"holdings": [{
            "ticker": ticker, "name": "A Co", "currency": currency,
            "shares": shares, "value": 5000.0, "price": 50.0,
            "price_date": "2026-11-30"}]}}

    def test_forecast_repeats_trailing_pattern(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-01-15", "amount": 0.10},
            {"date": "2026-04-15", "amount": 0.10},
            {"date": "2026-07-15", "amount": 0.10},
            {"date": "2026-10-15", "amount": 0.10}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        self.assertTrue(out["available"])
        self.assertAlmostEqual(out["expected_12m_sgd"], 40.0)
        held = out["holdings"][0]
        self.assertEqual(held["next_date"], "2027-01-15")
        self.assertFalse(held["payments"][0]["announced"])
        self.assertAlmostEqual(held["next_amount_sgd"], 10.0)
        self.assertEqual([p["month"] for p in out["monthly"]],
                         ["2027-01", "2027-04", "2027-07", "2027-12"][:3]
                         + ["2027-10"])
        jan = [x for x in out["monthly"] if x["month"] == "2027-01"][0]
        self.assertAlmostEqual(jan["amount_sgd"], 10.0)

    def test_announced_future_event_wins_over_pattern(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-10-15", "amount": 0.10},
            {"date": "2027-01-20", "amount": 0.12}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        held = out["holdings"][0]
        # The shifted 2027-10-15 repeat still counts; the announced
        # 2027-01-20 replaces the shifted 2026-10-15 -> 2027-01-15 one.
        dates = [p["date"] for p in held["payments"]]
        self.assertEqual(dates, ["2027-01-20", "2027-10-15"])
        self.assertTrue(held["payments"][0]["announced"])
        self.assertAlmostEqual(out["expected_12m_sgd"], 12.0 + 10.0)

    def test_foreign_currency_converts_and_string_shares_parse(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"MYR": 0.32}}
        events = {"1155.KL": [{"date": "2026-09-23", "amount": 0.30}]}
        out = m.dividend_projection(
            model, self._details(shares="1,000", ticker="1155.KL",
                                 currency="MYR"),
            events, dt.date(2026, 12, 1))
        held = out["holdings"][0]
        self.assertEqual(held["shares"], 1000.0)
        self.assertAlmostEqual(held["next_amount_native"], 300.0)
        self.assertAlmostEqual(held["next_amount_sgd"], 96.0)

    def test_forecast_carries_latest_rate_after_a_raise(self):
        # A payer that raised its dividend mid-year repeats at the new
        # rate in every cycle, not at last year's pre-raise amounts.
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-01-15", "amount": 0.10},
            {"date": "2026-04-15", "amount": 0.12},
            {"date": "2026-07-15", "amount": 0.12},
            {"date": "2026-10-15", "amount": 0.12}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        self.assertAlmostEqual(out["expected_12m_sgd"], 4 * 12.0)

    def test_seasonal_payer_keeps_same_cycle_amounts(self):
        # Alternating amounts (Feb/Aug pattern) repeat same-cycle.
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-02-15", "amount": 0.08},
            {"date": "2026-08-15", "amount": 0.09}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        held = out["holdings"][0]
        by_date = {p["date"]: p["gross_native"] for p in held["payments"]}
        self.assertAlmostEqual(by_date["2027-02-15"], 8.0)
        self.assertAlmostEqual(by_date["2027-08-15"], 9.0)

    def test_small_final_distribution_keeps_cycle_amounts(self):
        # Quarterly payer whose latest payout is a small final
        # distribution: earlier cycles keep their own (larger) amounts.
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-03-15", "amount": 0.20},
            {"date": "2026-09-15", "amount": 0.19},
            {"date": "2026-12-01", "amount": 0.05}]}
        # 2026-12-01 is today: trailing needs d < today, use Dec 2026-11-30
        events["AAA.SI"][2] = {"date": "2026-11-30", "amount": 0.05}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        held = out["holdings"][0]
        by_date = {p["date"]: p["gross_native"] for p in held["payments"]}
        self.assertAlmostEqual(by_date["2027-03-15"], 20.0)
        self.assertAlmostEqual(by_date["2027-09-15"], 19.0)
        self.assertAlmostEqual(by_date["2027-11-30"], 5.0)

    def test_special_latest_payout_does_not_repeat(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-01-15", "amount": 1.0},
            {"date": "2026-04-15", "amount": 1.0},
            {"date": "2026-07-15", "amount": 1.0},
            {"date": "2026-10-15", "amount": 5.0}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        held = out["holdings"][0]
        self.assertEqual([p["date"] for p in held["payments"]],
                         ["2027-01-15", "2027-04-15", "2027-07-15"])
        self.assertAlmostEqual(out["expected_12m_sgd"], 300.0)

    def test_announced_event_replaces_nearest_shifted_repeat(self):
        # Announced 48 days before the shifted repeat of the same cycle:
        # one payment for that cycle, not two.
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA.SI": [
            {"date": "2026-02-19", "amount": 1.0},
            {"date": "2026-05-21", "amount": 1.0},
            {"date": "2026-08-20", "amount": 1.0},
            {"date": "2026-11-19", "amount": 1.0},
            {"date": "2027-01-02", "amount": 1.1}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        held = out["holdings"][0]
        self.assertEqual([p["date"] for p in held["payments"]],
                         ["2027-01-02", "2027-05-21", "2027-08-20",
                          "2027-11-19"])
        self.assertTrue(held["payments"][0]["announced"])

    def test_missing_fx_rate_yields_none_not_zero(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        events = {"AAA": [{"date": "2026-10-15", "amount": 0.10}]}
        out = m.dividend_projection(
            model, self._details(shares=1000, currency="USD"), events,
            dt.date(2026, 12, 1))
        self.assertIsNone(out["holdings"][0]["expected_12m_sgd"])
        self.assertAlmostEqual(out["holdings"][0]["expected_12m_native"],
                               70.0)
        # The aggregate must not present a silent zero as the total.
        self.assertIsNone(out["expected_12m_sgd"])
        self.assertTrue(out["fx_incomplete"])
        self.assertEqual(out["monthly"], [{"month": "2027-10",
                                            "amount_sgd": 0.0,
                                            "partial": True}])

    def test_excluded_portfolio_shares_do_not_count(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1},
                 "rows": [{"key": "pp-portfolio:X", "counted": False}]}
        events = {"AAA.SI": [{"date": "2026-10-15", "amount": 0.10}]}
        out = m.dividend_projection(model, self._details(), events,
                                    dt.date(2026, 12, 1))
        self.assertFalse(out["available"])

    def test_us_dividends_net_of_30pct_withholding(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"USD": 1.3}}
        events = {"AAA": [
            {"date": "2026-01-15", "amount": 0.10},
            {"date": "2026-04-15", "amount": 0.10},
            {"date": "2026-07-15", "amount": 0.10},
            {"date": "2026-10-15", "amount": 0.10}]}
        out = m.dividend_projection(
            model, self._details(shares=1000, currency="USD"), events,
            dt.date(2026, 12, 1))
        held = out["holdings"][0]
        first = held["payments"][0]
        # Gross 1000 x 0.10 = 100 USD; 30% US withholding leaves 70.
        self.assertAlmostEqual(first["gross_native"], 100.0)
        self.assertAlmostEqual(first["tax_native"], 30.0)
        self.assertAlmostEqual(first["amount_native"], 70.0)
        self.assertEqual(first["withholding_pct"], 30)
        self.assertAlmostEqual(first["amount_sgd"], 91.0)
        self.assertAlmostEqual(out["expected_12m_sgd"], 4 * 91.0)

    def test_suffixed_usd_ticker_not_withheld_and_portfolios_attached(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"USD": 1.3}}
        events = {"AAA.L": [{"date": "2026-10-15", "amount": 0.10}]}
        out = m.dividend_projection(
            model, self._details(shares=1000, ticker="AAA.L",
                                 currency="USD"),
            events, dt.date(2026, 12, 1))
        held = out["holdings"][0]
        self.assertEqual(held["payments"][0]["withholding_pct"], 0)
        self.assertAlmostEqual(held["payments"][0]["amount_native"], 100.0)
        self.assertEqual(held["portfolios"], ["X"])

    def test_us_share_class_ticker_is_withheld(self):
        # BRK.B: the one-letter suffix is a US share class, not a
        # foreign listing suffix, so 30% withholding still applies.
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"USD": 1.3}}
        events = {"BRK.B": [{"date": "2026-10-15", "amount": 0.10}]}
        out = m.dividend_projection(
            model, self._details(shares=1000, ticker="BRK.B",
                                 currency="USD"),
            events, dt.date(2026, 12, 1))
        held = out["holdings"][0]
        self.assertEqual(held["payments"][0]["withholding_pct"], 30)
        self.assertAlmostEqual(held["payments"][0]["amount_native"], 70.0)

    def test_unavailable_when_no_events(self):
        m = load_module()
        model = {"as_of": "2026-12-01", "fx": {"SGD": 1}}
        out = m.dividend_projection(model, self._details(), {},
                                    dt.date(2026, 12, 1))
        self.assertFalse(out["available"])
        self.assertEqual(out["holdings"], [])


WIKI_CARDS_EVENTS = """
## Annual-fee and statement-cycle table

| Card | Statement | Facts |
| --- | --- | --- |
| Alpha Card | 28th monthly | Charge Date 2025-07-28; annual fee S$196.20. |
"""


class DetectEventsTests(unittest.TestCase):
    """networth -> Hermes confirmed events (fee charged, dividend paid)."""

    def setUp(self):
        self.m = load_module()
        self.today = dt.date(2026, 8, 10)

    def _actual(self, txns):
        accounts = [{"id": "card1", "name": "Alpha Card"}]
        return [("Main", "SGD", accounts, txns, {"p1": "Alpha"})]

    def _model(self):
        return {"as_of": "2026-08-10", "fx": {"SGD": 1.0},
                "rows": [{"key": "actual:Main:Alpha Card", "name": "Alpha Card",
                          "group": "Credit cards", "currency": "SGD"}]}

    def _detect(self, txns, pp=None, details=None, events=None):
        return self.m.detect_events(
            self._model(), details or {}, self._actual(txns),
            pp if pp is not None else {"recent_dividends": []},
            WIKI_CARDS_EVENTS, events or {}, self.today)

    def test_fee_charged_detected(self):
        # Occurrence 2026-07-28 (statement day in charge month); txn 07-29.
        txns = [{"account": "card1", "date": "2026-07-29",
                 "amount": -19620, "payee": "p1", "notes": ""}]
        events = self._detect(txns)
        self.assertEqual(len(events), 1, events)
        ev = events[0]
        self.assertEqual(ev["kind"], "fee_charged")
        self.assertEqual(ev["key"],
                         "networth:fee-charged:alpha-card:2026-07-28")
        self.assertEqual(ev["date"], "2026-07-29")
        self.assertAlmostEqual(ev["amount"], 196.20)

    def test_fee_not_detected_without_matching_txn(self):
        txns = [{"account": "card1", "date": "2026-07-29",
                 "amount": -5000, "payee": "p1", "notes": "groceries"}]
        self.assertEqual(self._detect(txns), [])

    def test_fee_suppressed_when_refunded(self):
        txns = [{"account": "card1", "date": "2026-07-29",
                 "amount": -19620, "payee": "p1", "notes": "annual fee"},
                {"account": "card1", "date": "2026-08-05",
                 "amount": 19620, "payee": "p1",
                 "notes": "annual fee waiver reversal"}]
        self.assertEqual(self._detect(txns), [])

    def test_dividend_untracked_detected(self):
        details = {"pp-portfolio:X": {"holdings": [
            {"ticker": "ES3", "currency": "SGD", "shares": 1000}]}}
        events = {"ES3.SI": [{"date": "2026-07-20", "amount": 0.10,
                              "pay_date": "2026-08-01"}]}
        out = self._detect([], details=details, events=events)
        self.assertEqual(len(out), 1, out)
        self.assertEqual(out[0]["kind"], "dividend_received")
        self.assertEqual(out[0]["ticker"], "ES3")
        self.assertEqual(out[0]["date"], "2026-08-01")
        self.assertAlmostEqual(out[0]["amount"], 100.0)

    def test_dividend_tracked_in_pp_suppressed(self):
        details = {"pp-portfolio:X": {"holdings": [
            {"ticker": "ES3", "currency": "SGD", "shares": 1000}]}}
        events = {"ES3.SI": [{"date": "2026-07-20", "amount": 0.10,
                              "pay_date": "2026-08-01"}]}
        pp = {"recent_dividends": [
            {"ticker": "ES3", "currency": "SGD", "amount": 100.0,
             "date": "2026-08-01"}]}
        self.assertEqual(self._detect([], pp=pp, details=details,
                                      events=events), [])

    def test_dividend_silent_without_pp_recent_list(self):
        details = {"pp-portfolio:X": {"holdings": [
            {"ticker": "ES3", "currency": "SGD", "shares": 1000}]}}
        events = {"ES3.SI": [{"date": "2026-07-20", "amount": 0.10,
                              "pay_date": "2026-08-01"}]}
        self.assertEqual(self._detect([], pp={}, details=details,
                                      events=events), [])

    def test_write_events_roundtrip(self):
        path = os.path.join(tempfile.mkdtemp(), "events.json")
        self.m.write_events(path, [{"key": "k1", "kind": "fee_charged"}],
                            "2026-08-10T09:00:00")
        with open(path) as f:
            data = json.load(f)
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["events"][0]["key"], "k1")


def _cb_holding(ticker, ccy, shares, price, avg, eff, net, portfolio="IBKR",
                first="2022-01-03", run="2022-01-03"):
    return {"ticker": ticker, "name": ticker + " Co", "currency": ccy,
            "shares_display": shares, "latest_price": price,
            "market_value": shares * price, "price_date": "2026-03-14",
            "by_portfolio": [{"portfolio_name": portfolio, "shares": shares,
                              "market_value": shares * price}],
            "cost_basis": {"avg_cost": avg, "effective_cost": eff,
                           "net_cash": net, "dividends": 0.0,
                           "premiums": 0.0, "first_buy": first,
                           "run_start": run}}


class CostBasisTests(unittest.TestCase):
    PP = {
        "holdings": [
            # 10 x 120, avg 110, 950 still in: +200 total, +100 unrealized.
            _cb_holding("AAA", "USD", 10, 120.0, 110.0, 95.0, 950.0),
            # 100 x 2, every cent back and 50 more: all cash out.
            _cb_holding("BBB", "SGD", 100, 2.0, 1.5, -0.5, -50.0,
                        first="2019-05-01", run="2023-02-01"),
            # Losing USD holding: 10 x 50 against 80 avg/eff.
            _cb_holding("CCC", "USD", 10, 50.0, 80.0, 80.0, 800.0),
            # A held fund without cost data (older pp-cli): left out.
            {"ticker": "OLD", "name": "Old", "currency": "SGD",
             "shares_display": 1, "latest_price": 1.0, "market_value": 1.0},
        ],
        "closed_positions": [
            {"name": "Gone", "ticker": "GONE", "currency": "GBP",
             "realized": 30.0},
            {"name": "Done", "ticker": "DONE", "currency": "USD",
             "realized": -20.0}],
        "cost_basis_warnings": ["X: sold more than held on 2020-01-01"],
    }

    def setUp(self):
        self.m = load_module()

    def test_groups_holdings_and_totals(self):
        cb = self.m.cost_basis_projection(
            self.PP, {"USD": 1.3, "GBP": 1.7}, TODAY)
        self.assertTrue(cb["available"])
        self.assertEqual([g["currency"] for g in cb["groups"]],
                         ["SGD", "USD", "GBP"])
        usd = cb["groups"][1]
        self.assertEqual([h["ticker"] for h in usd["holdings"]],
                         ["AAA", "CCC"])
        aaa = usd["holdings"][0]
        self.assertAlmostEqual(aaa["unrealized"], 100.0)
        self.assertAlmostEqual(aaa["total"], 250.0)
        self.assertAlmostEqual(aaa["realized"], 150.0)
        self.assertAlmostEqual(aaa["pct_vs_eff"], 120.0 / 95.0 - 1)
        self.assertEqual(aaa["where"], [{"portfolio": "IBKR", "shares": 10}])
        # USD: totals 250 + (500-800) = -50, closed DONE -20 -> -70.
        self.assertAlmostEqual(usd["total"], -70.0)
        self.assertAlmostEqual(usd["closed_realized"], -20.0)
        sgd = cb["groups"][0]["holdings"][0]
        self.assertTrue(sgd["all_cash_out"])
        self.assertIsNone(sgd["pct_vs_eff"])
        self.assertEqual(sgd["run_start"], "2023-02-01")
        gbp = cb["groups"][2]
        self.assertEqual(gbp["holdings"], [])
        self.assertAlmostEqual(gbp["total"], 30.0)
        # SGD totals: SGD 250, USD -70 x 1.3, GBP 30 x 1.7.
        self.assertAlmostEqual(cb["sgd"]["total"], 250 - 91 + 51)
        self.assertEqual(cb["sgd"]["missing"], [])
        self.assertEqual(cb["warnings"], self.PP["cost_basis_warnings"])

    def test_missing_rate_is_reported_not_summed(self):
        cb = self.m.cost_basis_projection(self.PP, {"USD": 1.3}, TODAY)
        self.assertEqual(cb["sgd"]["missing"], ["GBP"])
        self.assertAlmostEqual(cb["sgd"]["total"], 250 - 91)

    def test_unavailable_without_cost_data(self):
        cb = self.m.cost_basis_projection(None, {}, TODAY)
        self.assertFalse(cb["available"])
        cb = self.m.cost_basis_projection({"holdings": []}, {}, TODAY)
        self.assertFalse(cb["available"])

    def test_route_serves_projection_from_cached_status(self):
        self.m._cache["body"] = json.dumps({"as_of": TODAY.isoformat()})
        self.m._cache["raw"] = ([], self.PP, [])
        self.m._cache["spending"] = {"rates": {"USD": 1.3, "GBP": 1.7}}
        self.m.current_model = lambda refresh=False: self.m._cache["body"]
        server = HTTPServer(("127.0.0.1", 0), self.m.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = "http://127.0.0.1:%d/api/cost-basis" % server.server_port
        with urllib.request.urlopen(url, timeout=5) as r:
            data = json.loads(r.read())
        self.assertTrue(data["available"])
        self.assertEqual(len(data["groups"]), 3)
