#!/usr/bin/env python3
"""Realistic synthetic upstreams (Actual + PP) for the net worth app.

Test and design support only — not shipped. Everything here is made up:
two budgets ("Demo SGD", "Demo MYR"), 13 months of transactions with split
lines, card payments as transfers, a monthly transfer to the MYR budget,
category budgets, Portfolio Performance holdings and CPF accounts.

Usage:
  python3 stub_networth_demo.py --write-fixtures /tmp/nwdemo  # config, wiki
  python3 stub_networth_demo.py --port 18302
  NETWORTH_ACTUAL_URL=http://127.0.0.1:18302 \\
  NETWORTH_PP_STATUS_URL=http://127.0.0.1:18302/tools/pp-status \\
  NETWORTH_CONFIG=/tmp/nwdemo/config.json \\
  NETWORTH_WIKI_BILLS=/tmp/nwdemo/recurring-payments.md \\
  NETWORTH_WIKI_CARDS=/tmp/nwdemo/banks-cards.md \\
  NETWORTH_HISTORY=/tmp/nwdemo/history.json \\
  NETWORTH_SPX_CACHE=/tmp/nwdemo/spx.json \\
  python3 modules/hermes/scripts/networth-server.py --port 8301
"""

import argparse
import datetime as dt
import json
import os
import random
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TODAY = dt.date.today()
SGD, MYR = "Demo SGD", "Demo MYR"

GROUPS = {
    SGD: [
        ("Essential", False, ["Food", "Household", "Utilities", "Rent",
                              "Transport"]),
        ("Lifestyle", False, ["Shopping", "Travel", "Subscriptions"]),
        ("Family", False, ["Family Support"]),
        ("Insurance", False, ["Life cover"]),
        ("Financial Goals", False, ["General Investment"]),
        ("Income", True, ["Salary"]),
    ],
    MYR: [
        ("Malaysia", False, ["Family Support", "Food", "Utilities",
                             "Insurance"]),
        ("Income", True, ["Other income"]),
    ],
}
BUDGETED = {  # monthly budget per category, in the budget's currency
    SGD: {"Food": 650, "Household": 150, "Utilities": 120, "Rent": 1500,
          "Transport": 120, "Shopping": 300, "Travel": 200,
          "Subscriptions": 40, "Family Support": 600, "Life cover": 180,
          "General Investment": 1500},
    MYR: {"Family Support": 1800, "Food": 150, "Utilities": 200,
          "Insurance": 350},
}
ACCOUNTS = {
    SGD: [("sg-bank", "Everyday Bank", False), ("sg-save", "High-Yield Savings", False),
          ("sg-card", "Rewards Card", False), ("sg-card2", "Travel Card", False),
          ("sg-mirror", "Brokerage mirror", True), ("sg-loan", "Car Loan", True),
          ("sg-srs", "SRS", True)],
    MYR: [("my-bank", "MY Bank", False), ("my-card", "MY Card", False),
          ("my-epf", "EPF", True)],
}


def _cat_id(budget, name):
    return "%s/%s" % (budget, name)


def _months(n):
    y, m = TODAY.year, TODAY.month
    out = []
    for _ in range(n):
        out.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))


def build():
    rnd = random.Random(7)
    tx = {SGD: [], MYR: []}
    payees = {SGD: {}, MYR: {}}

    def payee(budget, name):
        pid = "p:" + name
        payees[budget][pid] = name
        return pid

    seq = [0]

    def add(budget, account, date, amount, pname, cat=None, subs=None,
            transfer=False, reconciled=None):
        if date > TODAY:
            return None
        seq[0] += 1
        t = {"id": "t%d" % seq[0], "account": account,
             "date": date.isoformat(), "amount": int(round(amount * 100)),
             "payee": payee(budget, pname),
             "category": _cat_id(budget, cat) if cat else None,
             "notes": None, "transfer_id": "x%d" % seq[0] if transfer else None,
             "reconciled": (date < TODAY - dt.timedelta(days=12)
                            if reconciled is None else reconciled),
             "cleared": True, "tombstone": False, "is_child": False,
             "is_parent": bool(subs), "subtransactions": []}
        for i, (amt, c, pn) in enumerate(subs or []):
            t["subtransactions"].append({
                "id": "%s-%d" % (t["id"], i), "account": account,
                "date": t["date"], "amount": int(round(amt * 100)),
                "payee": payee(budget, pn), "category": _cat_id(budget, c),
                "transfer_id": None, "is_child": True, "tombstone": False})
        tx[budget].append(t)
        return t

    # Opening balances, a year back.
    start = dt.date(*_months(13)[0], 1)
    add(SGD, "sg-bank", start, 18000, "Starting Balance", reconciled=True)
    add(SGD, "sg-save", start, 42000, "Starting Balance", reconciled=True)
    add(SGD, "sg-mirror", start, 61000, "Starting Balance", reconciled=True)
    add(SGD, "sg-loan", start, -24000, "Starting Balance", reconciled=True)
    add(SGD, "sg-srs", start, 31000, "Starting Balance", reconciled=True)
    add(MYR, "my-bank", start, 4200, "Starting Balance", reconciled=True)
    add(MYR, "my-epf", start, 61000, "Starting Balance", reconciled=True)
    for t in tx[SGD] + tx[MYR]:
        t["starting_balance_flag"] = True

    shops = {"Food": ["Hawker Centre", "Kopitiam", "Ramen House", "Grocer"],
             "Transport": ["MRT", "Bus", "Ride-hail"],
             "Shopping": ["Department Store", "Online Mall"],
             "Household": ["Hardware Shop", "Pharmacy"],
             "Travel": ["Airline", "Hotel"]}
    for y, m in _months(13):
        first = dt.date(y, m, 1)
        add(SGD, "sg-bank", dt.date(y, m, 26), 7800, "Employer", "Salary")
        add(SGD, "sg-bank", dt.date(y, m, 20), -1500, "Landlord", "Rent")
        add(SGD, "sg-bank", dt.date(y, m, 8), -rnd.uniform(70, 130),
            "Power Company", "Utilities")
        add(SGD, "sg-card", dt.date(y, m, 3), -15.98, "Music Service",
            "Subscriptions")
        add(SGD, "sg-card", dt.date(y, m, 4), -180, "Insurer", "Life cover")
        add(SGD, "sg-bank", dt.date(y, m, 3), -1500, "Robo-advisor",
            "General Investment")
        for _ in range(rnd.randint(28, 38)):
            cat = rnd.choice(["Food"] * 6 + ["Transport"] * 3 +
                             ["Shopping", "Household"])
            day = dt.date(y, m, rnd.randint(1, 28))
            card = rnd.choice(["sg-card", "sg-card", "sg-card2"])
            add(SGD, card, day, -round(rnd.uniform(4, 60) if cat != "Shopping"
                                       else rnd.uniform(30, 220), 2),
                rnd.choice(shops[cat]), cat)
        if m in (3, 9, 12):
            add(SGD, "sg-card2", dt.date(y, m, 14), -rnd.uniform(400, 900),
                "Airline", "Travel")
        # Card bills paid from the bank: transfers, never spending.
        for card in ("sg-card", "sg-card2"):
            add(SGD, "sg-bank", dt.date(y, m, 2), -600, card, transfer=True)
            add(SGD, card, dt.date(y, m, 2), 600, "Everyday Bank",
                transfer=True)
        # Savings sweep and loan instalment (transfers).
        add(SGD, "sg-bank", dt.date(y, m, 27), -1000, "High-Yield Savings",
            transfer=True)
        add(SGD, "sg-save", dt.date(y, m, 27), 1000, "Everyday Bank",
            transfer=True)
        add(SGD, "sg-bank", dt.date(y, m, 15), -800, "Car Loan", transfer=True)
        add(SGD, "sg-loan", dt.date(y, m, 15), 800, "Everyday Bank",
            transfer=True)
        # Monthly money for the MYR budget: a split to "<bank> (Demo MYR)".
        last = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
        add(SGD, "sg-bank", last, -700, "MY Bank (Demo MYR)", subs=[
            (-560, "Family Support", "MY Bank (Demo MYR)"),
            (-60, "Food", "MY Bank (Demo MYR)"),
            (-80, "Utilities", "MY Bank (Demo MYR)")])
        add(MYR, "my-bank", last, 2250, "Everyday Bank (Demo SGD)",
            "Other income")
        # Real ringgit spending.
        add(MYR, "my-bank", dt.date(y, m, 2), -1800, "Parents", "Family Support")
        add(MYR, "my-card", dt.date(y, m, 5), -94.35, "Fibre ISP", "Utilities")
        add(MYR, "my-card", dt.date(y, m, 12), -rnd.uniform(60, 160),
            "Water Company", "Utilities")
        add(MYR, "my-card", dt.date(y, m, 18), -rnd.uniform(80, 200),
            "Mamak", "Food")
        add(MYR, "my-card", dt.date(y, m, 20), -340, "Insurer", "Insurance")
        add(MYR, "my-bank", dt.date(y, m, 22), -560, "MY Card", transfer=True)
        add(MYR, "my-card", dt.date(y, m, 22), 560, "MY Bank", transfer=True)
        add(MYR, "my-epf", dt.date(y, m, 15), 1100, "Contribution")
    # Two recent uncategorised lines and an unreconciled card month.
    add(SGD, "sg-card", TODAY - dt.timedelta(days=2), -42.5, "Unknown merchant")
    add(SGD, "sg-card", TODAY - dt.timedelta(days=1), -18.2, "Bakery")
    for t in tx[SGD]:
        if t["account"] == "sg-card2":
            t["reconciled"] = t["date"] < (TODAY - dt.timedelta(days=70)).isoformat()
    return tx, payees


TX, PAYEES = build()


def budget_month(budget, month):
    groups = []
    for gname, is_income, cats in GROUPS[budget]:
        groups.append({
            "id": "g:" + gname, "name": gname, "is_income": is_income,
            "hidden": False,
            "categories": [{"id": _cat_id(budget, c), "name": c,
                            "is_income": is_income, "hidden": False,
                            "budgeted": int(BUDGETED[budget].get(c, 0) * 100)}
                           for c in cats]})
    return {"month": month, "categoryGroups": groups}


def accounts(budget):
    return [{"id": aid, "name": name, "offbudget": off, "closed": False}
            for aid, name, off in ACCOUNTS[budget]]


def pp_status():
    def p(days):
        return (TODAY - dt.timedelta(days=days)).isoformat()
    holdings = [
        {"ticker": "VWRA", "name": "Global All-World ETF", "currency": "USD",
         "latest_price": 142.3, "shares_display": 310, "market_value": 44113,
         "price_date": p(1), "by_portfolio": [
             {"portfolio_name": "Broker One", "shares": 310, "market_value": 44113}]},
        {"ticker": "ES3", "name": "STI ETF", "currency": "SGD",
         "latest_price": 3.92, "shares_display": 6000, "market_value": 23520,
         "price_date": p(2), "by_portfolio": [
             {"portfolio_name": "Broker One", "shares": 4000, "market_value": 15680},
             {"portfolio_name": "SRS Portfolio", "shares": 2000, "market_value": 7840}]},
        {"ticker": "WORLD", "name": "World Index Fund", "currency": "SGD",
         "latest_price": 228.5, "shares_display": 140, "market_value": 31990,
         "price_date": p(4), "by_portfolio": [
             {"portfolio_name": "SRS Portfolio", "shares": 100, "market_value": 22850},
             {"portfolio_name": "CPF Investment", "shares": 40, "market_value": 9140}]},
        {"ticker": "1155.KL", "name": "Malaysian Bank", "currency": "MYR",
         "latest_price": 10.36, "shares_display": 3000, "market_value": 31080,
         "price_date": p(110), "by_portfolio": [
             {"portfolio_name": "Bursa Broker", "shares": 3000, "market_value": 31080}]},
    ]
    # Cost basis per holding (pp-cli `cost_basis`), all made up.
    cost = {"VWRA": (118.4, 104.2, "2021-03-08", "2021-03-08", 412.5, 0),
            "ES3": (3.31, -0.05, "2016-07-01", "2020-04-02", 5120.0, 0),
            "WORLD": (241.0, 236.9, "2023-09-14", "2023-09-14", 0, 0),
            "1155.KL": (8.95, 6.1, "2018-01-15", "2018-01-15", 7420.0, 960.0)}
    for h in holdings:
        avg, eff, first, run, div, prem = cost[h["ticker"]]
        h["cost_basis"] = {"avg_cost": avg, "effective_cost": eff,
                           "net_cash": round(eff * h["shares_display"], 2),
                           "dividends": div, "premiums": prem,
                           "first_buy": first, "run_start": run}
    accts = [("CPF OA", "SGD", 48210.55), ("CPF SA", "SGD", 39120.10),
             ("CPF MA", "SGD", 41870.00), ("Broker One cash", "USD", 820.4),
             ("Mirror savings", "SGD", 42000)]
    history = []
    ends, end = [], TODAY
    for _ in range(24):
        ends.insert(0, end)
        end = end.replace(day=1) - dt.timedelta(days=1)
    for i, date in enumerate(ends):
        f = 0.72 + 0.28 * i / 23 + 0.03 * ((i * 7) % 5 - 2) / 2
        history.append({"date": date.isoformat(), "portfolios": {
            "Broker One": {"USD": round(44113 * f, 2), "SGD": round(15680 * f, 2)},
            "SRS Portfolio": {"SGD": round(30690 * f, 2)},
            "CPF Investment": {"SGD": round(9140 * f, 2)},
            "Bursa Broker": {"MYR": round(31080 * (0.9 + 0.1 * f), 2)}},
            "accounts": {"CPF OA": {"SGD": round(48210.55 - 900 * (23 - i), 2)},
                         "CPF SA": {"SGD": round(39120.10 - 700 * (23 - i), 2)},
                         "CPF MA": {"SGD": round(41870.0 - 650 * (23 - i), 2)},
                         "Mirror savings": {"SGD": 42000}}})
    return {
        "history": history,
        "summary": {"fx_rates_used": {"USD": 1.3, "MYR": 0.31, "SGD": 1}},
        "holdings": holdings,
        "closed_positions": [
            {"name": "UK retailer", "ticker": "UKR", "currency": "GBP",
             "realized": -310.0},
            {"name": "Chipmaker", "ticker": "CHIP", "currency": "USD",
             "realized": 1840.0}],
        "cost_basis_warnings": [],
        "portfolios": [{"name": "Broker One", "last_transaction_date": p(9)},
                       {"name": "SRS Portfolio", "last_transaction_date": p(40)},
                       {"name": "CPF Investment", "last_transaction_date": p(75)},
                       {"name": "Bursa Broker", "last_transaction_date": p(200)}],
        "accounts": [{"name": n, "currency": c, "balance": b,
                      "last_transaction_date": p(20)} for n, c, b in accts],
        "dividends_ytd_year": TODAY.year,
        "dividends_ytd": {"SGD": 1717.20, "USD": 121.55, "MYR": 990.0},
    }


CONFIG = {
    "budgets": [{"id": SGD, "currency": "SGD"}, {"id": MYR, "currency": "MYR"}],
    "exclude": ["actual:%s:Brokerage mirror" % SGD, "actual:%s:SRS" % SGD,
                "pp:Mirror savings", "actual:%s:EPF" % MYR],
    "groups": {"pp:CPF OA": "Retirement", "pp:CPF SA": "Retirement",
               "pp:CPF MA": "Retirement",
               "pp-portfolio:SRS Portfolio": "Retirement",
               "pp-portfolio:CPF Investment": "Retirement"},
    "cpf_accounts": {"oa": ["pp:CPF OA"], "sa": ["pp:CPF SA"],
                     "medisave": ["pp:CPF MA"],
                     "ia": ["pp-portfolio:CPF Investment"]},
    "checks": [{"label": "Savings (Actual vs PP)",
                "a": ["actual:%s:High-Yield Savings" % SGD],
                "b": ["pp:Mirror savings"]}],
    "statement_day": {"actual:%s:Rewards Card" % SGD: 25,
                      "actual:%s:Travel Card" % SGD: 10,
                      "actual:%s:MY Card" % MYR: 16},
    "pay_day": 26, "pay_from": "actual:%s:Everyday Bank" % SGD,
    "friday_web_url": "https://example.invalid/friday",
}

WIKI = """# Recurring payments

## Bills

| id | name | amount | currency | cadence | due | payer | handling | group | notes |
|---|---|---|---|---|---|---|---|---|---|
| fibre-isp | Fibre ISP | 94.35 | MYR | monthly | 2026-03-07 | Card | manual-pay | Phone & internet | |
| water-company | Water Company |  | SGD | monthly | 2026-03-01 | Bank | manual-pay | Utilities | variable |
| office-suite | Office suite | 540 | MYR | annual | 2026-11-06 | Card | auto-charge-watch | Subscriptions | Owner's own share RM90 |
| cloud-storage | Cloud storage | 239.90 | MYR | annual | 2026-05-23 | Card | auto-charge-watch | Subscriptions | |
| mobile-plan-parent | Mobile plan for parent | 110 | MYR | annual | 2026-12-01 | Card | manual-pay | Family support | |
| gym | Gym | 90 | SGD | monthly | 2026-03-01 | Card | manual-pay | Subscriptions | |
| income-tax-1 | Income tax instalment | 462.12 | SGD | monthly | 2026-10-19 | GIRO | auto-charge-no-action | Other | |
| income-tax-2 | Income tax instalment | 462.12 | SGD | monthly | 2026-11-17 | GIRO | auto-charge-no-action | Other | |
| income-tax-3 | Income tax instalment | 462.12 | SGD | monthly | 2026-12-17 | GIRO | auto-charge-no-action | Other | |
| critical-illness-plan | Critical illness plan | 4712 | MYR | annual | 2026-09-29 | Card | auto-charge-watch | Insurance | |
| term-life-ii | Term life (II) | 764.73 | SGD | quarterly | 2026-10-31 | Card | auto-charge-watch | Insurance | |
| long-term-care-top-up | Long-term care top-up | 591.22 | SGD | annual | 2026-06-21 | CPF Medisave | auto-charge-record | Insurance | record in CPF |
| accident-cover | Accident cover | 224.11 | SGD | annual | 2026-04-01 | Card | auto-charge-watch | Insurance | |
"""

CARDS = """# Banks and cards

## Annual-fee and statement-cycle card facts

| Card | Statement close | Annual-fee fact |
|---|---|---|
| Demo Rewards Card | 28th monthly | Live Notion Charge Date 2027-03-01; annual fee S$196.20, expected on the anniversary-month statement. |
| Demo Miles Card (MY) | 28th monthly | Live Notion Charge Date 2027-05-01; RM625 incl. SST; RM50,000 trailing-12-month waiver. |
| Demo Amex (MY) | Calendar month-end | RM50; anniversary month June (user-stated); Notion Charge Date empty, exact fee day unknown. |
| Demo Cashback Card | User-stated; no annual-fee reminder | No annual fee (user-stated); excluded from waiver-call list. |
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        budget = q.get("budget_id", [SGD])[0]
        if u.path == "/accounts":
            self._json(accounts(budget))
        elif u.path == "/transactions":
            self._json(TX[budget])
        elif u.path == "/payees":
            self._json([{"id": k, "name": v} for k, v in PAYEES[budget].items()])
        elif u.path == "/categories":
            self._json([{"id": _cat_id(budget, c), "name": c,
                         "is_income": inc}
                        for _, inc, cats in GROUPS[budget] for c in cats])
        elif u.path == "/budget-month":
            self._json(budget_month(budget, q.get("month", [""])[0]))
        elif u.path.startswith("/tools/pp-status"):
            self._json(pp_status())
        else:
            self.send_response(404)
            self.end_headers()

    do_POST = do_GET


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18302)
    ap.add_argument("--write-fixtures")
    a = ap.parse_args()
    if a.write_fixtures:
        os.makedirs(a.write_fixtures, exist_ok=True)
        with open(os.path.join(a.write_fixtures, "config.json"), "w") as f:
            json.dump(CONFIG, f, indent=1)
        with open(os.path.join(a.write_fixtures, "recurring-payments.md"),
                  "w") as f:
            f.write(WIKI)
        with open(os.path.join(a.write_fixtures, "banks-cards.md"),
                  "w") as f:
            f.write(CARDS)
        return
    ThreadingHTTPServer(("0.0.0.0", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
