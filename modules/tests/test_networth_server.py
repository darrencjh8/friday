"""Unit tests for networth-server.py (stdlib only, synthetic data)."""

import datetime as dt
import importlib.util
import json
import os
import tempfile
import threading
import time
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
        self.assertIn('BASE+"/networth"', body)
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
        # No forecast config: 4% return; contribution from history.
        model = {"total": 100000.0,
                 "history": [{"date": "2026-01-15", "total": 90000.0},
                             {"date": "2026-03-15", "total": 100000.0}]}
        f = self.m.forecast_projection(model, {})
        self.assertEqual(f["assumptions"]["expected_return"], 0.04)
        # 10000 over 59 days (Jan 15 -> Mar 15), annualised.
        self.assertAlmostEqual(
            f["assumptions"]["annual_contribution"],
            10000 * 365 / 59, places=2)
        # Too-short history: contribution defaults to 0.
        f2 = self.m.forecast_projection({"total": 100000.0, "history": []},
                                        {})
        self.assertEqual(f2["assumptions"]["annual_contribution"], 0)
        self.assertEqual(f2["assumptions"]["expected_return"], 0.04)
        f3 = self.m.forecast_projection(
            {"total": 100000.0,
             "history": [{"date": "2026-03-15", "total": 100000.0}]}, {})
        self.assertEqual(f3["assumptions"]["annual_contribution"], 0)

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
        # Due before pay day: the card bill only; the annual one is later.
        self.assertAlmostEqual(plan["due_total"], 30.0)
        self.assertTrue(plan["covered"])
        self.assertEqual(plan["pay_from_name"], "Bank")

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

    def test_activity_categories_and_paging(self):
        cat_txns = [
            tx("a1", "2026-03-01", -20000, category="c1"),
            tx("a1", "2026-03-02", -5000, category="c2"),
            tx("a1", "2026-03-03", 100000, category="c1"),
            tx("a1", "2026-02-01", -10000, category="c1"),
            tx("a1", "2026-03-04", -3000),
        ]
        data = [("Main", "SGD", ACCOUNTS, cat_txns, {"p1": "Grocer"},
                 {"c1": "Groceries", "c2": "Dining"})]
        model, details = self.m.build_model(rich_config(), data, PP_STATUS,
                                            TODAY)
        a = self.m.activity_projection(model, details, "2026-03", "", 1)
        self.assertEqual(a["month"], "2026-03")
        self.assertEqual(a["total_count"], 4)
        self.assertAlmostEqual(a["money_in"], 1000.0)
        self.assertAlmostEqual(a["money_out"], 280.0)
        self.assertAlmostEqual(a["ahead"], 720.0)
        cats = {c["name"]: c for c in a["categories"]}
        self.assertAlmostEqual(cats["Groceries"]["total"], 200.0)
        self.assertAlmostEqual(cats["Groceries"]["prev_total"], 100.0)
        self.assertAlmostEqual(cats["Groceries"]["change"], 100.0)
        self.assertAlmostEqual(cats["Dining"]["total"], 50.0)
        self.assertAlmostEqual(cats["Not sorted yet"]["total"], 30.0)
        # Paging: 55 transactions, 50 per page (all within the month,
        # none in the future).
        many = [tx("a1", "2026-03-%02d" % (i % 15 + 1), -100)
                for i in range(55)]
        data = [("Main", "SGD", ACCOUNTS, many, {}, {})]
        model, details = self.m.build_model(rich_config(), data, PP_STATUS,
                                            TODAY)
        p1 = self.m.activity_projection(model, details, "2026-03", "", 1)
        p2 = self.m.activity_projection(model, details, "2026-03", "", 2)
        self.assertEqual(p1["total_count"], 55)
        self.assertEqual(p1["pages"], 2)
        self.assertEqual(len(p1["transactions"]), 50)
        self.assertEqual(len(p2["transactions"]), 5)

    def test_activity_month_defaults_to_this_month(self):
        a = self.m.activity_projection(self.model, self.details,
                                       "2026-01", "", 1)
        self.assertEqual(a["month"], "2026-03")

    def test_benchmark_rebased_to_100(self):
        b = self.m.benchmark_projection("1Y", bench_model(), SPX)
        self.assertTrue(b["available"])
        self.assertEqual(b["currency"], "SGD")
        self.assertEqual(b["return_type"], "price return")
        self.assertEqual(b["source"], "Stooq ^SPX")
        self.assertEqual(b["portfolio"]["values"][0], 100.0)
        self.assertEqual(b["spx"]["values"][0], 100.0)
        self.assertAlmostEqual(b["portfolio_return"], 1000 / 900 - 1,
                               places=4)
        self.assertAlmostEqual(b["spx_return"], 5200 / 5000 - 1, places=4)
        self.assertAlmostEqual(b["gap"],
                               b["portfolio_return"] - b["spx_return"],
                               places=4)

    def test_benchmark_unavailable_reasons(self):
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
        self.assertEqual(man["name"], "Net Worth")
        self.assertEqual(man["display"], "standalone")
        self.assertTrue(man["start_url"])
        self.assertTrue(any(i["sizes"] == "192x192"
                            for i in man["icons"]))
        self.assertTrue(any(i["sizes"] == "512x512"
                            for i in man["icons"]))

    def test_service_worker_and_icons(self):
        status, ctype, body = self.get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", ctype)
        self.assertIn(b"networth-v1", body)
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

    def test_api_activity(self):
        status, _, body = self.get("/api/activity?month=2026-03")
        a = json.loads(body)
        self.assertEqual(a["month"], "2026-03")
        self.assertEqual(a["total_count"], 3)
        self.assertAlmostEqual(a["money_out"], 230.0)

    def test_api_benchmark(self):
        status, _, body = self.get("/api/benchmark?period=1Y")
        b = json.loads(body)
        self.assertTrue(b["available"])
        self.assertEqual(b["portfolio"]["values"][0], 100.0)
        self.assertEqual(b["return_type"], "price return")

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
        # Contribution from the 3-snapshot history: +60 over 28 days.
        self.assertAlmostEqual(f["assumptions"]["annual_contribution"],
                               60 * 365 / 28, places=2)

    def test_forecast_links_and_label(self):
        page = self.m.PAGE
        # Forecast is in the More menu (and sidebar NAV), not a mobile tab.
        self.assertIn('"/forecast","Forecast"', page)
        # Links from Insights and Retirement detail.
        self.assertEqual(page.count('href="${MOUNT}/forecast"'), 2)
        # The label, and the mount detector must know the route.
        self.assertIn("Projection, not financial advice", page)
        self.assertIn('"/forecast"', page)

    def test_page_has_hash_redirect_and_no_dialogs(self):
        page = self.m.PAGE
        self.assertIn('h.startsWith("#/account/")', page)
        self.assertIn('to="/accounts/"', page)
        self.assertIn('h==="#/todo"', page)
        self.assertIn('to="/refresh"', page)
        # The mount detector must know the drill-down routes, or a direct
        # load of /retirement (etc.) is misread as a mount prefix and the
        # API calls 404.
        for route in ("/retirement", "/portfolio", "/allocation",
                      "/forecast"):
            self.assertIn('"%s"' % route, page)
        self.assertNotIn("alert(", page)
        self.assertNotIn("confirm(", page)
        # The only prompt( is the PWA install-prompt API.
        self.assertEqual(page.count("prompt("), 1)
        self.assertIn("_bip.prompt()", page)

    def test_settings_tables_scroll_inside_card(self):
        # The Cross-checks table (5 columns of currency values) is wider
        # than a phone viewport; without a scroll wrapper it stretches the
        # whole page, clipping the left labels and displacing the fixed
        # bottom tab bar. Both Settings tables must scroll inside the card.
        page = self.m.PAGE
        self.assertIn(".tblwrap{overflow-x:auto}", page)
        self.assertIn('Cross-checks</h2><div class="tblwrap"><table>',
                      page)
        self.assertIn('<div class="tblwrap"><table><tbody>', page)


class SWRTests(unittest.TestCase):
    def setUp(self):
        self.m = load_module()
        self.dir = tempfile.TemporaryDirectory()
        self.m.HISTORY = os.path.join(self.dir.name, "history.json")
        self.m.load_config = lambda: rich_config()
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


if __name__ == "__main__":
    unittest.main()
