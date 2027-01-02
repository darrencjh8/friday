#!/usr/bin/env python3
"""Net worth web app (stdlib only).

Reads Actual Budget (actual-api) and Portfolio Performance (portfolio-tracker
pp-status) live, adds them up in SGD, and shows how fresh each account is and
what to do to refresh it: the last reconciled date of every Actual account
(and whether a statement has closed since), and the price and transaction
dates behind every Portfolio Performance portfolio and account.

Front end: modules/hermes/webui/networth/ (index.html, app.css, app.js),
copied to $NETWORTH_WEB_DIR in the image. Screens: Home, Accounts (and one
account), Spending, Plan, More, To update, Investments, Data & checks,
Settings. Installable PWA (manifest + service worker + icons).

Spending counts real spending only: categorised lines on on-budget
accounts, split lines one by one, in SGD. Transfers between accounts and
money sent to another configured budget (payee "<name> (<budget>)") are
left out, and that money is taken off the sending budget's category budget
so it is budgeted once. Bills: card statements (statement_day), dated rows
of the wiki recurring-payments page ($NETWORTH_WIKI_BILLS) and config bills.
Mirror tolerance comes from the wiki networth-mirrors page
($NETWORTH_WIKI_MIRRORS); the Home trend is month-end net worth: Actual
balances plus Portfolio
Performance values from pp-status history_months, at today's rates.

GET /                      app shell; every other non-file path too
GET /app.css, /app.js      front end
GET /manifest.json         PWA manifest
GET /sw.js                 service worker (network first; offline shell)
GET /icons/icon-192.png    PWA icon
GET /icons/icon-512.png    PWA icon
GET /api/networth          overview model (cached CACHE_SECONDS; ?refresh=1)
GET /api/summary           Home projection (small, from one model)
GET /api/spending          real spending of a month or a year:
                           ?month=YYYY-MM or YYYY &show=&category=&q=&page=
GET /api/benchmark         portfolio vs S&P 500, rebased to 100
GET /api/dividends         expected dividends, next 12 months, per holding
GET /api/cost-basis        cost basis and lifetime P&L per holding (pp-status)
GET /api/forecast          net worth projections at 5/10/20 years
POST /api/forecast         save forecast assumptions (Bearer edit key: the
                           router manager key, checked against
                           $FRIDAY_PASSWORD_SHA256)
POST /api/settings         change an account's group, counting or update
                           mode, a shared-cost category, or the emergency
                           fund months (same token)
GET /api/settings          what the owner chose and wrote down: SETTINGS_READ
                           of the config, the wiki's bills and card fees
GET /api/account?key=K     one account: history, transactions or holdings
GET /health                ok

Personal settings live in $NETWORTH_CONFIG, never in this repo. Keys:
  actual:<budget>:<account>   an Actual account
  pp:<account>                a Portfolio Performance deposit account
  pp-portfolio:<portfolio>    a Portfolio Performance securities portfolio
Config shape (every field optional except budgets):
  {"budgets": [{"id": "My SGD", "currency": "SGD"}],
   "exclude": ["pp:Cash mirror"],              # shown, but not counted
   "groups": {"pp:Pension": "Retirement"},     # override the default group
   "group_labels": {"Cash": "Bank accounts"},  # display name per group
   "retirement": {"cpf": ["actual:My SGD:CPF"], "epf": [], "srs": []},
   "cpf_accounts": {"oa": [keys], "sa": [keys], "medisave": [keys],
                    "ia": [keys]},
   "forecast": {"annual_contribution": 12000, "expected_return": 0.04},
   "checks": [{"label": "Pension", "a": [keys], "b": [keys]}],
   "statement_day": {"actual:My SGD:Card": 25},  # day the statement closes
   "statement_lag_days": 3,                    # days until it is available
   "refresh": {"pp:Pension": "Upload the yearly pension statement."},
   "bills": [{"name": "Insurance", "amount": 1200, "due": "2027-01-15"}],
   "bill_skip": ["reminder"],                  # wiki bill rows to leave out
   "wiki_bills": "/path/to/recurring-payments.md",
   "wiki_mirrors": "/path/to/networth-mirrors.md",
   "pay_from": "actual:My SGD:Bank",           # account bills are paid from
   "pay_day": 25,                              # day of month pay lands
   "friday_app_url": "friday://...?account={key}&reason={reason}",
   "friday_web_url": "https://.../friday",
   "app_links": {"actual:My SGD:Card": "https://bank.example/card"},
   "min_refresh_sgd": 50,                      # smaller accounts never due
   "fresh_days": 30, "stale_days": 90}
Each complete build writes one snapshot a day to $NETWORTH_HISTORY.
The last complete read of both sources is saved to $NETWORTH_LAST_FETCH;
on start the server builds from it (marked stale) and refreshes in the
background. With no cache, concurrent requests share one read.
The S&P 500 daily closes are cached in $NETWORTH_SPX_CACHE (24 h TTL).
Read-only towards both sources; the only writes are to the local
config file, through two authenticated endpoints, POST /api/forecast
(the forecast keys only) and POST /api/settings (account, category,
shared-cost and emergency-fund settings). Both need the edit key.
Nothing is logged except errors.
"""
import argparse
import csv
import datetime as dt
import difflib
import functools
import hashlib
import hmac
import http.cookiejar
import http.server
import io
import json
import math
import os
import re
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None

PORT = int(os.environ.get("NETWORTH_PORT", "8301"))
ACTUAL_URL = os.environ.get("NETWORTH_ACTUAL_URL", "http://actual-api:3000")
PP_STATUS_URL = os.environ.get(
    "NETWORTH_PP_STATUS_URL",
    "http://portfolio-tracker:8081/tools/pp-status")
PP_PULL_URL = os.environ.get(
    "NETWORTH_PP_PULL_URL",
    "http://portfolio-tracker:8081/tools/pp-pull")
CONFIG = os.environ.get("NETWORTH_CONFIG", "/opt/data/networth/config.json")
# The expense tracker's journal of reconciled statements, mounted read-only.
STATEMENT_DB = os.path.join(
    os.environ.get("EXPENSE_TRACKER_DATA", "/opt/data/expense-tracker-data"),
    "statement.db")
HISTORY = os.environ.get("NETWORTH_HISTORY",
                         "/opt/data/networth/history.json")
# The last successful read of Actual and PP, so a restart (every deploy)
# serves the previous figures at once while it reads the sources again.
LAST_FETCH = os.environ.get("NETWORTH_LAST_FETCH",
                            "/opt/data/networth/last-fetch.json")
# Confirmed events for the proactive tick (fee charged, dividend paid but
# untracked in PP); the tick dedupes them against its reminders, networth
# never notifies anyone itself.
EVENTS = os.environ.get("NETWORTH_EVENTS",
                        "/opt/data/networth/events.json")
SPX_CACHE = os.environ.get("NETWORTH_SPX_CACHE",
                           "/opt/data/networth/spx.json")
SPX_URL = "https://stooq.com/q/d/l/?s=%5Espx&i=d"
SPX_TTL_SECONDS = 24 * 3600
DIV_CACHE_DIR = os.environ.get("NETWORTH_DIV_CACHE_DIR",
                               "/opt/data/networth/dividends")
DIV_YAHOO_URL = ("https://query1.finance.yahoo.com/v8/finance/chart/%s"
                 "?range=5y&interval=1d&events=div")
DIV_PAY_URL = ("https://query2.finance.yahoo.com/v7/finance/quote"
               "?symbols=%s&fields=exDividendDate,dividendDate&crumb=%s")
CACHE_SECONDS = int(os.environ.get("NETWORTH_CACHE_SECONDS", "600"))
# Unattended rebuild cadence: the timer thread rebuilds (and so
# re-detects fee/dividend events) even when nobody opens the app.
REFRESH_SECONDS = int(os.environ.get("NETWORTH_REFRESH_SECONDS", "3600"))
# Comma-separated client IPs allowed besides loopback and the container's
# default gateway (host-loopback traffic arrives from it). Empty: allow all.
ALLOWED_CLIENTS = {ip.strip() for ip in os.environ.get(
    "NETWORTH_ALLOWED_CLIENTS", "").split(",") if ip.strip()}
# The owner's edit key is the owner's one password (FRIDAY_PASSWORD). This
# server never holds it: deploy passes only its SHA-256 as
# FRIDAY_PASSWORD_SHA256.
FRIDAY_PASSWORD_SHA256 = os.environ.get("FRIDAY_PASSWORD_SHA256", "").strip().lower()


def editing_enabled():
    return len(FRIDAY_PASSWORD_SHA256) == 64


def edit_key_ok(token):
    """True when token is the owner's password, checked by hash in
    constant time; never logs the token."""
    if not token or not token.isascii() or not editing_enabled():
        return False
    digest = hashlib.sha256(token.encode()).hexdigest()
    return hmac.compare_digest(digest, FRIDAY_PASSWORD_SHA256)
MAX_BODY = 16384
_CONFIG_LOCK = threading.Lock()
HTTP_TIMEOUT = 180
TREND_MONTHS = 24
RECENT_TXNS = 60
HISTORY_MAX = 3660
ACTIVITY_PAGE = 20
SPEND_MONTHS = 12          # budget months read again on every refresh
WIKI_BILLS = os.environ.get(
    "NETWORTH_WIKI_BILLS",
    "/opt/data/home/wiki/entities/accounts/recurring-payments.md")
WIKI_MIRRORS = os.environ.get(
    "NETWORTH_WIKI_MIRRORS",
    "/opt/data/home/wiki/entities/accounts/networth-mirrors.md")
WIKI_CARDS = os.environ.get(
    "NETWORTH_WIKI_CARDS",
    "/opt/data/home/wiki/entities/accounts/banks-cards.md")
WEB_DIR = os.environ.get("NETWORTH_WEB_DIR", "/opt/hermes-defaults/networth-web")
# Optional card faces and bank logos (cards/*.webp, logos/*.png), private to
# this install: which accounts exist and the banks' artwork stay out of the
# public repo. Without the folder the app draws plain cards and initials.
ART_DIR = os.environ.get("NETWORTH_ART_DIR", "/opt/data/networth/art")
TZ_NAME = os.environ.get("NETWORTH_TZ", "Asia/Singapore")
YAHOO_SPX_URL = ("https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC"
                 "?range=10y&interval=1d")
ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
GROUPS_ALL = ["Cash", "Investments", "Retirement", "Other assets",
              "Credit cards", "Loans"]
REFRESH_MODES = ("statement", "manual", "auto")
MAX_SETTINGS_BODY = 16384


def now_local():
    """Now in the owner's time zone (the container runs in UTC)."""
    try:
        return dt.datetime.now(ZoneInfo(TZ_NAME)).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 - no tz database: Singapore offset
        return dt.datetime.utcnow() + dt.timedelta(hours=8)


def today_local():
    return now_local().date()

ASSET_GROUPS = ["Cash", "Investments", "Retirement", "Other assets"]
LIABILITY_GROUPS = ["Credit cards", "Loans"]

# Condo affordability: 25% downpayment (MAS max LTV 75% for a first
# property) + 6% stamp duty / legal fees (conservative planning figure;
# assumes no ABSD, i.e. a first property for a Singapore citizen).
DOWNPAYMENT_PCT = 0.25
COSTS_PCT = 0.06

STEP_STATEMENT = ("Send the latest statement PDF to Friday, or let the "
                  "eStatement email arrive. Friday reconciles it in Actual.")
STEP_BALANCE = ("Send Friday the latest statement or a screenshot of the "
                "balance, and ask it to update this account in Actual.")
STEP_PRICES = ("Update quotes in Portfolio Performance (Online > Update "
               "quotes) and save, so the file syncs through OneDrive.")
STEP_TRADES = ("Send Friday the trade confirmations or the broker statement, "
               "or ask it to run the portfolio sync (IBKR updates itself "
               "there).")
STEP_MANUAL = ("Check the balance in the bank or provider app, then "
               "reconcile the account in Actual (no statement needed).")
STEP_PP_ACCOUNT = ("Send Friday the latest statement, or update the balance "
                   "in Portfolio Performance.")


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def _human_date(d):
    if not d:
        return "–"
    x = dt.date.fromisoformat(d[:10])
    return "%d %s" % (x.day, x.strftime("%b"))


def freshness(date_str, today, fresh_days=30, stale_days=90):
    """Age of a date and its level: fresh / aging / stale / never."""
    if not date_str:
        return {"date": None, "days": None, "level": "never"}
    days = (today - dt.date.fromisoformat(date_str[:10])).days
    if days < fresh_days:
        level = "fresh"
    elif days < stale_days:
        level = "aging"
    else:
        level = "stale"
    return {"date": date_str[:10], "days": days, "level": level}


def _month_end(y, m):
    return dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)


def month_ends(today, months):
    """Last day of each of the `months` months up to today's (today itself last)."""
    out = []
    y, m = today.year, today.month
    for _ in range(months):
        out.append(today if (y, m) == (today.year, today.month)
                   else _month_end(y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))


def last_statement_close(day, today, lag_days):
    """Newest closing date (day of month, clamped to month end) already available."""
    y, m = today.year, today.month
    for _ in range(3):
        end = _month_end(y, m)
        close = dt.date(y, m, min(day, end.day))
        if close + dt.timedelta(days=lag_days) <= today:
            return close
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return None


def next_statement_close(day, today):
    """Next closing date (day of month, clamped to month end) on/after today."""
    y, m = today.year, today.month
    for _ in range(3):
        end = _month_end(y, m)
        close = dt.date(y, m, min(day, end.day))
        if close >= today:
            return close
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return None


def next_pay_day(pay_day, today):
    """Next pay day (day of month, clamped) on/after today, or None."""
    if not pay_day:
        return None
    return next_statement_close(int(pay_day), today)


def statement_ends(path, today):
    """{account id: end date of its latest reconciled statement}.

    Empty when the journal cannot be read: ages then count from the newest
    settled line, which can only look older than it is, never newer.
    """
    ends = {}
    try:
        db = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(path),
                             uri=True, timeout=5)
        try:
            for account, end in db.execute(
                    "SELECT account_id, period_end FROM statement_journal"):
                if _valid_date(end) and end <= today.isoformat():
                    ends[account] = max(end, ends.get(account, ""))
        finally:
            db.close()
    except sqlite3.Error as exc:
        sys.stderr.write("networth: statement journal unreadable: %s\n"
                         % type(exc).__name__)
    return ends


def actual_rows(budget, currency, accounts, transactions, today, months,
                payees=None, categories=None, statement_ends=None):
    """Rows for open accounts plus per-row detail (history, recent txns)."""
    payees = payees or {}
    categories = categories or {}
    ends = month_ends(today, months)
    per = {}
    for a in accounts:
        if not a.get("closed"):
            per[a["id"]] = {"account": a, "txns": []}
    for t in transactions:
        if t.get("tombstone") or t.get("is_child"):
            continue
        acc = per.get(t.get("account"))
        if acc is None or t["date"] > today.isoformat():
            continue
        acc["txns"].append(t)
    rows, details = [], {}
    for item in per.values():
        a, txns = item["account"], item["txns"]
        txns.sort(key=lambda t: (t["date"], t.get("sort_order") or 0))
        balance, i, monthly = 0, 0, []
        for end in ends:
            end_s = end.isoformat()
            while i < len(txns) and txns[i]["date"] <= end_s:
                balance += txns[i]["amount"]
                i += 1
            monthly.append(balance / 100.0)
        # Friday reconciles by marking matched lines cleared; only a person in
        # Actual sets the reconciled lock. Either one means the line is settled.
        settled = [t["date"] for t in txns if t.get("reconciled") or t.get("cleared")]
        waiting = [t["date"] for t in txns if not (t.get("reconciled") or t.get("cleared"))]
        last = txns[-1]["date"] if txns else None
        key = "actual:%s:%s" % (budget, a["name"])
        rows.append({
            "key": key, "source": "Actual", "name": a["name"],
            "budget": budget, "currency": currency,
            "offbudget": bool(a.get("offbudget")),
            "balance": monthly[-1] if monthly else 0.0,
            "reconciled": max(settled, default=None), "last_activity": last,
            "statement_end": (statement_ends or {}).get(a["id"]),
            "locked": max((t["date"] for t in txns if t.get("reconciled")), default=None),
            "unreconciled": len(waiting),
            "oldest_unreconciled": min(waiting, default=None),
        })
        running = monthly[-1] * 100 if monthly else 0
        recent = []
        for t in reversed(txns[-RECENT_TXNS:]):
            recent.append({
                "date": t["date"],
                "payee": payees.get(t.get("payee")) or t.get(
                    "imported_payee") or "",
                "category": categories.get(t.get("category")) or "",
                "notes": t.get("notes") or "",
                "amount": t["amount"] / 100.0,
                "balance": running / 100.0,
                "reconciled": bool(t.get("reconciled")),
                "cleared": bool(t.get("cleared")),
            })
            running -= t["amount"]
        details[key] = {"history": {"labels": [e.isoformat() for e in ends],
                                    "values": monthly},
                        "transactions": recent,
                        "transaction_count": len(txns)}
    return rows, details, [e.isoformat() for e in ends]


def _dividends_ytd_sgd(pp_status, rates):
    """PP-status dividends_ytd ({currency: amount}) summed in SGD.

    None when PP is unavailable or any currency has no rate, so the
    UI never presents a partial sum as the received total.
    """
    divs = (pp_status or {}).get("dividends_ytd")
    if divs is None:
        return None
    total = 0.0
    for cc, amount in divs.items():
        rate = 1.0 if cc == "SGD" else (rates or {}).get(cc)
        if rate is None:
            return None
        total += (amount or 0.0) * rate
    return round(total, 2)


def pp_rows(status):
    """Rows for PP portfolios and non-zero deposit accounts, plus holdings."""
    portfolios = {}
    for h in status.get("holdings", []):
        # Older pp-cli builds have no per-portfolio split: one bucket.
        splits = h.get("by_portfolio")
        if splits is None:
            splits = [{"portfolio_name": "All securities",
                       "shares": h.get("shares_display"),
                       "market_value": h.get("market_value") or 0.0}]
        cc = h.get("currency") or "SGD"
        for split in splits:
            p = portfolios.setdefault(split["portfolio_name"], {
                "values": {}, "oldest_price": None, "holdings": []})
            p["values"][cc] = p["values"].get(cc, 0.0) + split["market_value"]
            price_date = h.get("price_date")
            if price_date and (p["oldest_price"] is None
                               or price_date < p["oldest_price"]):
                p["oldest_price"] = price_date
            p["holdings"].append({
                "ticker": h.get("ticker") or "", "name": h.get("name") or "",
                "currency": cc, "shares": split.get("shares"),
                "price": h.get("latest_price"),
                "value": split["market_value"], "price_date": price_date})
    last_txn = {p["name"]: p.get("last_transaction_date")
                for p in status.get("portfolios", [])}
    rows, details = [], {}
    for name, p in sorted(portfolios.items()):
        key = "pp-portfolio:%s" % name
        rows.append({
            "key": key, "source": "Portfolio Performance", "name": name,
            "kind": "portfolio", "values": p["values"],
            "holdings": len(p["holdings"]), "price_date": p["oldest_price"],
            "last_activity": last_txn.get(name)})
        details[key] = {"holdings": p["holdings"]}
    for a in status.get("accounts", []):
        if abs(a.get("balance") or 0) < 0.005:
            continue
        rows.append({
            "key": "pp:%s" % a["name"], "source": "Portfolio Performance",
            "name": a["name"], "kind": "account",
            "values": {a.get("currency") or "SGD": a["balance"]},
            "price_date": None, "cash_check": a.get("cash_check"),
            "last_activity": a.get("last_transaction_date")})
    return rows, details


def to_sgd(values, rates):
    """Sum a {currency: amount} map in SGD; unknown currencies are reported."""
    total, missing = 0.0, []
    for cc, amount in values.items():
        rate = 1.0 if cc == "SGD" else rates.get(cc)
        if rate is None:
            missing.append(cc)
            continue
        total += (amount or 0.0) * rate
    return total, missing


ECB_NS = "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"


def _parse_ecb_rates(text):
    """Parse the ECB eurofxref feed -> ({currency: SGD-per-unit}, date).

    Crosses every currency through EUR: X -> SGD = SGD-per-EUR / X-per-EUR.
    EUR itself is SGD-per-EUR; SGD is 1.0. Returns None when the feed is
    malformed, has no reference date, or has no SGD rate (no anchor).
    A single currency with an unparsable or non-positive rate is skipped;
    it falls back per currency.
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    ns = {"e": ECB_NS}
    cube = root.find(".//e:Cube[@time]", ns)
    if cube is None:
        return None
    as_of = cube.get("time")
    if not as_of:
        return None
    per_eur = {}
    for child in cube.findall("e:Cube", ns):
        code = child.get("currency")
        try:
            rate = float(child.get("rate"))
        except (TypeError, ValueError):
            continue
        if not code or rate <= 0:
            continue
        per_eur[code] = rate
    sgd_per_eur = per_eur.get("SGD")
    if not sgd_per_eur:
        return None
    rates = {"EUR": sgd_per_eur, "SGD": 1.0}
    for code, rate in per_eur.items():
        rates[code] = sgd_per_eur / rate
    return rates, as_of


def fetch_ecb_rates():
    """Fetch ECB reference rates; None on any failure (never raises)."""
    try:
        with urllib.request.urlopen(ECB_URL, timeout=10) as resp:
            return _parse_ecb_rates(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - rebuild must never fail on FX
        sys.stderr.write("networth: ECB rates unavailable: %s\n"
                         % type(exc).__name__)
        return None


_ecb_cache = {}


def get_ecb_rates(today):
    """(rates, as_of) for `today`, fetching at most once per day.

    Only a successful fetch is cached; a failure retries on the next call.
    """
    if today in _ecb_cache:
        return _ecb_cache[today]
    result = fetch_ecb_rates()
    if result is not None:
        _ecb_cache[today] = result
    return result


def default_group(row):
    if row["source"] == "Actual":
        if row["offbudget"]:
            return "Loans" if row["balance"] < 0 else "Other assets"
        return "Credit cards" if row["balance"] < 0 else "Cash"
    return "Investments"


def refresh_mode(row, config):
    """How an account is kept up to date: statement, manual or auto."""
    mode = (config.get("refresh_mode") or {}).get(row["key"])
    if mode in REFRESH_MODES:
        return mode
    if row["source"] != "Actual":
        return "auto" if row.get("kind") == "portfolio" else "manual"
    # Bank and card accounts get statements; loans, deposits and other
    # off-budget accounts are checked by hand, so their age is the last
    # reconcile (a loan with no new transactions still changes monthly).
    return "manual" if row["offbudget"] else "statement"


def _valid_date(v):
    """v when it is a YYYY-MM-DD date string, else None (hand-edited config
    must never crash the build)."""
    if not isinstance(v, str) or len(v) != 10:
        return None
    try:
        dt.date.fromisoformat(v)
    except ValueError:
        return None
    return v


def actual_freshness(row, config, today, fresh_days, stale_days):
    """Data age of an Actual account: how long since it was last confirmed.

    The day the owner marked it as checked always confirms it. So does a
    reconciled statement, on statement and auto accounts, up to the day it
    ends: a quiet month settles no line near that day. On manual accounts
    only Actual's reconcile lock counts: a cleared loan repayment says nothing
    about the balance. A line still waiting since before that keeps the older
    date, unless the owner marked the account as checked after it.
    """
    checked = _valid_date((config.get("checked") or {}).get(row["key"]))
    manual = refresh_mode(row, config) == "manual"
    confirmed = ([row["locked"]] if manual
                 else [row["reconciled"], row.get("statement_end")])
    last = max((d for d in confirmed + [checked] if d), default=None)
    waiting = None if manual else row.get("oldest_unreconciled")
    if waiting and checked and waiting <= checked:
        waiting = None
    oldest, end = waiting, row.get("statement_end")
    if waiting and end:
        # Same grace as refresh_action: a charge from the last days before
        # the close posts in the next cycle, so it does not reopen this one.
        grace = dt.timedelta(days=int(config.get("statement_grace_days", 7)))
        if waiting > (dt.date.fromisoformat(end) - grace).isoformat():
            oldest = None
    f = freshness(min(last, oldest) if last and oldest else last,
                  today, fresh_days, stale_days)
    if waiting:
        f["basis"] = "waiting"
    elif not manual and f["level"] == "fresh":
        f["basis"] = "all_reconciled"
    return f


def refresh_action(row, config, today):
    """What to do to refresh this account, and whether it is due now."""
    key = row["key"]
    steps = []
    reason = None
    due = row["fresh"]["level"] != "fresh"
    mode = refresh_mode(row, config)
    if row["source"] == "Actual":
        if mode == "manual":
            steps.append(STEP_MANUAL)
            if due:
                reason = ("Never checked." if row["fresh"]["days"] is None else
                          "Balance last checked %d days ago."
                          % row["fresh"]["days"])
        else:
            steps.append(STEP_STATEMENT if mode == "statement"
                         else STEP_BALANCE)
            day = (config.get("statement_day") or {}).get(key)
            close = None
            if day and mode == "statement":
                close = last_statement_close(
                    int(day), today, int(config.get("statement_lag_days", 3)))
            waiting = row["fresh"].get("basis") == "waiting"
            if close and waiting:
                # Charges in the last days before the close often post in
                # the next cycle, so only older ones show the statement is
                # still open.
                grace = int(config.get("statement_grace_days", 7))
                cutoff = (close - dt.timedelta(days=grace)).isoformat()
                if row["oldest_unreconciled"] <= cutoff:
                    due = True
                    reason = ("The %d %s statement is not reconciled yet."
                              % (close.day, close.strftime("%b")))
            if reason is None and due:
                reason = ("Never reconciled or checked."
                          if row["fresh"]["days"] is None
                          else "%d transactions waiting since %s."
                          % (row.get("unreconciled") or 0,
                             _human_date(row["oldest_unreconciled"]))
                          if waiting and row["fresh"]["date"] == row["oldest_unreconciled"]
                          else "No statement or check for %d days."
                          % row["fresh"]["days"])
    elif row.get("kind") == "portfolio":
        price = freshness(row["price_date"], today,
                          int(config.get("fresh_days", 30)),
                          int(config.get("stale_days", 90)))
        if price["level"] != "fresh":
            steps.append(STEP_PRICES)
            reason = ("Oldest price is %s days old." % price["days"]
                      if price["days"] is not None else "No prices.")
        steps.append(STEP_TRADES)
    else:
        steps.append(STEP_PP_ACCOUNT)
        if due:
            reason = ("No transactions recorded." if row["last_activity"]
                      is None else "Last updated %d days ago."
                      % row["fresh"]["days"])
        cash = row.get("cash_check") or {}
        checked = _valid_date((config.get("checked") or {}).get(key))
        if cash.get("matches") is False and (checked or "") < cash["date"]:
            due = True
            reason = ("The broker has %s %s, Portfolio Performance has %s."
                      % (cash["currency"], format(cash["broker"], ",.2f"),
                         format(cash["recorded"], ",.2f")))
    custom = (config.get("refresh") or {}).get(key)
    if custom:
        steps = [custom]
    # Near-empty accounts (pass-through, dormant) are not worth a refresh.
    big_enough = abs(row["sgd"]) >= float(config.get("min_refresh_sgd", 50))
    return {"due": bool(due and row["counted"] and big_enough),
            "reason": reason, "steps": steps}


_DUP_STOPWORDS = frozenset((
    "aia", "ii", "the", "plan", "life", "of", "and", "to", "a", "for",
    "monthly", "yearly", "annual", "premium", "bill", "utilities"))


def _bill_tokens(name):
    words = re.findall(r"[a-z0-9]+", name.lower())
    return {w for w in words if w not in _DUP_STOPWORDS}


def possible_duplicate_bills(bills, confirmed=()):
    """Pairs of wiki bills that look like the same bill listed twice.

    Two bills are a pair when their names share most of their words (the
    shorter name is mostly contained in the longer) and something else
    agrees: the same due date, the same amount, or amounts a whole-number
    multiple apart (a monthly figure beside its yearly one, or an amount
    in another currency read as SGD). Only a flag for the owner to look
    at; nothing is removed. `confirmed` is the set of name pairs from
    parse_confirmed_separate: a pair whose two names both match a
    confirmed entry is not flagged.
    """
    wiki = [b for b in bills if b.get("source") == "wiki"]
    out = []
    for i, a in enumerate(wiki):
        ta = _bill_tokens(a["name"])
        for b in wiki[i + 1:]:
            tb = _bill_tokens(b["name"])
            if not ta or not tb:
                continue
            overlap = len(ta & tb) / min(len(ta), len(tb))
            if overlap < 0.6:
                continue
            reasons = []
            if a["due"] == b["due"]:
                reasons.append("same due date")
            xa, xb = a.get("amount_native"), b.get("amount_native")
            if xa and xb:
                lo, hi = sorted((abs(xa), abs(xb)))
                ratio = hi / lo
                if hi - lo < 0.01:
                    reasons.append("same amount")
                else:
                    # 3x: SGD read as MYR; 4x: a quarter beside a year;
                    # 12x: a month beside a year.
                    for k in (3, 4, 12):
                        if abs(ratio - k) <= 0.08 * k:
                            reasons.append("amounts about %dx apart" % k)
                            break
            # An amount multiple alone is weak evidence; with only a partial
            # name match it would flag unrelated bills.
            if (len(reasons) == 1 and reasons[0].startswith("amounts")
                    and overlap < 0.8):
                reasons = []
            if reasons:
                pair = frozenset((_norm_name(a["name"]),
                                  _norm_name(b["name"])))
                if pair not in confirmed:
                    out.append({"a": a["name"], "b": b["name"],
                                "reasons": reasons})
    return out


def _rent_share(ledger, rates, today):
    """Your share of the rent: median monthly net in the Rent category.

    The full rent is paid from your account and partly repaid (shared
    category), so the share is the last 3 complete months' net spend
    (bills minus repayments) in Actual Budget, median. None when the
    ledger has no usable months.
    """
    if not ledger:
        return None
    by_month = {}
    for line in ledger:
        if line.get("category") != "Rent" or line.get("kind") != "expense":
            continue
        rate = 1.0 if line.get("currency") in (None, "SGD") \
            else (rates or {}).get(line.get("currency"))
        if rate is None:
            return None
        month = line["date"][:7]
        by_month[month] = by_month.get(month, 0.0) - line["amount"] * rate
    this_month = today.strftime("%Y-%m")
    nets = [by_month[m] for m in sorted(by_month)
            if m < this_month and by_month[m] > 100]
    if not nets:
        return None
    recent = sorted(nets[-3:])
    median = recent[len(recent) // 2] if len(recent) % 2 else \
        (recent[len(recent) // 2 - 1] + recent[len(recent) // 2]) / 2
    return round(median, 2)


def _shared_repaid_share(ledger, rates, today, bill_name):
    """Net cost of a `shared-repaid` bill: median monthly net, like rent.

    Bill lines are matched by payee naming the bill (payee in the bill
    name or vice versa); repayments (positive lines) in the same
    categories net against them, attributed to the nearest bill month
    (`attribute_shared`), so a repayment landing early next month still
    nets against this month's bill. Months with a bill line, complete
    months only; zeros count (fully repaid is a real net). None when no
    usable month exists.
    """
    if not ledger or not bill_name:
        return None
    low_name = bill_name.lower()
    bills = {}
    for line in ledger:
        if line.get("kind") != "expense":
            continue
        payee = (line.get("payee") or "").lower().strip()
        if not payee or not (payee in low_name or low_name in payee):
            continue
        bills.setdefault(line["date"][:7], set()).add(
            line.get("category") or "")
    if not bills:
        return None
    cats_all = set().union(*bills.values())
    moved = attribute_shared(ledger, cats_all) if cats_all else {}
    nets = {}
    for line in ledger:
        if line.get("kind") != "expense":
            continue
        month = moved.get(id(line), line["date"][:7])
        cats = bills.get(month)
        if cats is None or (line.get("category") or "") not in cats:
            continue
        payee = (line.get("payee") or "").lower().strip()
        is_bill = bool(payee) and (payee in low_name or low_name in payee)
        if not is_bill and not (line.get("amount") or 0) > 0:
            continue  # another bill in the category, not a repayment
        rate = 1.0 if line.get("currency") in (None, "SGD") \
            else (rates or {}).get(line.get("currency"))
        if rate is None:
            return None
        nets[month] = nets.get(month, 0.0) - line["amount"] * rate
    this_month = today.strftime("%Y-%m")
    vals = [nets[m] for m in sorted(nets) if m < this_month and m in bills]
    if not vals:
        return None
    recent = sorted(vals[-3:])
    median = recent[len(recent) // 2] if len(recent) % 2 else \
        (recent[len(recent) // 2 - 1] + recent[len(recent) // 2]) / 2
    return round(median, 2)


def parse_pay_day(text):
    """Pay day (the date bills are paid) from the wiki bills page.

    The wiki is the source of truth for personal dates, so the plan
    horizon bounds "due before pay day" by the first "pay day ... Nth"
    mention in the bills page text. Returns the day of month, or None
    when the page does not state one (callers fall back to config).
    """
    if not text:
        return None
    m = re.search(r"pay[\s-]?day\b[^0-9\n]{0,40}?(\d{1,2})"
                  r"(?:st|nd|rd|th)", text, re.I)
    if not m:
        return None
    day = int(m.group(1))
    return day if 1 <= day <= 31 else None


def parse_card_fees(text, today, rates=None):
    """Card annual fees from the wiki's annual-fee/statement-cycle table.

    A fee lands on the statement-out date in its anniversary month: the
    statement day (second column) in the month of the recorded Charge
    Date, or in the stated anniversary month when no Charge Date exists.
    Month-end statements use the last day; a statement day past the
    month's end (30th in February) clamps to month-end. Fees repeat
    yearly; only occurrences in the next 12 months are returned. Rows
    saying there is no annual fee are skipped. Amounts convert via
    rates (currency -> SGD per unit); a missing rate leaves amount None
    so the card shows the native amount only.
    """
    fees = []
    if not text:
        return fees
    rates = rates or {}
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if not section.lower().startswith("annual-fee"):
            continue
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or cells[0].lower() == "card":
            continue
        name, stmt, fact = cells[0], cells[1], cells[2]
        if "no annual fee" in fact.lower():
            continue
        amt = re.search(r"(S\$|RM)\s*([\d,]+(?:\.\d+)?)", fact)
        if not amt:
            continue
        currency = "SGD" if amt.group(1) == "S$" else "MYR"
        amount_native = float(amt.group(2).replace(",", ""))
        day_m = re.search(r"(\d{1,2})(?:st|nd|rd|th)\s+monthly", stmt, re.I)
        statement_day = int(day_m.group(1)) if day_m else None
        charge = re.search(r"Charge Date\s+(\d{4})-(\d{2})-\d{2}", fact)
        if charge:
            month = int(charge.group(2))
        else:
            anniv = re.search(r"anniversary month\s+([A-Za-z]+)", fact, re.I)
            if not anniv:
                continue
            try:
                month = dt.datetime.strptime(anniv.group(1), "%B").month
            except ValueError:
                continue
        occurrences = []
        for y in range(today.year - 1, today.year + 3):
            nxt = (dt.date(y + 1, 1, 1) if month == 12
                   else dt.date(y, month + 1, 1))
            last = (nxt - dt.timedelta(days=1)).day
            d = dt.date(y, month,
                        min(statement_day, last) if statement_day else last)
            if today <= d <= today + dt.timedelta(days=366):
                occurrences.append(d.isoformat())
        if not occurrences:
            continue
        rate = 1.0 if currency == "SGD" else rates.get(currency)
        fees.append({"name": "%s annual fee" % name,
                     "amount": (round(amount_native * rate, 2)
                                if rate else None),
                     "amount_native": amount_native, "currency": currency,
                     "due": occurrences[0], "occurrences": occurrences,
                     "statement_day": statement_day})
    return fees


def _charged_to_card(bill, rows):
    """Whether a bill is charged to a credit card, going by its payer.

    Its money then leaves with the card's own bill. The payer is free text
    ("demo miles elite"): the first word must be the card's bank and the
    rest must start like the card's name. Anything unclear counts as cash.
    """
    payer = _slug(bill.get("payer") or "").split("-")
    if "giro" in payer or "debit" in payer:
        return False
    if "card" in payer:
        return True
    text = "-".join(payer) + "-"
    if any(r["group"] == "Cash" and text.startswith(_slug(r["name"]) + "-")
           for r in rows):
        return False
    rest = "".join(payer[1:])
    for r in rows:
        if r["group"] != "Credit cards":
            continue
        bank, *words = _slug(r["name"]).split("-")
        name = "".join(w for w in words if w not in ("card", "visa"))
        if rest and name and bank == payer[0] and difflib.SequenceMatcher(
                a=name, b=rest[:len(name)]).ratio() >= .8:
            return True
    return False


PAID_EARLY_DAYS = 7


def _bill_paid_on(bill, ledger, rates, today, used):
    """Date of the payment that settles a bill's coming due date, or None.

    A payment counts when its payee shares the bill's name, its amount is
    within 5% and it was made in the week before the due date. Each payment
    settles one bill (`used`). A bill without a known amount never matches:
    better to keep showing it than to hide one that is still owed.
    """
    amounts = [a for a in (bill.get("amount_native"),
                           bill.get("amount_gross_native")) if a]
    words = _bill_tokens(bill["name"])
    cur = bill.get("currency") or "SGD"
    first = (dt.date.fromisoformat(bill["due"])
             - dt.timedelta(days=PAID_EARLY_DAYS)).isoformat()
    for i, line in enumerate(ledger or ()):
        if (i in used or not first <= line["date"] <= today.isoformat()
                or line.get("kind") in ("income", "to_budget")):
            continue
        payee = _bill_tokens(line.get("payee") or "")
        if (not words or not payee
                or len(words & payee) < .6 * min(len(words), len(payee))):
            continue
        paid, line_cur = -line["amount"], line.get("currency") or "SGD"
        if line_cur != cur:
            fx = {"SGD": 1.0, **(rates or {})}
            if not fx.get(cur) or not fx.get(line_cur):
                continue
            paid *= fx[line_cur] / fx[cur]
        if any(_close(paid, a, .05) for a in amounts):
            used.add(i)
            return line["date"]
    return None


def compute_bills(rows, config, today, wiki_bills=(), rates=None,
                  confirmed_separate=(), ledger=None, card_fees=()):
    """Bills due before the next pay day, and whether they are covered.

    Card bills come from card accounts + statement_day config; annual bills
    come from config["bills"]. A wiki bill already paid in Actual moves on to
    its next date and keeps the settled one as "paid_due". Returns a dict
    for the model["plan"].
    """
    bills = []
    statement_day = config.get("statement_day") or {}
    for r in rows:
        if r["source"] != "Actual" or r["group"] != "Credit cards":
            continue
        if not r["counted"] or abs(r["sgd"]) < 0.01:
            continue
        day = statement_day.get(r["key"])
        if not day:
            continue
        due = next_statement_close(int(day), today)
        if due is None:
            continue
        bills.append({"name": r["name"], "amount": round(abs(r["sgd"]), 2),
                      "due": due.isoformat(), "kind": "card",
                      "cadence": "monthly", "key": r["key"]})
    for r in rows:
        if r.get("group") != "Loans" or not r.get("counted", True):
            continue
        ends = _valid_date((config.get("loan_ends") or {}).get(r["key"]))
        if not ends or abs(r["sgd"]) < 0.01:
            continue
        # Past its end date with money still owed: keep it, marked overdue,
        # so an unpaid loan never drops out of the plan.
        bills.append({"name": "%s payoff" % r["name"],
                      "amount": round(abs(r["sgd"]), 2), "due": ends,
                      "kind": "loan", "cadence": "once", "key": r["key"],
                      "overdue": ends < today.isoformat()})
    rates = rates or {}
    settled = set()
    for b in wiki_bills:
        paid_on = _bill_paid_on(b, ledger, rates, today, settled)
        paid_due = b["due"] if paid_on else None
        if paid_on:
            if not b.get("next_due"):
                continue  # that was the last one
            b = {**b, "due": b["next_due"]}
        rate = (1.0 if b["currency"] in (None, "SGD")
                else rates.get(b["currency"]))
        amount = (round(b["amount_native"] * rate, 2)
                  if b["amount_native"] is not None and rate is not None
                  else None)
        if amount is None and re.search(r"\brent\b", b["name"], re.I):
            # The wiki lists rent without an amount (it varies); your
            # share comes from Actual Budget instead.
            share = _rent_share(ledger, rates, today)
            if share is not None:
                amount = share
                b = {**b, "amount_native": share, "currency": "SGD"}
        elif b.get("shared_repaid"):
            # Billed gross, always repaid: net it from Actual like rent.
            net = _shared_repaid_share(ledger, rates, today, b["name"])
            if net is not None:
                amount = net
        bills.append({"name": b["name"], "amount": amount,
                      "amount_native": b["amount_native"],
                      "currency": b["currency"], "due": b["due"],
                      "kind": "annual" if b["cadence"] != "monthly"
                      else "monthly", "cadence": b["cadence"],
                      "approx_date": b["approx_date"],
                      "paid_by_cpf": b["paid_by_cpf"], "source": "wiki",
                      "payer": b.get("payer"), "handling": b.get("handling"),
                      "group": b.get("group") or "Other",
                      "shared_repaid": bool(b.get("shared_repaid")),
                      "own_share": bool(b.get("own_share")),
                      "occurrences": b.get("occurrences"),
                      "paid_due": paid_due, "key": None})
    for b in config.get("bills") or []:
        try:
            due = dt.date.fromisoformat(str(b.get("due"))[:10])
            amount = float(b.get("amount") or 0)
        except (ValueError, TypeError):
            continue
        bills.append({"name": str(b.get("name") or "Bill"),
                      "amount": round(amount, 2), "due": due.isoformat(),
                      "kind": "annual", "cadence": "annual", "key": None})
    bills.sort(key=lambda b: (b["due"], b["name"]))
    # Horizon: the next pay day, else the next statement close, else 30 days.
    pay_day = config.get("pay_day")
    if pay_day:
        horizon = next_pay_day(pay_day, today)
        horizon_label = "pay day"
    else:
        closes = [next_statement_close(int(d), today)
                  for d in statement_day.values()]
        closes = [c for c in closes if c is not None]
        if closes:
            horizon = min(closes)
            horizon_label = "next statement close"
        else:
            horizon = today + dt.timedelta(days=30)
            horizon_label = "next 30 days"
    # What has to leave the bank by then, per currency: ringgit bills need
    # ringgit cash. A currency with no cash account is paid from SGD.
    by_key = {r["key"]: r for r in rows}
    cash = {}
    for r in rows:
        if r["group"] == "Cash" and r["counted"]:
            cur = r.get("currency") or "SGD"
            cash[cur] = cash.get(cur, 0.0) + r["sgd"]
    labels = config.get("group_labels") or {}
    pay_from = by_key.get(config.get("pay_from"))
    pots = {}
    for b in bills:
        if (b["due"] > horizon.isoformat() or b.get("paid_by_cpf")
                or b.get("overdue") or b.get("handling") == "not-mine"
                or _charged_to_card(b, rows)):
            continue
        cur = (by_key.get(b.get("key")) or b).get("currency") or "SGD"
        if cur not in cash:
            cur = "SGD"
        pot = pots.setdefault(cur, {"currency": cur, "due": 0.0,
                                    "unknown": []})
        if b["amount"] is None:
            pot["unknown"].append(b["name"])
        else:
            pot["due"] = round(pot["due"] + b["amount"], 2)
    for cur, pot in pots.items():
        own = pay_from and (pay_from.get("currency") or "SGD") == cur
        pot["name"] = pay_from["name"] if own else labels.get("Cash") or "Cash"
        pot["have"] = round(pay_from["sgd"] if own else cash.get(cur, 0.0), 2)
        pot["covered"] = pot["have"] >= pot["due"]
    pots = sorted(pots.values(), key=lambda p: (p["currency"] != "SGD",
                                                p["currency"]))
    return {"bills": bills, "card_fees": list(card_fees),
            "duplicates": possible_duplicate_bills(bills, confirmed_separate),
            "next_pay_day": horizon.isoformat(),
            "horizon_label": horizon_label,
            "due_total": round(sum(p["due"] for p in pots), 2),
            "covered": all(p["covered"] for p in pots),
            "pots": pots}


def insight_notes(model, details, history, benchmark=None):
    """Plain-English monthly check-up notes; each shows its working.

    Pure function (no I/O). `benchmark` is the /api/benchmark result
    (or None when the S&P 500 series is unavailable) — the note is
    skipped then, never invented.
    """
    notes = []
    try:
        today = dt.date.fromisoformat(model["as_of"])
    except (KeyError, ValueError):
        return notes
    this_month = today.strftime("%Y-%m")
    next_month = _shift_month(this_month, 1)
    # Variable spending so far, against the same days of last month (SGD).
    spending = (details or {}).get("__spending__") or _cache.get("spending")
    if spending:
        p = spending_projection(spending["ledger"], spending["budgets"],
                                spending["rates"], this_month, today,
                                **spending_options(load_config()))
        now, before = p["spent"], p["prev_spent_to_date"]
        if now > 0 and before > 0:
            def sgd(v):
                return "S$" + format(round(v), ",")
            by_now = {c["name"]: c["spent"] for c in p["categories"]
                      if c["kind"] == "variable"}
            by_then = p["prev_to_date_by_category"]
            if abs(now - before) < 1:
                text = ("Spending is level with last month so far: %s."
                        % sgd(now))
            else:
                # The category that moved furthest the same way as the total.
                sign = 1 if now > before else -1
                driver = max(sorted(set(by_now) | set(by_then)), key=lambda c:
                             sign * (by_now.get(c, 0) - by_then.get(c, 0)))
                text = ("Spending is %s so far this month: %s against %s by "
                        "this day last month, mostly %s (%s vs %s)."
                        % ("up" if sign > 0 else "down", sgd(now), sgd(before),
                           driver, sgd(by_now.get(driver, 0)),
                           sgd(by_then.get(driver, 0))))
            notes.append({"text": text, "route": "/spending"})
    # The account that moved net worth most (Actual month-end history).
    best, best_change = None, 0.0
    for key, d in details.items():
        hist = d.get("history", {})
        vals = hist.get("values_sgd") or hist.get("values") or []
        if len(vals) >= 2:
            change = vals[-1] - vals[-2]
            if abs(change) > abs(best_change):
                best, best_change = key, change
    if best:
        row = next((r for r in model["rows"] if r["key"] == best), None)
        if row:
            notes.append({
                "text": "%s moved your net worth most: %sS$%s vs last "
                        "month." % (row["name"],
                                    "+" if best_change >= 0 else "-",
                                    format(round(abs(best_change)), ",")),
                "route": "/accounts/" + urllib.parse.quote(best)})
    # Benchmark check-up (only when the S&P 500 series is available).
    if benchmark and benchmark.get("available"):
        gap = benchmark["gap"]
        notes.append({
            "text": ("Your investments returned %.1f%% this period; the "
                     "S&P 500 returned %.1f%% — %s by %.1f points.")
                    % (benchmark["portfolio_return"] * 100,
                       benchmark["spx_return"] * 100,
                       "ahead" if gap >= 0 else "behind", abs(gap) * 100),
            "route": "/portfolio"})
    # An annual bill due next month.
    plan = model.get("plan") or {}
    for b in plan.get("bills", []):
        if b.get("kind") == "annual" and (b.get("due") or "").startswith(
                next_month):
            notes.append({
                "text": ("A bill that only comes once a year is due next "
                         "month: %s (S$%s, due %s).")
                        % (b["name"], format(round(b["amount"]), ","),
                           _human_date(b["due"])),
                "route": "/plan"})
            break
    return notes


# --------------------------------------------------------------------------
# Spending ledger (real spending only) and budgets
# --------------------------------------------------------------------------

def _month_key(d):
    return d[:7]


def _shift_month(month, delta):
    y, m = int(month[:4]), int(month[5:7])
    m += delta
    while m < 1:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return "%04d-%02d" % (y, m)


def category_meta(budget_months):
    """{category id: {name, group, is_income}} from budget-month responses."""
    meta = {}
    for bm in (budget_months or {}).values():
        for g in (bm or {}).get("categoryGroups") or []:
            for c in g.get("categories") or []:
                meta[c["id"]] = {"name": c.get("name") or "",
                                 "group": g.get("name") or "",
                                 "is_income": bool(c.get("is_income")
                                                   or g.get("is_income"))}
    return meta


def spending_lines(budget, currency, accounts, transactions, payees,
                   cat_meta, other_budgets, today, funding_accounts=()):
    """Real spending and income lines for one budget.

    Kept: on-budget accounts, categorised lines, split lines one by one.
    Left out: transfers between accounts, starting balances, future dates.
    Lines paid to another configured budget (payee "<name> (<budget>)")
    are kept apart as kind "to_budget": that money is budgeted and spent
    again in the other budget, so it is neither spending nor income here.
    A split whose parent is paid to another budget is such a transfer as a
    whole, whatever payees its lines carry. So is every categorised line of
    a funding account (`funding_accounts`, account keys): an account that
    stands for money held in the other budget, whose real spending is
    booked there.
    """
    on_budget = {a["id"]: a.get("name") or "" for a in accounts
                 if not a.get("offbudget")}
    off_budget = {a.get("name") or "" for a in accounts if a.get("offbudget")}
    suffixes = tuple("(%s)" % b for b in other_budgets)
    funding = {a["id"] for a in accounts
               if "actual:%s:%s" % (budget, a.get("name") or "")
               in set(funding_accounts or ())}
    out = []
    today_s = today.isoformat()
    for t in transactions:
        if t.get("tombstone") or t.get("is_child"):
            continue
        if t.get("account") not in on_budget or t["date"] > today_s:
            continue
        if t.get("starting_balance_flag"):
            continue
        parts = [s for s in (t.get("subtransactions") or [])
                 if not s.get("tombstone")] or [t]
        parent_payee = payees.get(t.get("payee")) or ""
        to_other = bool(suffixes) and (
            parent_payee.endswith(suffixes) or t["account"] in funding)
        for s in parts:
            payee = payees.get(s.get("payee") or t.get("payee")) or \
                t.get("imported_payee") or ""
            if s.get("transfer_id"):
                # Moves to an off-budget account (broker, loan, deposit)
                # are kept so the model can classify them by that account;
                # moves between budget accounts are just shuffling money.
                if payee in off_budget:
                    out.append({
                        "date": t["date"], "budget": budget,
                        "currency": currency,
                        "account": on_budget[t["account"]], "payee": payee,
                        "category": "", "group": "",
                        "notes": s.get("notes") or t.get("notes") or "",
                        "amount": s["amount"] / 100.0,
                        "kind": "transfer_off", "counterpart": payee})
                continue
            cat = cat_meta.get(s.get("category"))
            if suffixes and (payee.endswith(suffixes) or to_other):
                kind = "to_budget"
            elif cat is None:
                kind = "uncategorised"
            elif cat["is_income"]:
                kind = "income"
            else:
                kind = "expense"
            out.append({
                "date": t["date"], "budget": budget, "currency": currency,
                "account": on_budget[t["account"]],
                "payee": payee,
                "category": cat["name"] if cat else "",
                "group": cat["group"] if cat else "",
                "notes": s.get("notes") or t.get("notes") or "",
                "amount": s["amount"] / 100.0, "kind": kind})
    return out


LOAN_REPAYMENTS = "Loan repayments"


def classify_account_transfers(ledger, rows):
    """Give moves to off-budget accounts a meaning from that account's group.

    Investments / Retirement accounts: money put in (or taken out) is
    "invest". Loans: a payment is a commitment under "Loan repayments";
    money borrowed is neither spending nor income ("borrow"). Anything
    else (deposits, lending) stays a plain "transfer". The category on the
    transfer is not used: the owner books loans and brokers alike under
    one investment category.
    """
    info = {(r.get("budget"), r["name"]): (r["group"], r["counted"])
            for r in rows if r["source"] == "Actual"}
    for line in ledger:
        if line["kind"] != "transfer_off":
            continue
        g, counted = info.get((line["budget"], line["counterpart"]),
                              (None, True))
        # An excluded off-budget account that is not a loan is a mirror of
        # holdings tracked in Portfolio Performance (broker, CPF, SRS).
        if g in ("Investments", "Retirement") or (
                not counted and g not in ("Loans", "Credit cards")):
            line["kind"] = "invest"
        elif g == "Loans":
            if line["amount"] < 0:
                line["kind"] = "expense"
                line["category"] = LOAN_REPAYMENTS
                line["group"] = LOAN_REPAYMENTS
            else:
                line["kind"] = "borrow"
        else:
            line["kind"] = "transfer"


def budgeted_by_month(budget_months, cat_meta):
    """{month: {category name: budgeted}} in the budget's currency."""
    out = {}
    for month, bm in (budget_months or {}).items():
        per = out.setdefault(month, {})
        for g in (bm or {}).get("categoryGroups") or []:
            if g.get("is_income"):
                continue
            for c in g.get("categories") or []:
                if c.get("is_income") or c.get("hidden"):
                    continue
                per[c["name"]] = per.get(c["name"], 0.0) + \
                    (c.get("budgeted") or 0) / 100.0
    return out


def attribute_shared(ledger, shared, window_days=31):
    """Effective month of each line for shared-cost categories.

    A repayment (positive line) in a shared category counts in the month
    of the nearest bill (negative line) of that category within the window,
    so rent paid on the 20th and repaid on the 1st nets in one month.
    Returns {id(line): "YYYY-MM"} for moved lines only.
    """
    moved = {}
    if not shared:
        return moved
    bills = {}
    for line in ledger:
        if line["kind"] == "expense" and line["category"] in shared \
                and line["amount"] < 0:
            bills.setdefault((line["budget"], line["category"]), []).append(
                dt.date.fromisoformat(line["date"]))
    for line in ledger:
        if line["kind"] != "expense" or line["category"] not in shared \
                or line["amount"] <= 0:
            continue
        d = dt.date.fromisoformat(line["date"])
        near = [b for b in bills.get((line["budget"], line["category"]), [])
                if abs((b - d).days) <= window_days]
        if near:
            best = min(near, key=lambda b: (abs((b - d).days), b > d))
            if best.strftime("%Y-%m") != line["date"][:7]:
                moved[id(line)] = best.strftime("%Y-%m")
    return moved


# "excluded": money that only funds spending recorded elsewhere (e.g. a
# category that sends money to the other budget, where the real bills are
# booked); it is neither spending nor investment.
RETIREMENT_SCHEMES = ("cpf", "epf", "srs")
SPEND_KINDS = ("variable", "commitment", "investment", "excluded")
KIND_ERROR = "kind must be variable, commitment, investment or excluded"


def group_kind(group, kinds=None):
    """variable / commitment / investment for a category group.

    The owner's choice (config group_kinds) wins; otherwise the group name
    decides: savings and investment goals are investments (left out of
    spending), insurance, debt, loans and fixed costs are commitments, and
    everything else is variable spending.
    """
    chosen = (kinds or {}).get(group)
    if chosen in SPEND_KINDS:
        return chosen
    low = (group or "").lower()
    if any(w in low for w in ("invest", "financial goal", "saving")):
        return "investment"
    if any(w in low for w in ("insurance", "debt", "loan", "fixed",
                              "commitment", "mortgage")):
        return "commitment"
    return "variable"


def merge_categories(ledger, budgets, merge):
    """The ledger and budgets with merged categories renamed.

    merge: {category: category it is counted under}, e.g. two budgets'
    names for the same bill. Pure: returns new lists, never mutates.
    """
    merge = {k: v for k, v in (merge or {}).items()
             if isinstance(k, str) and isinstance(v, str) and k != v}
    if not merge:
        return ledger, budgets
    new_ledger = []
    for line in ledger:
        into = merge.get(line.get("category"))
        new_ledger.append(dict(line, category=into) if into else line)
    new_budgets = []
    for entry in budgets:
        by_month = {}
        for month, cats in (entry[1] or {}).items():
            out = {}
            for name, amount in (cats or {}).items():
                key = merge.get(name, name)
                out[key] = out.get(key, 0.0) + amount
            by_month[month] = out
        rest = list(entry[2:])
        if rest:
            groups = {}
            for name, grp in (rest[0] or {}).items():
                groups.setdefault(merge.get(name, name), grp)
            # the target keeps its own group when it has one
            for name, grp in (rest[0] or {}).items():
                if name not in merge:
                    groups[name] = grp
            rest[0] = groups
        new_budgets.append((entry[0], by_month, *rest))
    return new_ledger, new_budgets


def spending_options(config):
    """Keyword options for spending_projection from the settings file."""
    return {"shared": config.get("shared_categories") or (),
            "kinds": config.get("group_kinds") or {},
            "category_kinds": config.get("category_kinds") or {},
            "merge": config.get("category_merge") or {}}


# The names of the config that are in the answer of GET /api/settings. The rest,
# such as paths and addresses, stays here.
SETTINGS_READ = (
    "groups", "exclude", "retirement", "cpf_accounts", "refresh_mode",
    "checked", "loan_instalments", "loan_ends", "funding_accounts", "mirrors",
    "shared_categories", "group_kinds", "category_kinds", "category_merge",
    "emergency_months", "statement_day", "pay_day", "pay_from")
BILL_READ = (
    "id", "name", "cadence", "due", "first_due", "ends", "amount_native",
    "amount_gross_native", "currency", "amount_from_actual",
    "due_from_actual", "actual", "payer", "handling", "group",
    "shared_repaid", "own_share")


def settings_projection(config, written):
    """What the owner chose and wrote down, for an app that takes it over.

    `written` is what build_model found in the wiki; its pay day wins over
    the config's, as in the plan. A name that is not set is left out.
    """
    written = written or {}
    settings = {k: config[k] for k in SETTINGS_READ
                if config.get(k) is not None}
    if written.get("pay_day"):
        settings["pay_day"] = written["pay_day"]
    forecast = config.get("forecast")
    if isinstance(forecast, dict):
        settings["forecast"] = {
            k: forecast[k] for k in ("annual_contribution", "expected_return")
            if forecast.get(k) is not None}
    return {"settings": settings,
            "bills": [{k: b[k] for k in BILL_READ if k in b}
                      for b in written.get("bills") or ()],
            # Names of bills that look alike and are two, in small letters.
            "separate_bills": sorted(
                sorted(pair) for pair in written.get("separate") or ()),
            "card_fees": written.get("card_fees") or []}


def spending_projection(ledger, budgets, rates, month, today,
                        category="", query="", page=1, months_back=12,
                        shared=(), kinds=None, category_kinds=None,
                        merge=None, show=""):
    """One month of spending in SGD: variable, commitments, investments.

    `month` may also be a year ("2026"): see spending_year. `show` keeps the
    transactions of one kind (a SPEND_KINDS name, "income" or
    "uncategorised"), so the list adds up to that kind's total.

    budgets: [(currency, {month: {category: budgeted}}, {category: group})].
    Each category's group decides its kind (group_kind). Investment lines
    are left out of spending and only reported as "invested". A budget's
    money sent to another budget is taken off its budgeted amount for that
    category, so a ringgit is budgeted only once. Categories in `merge`
    are counted under the category they are merged into; "excluded"
    categories are left out and only listed.
    """
    if re.fullmatch(r"\d{4}", month or ""):
        return spending_year(
            ledger, budgets, rates, month, today, category, query, page,
            shared=shared, kinds=kinds, category_kinds=category_kinds,
            merge=merge, show=show)
    ledger, budgets = merge_categories(ledger, budgets, merge)
    cat_group = {}
    for entry in budgets:
        if len(entry) > 2:
            for name, grp in (entry[2] or {}).items():
                cat_group.setdefault(name, grp)  # first budget wins
    for line in ledger:
        if line.get("kind") == "expense" and line.get("category") \
                and line.get("group"):
            cat_group.setdefault(line["category"], line["group"])

    category_kinds = category_kinds or {}

    def kind_of(name):
        # The owner's choice for one category beats its group.
        if category_kinds.get(name) in SPEND_KINDS:
            return category_kinds[name]
        if name == LOAN_REPAYMENTS and name not in cat_group:
            return "commitment"
        return group_kind(cat_group.get(name, ""), kinds)
    this_month = today.strftime("%Y-%m")
    recent = [_shift_month(this_month, -i) for i in range(months_back)]
    first = min([_month_key(line["date"]) for line in ledger] + recent[-1:])
    months = list(recent)
    while months[-1] > first:
        months.append(_shift_month(months[-1], -1))
    if month not in months:
        month = this_month
    # The chart: the latest months, or the whole year of an older month.
    charted = recent if month in recent else [
        "%s-%02d" % (month[:4], i) for i in range(12, 0, -1)]
    prev = _shift_month(month, -1)

    def sgd(line):
        rate = 1.0 if line["currency"] == "SGD" else rates.get(
            line["currency"])
        return None if rate is None else line["amount"] * rate

    spent, prev_spent, counts = {}, {}, {}
    invested = 0.0
    invested_by_cat = {}
    excluded_by_cat = {}
    prev_to_date = {}  # by category
    # The same day of the previous month (clamped), for a fair comparison
    # while the month is still running.
    cut_day = today.day if month == this_month else 31
    sent, sent_prev = {}, {}
    moved = attribute_shared(ledger, set(shared or ()))
    income = uncat_total = 0.0
    uncat_count = 0
    trend = {m: {"variable": 0.0, "commitment": 0.0} for m in charted}
    for line in ledger:
        v = sgd(line)
        if v is None:
            continue
        m = moved.get(id(line)) or _month_key(line["date"])
        if line["kind"] == "invest":
            if m == month:
                invested += -v
            continue
        if line["kind"] == "expense" and kind_of(line["category"]) == \
                "excluded":
            if m == month:
                excluded_by_cat[line["category"]] = (
                    excluded_by_cat.get(line["category"], 0.0) - v)
            continue
        if line["kind"] == "expense" and kind_of(line["category"]) == \
                "investment":
            if m == month:
                invested += -v
                invested_by_cat[line["category"]] = (
                    invested_by_cat.get(line["category"], 0.0) - v)
            continue
        if line["kind"] == "expense":
            if m in trend:
                trend[m][kind_of(line["category"])] += -v
            if m == month:
                spent[line["category"]] = spent.get(line["category"], 0) - v
                counts[line["category"]] = counts.get(line["category"], 0) + 1
            elif m == prev:
                prev_spent[line["category"]] = (
                    prev_spent.get(line["category"], 0) - v)
                if int(line["date"][8:10]) <= cut_day and kind_of(
                        line["category"]) == "variable":
                    prev_to_date[line["category"]] = (
                        prev_to_date.get(line["category"], 0.0) - v)
        elif line["kind"] == "to_budget" and line["category"] and m == prev:
            key = (line["currency"], line["category"])
            sent_prev[key] = sent_prev.get(key, 0.0) - line["amount"]
            continue
        elif m != month:
            continue
        elif line["kind"] == "income":
            income += v
        elif line["kind"] == "uncategorised":
            uncat_total += -v
            uncat_count += 1
        elif line["kind"] == "to_budget" and line["category"]:
            key = (line["currency"], line["category"])
            sent[key] = sent.get(key, 0.0) - line["amount"]
    # The money for the other budget usually leaves at the month's end:
    # until it has, last month's amount stands in for it.
    sent_currencies = {c for c, _ in sent}
    for key, value in sent_prev.items():
        if key[0] not in sent_currencies:
            sent[key] = value
    budgeted = {}
    for entry in budgets:
        currency, by_month = entry[0], entry[1]
        rate = 1.0 if currency == "SGD" else rates.get(currency)
        if rate is None:
            continue
        for name, amount in (by_month.get(month) or {}).items():
            own = amount - max(0.0, sent.get((currency, name), 0.0))
            if own > 0:
                budgeted[name] = budgeted.get(name, 0.0) + own * rate
    names = {n for n in set(spent) | {n for n, b in budgeted.items()
                                       if b > 0.5}
             if kind_of(n) not in ("investment", "excluded")}
    cats = []
    for name in names:
        cats.append({"name": name, "spent": round(spent.get(name, 0.0), 2),
                     "budgeted": round(budgeted.get(name, 0.0), 2),
                     "prev_spent": round(prev_spent.get(name, 0.0), 2),
                     "count": counts.get(name, 0),
                     "group": cat_group.get(name, ""),
                     "kind": kind_of(name),
                     "kind_set": name in category_kinds})

    def by_kind(d, kind):
        return round(sum(v for n, v in d.items() if kind_of(n) == kind), 2)
    cats.sort(key=lambda c: (-c["spent"], -c["budgeted"], c["name"]))
    # A line is listed in the month it is counted in, under what it counts as.
    lines = []
    for line in ledger:
        if line["kind"] not in ("expense", "income", "uncategorised",
                                "invest"):
            continue
        if (moved.get(id(line)) or _month_key(line["date"])) != month:
            continue
        counts_as = {"expense": kind_of(line["category"]),
                     "invest": "investment"}.get(line["kind"], line["kind"])
        if show and counts_as != show:
            continue
        v = sgd(line)
        lines.append(dict(line, counts_as=counts_as, month=month,
                          sgd=None if v is None else round(v, 2)))
    if category:
        lines = [line for line in lines if line["category"] == category
                 or (category == "__uncategorised__"
                     and line["kind"] == "uncategorised")]
    if query:
        q = query.lower()
        lines = [line for line in lines if q in line["payee"].lower()
                 or q in line["notes"].lower()
                 or q in line["category"].lower()]
    groups_seen = sorted({g for n, g in cat_group.items() if g})
    return {
        "month": month, "months": months,
        # "spent" is variable spending, the figure the owner steers by.
        "spent": by_kind(spent, "variable"),
        "commitments": by_kind(spent, "commitment"),
        "total_spent": round(by_kind(spent, "variable")
                             + by_kind(spent, "commitment"), 2),
        "invested": round(invested, 2),
        "loan_repayments": round(spent.get(LOAN_REPAYMENTS, 0.0), 2),
        "investment_categories": [
            {"name": n, "amount": round(a, 2), "kind": "investment",
             "group": cat_group.get(n, ""), "kind_set": n in category_kinds}
            for n, a in sorted(invested_by_cat.items(),
                               key=lambda kv: -abs(kv[1]))],
        "excluded_categories": [
            {"name": n, "amount": round(a, 2), "kind": "excluded",
             "group": cat_group.get(n, ""), "kind_set": n in category_kinds}
            for n, a in sorted(excluded_by_cat.items(),
                               key=lambda kv: -abs(kv[1]))],
        "merged": {k: v for k, v in (merge or {}).items()
                   if isinstance(k, str) and isinstance(v, str)},
        "prev_spent": by_kind(prev_spent, "variable"),
        "prev_commitments": by_kind(prev_spent, "commitment"),
        "prev_spent_to_date": round(sum(prev_to_date.values()), 2),
        "prev_to_date_by_category": {k: round(v, 2)
                                     for k, v in prev_to_date.items()},
        "month_running": month == this_month,
        "budgeted": by_kind(budgeted, "variable"),
        "budgeted_commitments": by_kind(budgeted, "commitment"),
        "groups": [{"name": g, "kind": group_kind(g, kinds)}
                   for g in groups_seen],
        "income": round(income, 2),
        "uncategorised": {"count": uncat_count,
                          "total": round(uncat_total, 2)},
        "categories": cats,
        "trend": [{"month": m, "spent": round(trend[m]["variable"], 2),
                   "commitments": round(trend[m]["commitment"], 2)}
                  for m in reversed(charted)],
        **_paged_lines(lines, page),
        "category": category, "query": query, "show": show,
        "shared": sorted(shared or ()),
    }


def _paged_lines(lines, page):
    """Newest first, one page of them; page None returns every line."""
    lines = sorted(lines, key=lambda line: (line["date"], line["payee"]),
                   reverse=True)
    total = len(lines)
    pages = max(1, (total + ACTIVITY_PAGE - 1) // ACTIVITY_PAGE)
    at = max(1, min(page or 1, pages))
    return {"transactions": lines if page is None else
            lines[(at - 1) * ACTIVITY_PAGE:at * ACTIVITY_PAGE],
            "total_count": total,
            "listed_total": round(sum(line["sgd"] or 0.0
                                      for line in lines), 2),
            "page": at, "pages": pages}


def spending_year(ledger, budgets, rates, year, today, category="", query="",
                  page=1, **options):
    """A calendar year of spending, in the shape of spending_projection.

    Sums spending_projection month by month, so the year uses exactly the
    monthly rules (merges, kinds, shared costs, money sent to another
    budget). The running month counts its full budget. Months without a
    budget have spending only; `budget_months` says how many had one.

    Averages per month (`avg_month`, `avg_budget_month`, each category's
    `avg`) use only the completed months, since the running month is
    partial; in January, with none completed, they use January so far.
    `avg_basis` names which.
    """
    this_month = today.strftime("%Y-%m")
    first = min([_month_key(line["date"]) for line in ledger] + [this_month])
    years = [str(y) for y in range(today.year, int(first[:4]) - 1, -1)]
    if year not in years:
        year = years[0]
    months = [m for m in ("%s-%02d" % (year, i) for i in range(1, 13))
              if first <= m <= this_month]
    parts = [spending_projection(ledger, budgets, rates, m, today, category,
                                 query, None, **options) for m in months]
    done = [p for p in parts if not p["month_running"]]
    basis = done or parts
    with_budget = [p["budgeted"] for p in basis if p["budgeted"] > 0]

    def total(key, src=parts):
        return round(sum(p[key] for p in src), 2)

    def merged(key, amounts):
        """The categories of every month under `key`, amounts summed."""
        out = {}
        for p in parts:
            for c in p[key]:
                into = out.setdefault(c["name"], dict(
                    c, **{a: 0 for a in amounts}))
                for a in amounts:
                    into[a] = round(into[a] + c[a], 2)
        return sorted(out.values(),
                      key=lambda c: (-abs(c[amounts[0]]), c["name"]))
    cats = merged("categories", ("spent", "budgeted", "count"))
    in_basis = {}
    for p in basis:
        for c in p["categories"]:
            in_basis[c["name"]] = in_basis.get(c["name"], 0.0) + c["spent"]
    for c in cats:
        c.pop("prev_spent", None)
        c["avg"] = round(in_basis.get(c["name"], 0.0) / len(basis), 2)
    cats.sort(key=lambda c: (-c["spent"], -c["budgeted"], c["name"]))
    lines = [line for p in parts for line in p["transactions"]]
    by_month = {p["month"]: p for p in parts}
    out = {k: total(k) for k in (
        "spent", "commitments", "total_spent", "invested", "loan_repayments",
        "budgeted", "budgeted_commitments", "income")}
    out.update({k: parts[-1][k] for k in (
        "merged", "groups", "shared", "category", "query", "show")})
    out.update(_paged_lines(lines, page))
    out.update({
        "month": year, "months": years,
        "month_running": year == this_month[:4],
        "uncategorised": {
            "count": sum(p["uncategorised"]["count"] for p in parts),
            "total": round(sum(p["uncategorised"]["total"]
                               for p in parts), 2)},
        "categories": cats,
        "investment_categories": merged("investment_categories",
                                        ("amount",)),
        "excluded_categories": merged("excluded_categories", ("amount",)),
        "trend": [{"month": m, "spent": p["spent"],
                   "commitments": p["commitments"],
                   "budgeted": p["budgeted"]} for m, p in by_month.items()],
        "budget_months": sum(1 for p in parts if p["budgeted"] > 0),
        "avg_month": round(total("spent", basis) / len(basis), 2),
        "avg_budget_month": round(sum(with_budget) / len(with_budget), 2)
        if with_budget else None,
        "avg_months": len(basis),
        "avg_basis": "completed" if done else "running",
        "avg_from": basis[0]["month"], "avg_to": basis[-1]["month"]})
    return out


# --------------------------------------------------------------------------
# Bills from the wiki (recurring-payments page)
# --------------------------------------------------------------------------

_PLAIN_AMOUNT_RE = re.compile(r"^\d[\d,]*(\.\d+)?$")
_CURRENCY = {"sgd": "SGD", "myr": "MYR", "rm": "MYR"}
_HANDLING = ("manual-pay", "auto-charge-no-action", "auto-charge-watch",
             "auto-charge-record", "not-mine")
_BILL_COLUMNS = ("id", "name", "amount", "currency", "cadence", "due",
                 "payer", "handling", "group", "notes", "actual")
_FROM_ACTUAL = "actual"  # an amount or due cell saying this is read from there
_ENDS_RE = re.compile(r"\bends (\d{4}-\d{2}-\d{2})\b", re.I)
_OWN_SHARE_RE = re.compile(
    r"own share\s+(?:rm|s\$|\$)?\s*([\d][\d,]*(?:\.\d+)?)", re.I)


def _safe_date(y, m, d):
    return dt.date(y, m, min(d, _month_end(y, m).day))


def _add_months(d, n, day):
    y, m = d.year, d.month + n
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return _safe_date(y, m, day)


def _slug_id(raw):
    return re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")


def _norm_name(name):
    return " ".join(name.lower().split())


def parse_confirmed_separate(text):
    """Pairs of bills the owner confirmed are separate bills.

    Reads the ## Confirmed separate bullets of a wiki page: each bullet
    names two bills as `<name A> / <name B> — confirmed separate <date>:
    <why>`. Returns a set of frozensets of the two normalized names, so
    order does not matter and a repeated bullet dedups. A bullet that
    does not match that shape is ignored silently: the pair stays
    flagged, which is the safe direction.
    """
    confirmed = set()
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if section.lower() != "confirmed separate":
            continue
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        low = stripped[2:].lower()
        marker = low.find("confirmed separate")
        if marker < 0:
            continue
        names = stripped[2:][:marker].rstrip("-–—: ").split(" / ")
        if len(names) != 2:
            continue
        a, b = _norm_name(names[0]), _norm_name(names[1])
        if not a or not b:
            continue
        confirmed.add(frozenset((a, b)))
    return confirmed


def outgoing_charges(currency, txns, accounts, payees):
    """Money out of one Actual budget, as plain rows with the names filled in.

    An uncleared row made by a schedule is a forecast, not evidence of a
    charge, so it is left out.
    """
    names = {a["id"]: a.get("name") or "" for a in accounts}
    return [{"date": t["date"], "amount": -t["amount"] / 100,
             "currency": currency, "account": names.get(t["account"], ""),
             "text": "%s %s" % (payees.get(t.get("payee")) or "",
                                t.get("notes") or ""),
             "scheduled": bool(t.get("schedule"))}
            for t in txns
            if t["amount"] < 0 and (t.get("cleared") or not t.get("schedule"))]


def planned_payments(currency, schedules, payees):
    """Active outgoing schedules of one Actual budget as plain rows."""
    out = []
    for s in schedules:
        rule = s.get("date")
        start = rule.get("start") if isinstance(rule, dict) else rule
        if (s.get("completed") or not isinstance(s.get("amount"), (int, float))
                or s["amount"] >= 0 or not start):
            continue
        out.append({"date": start, "amount": -s["amount"] / 100,
                    "currency": currency,
                    "text": "%s %s" % (s.get("name") or "",
                                       payees.get(s.get("payee")) or "")})
    return out


def fetch_schedules(config):
    """planned_payments of every budget; raises when Actual cannot be read."""
    out = []
    for b in config.get("budgets") or []:
        q = urllib.parse.quote(b["id"])
        out += planned_payments(
            b.get("currency", "SGD"),
            _get_json("%s/schedules?budget_id=%s" % (ACTUAL_URL, q)),
            {p["id"]: p.get("name") or "" for p in _get_json(
                "%s/payees?budget_id=%s" % (ACTUAL_URL, q))})
    return out


def bill_in_actual(words, currency, today, charges, schedules):
    """The record of one bill in Actual: its last charge or its schedule.

    A charge that no schedule made came by email or by hand, and counts over
    a schedule. None when nothing matches, or when several schedules do and
    there is no such charge: picking one would be a guess.
    """
    low = words.lower()

    def mine(rows):
        return [r for r in rows
                if r["currency"] == currency and low in r["text"].lower()]

    paid = [c for c in mine(charges) if c["date"] <= today.isoformat()]
    last = max(paid, key=lambda c: c["date"], default=None)
    planned = mine(schedules)
    if last and not last["scheduled"]:
        return last
    if planned:
        return planned[0] if len(planned) == 1 else None
    return last


def parse_structured_bills(text, today, skip=(), include_collect=False,
                           actual=None):
    """Bills from the structured ## Bills table of a wiki page.

    An amount or due cell that says `actual` is read from Actual Budget: the
    row's `actual` column holds the words to find there, and `actual` is a
    (charges, schedules) pair from outgoing_charges and planned_payments.
    An empty amount still means that the bill varies.

    Returns (bills, errors): one dict per kept row, one error string per
    dropped row or defaulted handling value. `due` is the next date, and
    `first_due` the one the cell gives, from which the others are counted.
    Only tables under ## Bills
    whose header carries id, name, amount, currency, cadence, due and
    payer are read; every other table is ignored. A bad row is dropped
    with an error and never takes the rest of the table with it. Rows
    whose name or notes say "collect" are incoming money, not bills; the
    reminders job asks for them with include_collect. A row whose notes say
    `ends YYYY-MM-DD` stops after that date instead of rolling on forever.
    `skip` matches name, id or notes (case-insensitive substring);
    not-mine rows are left out of the cash check — handling only
    steers the reminders job, which reads the wiki directly.
    """
    bills, errors, seen = [], [], set()
    section = ""
    cols = None
    skip_low = [s.lower() for s in skip if s]
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            cols = None
            continue
        if section.lower() != "bills":
            continue
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [c.lower() for c in cells]
        if all(c in low for c in ("id", "name", "amount", "currency",
                                  "cadence", "due", "payer")):
            cols = {name: low.index(name) for name in _BILL_COLUMNS
                    if name in low}
            continue
        if cols is None:
            continue

        def cell(name):
            i = cols.get(name)
            return cells[i] if i is not None and i < len(cells) else ""

        bid = _slug_id(cell("id"))
        name = cell("name").strip(" *`")
        if not bid:
            errors.append("bill row has no id (name %r)" % name)
            continue
        if bid in seen:
            errors.append("duplicate bill id %r" % bid)
            continue
        if not name:
            errors.append("bill %r has no name" % bid)
            continue
        if (not include_collect
                and "collect" in (name + " " + cell("notes")).lower()):
            continue
        if any(s in bid or s in name.lower()
               or s in cell("notes").lower() for s in skip_low):
            continue
        amount_cell, due_cell = cell("amount"), cell("due")
        amount_there, due_there = (c.lower() == _FROM_ACTUAL
                                   for c in (amount_cell, due_cell))
        currency = _CURRENCY.get(cell("currency").lower())
        words = cell("actual").strip("`")
        if amount_there or due_there:
            record = (bill_in_actual(words, currency, today, *actual)
                      if words and actual else None)
            if record is None:
                errors.append(
                    "bill %r: %s" % (bid, (
                        "its `actual` column is empty" if not words
                        else "Actual could not be read" if not actual
                        else "no single match for %r in Actual" % words)))
                continue
            if amount_there:
                amount_cell = "%.2f" % record["amount"]
            if due_there:
                due_cell = record["date"]
        amount = None
        if amount_cell:
            if not _PLAIN_AMOUNT_RE.match(amount_cell):
                errors.append("bill %r amount %r is not a plain number"
                              % (bid, amount_cell))
                continue
            amount = float(amount_cell.replace(",", ""))
        if amount is not None and currency is None:
            errors.append("bill %r has an amount but no explicit currency"
                          % bid)
            continue
        cadence = cell("cadence").lower()
        if cadence not in ("monthly", "quarterly", "annual"):
            errors.append("bill %r has unknown cadence %r"
                          % (bid, cell("cadence")))
            continue
        try:
            anchor = dt.date.fromisoformat(due_cell)
        except ValueError:
            errors.append("bill %r has unparseable due date %r"
                          % (bid, due_cell))
            continue
        step = {"monthly": 1, "quarterly": 3, "annual": 12}[cadence]
        due = anchor
        while due < today:
            due = _add_months(due, step, anchor.day)
        ends_on = _ENDS_RE.search(cell("notes"))
        ends_on = ends_on.group(1) if ends_on else None
        ends = ends_on or "9999-12-31"
        if due.isoformat() > ends:
            seen.add(bid)
            continue
        following = _add_months(due, step, anchor.day).isoformat()
        occurrences = None
        if cadence != "monthly":
            occurrences = []
            occ = due
            while occ <= today + dt.timedelta(days=366):
                if occ.isoformat() <= ends:
                    occurrences.append(occ.isoformat())
                occ = _add_months(occ, step, anchor.day)
        payer = cell("payer")
        handling = cell("handling").lower() or "manual-pay"
        if handling not in _HANDLING:
            errors.append("bill %r has unknown handling %r; manual-pay"
                          % (bid, cell("handling")))
            handling = "manual-pay"
        seen.add(bid)
        notes = cell("notes")
        own_share = False
        gross = amount
        share_match = _OWN_SHARE_RE.search(notes) if amount is not None else None
        if share_match:
            own_share = True
            amount = float(share_match.group(1).replace(",", ""))
        bill = {
            "id": bid, "name": name, "cadence": cadence,
            "due": due.isoformat(), "approx_date": False,
            "first_due": anchor.isoformat(), "ends": ends_on,
            "amount_from_actual": amount_there, "due_from_actual": due_there,
            "next_due": following if following <= ends else None,
            "amount_native": amount, "currency": currency,
            "paid_by_cpf": "medisave" in payer.lower()
            or "cpf" in payer.lower(),
            "section": section, "payer": payer, "handling": handling,
            "group": cell("group").strip() or "Other",
            "shared_repaid": "shared-repaid" in notes.lower(),
            "own_share": own_share,
            "actual": words,
            "notes": notes}
        if own_share:
            bill["amount_gross_native"] = gross
        if occurrences is not None:
            bill["occurrences"] = occurrences
        bills.append(bill)
    return bills, errors


def return_index(values, flows):
    """Time-weighted return index (starts at 100) from month-end values.

    Each month's return leaves out the money added that month (modified
    Dietz: flows assumed mid-month), so deposits do not count as gains.
    A month starting from (near) nothing has no return.
    """
    index = [100.0]
    for i in range(1, len(values)):
        v0, v1, f = values[i - 1], values[i], flows[i]
        base = v0 + f / 2.0
        r = (v1 - v0 - f) / base if base > 1.0 else 0.0
        index.append(round(index[-1] * (1 + r), 4))
    return index


def month_end_networth(rows, details, labels, pp_history, exclude, rates):
    """Net worth at each month-end: Actual balances plus PP values.

    Uses today's exchange rates throughout, like the Actual trend. Adds a
    month-end "history" to each PP row's details. Returns None when
    Portfolio Performance sent no history (older pp-cli), so the page can
    say the line is incomplete instead of drawing a wrong one.
    """
    if not pp_history or not labels:
        return None
    by_month = {p["date"][:7]: p for p in pp_history}
    totals = []
    pp_series = {}
    pp_flows = {}
    for i, label in enumerate(labels):
        total = 0.0
        for r in rows:
            if r["source"] == "Actual" and r["counted"]:
                vals = (details.get(r["key"], {}).get("history") or {}).get(
                    "values_sgd") or []
                if i < len(vals):
                    total += vals[i]
        point = by_month.get(label[:7]) or {}
        for kind, prefix in (("portfolios", "pp-portfolio:"),
                             ("accounts", "pp:")):
            for name, values in (point.get(kind) or {}).items():
                key = prefix + name
                value, _ = to_sgd(values, rates)
                pp_series.setdefault(key, [0.0] * len(labels))[i] = value
                if key not in exclude:
                    total += value
            for name, values in ((point.get("flows") or {}).get(kind)
                                 or {}).items():
                flow, _ = to_sgd(values, rates)
                pp_flows.setdefault(prefix + name, [0.0] * len(labels))[i] = flow
        totals.append(round(total, 2))
    for key in set(pp_series) | set(pp_flows):
        values = pp_series.get(key) or [0.0] * len(labels)
        d = details.setdefault(key, {})
        d["history"] = {"labels": labels, "values": values,
                        "values_sgd": values}
        if key in pp_flows:
            d["history"]["flows_sgd"] = pp_flows[key]
    return {"labels": labels, "values": totals}


def build_model(config, actual_data, pp_status, today, errors=(),
                wiki_text=None, wiki_mirrors_text=None, ecb=None,
                wiki_cards_text=None, statement_ends=None, schedules=None):
    """Combine both sources into (overview model, per-account details).

    actual_data: [(budget, currency, accounts, transactions, payees,
                   categories?)]
    pp_status: pp-status response or None when unavailable.
    ecb: (rates, as_of) from get_ecb_rates, or None; when given, the ECB
    rates overlay the merged rates and model["fx_as_of"] is the ECB
    reference date, else model["fx_as_of"] is None.
    statement_ends: {account id: date} from statement_ends(), or None.
    schedules: planned payments from fetch_schedules(), or None when unread.
    """
    fresh_days = int(config.get("fresh_days", 30))
    stale_days = int(config.get("stale_days", 90))
    # Accounts go stale after the owner's limit; prices keep the two above.
    limit = parse_stale_after(wiki_mirrors_text)
    account_days = (limit, limit) if limit else (fresh_days, stale_days)
    exclude = set(config.get("exclude", []))
    groups_cfg = config.get("groups", {})
    group_labels = config.get("group_labels") or {}
    scheme_by_key = {}
    for scheme, keys in (config.get("retirement") or {}).items():
        for k in keys or []:
            scheme_by_key[k] = scheme
    cpf_sub_by_key = {}
    for sub, keys in (config.get("cpf_accounts") or {}).items():
        for k in keys or []:
            cpf_sub_by_key[k] = sub
    rates = dict((pp_status or {}).get("summary", {}).get("fx_rates_used")
                 or {})
    rates.update(config.get("fx_fallback", {}))
    fx_as_of = None
    if ecb is not None:
        rates.update(ecb[0])
        fx_as_of = ecb[1]
    errors = list(errors)
    rows, details, month_labels = [], {}, []
    ledger, budgets = [], []
    budget_ids = [e[0] for e in actual_data]
    for entry in actual_data:
        budget, currency, accounts, txns = entry[:4]
        payees = entry[4] if len(entry) > 4 else {}
        categories = entry[5] if len(entry) > 5 else {}
        budget_months = entry[6] if len(entry) > 6 else {}
        meta = category_meta(budget_months)
        ledger.extend(spending_lines(
            budget, currency, accounts, txns, payees, meta,
            [b for b in budget_ids if b != budget], today,
            config.get("funding_accounts") or ()))
        budgets.append((currency, budgeted_by_month(budget_months, meta),
                        {c["name"]: c["group"] for c in meta.values()
                         if not c["is_income"]}))
        brows, bdetails, month_labels = actual_rows(
            budget, currency, accounts, txns, today, TREND_MONTHS, payees,
            categories, statement_ends)
        for r in brows:
            r["values"] = {currency: r["balance"]}
        rows.extend(brows)
        details.update(bdetails)
    if pp_status is not None:
        prows, pdetails = pp_rows(pp_status)
        rows.extend(prows)
        details.update(pdetails)
    missing_fx = set()
    for r in rows:
        r["sgd"], miss = to_sgd(r["values"], rates)
        missing_fx.update(miss)
        r["counted"] = r["key"] not in exclude
        r["group"] = groups_cfg.get(r["key"]) or default_group(r)
        r["display_group"] = group_labels.get(r["group"], r["group"])
        r["scheme"] = (scheme_by_key.get(r["key"])
                       if r["group"] == "Retirement" else None)
        # CPF sub-account (oa/sa/medisave/ia) only when the row is a CPF
        # scheme row and its key is mapped; never guessed from a total.
        r["cpf_sub"] = (cpf_sub_by_key.get(r["key"])
                        if r["scheme"] == "cpf" else None)
        r["refresh_mode"] = refresh_mode(r, config)
        if r["source"] == "Actual":
            r["fresh"] = actual_freshness(r, config, today, *account_days)
        else:
            basis = r["price_date"] or r["last_activity"]
            checked = _valid_date((config.get("checked") or {}).get(r["key"]))
            # The daily sync compares broker cash; a match is a check too.
            synced = _valid_date((r.get("cash_check") or {}).get("matched_on"))
            if r.get("kind") != "portfolio":
                basis = max((d for d in (basis, checked, synced) if d), default=None)
            r["fresh"] = freshness(basis, today, *(
                (fresh_days, stale_days) if r.get("kind") == "portfolio" else account_days))
        r["action"] = refresh_action(r, config, today)
    if missing_fx:
        errors.append("No exchange rate for %s; those amounts are left out."
                      % ", ".join(sorted(missing_fx)))
    for key, d in details.items():
        row = next(r for r in rows if r["key"] == key)
        rate = rates.get(row["currency"], 1.0 if row.get("currency") == "SGD"
                         else None) if row["source"] == "Actual" else None
        if "history" in d and rate is not None:
            d["history"]["values_sgd"] = [v * rate
                                          for v in d["history"]["values"]]
        for h in d.get("holdings", []):
            r_ = 1.0 if h["currency"] == "SGD" else rates.get(h["currency"])
            h["value_sgd"] = None if r_ is None else h["value"] * r_
    groups = {}
    for r in rows:
        if r["counted"]:
            groups[r["group"]] = groups.get(r["group"], 0.0) + r["sgd"]
    networth_trend = month_end_networth(rows, details, month_labels,
                                        (pp_status or {}).get("history"),
                                        exclude, rates)
    trend_investments = None
    if networth_trend:
        inv = [0.0] * len(month_labels)
        for r in rows:
            if r["counted"] and r["group"] == "Investments":
                vals = (details.get(r["key"], {}).get("history") or {}).get(
                    "values_sgd") or []
                for i, v in enumerate(vals[:len(inv)]):
                    inv[i] += v
        flows = [0.0] * len(month_labels)
        have_flows = False
        for r in rows:
            if not (r["counted"] and r["group"] == "Investments"):
                continue
            hist = details.get(r["key"], {}).get("history") or {}
            if r["source"] == "Actual":
                # Actual investment accounts: every change counts as money
                # added (no return is assumed for them).
                vals = hist.get("values_sgd") or []
                for i in range(1, min(len(vals), len(flows))):
                    flows[i] += vals[i] - vals[i - 1]
            elif "flows_sgd" in hist:
                have_flows = True
                for i, f in enumerate(hist["flows_sgd"][:len(flows)]):
                    flows[i] += f
        trend_investments = {"labels": month_labels,
                             "values": [round(v, 2) for v in inv]}
        if have_flows:
            trend_investments["flows"] = [round(f, 2) for f in flows]
            trend_investments["index"] = return_index(inv, flows)
    total = sum(groups.values())
    trend = [0.0] * len(month_labels)
    for r in rows:
        if r["source"] == "Actual" and r["counted"]:
            hist = details.get(r["key"], {}).get("history", {})
            for i, v in enumerate(hist.get("values_sgd") or []):
                trend[i] += v
    mirror_tol = parse_mirror_tolerance(wiki_mirrors_text)
    if (wiki_mirrors_text and mirror_tol is None
            and (config.get("mirrors") or config.get("checks"))):
        # Mirrors page read but the bullet is gone or changed shape: say
        # so, never fall back to a literal copy. No mirrors page at all
        # (page unreadable) leaves mirrors unmarked, as with the bills.
        errors.append("Could not read the mirror tolerance from the wiki page.")
    checks = []
    by_key = {r["key"]: r for r in rows}
    for c in config.get("checks", []):
        a_keys = list(c.get("a", []))
        b_keys = list(c.get("b", []))
        if "pp:Loan" in a_keys or "pp:Loan" in b_keys:
            # Same derivation as the pp:Loan mirror (#490); config lists
            # for this check go stale when loan accounts are added.
            # Non-loan-like companions on the replaced side are preserved.
            orig_a, orig_b = a_keys, b_keys
            derived = loan_mirror_sources(rows)
            if "pp:Loan" in orig_b:
                a_keys = derived + [k for k in orig_a
                                    if k in by_key and k not in derived
                                    and not _loan_like(by_key.get(k))]
            if "pp:Loan" in orig_a:
                b_keys = derived + [k for k in orig_b
                                    if k in by_key and k not in derived
                                    and not _loan_like(by_key.get(k))]
        missing = [k for k in a_keys + b_keys if k not in by_key]
        a = sum(by_key[k]["sgd"] for k in a_keys if k in by_key)
        b = sum(by_key[k]["sgd"] for k in b_keys if k in by_key)
        diff = a - b
        tolerance = (max(mirror_tol[0], mirror_tol[1] * max(abs(a), abs(b)))
                     if mirror_tol else 0.0)
        ok = abs(diff) <= tolerance and not missing
        expected = None
        if not ok and not missing:
            if any(k.startswith("pp-portfolio:") for k in a_keys + b_keys):
                expected = "market"
            else:
                def curs(keys):
                    return {cur for k in keys if k in by_key
                            for cur in (by_key[k].get("values") or {})}
                ca, cb = curs(a_keys), curs(b_keys)
                if ca and cb and ca.isdisjoint(cb):
                    expected = "fx"
        checks.append({"label": c.get("label", ""), "a": a, "b": b,
                       "a_keys": a_keys, "b_keys": b_keys,
                       "diff": diff, "ok": ok, "missing": missing,
                       "drift": expected == "market", "expected": expected})
    covered = {(tuple(sorted(c["a_keys"])), tuple(sorted(c["b_keys"])))
               for c in checks}
    for c in compare_mirrors(rows, config.get("mirrors"), mirror_tol):
        pair = (tuple(sorted(c["a_keys"])), tuple(sorted(c["b_keys"])))
        if pair not in covered and pair[::-1] not in covered:
            checks.append(c)
    wiki_bills = []
    bill_errors = []
    if wiki_text:
        try:
            wiki_bills, bill_errors = parse_structured_bills(
                wiki_text, today, config.get("bill_skip") or (),
                actual=None if schedules is None else (
                    [c for entry in actual_data for c in outgoing_charges(
                        entry[1], entry[3], entry[2], entry[4])],
                    schedules))
        except Exception:  # noqa: BLE001 - bills are optional
            errors.append("Could not read bills from the wiki page.")
    confirmed = (parse_confirmed_separate(wiki_text) if wiki_text else ())
    wiki_pay_day = parse_pay_day(wiki_text) if wiki_text else None
    if wiki_pay_day:
        config = {**config, "pay_day": wiki_pay_day}
    card_fees = []
    if wiki_cards_text:
        try:
            card_fees = parse_card_fees(wiki_cards_text, today, rates)
        except Exception:  # noqa: BLE001 - card fees are optional
            errors.append("Could not read card annual fees from the wiki page.")
    plan = compute_bills(rows, config, today, wiki_bills, rates,
                         confirmed_separate=confirmed, ledger=ledger,
                         card_fees=card_fees)
    classify_account_transfers(ledger, rows)
    details["__spending__"] = {"ledger": ledger, "budgets": budgets,
                               "rates": rates}
    details["__settings__"] = {"pay_day": wiki_pay_day, "bills": wiki_bills,
                               "card_fees": card_fees,
                               "separate": confirmed}
    model = {
        "as_of": today.isoformat(),
        "total": total,
        "groups": groups,
        "group_display": {g: group_labels.get(g, g)
                          for g in set(list(groups) + ASSET_GROUPS
                                       + LIABILITY_GROUPS)},
        "asset_groups": ASSET_GROUPS,
        "liability_groups": LIABILITY_GROUPS,
        "rows": rows,
        "checks": checks,
        "plan": plan,
        "trend_actual": {"labels": month_labels, "values": trend},
        "trend_networth": networth_trend,
        "trend_investments": trend_investments,
        "dividends_ytd": {cc: round(v, 2) for cc, v in
                          ((pp_status or {}).get("dividends_ytd") or {}).items()},
        "dividends_ytd_year": (pp_status or {}).get("dividends_ytd_year") or today.year,
        "dividends_ytd_sgd": _dividends_ytd_sgd(pp_status, rates),
        "groups_all": GROUPS_ALL,
        "shared_categories": sorted(config.get("shared_categories") or []),
        "loan_instalments": config.get("loan_instalments") or {},
        "loan_ends": config.get("loan_ends") or {},
        "funding_accounts": config.get("funding_accounts") or [],
        "mirrors": config.get("mirrors") or {},
        "checked": config.get("checked") or {},
        "fx": rates,
        "fx_as_of": fx_as_of,
        "configured": bool(config),
        "complete": pp_status is not None and not errors,
        "errors": errors,
        "bill_errors": bill_errors,
        "fresh_days": fresh_days,
        "stale_days": stale_days,
        "friday_app_url": config.get("friday_app_url") or "",
        "friday_web_url": config.get("friday_web_url") or "",
        "app_links": config.get("app_links") or {},
    }
    return model, details


def record_snapshot(path, model):
    """Keep one snapshot per day (the latest wins); only complete models."""
    history = load_history(path)
    if not model["complete"]:
        return history
    history = [h for h in history if h.get("date") != model["as_of"]]
    history.append({"date": model["as_of"], "total": round(model["total"], 2),
                    "groups": {k: round(v, 2)
                               for k, v in model["groups"].items()}})
    history.sort(key=lambda h: h["date"])
    history = history[-HISTORY_MAX:]
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".history-")
    with os.fdopen(fd, "w") as f:
        json.dump(history, f)
    os.replace(tmp, path)
    return history


def load_history(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


# --------------------------------------------------------------------------
# I/O
# --------------------------------------------------------------------------

def load_config():
    try:
        with open(CONFIG) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _get_json(url, data=None):
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.load(resp)


def _atomic_write_json(path, data):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".networth-")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _read_config_strict():
    """Config for a write: {} when the file is missing.

    Raises ValueError when the file is present but is not a valid JSON
    object — writing over it would destroy the rest of the config.
    """
    try:
        with open(CONFIG) as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise ValueError("config unreadable")
    if not isinstance(data, dict):
        raise ValueError("config unreadable")
    return data


def mirror_entry(value):
    """A mirrors config value as {"of": [keys], "note": str, "why": str}.

    Older values are a list of keys or a plain note string.
    """
    if isinstance(value, list):
        return {"of": list(value), "note": "", "why": ""}
    if isinstance(value, str):
        return {"of": [], "note": value, "why": ""}
    if isinstance(value, dict):
        of = value.get("of")
        return {"of": list(of) if isinstance(of, list) else [],
                "note": value.get("note") if isinstance(
                    value.get("note"), str) else "",
                "why": value.get("why") if isinstance(
                    value.get("why"), str) else ""}
    return {"of": [], "note": "", "why": ""}


def loan_mirror_sources(rows):
    """Actual SGD loan accounts that pp:Loan copies (#490).

    Derived from row fields, never the config mirror/check lists: those go
    stale whenever a loan account is added. Proxy for the PP sync's
    JEV-decided set (see docs/plans/490): SGD, off-budget, negative.
    """
    return [r["key"] for r in rows
            if r.get("source") == "Actual" and r.get("currency") == "SGD"
            and r.get("offbudget") and (r.get("balance") or 0) < 0]


def _loan_like(row):
    """Actual off-budget account of any currency/balance (companion filter, #490)."""
    return bool(row) and row.get("source") == "Actual" and row.get("offbudget")


def parse_stale_after(wiki_text):
    """Days without a statement or check before an account is stale, from the
    **Stale after** bullet of the wiki networth-mirrors page; None if absent."""
    m = re.search(r"\*\*Stale after:\*\*\s*(\d+)\s*days", wiki_text or "")
    return int(m.group(1)) if m and int(m.group(1)) else None


def parse_mirror_tolerance(wiki_text):
    """(floor SGD, share, fx share) from the wiki page
    entities/accounts/networth-mirrors.md (**Mirror tolerance** bullet):
    "differences within max(S$<floor>, <pct>%) are fine; a copy kept in
    another currency may drift by up to <fx>%". No-hardcode
    (friday-os#93): the wiki page is the sole source for these values.
    None when the bullet or its numbers cannot be read."""
    if not wiki_text:
        return None
    anchor = wiki_text.find("Mirror tolerance")
    if anchor < 0:
        return None
    window = wiki_text[anchor:anchor + 400]
    base = re.search(r"max\(S\$([\d.,]+),\s*([\d.]+)%\)", window)
    fx = re.search(r"up to ([\d.]+)%", window)
    if not base or not fx:
        return None
    return (float(base.group(1).replace(",", "")), float(base.group(2)) / 100,
            float(fx.group(1)) / 100)


def compare_mirrors(rows, mirrors, tolerance=None):
    """Set row["mirror"] on mirrored rows and row["mirrored_by"] on the
    accounts they copy, comparing the two balances.

    tolerance is the (floor SGD, share, fx share) triple from
    parse_mirror_tolerance (wiki entities/accounts/networth-mirrors.md,
    the sole source — friday-os#93); None (wiki bullet unreadable)
    compares nothing and returns no checks, so no mirror is ever judged
    by a literal copy of the owner policy.

    The comparison is in the mirror's own currency when it and every
    account it copies share one currency, else in SGD. Differences
    within the tolerance are fine; a copy in another currency (one
    currency against one other) may drift by up to the fx share with
    the exchange rate. A mirror out of tolerance that copies only PP securities
    portfolios (keys starting "pp-portfolio:") with nothing missing is
    price drift: info and the check carry drift True, but ok stays False
    so the monthly mirror review still judges it. Returns the comparisons
    as checks. Out-of-tolerance mirrors with nothing missing also carry
    `expected`: "market" when any target is a pp-portfolio (prices moved),
    else "fx" for a cross-currency copy beyond its fx allowance, else None
    (a real mismatch: same-currency cash/balance copies). Market wins over
    fx when both apply; ok or missing mirrors always carry expected None.
    """
    by_key = {r["key"]: r for r in rows}
    checks = []
    for r in rows:
        r.setdefault("mirrored_by", [])
    if tolerance is None:
        return checks
    floor_sgd, pct, fx_pct = tolerance
    for key, value in (mirrors or {}).items():
        r = by_key.get(key)
        if r is None:
            continue
        m = mirror_entry(value)
        if key == "pp:Loan":
            # Derived, not config-listed (#490): new loan accounts included
            # automatically; the stale config list would mismatch forever.
            # Non-loan-like config companions are preserved.
            derived = loan_mirror_sources(rows)
            companions = [k for k in m["of"]
                          if k in by_key and k not in derived
                          and not _loan_like(by_key.get(k))]
            m = dict(m, of=derived + companions)
        targets = [by_key[k] for k in m["of"] if k in by_key]
        missing = [k for k in m["of"] if k not in by_key]
        info = dict(m, missing=missing, currency=None, value=None,
                    target=None, diff=None, fx=False, drift=False,
                    expected=None,
                    ok=False if missing else None)
        if targets:
            for t in targets:
                t["mirrored_by"].append(key)
            own = list(r.get("values") or {})
            cur = own[0] if len(own) == 1 and all(
                list(t.get("values") or {}) == own for t in targets) else None
            # A copy kept in one currency of money held in one other
            # currency (an SGD copy of a ringgit loan) drifts with the
            # exchange rate until it is revalued; the fx share allows for that.
            target_curs = {c for t in targets for c in (t.get("values") or {})}
            fx = (cur is None and len(own) == 1 and len(target_curs) == 1
                  and all(len(t.get("values") or {}) == 1 for t in targets))
            if cur:
                a = r["values"][cur]
                b = sum(t["values"][cur] for t in targets)
                rate = abs(r["sgd"] / a) if a else 1.0
            else:
                cur, a, b, rate = "SGD", r["sgd"], sum(
                    t["sgd"] for t in targets), 1.0
            diff = a - b
            share = fx_pct if fx else pct
            tolerance = max(floor_sgd / (rate or 1.0),
                            share * max(abs(a), abs(b)))
            ok = abs(diff) <= tolerance and not missing
            drift = (not ok and not missing and bool(targets)
                     and all(k.startswith("pp-portfolio:")
                             for k in m["of"]))
            expected = None
            if not ok and not missing and targets:
                if any(k.startswith("pp-portfolio:") for k in m["of"]):
                    expected = "market"
                elif fx:
                    expected = "fx"
            info.update(currency=cur, value=round(a, 2), target=round(b, 2),
                        diff=round(diff, 2), ok=ok, fx=fx, drift=drift,
                        expected=expected)
            checks.append({"label": "Mirror: %s" % r["name"],
                           "a": r["sgd"],
                           "b": sum(t["sgd"] for t in targets),
                           "a_keys": [key], "b_keys": m["of"],
                           "diff": r["sgd"] - sum(t["sgd"] for t in targets),
                           "ok": ok, "missing": missing, "drift": drift,
                           "expected": expected})
        elif key == "pp:Loan" and any((r.get("values") or {}).values()):
            # Derived set empty while PP Loan is nonzero (#490): stay red
            # instead of silently dropping the check.
            info["ok"] = False
            checks.append({"label": "Mirror: %s" % r["name"], "a": r["sgd"],
                           "b": 0.0, "a_keys": [key], "b_keys": [],
                           "diff": r["sgd"], "ok": False,
                           "missing": [], "drift": False, "expected": None})
        elif missing:
            checks.append({"label": "Mirror: %s" % r["name"], "a": r["sgd"],
                           "b": 0.0, "a_keys": [key], "b_keys": m["of"],
                           "diff": r["sgd"], "ok": False,
                           "missing": missing, "drift": False,
                           "expected": None})
        r["mirror"] = info
    return checks


def apply_settings_update(config, payload, known_keys=None):
    """New config with one app setting changed. Pure; raises ValueError.

    payload forms:
      {"action": "account", "key": K, "group"?: G, "counted"?: bool,
       "refresh_mode"?: "statement"|"manual"|"auto"|null,
       "scheme"?: "cpf"|"epf"|"srs"|null}
      {"action": "mirror", "key": K, "of"?: [keys]|note|null,
       "note"?: str, "why"?: str}
      {"action": "shared_category", "name": N, "shared": bool}
      {"action": "insights", "emergency_months"?: n}
      {"action": "category_kind", "name": N,
       "kind": "variable"|"commitment"|"investment"|null}
      {"action": "group_kind", "group": G,
       "kind": "variable"|"commitment"|"investment"|null}
    known_keys, when given, limits account keys to accounts that exist.
    """
    if not isinstance(payload, dict):
        raise ValueError("object expected")
    action = payload.get("action")
    new = dict(config)
    if action == "account":
        key = payload.get("key")
        if not isinstance(key, str) or not key or len(key) > 300:
            raise ValueError("key required")
        if known_keys is not None and key not in known_keys:
            raise ValueError("unknown account")
        extra = set(payload) - {"action", "key", "group", "counted",
                                "refresh_mode", "instalment", "checked",
                                "ends_on", "scheme"}
        for field, store_key in (("checked", "checked"),
                                 ("ends_on", "loan_ends")):
            if field not in payload:
                continue
            v = payload[field]
            dates = dict(new.get(store_key) or {})
            if v is None:
                dates.pop(key, None)
            else:
                try:
                    if not isinstance(v, str) or len(v) != 10:
                        raise ValueError
                    dt.date.fromisoformat(v)
                except ValueError:
                    raise ValueError("%s must be a date (YYYY-MM-DD)" % field)
                dates[key] = v
            new[store_key] = dates
        if extra:
            raise ValueError("unknown field: %s" % sorted(extra)[0])
        if "group" in payload:
            g = payload["group"]
            groups = dict(new.get("groups") or {})
            if g is None:
                groups.pop(key, None)
            elif g in GROUPS_ALL:
                groups[key] = g
            else:
                raise ValueError("unknown group")
            new["groups"] = groups
        if "counted" in payload:
            c = payload["counted"]
            if not isinstance(c, bool):
                raise ValueError("counted must be true or false")
            exclude = [k for k in (new.get("exclude") or []) if k != key]
            if not c:
                exclude.append(key)
            new["exclude"] = exclude
        if "scheme" in payload:
            sch = payload["scheme"]
            if sch is not None and sch not in RETIREMENT_SCHEMES:
                raise ValueError("scheme must be one of %s"
                                 % ", ".join(RETIREMENT_SCHEMES))
            retirement = {k: [x for x in (v or []) if x != key]
                          for k, v in (new.get("retirement") or {}).items()}
            if sch:
                retirement.setdefault(sch, []).append(key)
            new["retirement"] = retirement
        if "instalment" in payload:
            v = payload["instalment"]
            inst = dict(new.get("loan_instalments") or {})
            if v is None:
                inst.pop(key, None)
            elif (isinstance(v, bool) or not isinstance(v, (int, float))
                  or not math.isfinite(v) or not 0 <= v <= 1e7):
                raise ValueError("instalment must be a number >= 0")
            else:
                inst[key] = v
            new["loan_instalments"] = inst
        if "refresh_mode" in payload:
            m = payload["refresh_mode"]
            modes = dict(new.get("refresh_mode") or {})
            if m is None:
                modes.pop(key, None)
            elif m in REFRESH_MODES:
                modes[key] = m
            else:
                raise ValueError("unknown refresh mode")
            new["refresh_mode"] = modes
        return new
    if action == "shared_category":
        name = payload.get("name")
        if not isinstance(name, str) or not name or len(name) > 120:
            raise ValueError("name required")
        if not isinstance(payload.get("shared"), bool):
            raise ValueError("shared must be true or false")
        cats = [c for c in (new.get("shared_categories") or []) if c != name]
        if payload["shared"]:
            cats.append(name)
        new["shared_categories"] = sorted(cats)
        return new
    if action == "group_kind":
        group = payload.get("group")
        kind = payload.get("kind")
        if not isinstance(group, str) or not group or len(group) > 120:
            raise ValueError("group required")
        if kind not in SPEND_KINDS and kind is not None:
            raise ValueError(KIND_ERROR)
        kinds = dict(new.get("group_kinds") or {})
        if kind is None:
            kinds.pop(group, None)
        else:
            kinds[group] = kind
        new["group_kinds"] = kinds
        return new
    if action == "category_kind":
        name = payload.get("name")
        kind = payload.get("kind")
        if not isinstance(name, str) or not name or len(name) > 120:
            raise ValueError("name required")
        if kind not in SPEND_KINDS and kind is not None:
            raise ValueError(KIND_ERROR)
        kinds = dict(new.get("category_kinds") or {})
        if kind is None:
            kinds.pop(name, None)
        else:
            kinds[name] = kind
        new["category_kinds"] = kinds
        return new
    if action == "mirror":
        # {"key", "of": [keys] | "note" | null, "note"?, "why"?}
        key, of = payload.get("key"), payload.get("of")
        if not isinstance(key, str) or not key or len(key) > 200:
            raise ValueError("key required")
        if key == "pp:Loan" and "of" in payload:
            raise ValueError("pp:Loan sources are derived (#490); edit not accepted")
        extra = set(payload) - {"action", "key", "of", "note", "why"}
        if extra:
            raise ValueError("unknown field: %s" % sorted(extra)[0])
        if of is not None and not (
                (isinstance(of, str) and 0 < len(of) <= 200) or
                (isinstance(of, list) and 0 < len(of) <= 10 and all(
                    isinstance(k, str) and 0 < len(k) <= 200 and k != key
                    for k in of))):
            raise ValueError("of must be account keys or a short note")
        for field in ("note", "why"):
            v = payload.get(field)
            if v is not None and not (isinstance(v, str) and len(v) <= 300):
                raise ValueError("%s must be text up to 300 characters"
                                 % field)
        mirrors = dict(new.get("mirrors") or {})
        entry = mirror_entry(mirrors.get(key))
        if "of" in payload:
            if isinstance(of, str):
                entry["of"], entry["note"] = [], of
            else:
                entry["of"] = list(of or [])
        for field in ("note", "why"):
            if field in payload:
                entry[field] = (payload[field] or "").strip()
        if not (entry["of"] or entry["note"] or entry["why"]):
            mirrors.pop(key, None)
        else:
            mirrors[key] = {k: v for k, v in entry.items() if v}
        new["mirrors"] = mirrors
        return new
    if action == "funding_account":
        key, on = payload.get("key"), payload.get("funding")
        if not isinstance(key, str) or not key.startswith("actual:") \
                or len(key) > 200:
            raise ValueError("key must be an Actual account key")
        if not isinstance(on, bool):
            raise ValueError("funding must be true or false")
        keys = [k for k in (new.get("funding_accounts") or []) if k != key]
        if on:
            keys.append(key)
        new["funding_accounts"] = sorted(keys)
        return new
    if action == "category_merge":
        name, into = payload.get("name"), payload.get("into")
        if not isinstance(name, str) or not name or len(name) > 120:
            raise ValueError("name required")
        if into is not None and (not isinstance(into, str) or not into
                                 or len(into) > 120 or into == name):
            raise ValueError("into must be another category")
        merge = dict(new.get("category_merge") or {})
        if into is None:
            merge.pop(name, None)
        else:
            if name in merge.values():
                raise ValueError("%s already has categories merged into it"
                                 % name)
            if into in merge:
                raise ValueError("%s is itself merged into %s"
                                 % (into, merge[into]))
            merge[name] = into
        new["category_merge"] = merge
        return new
    if action == "insights":
        months = payload.get("emergency_months")
        if (isinstance(months, bool) or not isinstance(months, (int, float))
                or not math.isfinite(months) or not 0 <= months <= 36):
            raise ValueError("emergency_months must be 0 to 36")
        new["emergency_months"] = months
        return new
    raise ValueError("unknown action")


def apply_forecast_update(config, payload):
    """New config with only the forecast keys from payload applied.

    Pure function: returns a new dict, never mutates its input. Raises
    ValueError on an unknown key, an empty payload, or a value that is
    not a finite number in range.
    """
    if not isinstance(payload, dict):
        raise ValueError("object expected")
    if not payload:
        raise ValueError("nothing to save")
    for key in payload:
        if key not in ("annual_contribution", "expected_return"):
            raise ValueError("unknown key: %s" % key)
    if "annual_contribution" in payload:
        c = payload["annual_contribution"]
        if (isinstance(c, bool) or not isinstance(c, (int, float))
                or not math.isfinite(c) or c < 0):
            raise ValueError("annual_contribution must be a number >= 0")
    if "expected_return" in payload:
        r = payload["expected_return"]
        if (isinstance(r, bool) or not isinstance(r, (int, float))
                or not math.isfinite(r) or not -1 <= r <= 1):
            raise ValueError(
                "expected_return must be a number between -1 and 1")
    new = dict(config)
    fc = new.get("forecast")
    fc = dict(fc) if isinstance(fc, dict) else {}
    if "annual_contribution" in payload:
        fc["annual_contribution"] = payload["annual_contribution"]
    if "expected_return" in payload:
        fc["expected_return"] = payload["expected_return"]
    new["forecast"] = fc
    return new


def pp_pull_fresh():
    """Ask portfolio-tracker to download the latest PP file from OneDrive.

    Returns None when the local copy is fresh (``ok``) or newer than
    OneDrive (``skipped`` — tracker has unpushed local writes). Any other
    outcome returns an error string; callers fail open on the local copy.
    Never raises.
    """
    try:
        resp = _get_json(PP_PULL_URL, b"{}")
    except Exception as exc:  # noqa: BLE001 - pull is best-effort on refresh
        return ("Portfolio Performance could not be updated (%s). "
                "Showing the last copy"
                % type(exc).__name__)
    if not isinstance(resp, dict):
        return ("Portfolio Performance could not be updated (bad response). "
                "Showing the last copy")
    if resp.get("error"):
        return ("Portfolio Performance could not be updated (%s). "
                "Showing the last copy"
                % str(resp.get("error"))[:120])
    if resp.get("status") in ("ok", "skipped"):
        return None
    detail = resp.get("detail") or resp.get("status") or "unknown status"
    return ("Portfolio Performance could not be updated (%s). "
                "Showing the last copy"
            % str(detail)[:120])


# ponytail: budgets of months over a year old are read once per process; a
# change to one of them shows after the next restart.
_old_budget_months = {}


def fetch_sources(config):
    errors = []
    actual_data = []
    budgets = config.get("budgets") or []
    if not budgets:
        errors.append("No budgets configured; Actual is not read.")
    for b in budgets:
        q = urllib.parse.quote(b["id"])
        try:
            accounts = _get_json("%s/accounts?budget_id=%s" % (ACTUAL_URL, q))
            txns = _get_json("%s/transactions?budget_id=%s"
                             % (ACTUAL_URL, q))
            try:
                payees = {p["id"]: p.get("name") or "" for p in _get_json(
                    "%s/payees?budget_id=%s" % (ACTUAL_URL, q))}
            except Exception:  # noqa: BLE001 - names are optional
                payees = {}
            try:
                categories = {c["id"]: c.get("name") or "" for c in _get_json(
                    "%s/categories?budget_id=%s" % (ACTUAL_URL, q))}
            except Exception:  # noqa: BLE001 - categories are optional
                categories = {}
            budget_months = {}
            today = today_local()
            # Back to January of last year, for the yearly view.
            for i in range(today.month + 12):
                m = _shift_month(today.strftime("%Y-%m"), -i)
                saved = _old_budget_months.get((b["id"], m))
                if i >= SPEND_MONTHS and saved:
                    budget_months[m] = saved
                    continue
                try:
                    budget_months[m] = _get_json(
                        "%s/budget-month?budget_id=%s&month=%s"
                        % (ACTUAL_URL, q, m))
                except Exception:  # noqa: BLE001 - budgets are optional
                    break
                if i >= SPEND_MONTHS:
                    _old_budget_months[(b["id"], m)] = budget_months[m]
            actual_data.append((b["id"], b.get("currency", "SGD"),
                                accounts, txns, payees, categories,
                                budget_months))
        except Exception as exc:  # noqa: BLE001 - shown on the page
            errors.append("Actual budget %s unavailable: %s"
                          % (b["id"], type(exc).__name__))
    try:
        pp = _get_json(PP_STATUS_URL, json.dumps(
            {"history_months": TREND_MONTHS}).encode())
        if not isinstance(pp, dict) or pp.get("error"):
            raise ValueError("error response")
    except Exception as exc:  # noqa: BLE001 - shown on the page
        pp = None
        errors.append("Portfolio Performance unavailable: %s"
                      % type(exc).__name__)
    return actual_data, pp, errors


# --------------------------------------------------------------------------
# S&P 500 (Yahoo first, Stooq fallback; lazy — never during the model build)
# --------------------------------------------------------------------------

_spx_cache = {"at": 0.0, "closes": None}


def _parse_spx_csv(text):
    closes = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        try:
            date = (row.get("Date") or "").strip()[:10]
            close = float(row.get("Close"))
        except (ValueError, TypeError):
            continue
        if date and close > 0:
            closes.append({"date": date, "close": close})
    closes.sort(key=lambda c: c["date"])
    return closes


def load_spx_cache():
    """Cached S&P 500 closes, or None when absent/stale (no network)."""
    now = time.time()
    if (_spx_cache["closes"] is not None
            and now - _spx_cache["at"] < SPX_TTL_SECONDS):
        return _spx_cache["closes"]
    try:
        with open(SPX_CACHE) as f:
            data = json.load(f)
        fetched = dt.datetime.fromisoformat(data["fetched_at"])
        age = (dt.datetime.now() - fetched).total_seconds()
        if age < SPX_TTL_SECONDS and isinstance(data.get("closes"), list):
            _spx_cache.update(at=now, closes=data["closes"])
            return data["closes"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _parse_yahoo_chart(data):
    """Daily closes from a Yahoo chart response, oldest first."""
    result = ((data or {}).get("chart") or {}).get("result") or []
    if not result:
        return []
    r = result[0]
    stamps = r.get("timestamp") or []
    quotes = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []
    out = []
    for ts, close in zip(stamps, closes):
        if close is None:
            continue
        day = dt.datetime.utcfromtimestamp(ts).date().isoformat()
        if out and out[-1]["date"] == day:
            out[-1]["close"] = close
        else:
            out.append({"date": day, "close": float(close)})
    return out


def _fetch_spx_yahoo():
    try:
        req = urllib.request.Request(YAHOO_SPX_URL, headers={
            "User-Agent": "Mozilla/5.0 (networth)"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return _parse_yahoo_chart(json.load(resp))
    except Exception:  # noqa: BLE001 - Stooq is tried next
        return []


def fetch_spx():
    """S&P 500 daily closes (Yahoo, Stooq fallback), cached 24 h."""
    cached = load_spx_cache()
    if cached is not None:
        return cached
    try:
        closes = _fetch_spx_yahoo()
        if not closes:
            req = urllib.request.Request(SPX_URL, headers={
                "User-Agent": "networth/2"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8", "replace")
            closes = _parse_spx_csv(text)
        if not closes:
            raise ValueError("empty series")
    except Exception as exc:  # noqa: BLE001 - caller degrades cleanly
        sys.stderr.write("networth: spx fetch failed: %s\n"
                         % type(exc).__name__)
        return None
    try:
        _atomic_write_json(SPX_CACHE, {
            "fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
            "closes": closes})
    except OSError:
        sys.stderr.write("networth: spx cache write failed\n")
    _spx_cache.update(at=time.time(), closes=closes)
    return closes


# --------------------------------------------------------------------------
# Dividends (chart events; lazy — keep out of the model build)
# --------------------------------------------------------------------------

def yahoo_symbol(ticker, currency):
    """Yahoo symbol for a PP holding ticker, or None when unknowable.

    PP tickers arrive bare ("ES3") or suffixed ("1155.KL"); the holding
    currency decides the suffix for the bare SG/MY forms. Other bare
    currencies (a EUR ticker could be .DE, .PA, ...) are left out rather
    than guessed — their forecast row simply does not appear.
    """
    t = (ticker or "").strip()
    if not t:
        return None
    if "." in t:
        return t
    suffix = {"SGD": ".SI", "MYR": ".KL", "USD": ""}.get(currency or "")
    return t + suffix if suffix is not None else None


def _parse_yahoo_dividends(data):
    """Dividend events from a Yahoo chart response, oldest first.

    Dates use the chart meta gmtoffset: Yahoo stamps ex-dates at
    midnight exchange time, which is the previous day in UTC.
    """
    result = ((data or {}).get("chart") or {}).get("result") or []
    if not result:
        return []
    r = result[0]
    offset = (r.get("meta") or {}).get("gmtoffset") or 0
    out = []
    for ev in ((r.get("events") or {}).get("dividends") or {}).values():
        try:
            day = dt.datetime.utcfromtimestamp(
                int(ev["date"]) + int(offset)).date().isoformat()
            amount = float(ev["amount"])
        except Exception:  # noqa: BLE001 - one bad event never sinks the rest
            continue
        if amount > 0:
            out.append({"date": day, "amount": amount})
    out.sort(key=lambda e: e["date"])
    return out


def _yahoo_day(value):
    """Epoch (or {raw, fmt}) -> ISO date, or None."""
    if isinstance(value, dict):
        fmt = str(value.get("fmt") or "")[:10]
        try:
            return dt.date.fromisoformat(fmt).isoformat()
        except ValueError:
            value = value.get("raw")
    try:
        return dt.datetime.utcfromtimestamp(int(value)).date().isoformat()
    except Exception:  # noqa: BLE001 - any unparsable stamp is simply absent
        return None


def _parse_yahoo_pay_dates(data):
    """{symbol: {"ex_date", "pay_date"}} from a Yahoo quote response.

    Only symbols with both dates published appear: a pay date nobody
    has announced yet is never invented here.
    """
    out = {}
    for q in ((data or {}).get("quoteResponse") or {}).get("result") or []:
        ex = _yahoo_day(q.get("exDividendDate"))
        pay = _yahoo_day(q.get("dividendDate"))
        if q.get("symbol") and ex and pay:
            out[q["symbol"]] = {"ex_date": ex, "pay_date": pay}
    return out


_pay_cache = {}


def fetch_dividend_pay_dates(symbols):
    """Announced ex/pay date pairs for `symbols`, disk-cached 24 h.

    The quote endpoint needs a Yahoo cookie+crumb session. Fail-soft
    like fetch_dividend_events: stale pairs when Yahoo fails, {} when
    nothing is known — the calendar then shows the ex-date only.
    """
    symbols = sorted(set(symbols))
    if not symbols:
        return {}
    now = time.time()
    hit = _pay_cache.get("all")
    if hit and now - hit[0] < SPX_TTL_SECONDS:
        return {s: hit[1][s] for s in symbols if s in hit[1]}
    stale = {}
    try:
        with open(os.path.join(DIV_CACHE_DIR, "pay-dates.json")) as f:
            data = json.load(f)
        fetched = dt.datetime.fromisoformat(data["fetched_at"])
        stale = data.get("pairs") or {}
        if (dt.datetime.now() - fetched).total_seconds() < SPX_TTL_SECONDS:
            _pay_cache["all"] = (now, stale)
            return {s: stale[s] for s in symbols if s in stale}
    except Exception:  # noqa: BLE001 - any unreadable cache falls through to a refetch
        pass
    pairs, fetched_ok = {}, False
    try:
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        opener.addheaders = [("User-Agent", "Mozilla/5.0 (networth)")]
        try:
            opener.open("https://fc.yahoo.com", timeout=30).read()
        except Exception:  # noqa: BLE001 - cookie seed; a 404 here is expected
            pass
        crumb = opener.open(
            "https://query2.finance.yahoo.com/v1/test/getcrumb",
            timeout=30).read().decode()
        url = DIV_PAY_URL % (
            urllib.parse.quote(",".join(symbols), safe=","),
            urllib.parse.quote(crumb, safe=""))
        pairs = _parse_yahoo_pay_dates(json.load(opener.open(url, timeout=30)))
        fetched_ok = True
    except Exception:  # noqa: BLE001 - stale cache below still serves
        sys.stderr.write("networth: dividend pay-dates fetch failed\n")
    merged = ({k: v for k, v in stale.items() if k not in symbols}
              if fetched_ok else stale)
    merged.update(pairs)
    if fetched_ok:
        try:
            _atomic_write_json(os.path.join(DIV_CACHE_DIR, "pay-dates.json"), {
                "fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
                "pairs": merged})
        except OSError:
            sys.stderr.write("networth: pay-date cache write failed\n")
    _pay_cache["all"] = (now, merged)
    return {s: merged[s] for s in symbols if s in merged}


def _held_symbols(details):
    """Sorted Yahoo symbols for every holding in `details`."""
    symbols = set()
    for detail in (details or {}).values():
        for h in (detail or {}).get("holdings") or []:
            sym = yahoo_symbol(h.get("ticker"),
                               (h.get("currency") or "SGD").upper())
            if sym:
                symbols.add(sym)
    return sorted(symbols)


_div_cache = {}


def _div_cache_path(symbol):
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in symbol)
    return os.path.join(DIV_CACHE_DIR, safe + ".json")


def fetch_dividend_events(symbol):
    """One symbol's dividend events, disk-cached 24 h like the S&P series.

    Stale cache is served when Yahoo fails (it rate-limits bursts);
    [] when nothing is known. A genuinely empty result is negative-
    cached in memory so a page view does not refetch every ticker.
    """
    now = time.time()
    hit = _div_cache.get(symbol)
    if hit and now - hit[0] < SPX_TTL_SECONDS:
        return hit[1]
    stale = []
    try:
        with open(_div_cache_path(symbol)) as f:
            data = json.load(f)
        fetched = dt.datetime.fromisoformat(data["fetched_at"])
        age = (dt.datetime.now() - fetched).total_seconds()
        stale = data.get("events") or []
        if age < SPX_TTL_SECONDS:
            _div_cache[symbol] = (now, stale)
            return stale
    except Exception:  # noqa: BLE001 - any unreadable cache falls through to a refetch
        pass
    events = []
    try:
        req = urllib.request.Request(
            DIV_YAHOO_URL % urllib.parse.quote(symbol, safe=""),
            headers={"User-Agent": "Mozilla/5.0 (networth)"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            events = _parse_yahoo_dividends(json.load(resp))
    except Exception:  # noqa: BLE001 - stale cache below still serves
        sys.stderr.write("networth: dividends fetch failed for %s\n"
                         % symbol)
    if events:
        try:
            _atomic_write_json(_div_cache_path(symbol), {
                "fetched_at": dt.datetime.now().isoformat(
                    timespec="seconds"),
                "events": events})
        except OSError:
            sys.stderr.write("networth: dividend cache write failed\n")
    else:
        events = stale
    _div_cache[symbol] = (now, events)
    return events


def _shares_of(holding):
    raw = holding.get("shares")
    if isinstance(raw, (int, float)):
        return float(raw)
    try:
        return float(str(raw).replace(",", "").strip())
    except Exception:  # noqa: BLE001 - unparsable shares simply do not count
        return None


def _shift_year(day):
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 Feb -> 28 Feb next year
        return day.replace(year=day.year + 1, day=28)


def dividend_projection(model, details, events_by_symbol, today):
    """Expected dividends over the next 12 months, per holding.

    Announced (future-dated) Yahoo events count as-is. Each payout in
    the trailing 12 months repeats one year on as the forecast for its
    cycle, unless an announced event lands within 45 days of the repeat
    (same cycle, real date wins; nearest repeat within 60 days).
    Amounts are shares x amount per
    share, converted at the model FX rates when known. US-listed
    holdings are net of the 30% withholding tax taken at source;
    gross and tax are reported alongside per payment.

    ponytail: pattern-repeat assumes unchanged payout cadence —
    frequent payers repeat at max(same-cycle, latest) rate, infrequent
    ones at their same-cycle amount, a one-off special latest payout
    does not repeat; announced-only feeds can replace it when a
    holding's real ex-date is known, which this already prefers.
    """
    fx = model.get("fx") or {}
    horizon = today + dt.timedelta(days=365)
    window_start = today - dt.timedelta(days=366)
    # Only counted portfolios contribute shares (an excluded mirror
    # must not double them). No rows in the model (unit tests): all count.
    counted_keys = ({r.get("key") for r in model.get("rows") or []
                     if r.get("counted")}
                    if model.get("rows") else None)
    by_symbol = {}
    for key, detail in (details or {}).items():
        if counted_keys is not None and key not in counted_keys:
            continue
        for h in (detail or {}).get("holdings") or []:
            ticker = (h.get("ticker") or "").strip()
            currency = (h.get("currency") or "SGD").upper()
            symbol = yahoo_symbol(ticker, currency)
            shares = _shares_of(h)
            if not symbol or shares is None or shares <= 0:
                continue
            agg = by_symbol.setdefault((symbol, currency), {
                "ticker": ticker, "symbol": symbol,
                "name": h.get("name") or "",
                "currency": currency, "shares": 0.0, "portfolios": []})
            agg["shares"] += shares
            if key.startswith("pp-portfolio:"):
                pname = key.split(":", 1)[1]
                if pname not in agg["portfolios"]:
                    agg["portfolios"].append(pname)
    holdings_out = []
    monthly = {}
    monthly_partial = set()
    fx_incomplete = False
    total_sgd = 0.0
    for agg_key in sorted(by_symbol):
        agg = by_symbol[agg_key]
        symbol = agg["symbol"]
        events = []
        for ev in events_by_symbol.get(symbol) or []:
            try:
                pay = ev.get("pay_date")
                if pay:
                    pay = dt.date.fromisoformat(str(pay)[:10]).isoformat()
                events.append((dt.date.fromisoformat(ev["date"]),
                               float(ev["amount"]), pay or None))
            except Exception:  # noqa: BLE001 - one bad event never sinks the rest
                continue
        if not events:
            continue
        events.sort(key=lambda e: e[0])
        announced = [(d, a, p) for d, a, p in events
                     if today <= d <= horizon]
        trailing = [(d, a) for d, a, _p in events
                    if window_start < d < today]
        # Repeat pricing for frequent payers (3+ payouts in the trailing
        # year): max(same-cycle, latest) — a mid-year raise persists into
        # the pre-raise quarters, while a small final distribution does
        # not drag earlier cycles down. A latest payout over twice the
        # trailing median reads as a one-off special: it does not repeat
        # and does not reprice the other cycles. Less frequent payers
        # keep their same-cycle amount (semi-annual seasonals differ).
        amounts = [a for _, a in trailing]
        latest = amounts[-1] if amounts else None
        ordered = sorted(amounts)
        median = (ordered[len(ordered) // 2] if len(ordered) % 2
                  else (ordered[len(ordered) // 2 - 1] + ordered[len(ordered) // 2]) / 2) if ordered else 0
        special_latest = (len(amounts) >= 3 and median > 0
                          and latest is not None and latest > 2 * median)
        frequent = len(trailing) >= 3 and not special_latest
        shifted = []
        for d, a in trailing:
            if special_latest and (d, a) == trailing[-1]:
                continue
            s = _shift_year(d)
            if not (today <= s <= horizon):
                continue
            shifted.append([s, max(a, latest) if frequent else a])
        # Each announced event replaces its nearest shifted repeat
        # (within 60 days), one-for-one, so a schedule drift neither
        # double-counts the cycle nor suppresses the wrong one.
        for ad, _aa, _pd in announced:
            best = None
            for sh in shifted:
                diff = abs((sh[0] - ad).days)
                if diff <= 60 and (best is None or diff < best[0]):
                    best = (diff, sh)
            if best is not None:
                shifted.remove(best[1])
        payments = []
        for d, a, pd in announced:
            payment = {"date": d.isoformat(), "per_share": a,
                       "announced": True}
            if pd:
                payment["pay_date"] = pd
            payments.append(payment)
        payments += [{"date": s.isoformat(), "per_share": a,
                      "announced": False} for s, a in shifted]
        payments.sort(key=lambda p: p["date"])
        deduped, seen_dates = [], set()
        for p in payments:
            if p["date"] in seen_dates:
                continue
            seen_dates.add(p["date"])
            deduped.append(p)
        if not deduped:
            continue
        rate = 1.0 if agg["currency"] == "SGD" else fx.get(agg["currency"])
        # Bare USD tickers are US-listed: 30% withholding tax is taken at
        # source (no SG-US treaty), so the receivable is the net amount.
        # Suffixed listings (e.g. .L) are not US-listed and keep gross.
        # A/B/C after the dot is a US share class (BRK.B), not a foreign
        # listing suffix (.L also has one letter, so it stays gross).
        suffix = symbol.rsplit(".", 1)[1] if "." in symbol else ""
        withheld = (agg["currency"] == "USD"
                    and (not suffix or suffix in ("A", "B", "C")))
        total_native = 0.0
        total_holding_sgd = 0.0
        for p in deduped:
            gross = round(p["per_share"] * agg["shares"], 2)
            tax = round(gross * 0.30, 2) if withheld else 0.0
            native = round(gross - tax, 2)
            sgd = round(native * rate, 2) if rate else None
            p["gross_native"] = gross
            p["tax_native"] = tax
            p["withholding_pct"] = 30 if withheld else 0
            p["amount_native"] = native
            p["amount_sgd"] = sgd
            total_native += native
            month = p["date"][:7]
            if sgd is not None:
                total_holding_sgd += sgd
                monthly[month] = monthly.get(month, 0.0) + sgd
                total_sgd += sgd
            else:
                # Without an FX rate: SGD aggregates must not silently
                # present a partial sum as the complete total.
                fx_incomplete = True
                monthly_partial.add(month)
                monthly.setdefault(month, 0.0)
        first = deduped[0]
        holdings_out.append({
            "ticker": agg["ticker"], "symbol": symbol,
            "name": agg["name"], "currency": agg["currency"],
            "shares": agg["shares"], "portfolios": agg["portfolios"],
            "next_date": first["date"],
            "next_amount_native": first["amount_native"],
            "next_amount_sgd": first["amount_sgd"],
            "expected_12m_native": round(total_native, 2),
            "expected_12m_sgd": (round(total_holding_sgd, 2) if rate
                                 else None),
            "payments": deduped})
    holdings_out.sort(key=lambda h: h["next_date"])
    available = bool(holdings_out)
    return {
        "available": available,
        "reason": None if available else
            "No dividend data for your holdings yet",
        "as_of": today.isoformat(),
        "expected_12m_sgd": (None if fx_incomplete
                             else round(total_sgd, 2)),
        "fx_incomplete": fx_incomplete,
        "monthly": [{"month": m, "amount_sgd": round(v, 2),
                     "partial": m in monthly_partial}
                    for m, v in sorted(monthly.items())],
        "holdings": holdings_out}


# --------------------------------------------------------------------------
# Cost basis (pp-status `cost_basis`, moved from the former sheet)
# --------------------------------------------------------------------------

CB_CURRENCY_ORDER = ("MYR", "SGD", "USD")


def cost_basis_projection(pp_status, rates, today):
    """Cost basis per holding and lifetime P&L per currency.

    Pure. pp-status computes avg and effective cost per security in its own
    currency on every read of the PP file, so this updates with each
    portfolio sync. Per holding: unrealized = (price - avg) x shares;
    total = market value - net cash still in; realized = total -
    unrealized (trading gains, dividends and premiums less taxes). Closed
    positions add their realized P&L to their currency. The SGD summary
    converts each currency total at today's rates (an approximation);
    currencies without a rate are listed in `missing`, never summed.
    """
    groups = {}

    def group(cc):
        return groups.setdefault(cc, {
            "currency": cc, "holdings": [], "unrealized": 0.0,
            "realized": 0.0, "closed_realized": 0.0, "total": 0.0})

    for h in (pp_status or {}).get("holdings") or []:
        cb = h.get("cost_basis")
        price = h.get("latest_price")
        shares = h.get("shares_display")
        if not cb or price is None or not shares:
            continue
        cc = h.get("currency") or "SGD"
        eff, avg, net = cb["effective_cost"], cb["avg_cost"], cb["net_cash"]
        value = price * shares
        unrealized = (price - avg) * shares
        total = value - net
        g = group(cc)
        g["holdings"].append({
            "ticker": h.get("ticker") or "", "name": h.get("name") or "",
            "shares": shares, "price": price,
            "price_date": h.get("price_date"),
            "avg_cost": avg, "effective_cost": eff, "net_cash": net,
            "market_value": round(value, 2),
            "unrealized": round(unrealized, 2),
            "realized": round(total - unrealized, 2),
            "total": round(total, 2),
            "all_cash_out": eff <= 0,
            "pct_vs_eff": None if eff <= 0 else price / eff - 1,
            "dividends": cb.get("dividends") or 0.0,
            "premiums": cb.get("premiums") or 0.0,
            "first_buy": cb.get("first_buy"),
            "run_start": cb.get("run_start"),
            "where": [{"portfolio": s["portfolio_name"], "shares": s["shares"]}
                      for s in h.get("by_portfolio") or []]})
        g["unrealized"] += unrealized
        g["realized"] += total - unrealized
        g["total"] += total
    for c in (pp_status or {}).get("closed_positions") or []:
        g = group(c.get("currency") or "SGD")
        g["closed_realized"] += c.get("realized") or 0.0
        g["realized"] += c.get("realized") or 0.0
        g["total"] += c.get("realized") or 0.0

    # All cash out first (largest profit first), then % vs effective cost.
    def order(h):
        if h["all_cash_out"]:
            return (0, -h["shares"] * (h["price"] - h["effective_cost"]))
        return (1, -h["pct_vs_eff"])

    sgd = {"total": 0.0, "unrealized": 0.0, "realized": 0.0, "missing": []}
    out = []
    for cc in sorted(groups, key=lambda c: (
            CB_CURRENCY_ORDER.index(c) if c in CB_CURRENCY_ORDER
            else len(CB_CURRENCY_ORDER), c)):
        g = groups[cc]
        g["holdings"].sort(key=order)
        rate = 1.0 if cc == "SGD" else rates.get(cc)
        if rate is None:
            sgd["missing"].append(cc)
        else:
            for k in ("total", "unrealized", "realized"):
                sgd[k] += g[k] * rate
        for k in ("unrealized", "realized", "closed_realized", "total"):
            g[k] = round(g[k], 2)
        out.append(g)
    for k in ("total", "unrealized", "realized"):
        sgd[k] = round(sgd[k], 2)
    return {
        "available": bool(out),
        "reason": None if out else
            "No cost data from Portfolio Performance yet",
        "as_of": today.isoformat(),
        "groups": out, "sgd": sgd,
        "rates": {cc: rates[cc] for cc in groups if cc in rates},
        "warnings": list((pp_status or {}).get("cost_basis_warnings") or [])}


# --------------------------------------------------------------------------
# Confirmed events for Hermes (fee charged, dividend paid but untracked)
# --------------------------------------------------------------------------
# Written to EVENTS on every rebuild; proactive-tick.py merges them with
# its other sources and dedupes against the wiki reminders, so the owner
# is told once. Networth itself never calls Hermes or notifies anyone.
# Forecasts emit nothing: only a posted Actual charge / an announced
# Yahoo pay date already past counts as confirmed.

FEE_REFUND_WORDS = ("fee", "annual", "waiver", "refund", "reversal",
                    "chargeback")
DIV_LOOKBACK_DAYS = 45


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def _art_names(kind):
    try:
        return os.listdir(os.path.join(ART_DIR, kind))
    except OSError:
        return []


def _art_fit(stem, name):
    """How well a file name fits the start of an account name, None if not.

    Word by word. Longer words may hold a typo or a plural; .87 still keeps
    apart banks whose names differ by a letter or two.
    """
    want, have = stem.split("-"), name.split("-")
    if len(have) < len(want):
        return None
    score = 0
    for a, b in zip(want, have):
        same = 1 if a == b else (
            difflib.SequenceMatcher(a=a, b=b).ratio()
            if min(len(a), len(b)) >= 5 else 0)
        if same < .87:
            return None
        score += same
    return score


def attach_art(rows):
    """Give each row the artwork whose file name starts its account name.

    cards/demo-duo.webp fits "demo duo visa"; the best fit wins, so
    cards/demo-duo-plus.webp takes "demo duo+ visa". The file time in the URL
    makes a replaced picture show at once.
    """
    found = {}
    for kind in ("cards", "logos"):
        for name in _art_names(kind):
            path = "%s/%s" % (kind, name)
            if ART_PATH.match(path):
                found.setdefault(kind, {})[name.rsplit(".", 1)[0]] = path
    for r in rows:
        # The currency tells apart accounts that share a name:
        # cards/demo-pay-myr.webp takes only the ringgit one.
        slug = _slug("%s %s" % ((r.get("name") or "").replace("+", " plus "),
                                r.get("currency") or ""))
        r["art"] = {}
        for kind, files in found.items():
            fits = {s: fit for s in files
                    if (fit := _art_fit(s, slug)) is not None}
            if not fits:
                continue
            path = files[max(fits, key=fits.get)]
            try:
                stamp = int(os.path.getmtime(os.path.join(ART_DIR, path)))
            except OSError:
                continue
            r["art"][kind[:-1]] = "%s?v=%d" % (path, stamp)


def _parse_day(value):
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (
        TypeError,
        ValueError,
    ):
        return None


def _close(amount, expected, pct=0.005):
    return abs(amount - expected) <= max(0.02, pct * abs(expected))


def _txn_text(txn, payees, categories):
    payee = (payees or {}).get(txn.get("payee")) or txn.get(
        "imported_payee") or ""
    category = (categories or {}).get(txn.get("category")) or ""
    return payee, category, txn.get("notes") or ""


def _fee_events(model, actual_data, wiki_cards_text, today):
    rates = (model or {}).get("fx") or {}
    try:
        fees = parse_card_fees(wiki_cards_text or "",
                               today - dt.timedelta(days=366), rates)
    except Exception:  # noqa: BLE001 - fees are optional everywhere
        return []
    accounts = {}  # card name -> (budget currency, account id, txns, payees, categories)
    for entry in actual_data or []:
        budget_ccy, accts, txns = entry[1], entry[2], entry[3]
        payees = entry[4] if len(entry) > 4 else {}
        categories = entry[5] if len(entry) > 5 else {}
        for a in accts or []:
            if not a.get("closed"):
                accounts[a.get("name") or ""] = (
                    budget_ccy, a.get("id"), txns or [], payees, categories)
    out = []
    for fee in fees:
        card = fee["name"]
        if card.endswith(" annual fee"):
            card = card[:-len(" annual fee")]
        acct = accounts.get(card)
        if not acct or acct[0] != fee["currency"]:
            continue
        _ccy, acct_id, txns, payees, categories = acct
        for occ_s in fee.get("occurrences") or []:
            occ = _parse_day(occ_s)
            if occ is None or occ > today:
                continue
            charge = None
            for t in txns:
                if t.get("tombstone") or t.get("is_child") \
                        or t.get("account") != acct_id:
                    continue
                try:
                    amount = float(t["amount"]) / 100.0
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                ):
                    continue
                day = _parse_day(t.get("date"))
                if amount >= 0 or day is None or day > today \
                        or not (occ - dt.timedelta(days=2) <= day
                                <= occ + dt.timedelta(days=5)) \
                        or not _close(abs(amount), fee["amount_native"]):
                    continue
                if charge is None or abs((day - occ).days) \
                        < abs((charge[0] - occ).days):
                    charge = (day, abs(amount), t)
            if charge is None:
                continue
            day, amount, txn = charge
            refunded = False
            for t in txns:
                if t.get("tombstone") or t.get("is_child") \
                        or t.get("account") != acct_id:
                    continue
                try:
                    t_amount = float(t["amount"]) / 100.0
                except (
                    KeyError,
                    TypeError,
                    ValueError,
                ):
                    continue
                t_day = _parse_day(t.get("date"))
                if t_amount <= 0 or t_day is None \
                        or not (day < t_day <= day + dt.timedelta(days=90)) \
                        or not _close(t_amount, fee["amount_native"]):
                    continue
                text = " ".join(_txn_text(t, payees, categories)).lower()
                if any(word in text for word in FEE_REFUND_WORDS):
                    refunded = True
                    break
            if refunded:
                continue
            payee = _txn_text(txn, payees, categories)[0]
            out.append({
                "key": "networth:fee-charged:%s:%s" % (_slug(card), occ_s),
                "kind": "fee_charged",
                "title": "%s annual fee charged" % card,
                "detail": "%s annual fee of %s %s posted on %s"
                          " (statement %s)%s. Remember to ask for the "
                          "waiver."
                          % (card, round(amount, 2), fee["currency"],
                             day.isoformat(), occ_s,
                             (" to %s" % payee) if payee else ""),
                "date": day.isoformat(), "occurrence": occ_s,
                "card": card, "amount": round(amount, 2),
                "currency": fee["currency"],
            })
    return out


def _dividend_events(details, pp_status, events_by_symbol, today):
    # Silent until pp-cli reports recent_dividends: without that list an
    # untracked dividend cannot be told from a tracked one.
    if not pp_status or "recent_dividends" not in pp_status:
        return []
    recent = pp_status.get("recent_dividends") or []
    by_symbol = {}
    for detail in (details or {}).values():
        for h in (detail or {}).get("holdings") or []:
            ticker = (h.get("ticker") or "").strip()
            currency = (h.get("currency") or "SGD").upper()
            symbol = yahoo_symbol(ticker, currency)
            shares = _shares_of(h)
            if not symbol or shares is None or shares <= 0:
                continue
            agg = by_symbol.setdefault((symbol, currency), {
                "ticker": ticker, "symbol": symbol,
                "name": h.get("name") or "", "currency": currency,
                "shares": 0.0})
            agg["shares"] += shares
    out = []
    for agg in by_symbol.values():
        symbol, currency = agg["symbol"], agg["currency"]
        suffix = symbol.rsplit(".", 1)[1] if "." in symbol else ""
        withheld = (currency == "USD"
                    and (not suffix or suffix in ("A", "B", "C")))
        for ev in (events_by_symbol or {}).get(symbol) or []:
            pay = _parse_day(ev.get("pay_date"))
            if pay is None or pay > today \
                    or pay < today - dt.timedelta(days=DIV_LOOKBACK_DAYS):
                continue
            try:
                per_share = float(ev["amount"])
            except (
                KeyError,
                TypeError,
                ValueError,
            ):
                continue
            gross = round(per_share * agg["shares"], 2)
            net = round(gross * 0.70, 2) if withheld else gross
            tracked = False
            for r in recent:
                r_day = _parse_day(r.get("date"))
                r_ticker = (r.get("ticker") or "").strip()
                r_ccy = (r.get("currency") or currency).upper()
                try:
                    r_amount = float(r.get("amount"))
                except (
                    TypeError,
                    ValueError,
                ):
                    continue
                if r_day is None or abs((r_day - pay).days) > 3 \
                        or r_ccy != currency \
                        or not _close(r_amount, net, pct=0.02) \
                        or not (r_ticker == agg["ticker"]
                                or yahoo_symbol(r_ticker, r_ccy) == symbol):
                    continue
                tracked = True
                break
            if tracked:
                continue
            out.append({
                "key": "networth:dividend:%s:%s:%.2f"
                       % (_slug(agg["ticker"]), pay.isoformat(), net),
                "kind": "dividend_received",
                "title": "%s dividend received (%s %.2f), not yet in PP"
                         % (agg["ticker"], currency, net),
                "detail": "%s paid %s %.2f on %s; no matching dividend "
                          "in Portfolio Performance yet."
                          % (agg["ticker"], currency, net, pay.isoformat()),
                "date": pay.isoformat(),
                "ex_date": (_parse_day(ev.get("date")) or pay).isoformat(),
                "ticker": agg["ticker"], "symbol": symbol,
                "name": agg["name"], "shares": agg["shares"],
                "per_share": per_share, "amount": net,
                "amount_native": net, "currency": currency,
            })
    return out


def detect_events(model, details, actual_data, pp_status,
                  wiki_cards_text, events_by_symbol, today):
    """Confirmed events since the last rebuild window, stable-keyed.

    Fees: a wiki annual-fee occurrence (last 366 days) with a matching
    outflow on the card's Actual account and no later waiver/refund.
    Dividends: an announced pay date in the last DIV_LOOKBACK_DAYS with
    no matching recent PP dividend. Sorted by key for a stable file.
    """
    events = _fee_events(model, actual_data, wiki_cards_text, today)
    events += _dividend_events(details, pp_status, events_by_symbol, today)
    events.sort(key=lambda e: (e.get("date") or "", e.get("key") or ""))
    return events


def write_events(path, events, generated_at):
    """Atomically replace the events file the proactive tick reads."""
    _atomic_write_json(path, {"version": 1, "generated_at": generated_at,
                              "events": list(events)})


def _cached_dividend_events(symbol):
    """Dividend events already known (memory/disk cache), never a fetch:
    a rebuild must not wait on Yahoo; /api/dividends warms the cache."""
    hit = _div_cache.get(symbol)
    if hit:
        return hit[1]
    try:
        with open(_div_cache_path(symbol)) as f:
            return json.load(f).get("events") or []
    except Exception:  # noqa: BLE001 - cold cache: no events known yet
        return []


def _cached_pay_dates(symbols):
    """Announced pay dates already known, never a fetch (see above)."""
    hit = _pay_cache.get("all")
    pairs = hit[1] if hit else {}
    if not pairs:
        try:
            with open(os.path.join(DIV_CACHE_DIR, "pay-dates.json")) as f:
                pairs = json.load(f).get("pairs") or {}
        except Exception:  # noqa: BLE001 - cold cache: no pay dates known
            pairs = {}
    return {s: pairs[s] for s in symbols if s in pairs}


def _write_detected_events(model, details, actual_data, pp_status,
                           wiki_cards_text, today, generated_at):
    """Refresh the events file from cached dividend data only. Fail-soft."""
    symbols = set()
    for detail in (details or {}).values():
        for h in (detail or {}).get("holdings") or []:
            sym = yahoo_symbol(h.get("ticker"),
                               (h.get("currency") or "SGD").upper())
            if sym:
                symbols.add(sym)
    events = {s: [dict(e) for e in _cached_dividend_events(s)]
              for s in sorted(symbols)}
    for sym, pair in _cached_pay_dates(sorted(symbols)).items():
        for ev in events.get(sym) or []:
            if ev.get("date") == pair["ex_date"]:
                ev["pay_date"] = pair["pay_date"]
    write_events(EVENTS, detect_events(
        model, details, actual_data, pp_status, wiki_cards_text, events,
        today), generated_at)


# --------------------------------------------------------------------------
# Model cache (stale-while-revalidate)
# --------------------------------------------------------------------------

_cache = {"at": 0.0, "body": None, "details": {}, "spending": None,
          "written": None, "raw": None, "rebuilding": False}
_lock = threading.Lock()
# Held while the sources are read, so requests arriving with no cache wait
# for one read instead of each starting their own.
_fetch_lock = threading.Lock()


def _save_last_fetch(raw):
    try:
        _atomic_write_json(LAST_FETCH, list(raw))
    except (OSError, TypeError, ValueError):
        sys.stderr.write("networth: last fetch not saved\n")


def _load_last_fetch():
    try:
        with open(LAST_FETCH) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return None
    if not (isinstance(raw, list) and len(raw) == 3):
        return None
    return raw


def warm_start():
    """Build from the saved fetch, marked stale, so the first request is
    answered at once and refreshes in the background."""
    raw = _load_last_fetch()
    if raw is None:
        return False
    try:
        _do_rebuild(0.0, raw)
    except Exception as exc:  # noqa: BLE001 - fall back to a cold build
        sys.stderr.write("networth: warm start failed: %s\n"
                         % type(exc).__name__)
        return False
    return True


def _do_rebuild(now, raw=None, pull_pp=False, reuse_cached=False):
    """Fetch both sources (or reuse `raw`), build and store the model.

    Returns the JSON body. `raw` is the previous fetch, used after a
    settings change so the page updates without reading the sources again.
    `pull_pp` (manual refresh only) downloads the latest PP file first;
    its error merges into the fetch errors before the last-fetch gate and
    the model build, so a pull-failed build is incomplete and unsaved.
    `reuse_cached` (cold path only) returns the cached body when another
    thread built it while this one waited for `_fetch_lock`.
    """
    with _fetch_lock:
        if reuse_cached:
            with _lock:
                if _cache["body"] is not None:
                    return _cache["body"]
        if raw is not None:
            with _lock:
                cached_raw = _cache.get("raw")
            if cached_raw is not None and cached_raw is not raw:
                raw = cached_raw
        return _rebuild_locked(now, raw, pull_pp)


def missing_wiki_data(wiki_text, wiki_cards_text, plan):
    """Say so when a wiki page gives no bills or card fees.

    A moved page or a dropped table otherwise just shortens the Plan, which
    reads as money that is not owed.
    """
    problems = []
    if not wiki_text or not any(b.get("source") == "wiki"
                                for b in plan["bills"]):
        problems.append("No recurring bills could be read from the wiki, "
                        "so the plan is missing them.")
    if not wiki_cards_text or not plan["card_fees"]:
        problems.append("No card annual fees could be read from the wiki, "
                        "so the plan is missing them.")
    return problems


def _rebuild_locked(now, raw, pull_pp):
    config = load_config()
    if raw is None:
        pull_error = pp_pull_fresh() if pull_pp else None
        actual_data, pp, errors = fetch_sources(config)
        if pull_error:
            errors = [pull_error] + list(errors)
        raw = (actual_data, pp, list(errors))
        if not errors:
            _save_last_fetch(raw)
    actual_data, pp, errors = raw[0], raw[1], list(raw[2])
    try:
        with open(config.get("wiki_bills") or WIKI_BILLS) as f:
            wiki_text = f.read()
    except OSError:
        wiki_text = None
    try:
        with open(config.get("wiki_mirrors") or WIKI_MIRRORS) as f:
            wiki_mirrors_text = f.read()
    except OSError:
        wiki_mirrors_text = None
    try:
        with open(config.get("wiki_cards") or WIKI_CARDS) as f:
            wiki_cards_text = f.read()
    except OSError:
        wiki_cards_text = None
    schedules = None
    if re.search(r"\|\s*actual\s*\|", wiki_text or "", re.I):
        try:
            schedules = fetch_schedules(config)
        except Exception as exc:  # noqa: BLE001 - shown on the page
            errors.append("Actual schedules unavailable: %s"
                          % type(exc).__name__)
    model, details = build_model(config, actual_data, pp,
                                 today_local(), errors, wiki_text,
                                 wiki_mirrors_text=wiki_mirrors_text,
                                 ecb=get_ecb_rates(today_local()),
                                 wiki_cards_text=wiki_cards_text,
                                 statement_ends=statement_ends(
                                     STATEMENT_DB, today_local()),
                                 schedules=schedules)
    attach_art(model["rows"])
    model["bill_errors"] += missing_wiki_data(wiki_text, wiki_cards_text,
                                              model["plan"])
    spending = details.pop("__spending__", None)
    written = details.pop("__settings__", None)
    try:
        history = record_snapshot(HISTORY, model)
    except OSError:
        sys.stderr.write("networth: history write failed\n")
        history = load_history(HISTORY)
    model["history"] = history
    model["generated_at"] = now_local().isoformat(timespec="seconds")
    try:  # confirmed events for Hermes; never fail the build over them
        _write_detected_events(model, details, actual_data, pp,
                               wiki_cards_text, today_local(),
                               model["generated_at"])
    except Exception:  # noqa: BLE001 - logged, model still served above
        sys.stderr.write("networth: events write failed\n")
    body = json.dumps(model)
    with _lock:
        _cache.update(at=now, body=body, details=details,
                      spending=spending, written=written, raw=raw)
    return body


def _rebuild_background():
    try:
        _do_rebuild(time.time())
    except Exception as exc:  # noqa: BLE001 - logged, cache stays stale
        sys.stderr.write("networth: background rebuild failed: %s\n"
                         % type(exc).__name__)
    finally:
        with _lock:
            _cache["rebuilding"] = False


def current_model(refresh=False, clock=time.time):
    """Overview JSON.

    Fresh cache: served. Stale cache: served at once, rebuild in the
    background (single-flight). No cache yet, or ?refresh=1: blocking
    rebuild — the fetch happens outside the lock, only the cache swap
    is under it.
    """
    now = clock()
    with _lock:
        body = _cache["body"]
        if not refresh and body is not None \
                and now - _cache["at"] < CACHE_SECONDS:
            return body
        if not refresh and body is not None:
            if not _cache.get("rebuilding"):
                _cache["rebuilding"] = True
                threading.Thread(target=_rebuild_background,
                                 daemon=True).start()
            return body
    if refresh:
        return _do_rebuild(now, pull_pp=True)
    return _do_rebuild(now, reuse_cached=True)


def _auto_refresh():
    """One unattended pass: warm the dividend caches, then rebuild.

    The event detector reads the caches only, so warming first means
    the rebuild it triggers sees fresh ex/pay dates. Both fetchers
    are 24 h TTL-guarded and fail-soft (stale cache served); a
    failure here never blocks the rebuild. Runs hourly from the
    timer thread so events land even when nobody opens the app.
    """
    try:
        symbols = _held_symbols(_cache.get("details") or {})
        for sym in symbols:
            try:
                fetch_dividend_events(sym)
            except Exception:  # noqa: BLE001 - logged inside the fetcher
                pass
        if symbols:
            try:
                fetch_dividend_pay_dates(symbols)
            except Exception:  # noqa: BLE001 - logged inside the fetcher
                pass
    except Exception as exc:  # noqa: BLE001 - timer thread must survive
        sys.stderr.write("networth: auto refresh warm failed: %s\n"
                         % type(exc).__name__)
    try:
        current_model()
    except Exception as exc:  # noqa: BLE001 - timer thread must survive
        sys.stderr.write("networth: auto refresh rebuild failed: %s\n"
                         % type(exc).__name__)


def _refresh_loop():
    while True:
        time.sleep(REFRESH_SECONDS)
        _auto_refresh()


def account_detail(key):
    """Detail JSON for one account key, or None when unknown."""
    if _cache["body"] is None:
        current_model()
    detail = _cache["details"].get(key)
    if detail is None or key.startswith("__"):
        return None
    return json.dumps(detail)


def _current_model_dict(refresh=False):
    return json.loads(current_model(refresh))


def _have_owe(groups, asset_groups, liability_groups):
    """(what you have, what you owe) from group totals, both >= 0."""
    have, owe = 0.0, 0.0
    for g, v in groups.items():
        if g in liability_groups:
            owe += -v if v < 0 else 0.0
            have += v if v > 0 else 0.0
        elif g in asset_groups:
            have += v
        elif v >= 0:
            have += v
        else:
            owe += -v
    return round(have, 2), round(owe, 2)


def insights_projection(model, spending, config, have, owe):
    """Money health figures from the model and the spending ledger."""
    try:
        today = dt.date.fromisoformat(model["as_of"])
    except (KeyError, ValueError):
        today = today_local()
    groups = model.get("groups") or {}
    months = []
    if spending and spending.get("ledger"):
        this_month = today.strftime("%Y-%m")
        for i in (1, 2, 3):
            m = _shift_month(this_month, -i)
            p = spending_projection(spending["ledger"], spending["budgets"],
                                    spending["rates"], m, today,
                                    **spending_options(config))
            if p["month"] == m:
                # Living costs = variable spending plus commitments; money
                # put into investments is not spending.
                # Paying down a loan lowers debt by the same amount, so it
                # is saving, not a living cost; the scheduled instalments
                # come back in below for the emergency fund.
                months.append({"month": m,
                               "spent": round(p["total_spent"]
                                              - p["loan_repayments"], 2),
                               "variable": p["spent"],
                               "commitments": p["commitments"],
                               "loan_repayments": p["loan_repayments"],
                               "invested": p["invested"],
                               "income": p["income"]})
    avg_spend = (sum(m["spent"] for m in months) / len(months)
                 if months else None)
    avg_loans = (sum(m["loan_repayments"] for m in months) / len(months)
                 if months else 0.0)
    instalments = 0.0
    ends = config.get("loan_ends") or {}
    for k, v in (config.get("loan_instalments") or {}).items():
        end = _valid_date(ends.get(k))
        if end and end < today.isoformat():
            continue  # the loan has run its term
        try:
            instalments += max(0.0, float(v))
        except (TypeError, ValueError):
            pass
    monthly_need = (avg_spend or 0.0) + instalments
    avg_income = (sum(m["income"] for m in months) / len(months)
                  if months else None)
    liquid_cash = groups.get("Cash", 0.0)
    liquid_assets = sum(groups.get(g, 0.0) for g in
                        ("Cash", "Investments", "Other assets"))
    plan = model.get("plan") or {}
    emergency_months = float(config.get("emergency_months", 6))
    emergency = (monthly_need * emergency_months) if avg_spend is not None else None
    # Loans that must be paid off in the next 3 months take that cash.
    horizon = (today + dt.timedelta(days=92)).isoformat()
    pay_day = plan.get("next_pay_day") or ""
    # Payoffs due by the next pay day are already in due_total; only the
    # later ones (or overdue ones, which due_total never holds) are added.
    payoffs_soon = round(sum(b.get("amount") or 0
                             for b in plan.get("bills") or []
                             if b.get("kind") == "loan"
                             and b["due"] <= horizon
                             and (b.get("overdue") or b["due"] > pay_day)),
                         2)
    investable = (liquid_cash - (emergency or 0) - (plan.get("due_total")
                                                     or 0) - payoffs_soon)
    tn = model.get("trend_networth") or {}
    vals = tn.get("values") or []
    growth_12m = (round(vals[-1] - vals[-13], 2) if len(vals) >= 13
                  else None)
    retirement = groups.get("Retirement", 0.0)
    return {
        "months": months,
        "avg_spend": None if avg_spend is None else round(avg_spend, 2),
        "avg_loan_repayments": round(avg_loans, 2),
        "loan_instalments": round(instalments, 2),
        "monthly_need": round(monthly_need, 2),
        "avg_income": None if avg_income is None else round(avg_income, 2),
        "savings_rate": (round((avg_income - avg_spend) / avg_income, 4)
                         if avg_income else None),
        "liquid_cash": round(liquid_cash, 2),
        "liquid_assets": round(liquid_assets, 2),
        "runway_months": (round(liquid_cash / monthly_need, 1)
                          if avg_spend is not None and monthly_need else None),
        "emergency_months": emergency_months,
        "emergency_target": None if emergency is None else round(emergency, 2),
        "investable_cash": round(investable, 2),
        "due_before_pay_day": plan.get("due_total") or 0,
        "loan_payoffs_soon": payoffs_soon,
        "debt_asset_ratio": round(owe / have, 4) if have else None,
        "retirement_share": round(retirement / have, 4) if have else None,
        "growth_12m": growth_12m,
    }


def summary_projection(model, details):
    """Home/Insights projection: small, from the one cached model."""
    history = model.get("history") or []
    as_of = model["as_of"]
    have, owe = _have_owe(model["groups"], model["asset_groups"],
                          model["liability_groups"])
    # Change vs last month (30 days ago) and vs yesterday (last snapshot).
    prev_month = None
    try:
        today = dt.date.fromisoformat(as_of)
        target = (today - dt.timedelta(days=30)).isoformat()
        prev_month = next((h for h in history if h["date"] <= target),
                          history[0] if history else None)
    except ValueError:
        prev_month = history[0] if history else None
    prev_day = next((h for h in reversed(history)
                     if h["date"] < as_of), None)
    change_month = (round(model["total"] - prev_month["total"], 2)
                    if prev_month else None)
    change_day = (round(model["total"] - prev_day["total"], 2)
                  if prev_day else None)
    # Benchmark note only when the S&P 500 series is already cached
    # (no network fetch here — /api/benchmark does the lazy fetch).
    benchmark = None
    spx = load_spx_cache()
    if spx:
        benchmark = benchmark_projection("1Y", model, spx)
        if not benchmark.get("available"):
            benchmark = None
    notes = insight_notes(model, details, history, benchmark)
    due = sum(1 for r in model["rows"] if r["action"]["due"])
    # Movers: what moved the total vs last month, largest first.
    # Accounts from Actual month-end history; groups from daily snapshots.
    movers = []
    for key, d in (details or {}).items():
        hist = (d or {}).get("history") or {}
        vals = hist.get("values_sgd") or []
        if len(vals) < 2:
            continue
        change = round(vals[-1] - vals[-2], 2)
        if change == 0:
            continue
        name = next((r["name"] for r in model["rows"]
                     if r["key"] == key), key)
        movers.append({"key": key, "name": name, "change": change})
    movers.sort(key=lambda x: -abs(x["change"]))
    movers = movers[:5]
    group_movers = []
    if history and prev_month:
        last_g = history[-1].get("groups") or {}
        prev_g = prev_month.get("groups") or {}
        for g in set(last_g) | set(prev_g):
            change = round((last_g.get(g) or 0) - (prev_g.get(g) or 0), 2)
            if change == 0:
                continue
            group_movers.append({
                "group": g,
                "display": (model.get("group_display") or {}).get(g, g),
                "change": change})
    group_movers.sort(key=lambda x: -abs(x["change"]))
    group_movers = group_movers[:6]
    # Liquid cash (Cash group; Retirement is a separate group) and the
    # housing budget (CPF OA + CPF IA + liquid cash). Unmapped CPF parts
    # are named, never estimated from a total.
    liquid_cash = round(model["groups"].get("Cash", 0.0), 2)
    oa_total = round(sum(r["sgd"] for r in model["rows"]
                         if r.get("cpf_sub") == "oa" and r["counted"]), 2)
    ia_total = round(sum(r["sgd"] for r in model["rows"]
                         if r.get("cpf_sub") == "ia" and r["counted"]), 2)
    housing_budget = round(oa_total + ia_total + liquid_cash, 2)
    housing_missing = []
    if not any(r.get("cpf_sub") == "oa" and r["counted"]
               for r in model["rows"]):
        housing_missing.append("oa")
    if not any(r.get("cpf_sub") == "ia" and r["counted"]
               for r in model["rows"]):
        housing_missing.append("ia")
    # Condo affordability: 25% down + 6% stamp duty/legal on the housing
    # budget; the loan is 75% of the max price (75% LTV). Facts only.
    affordability = {"downpayment_pct": DOWNPAYMENT_PCT,
                     "costs_pct": COSTS_PCT,
                     "debts": owe, "assets": have}
    if have > 0:
        affordability["debt_asset_ratio"] = round(owe / have, 4)
    if housing_budget > 0:
        max_price = round(housing_budget / (DOWNPAYMENT_PCT + COSTS_PCT), 2)
        affordability.update({
            "max_price": max_price,
            "downpayment": round(max_price * DOWNPAYMENT_PCT, 2),
            "costs": round(max_price * COSTS_PCT, 2),
            "loan": round(max_price * (1 - DOWNPAYMENT_PCT), 2)})
    else:
        affordability["reason"] = (
            "Housing budget not available yet — map CPF Ordinary / "
            "Investment Account in config cpf_accounts")
    return {
        "as_of": as_of,
        "generated_at": model.get("generated_at"),
        "total": model["total"],
        "have": have,
        "owe": owe,
        "liquid_cash": liquid_cash,
        "housing_budget": housing_budget,
        "housing_parts": {"oa": oa_total, "ia": ia_total,
                          "liquid_cash": liquid_cash},
        "housing_missing": housing_missing,
        "affordability": affordability,
        "change_month": change_month,
        "change_month_since": prev_month["date"] if prev_month else None,
        "change_day": change_day,
        "change_day_since": prev_day["date"] if prev_day else None,
        "trend_monthly": model["trend_actual"],
        "trend_networth": model.get("trend_networth"),
        "trend_daily": [{"date": h["date"], "total": h["total"]}
                        for h in history],
        "plan": model.get("plan") or {},
        "notes": notes,
        "due_refresh_count": due,
        "errors": model.get("errors") or [],
        "configured": model.get("configured", False),
        "complete": model.get("complete", False),
        "groups": model["groups"],
        "group_display": model.get("group_display") or {},
        "movers": movers,
        "group_movers": group_movers,
        "insights": insights_projection(model, _cache.get("spending")
                                        or (details or {}).get(
                                            "__spending__"),
                                        load_config(), have, owe),
    }


def benchmark_projection(period, model, spx=None):
    """Portfolio vs S&P 500, both rebased to 100 at the period start.

    `spx` is the cached/fetched S&P 500 closes (list of {date, close});
    when None it is fetched lazily here. Independent of the model build:
    a failure of both providers returns available=false, never a broken chart.
    """
    history = model.get("history") or []
    if spx is None:
        spx = fetch_spx()
    ti = model.get("trend_investments")
    return_type = "value change, including money added"
    if ti and ti.get("index") and len(ti.get("labels") or []) >= 2:
        portfolio = [{"date": d, "value": v}
                     for d, v in zip(ti["labels"], ti["index"])]
        return_type = "time-weighted return (money added left out)"
    elif ti and len(ti.get("labels") or []) >= 2:
        portfolio = [{"date": d, "value": v}
                     for d, v in zip(ti["labels"], ti["values"]) if v > 0]
    else:
        portfolio = [{"date": h["date"],
                      "value": (h.get("groups") or {}).get("Investments", 0.0)}
                     for h in history]
    if spx is None:
        return {"available": False,
                "reason": "S&P 500 feed unreachable",
                "portfolio": portfolio}
    if len(portfolio) < 2:
        return {"available": False,
                "reason": "Portfolio history too short yet",
                "portfolio": portfolio}
    try:
        as_of = dt.date.fromisoformat(model["as_of"])
    except ValueError:
        as_of = today_local()
    days = {"1M": 30, "6M": 180, "1Y": 365, "2Y": 730}.get(period)
    if period == "YTD":
        start = dt.date(as_of.year, 1, 1).isoformat()
    elif days is not None:
        start = (as_of - dt.timedelta(days=days)).isoformat()
    else:
        period = "All"
        start = portfolio[0]["date"]
    start = max(start, portfolio[0]["date"])
    p_series = [p for p in portfolio if p["date"] >= start]
    if len(p_series) < 2:
        return {"available": False,
                "reason": "Portfolio history too short for this period",
                "portfolio": portfolio}
    usd_rate = (model.get("fx") or {}).get("USD")
    if not usd_rate:
        return {"available": False,
                "reason": "No USD/SGD rate in the model",
                "portfolio": portfolio}
    s_series = [{"date": c["date"], "value": c["close"] * usd_rate}
                for c in spx if c["date"] >= start]
    if len(s_series) < 2:
        return {"available": False,
                "reason": "S&P 500 history too short for this period",
                "portfolio": portfolio}
    p0, p1 = p_series[0]["value"], p_series[-1]["value"]
    s0, s1 = s_series[0]["value"], s_series[-1]["value"]
    if p0 == 0 or s0 == 0:
        return {"available": False,
                "reason": "Cannot rebase from a zero start value",
                "portfolio": portfolio}
    p_ret = p1 / p0 - 1
    s_ret = s1 / s0 - 1
    return {"available": True, "period": period,
            "coverage_start": start, "currency": "SGD",
            "return_type": return_type, "source": "Yahoo ^GSPC (Stooq fallback)",
            "spx_last_date": s_series[-1]["date"],
            "portfolio": {"dates": [p["date"] for p in p_series],
                          "values": [round(100 * p["value"] / p0, 2)
                                     for p in p_series]},
            "spx": {"dates": [s["date"] for s in s_series],
                    "values": [round(100 * s["value"] / s0, 2)
                               for s in s_series]},
            "portfolio_return": round(p_ret, 4),
            "spx_return": round(s_ret, 4),
            "gap": round(p_ret - s_ret, 4)}


def _savings_per_year(model):
    """Average monthly income minus spending (last 3 full months) x 12."""
    try:
        ins = insights_projection(model, _cache.get("spending"), load_config(),
                                  0.0, 0.0)
    except Exception:  # noqa: BLE001 - the forecast falls back
        return None
    if ins.get("avg_income") is None or ins.get("avg_spend") is None:
        return None
    return (ins["avg_income"] - ins["avg_spend"]) * 12


def forecast_projection(model, config, savings_per_year=None):
    """Project the net worth total 5/10/20 years out (not advice).

    Compound growth of the current total plus an end-of-year annuity for
    the annual contribution. Pure function (no I/O). `config` carries the
    optional `forecast` key; when it is absent the defaults apply and are
    labelled as assumptions, never presented as fact.
    """
    total = model["total"]
    fc = (config or {}).get("forecast")
    if not isinstance(fc, dict):
        fc = {}
    # Expected return: the config value when it parses, else the default.
    try:
        r = float(fc.get("expected_return", 0.04))
    except (TypeError, ValueError):
        r = 0.04
        return_source = "default"
    else:
        return_source = ("config" if "expected_return" in fc
                         else "default")
    # Annual contribution: from config, else the recent net-worth pace
    # (total change over the available daily snapshots, annualised),
    # else unset — a 0 is shown only when the owner actually set 0.
    # Parse first, then decide the source: a garbage config value falls
    # through instead of becoming 0 labelled "config".
    history = model.get("history") or []
    contrib = None
    source = "unset"
    window_days = None
    if "annual_contribution" in fc:
        try:
            contrib = float(fc["annual_contribution"])
        except (TypeError, ValueError):
            contrib = None
        else:
            source = "config"
    if contrib is None and savings_per_year is not None:
        contrib = round(savings_per_year, 2)
        source = "savings"
    if contrib is None and len(history) >= 2:
        try:
            first = dt.date.fromisoformat(history[0]["date"])
            last = dt.date.fromisoformat(history[-1]["date"])
            days = (last - first).days
        except (KeyError, ValueError):
            days = 0
        # A few days of snapshots say nothing about a year: only a
        # half-year window is extrapolated.
        if days >= 180:
            contrib = round((history[-1]["total"] - history[0]["total"])
                            * 365 / days, 2)
            source = "history"
            window_days = days
    if contrib is None:
        contrib = 0.0
        source = "unset"
    horizons = []
    for n in (5, 10, 20):
        if r != 0:
            value = total * (1 + r) ** n + contrib * (((1 + r) ** n - 1) / r)
        else:
            value = total + contrib * n
        horizons.append({"years": n, "total": round(value, 2)})
    assumptions = {"annual_contribution": contrib,
                   "expected_return": r,
                   "contribution_source": source,
                   "return_source": return_source}
    if window_days is not None:
        assumptions["history_days"] = window_days
    return {"current": round(total, 2), "assumptions": assumptions,
            "horizons": horizons}


def default_gateway(route_file="/proc/net/route"):
    """IPv4 default gateway of this container, or None."""
    try:
        with open(route_file) as f:
            for line in f.readlines()[1:]:
                fields = line.split()
                if len(fields) > 2 and fields[1] == "00000000":
                    raw = bytes.fromhex(fields[2])[::-1]
                    return ".".join(str(b) for b in raw)
    except (OSError, ValueError):
        pass
    return None


def client_allowed(ip, allowed, gateway):
    if not allowed:
        return True
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    return (ip in allowed or ip.startswith("127.") or ip == "::1"
            or (gateway is not None and ip == gateway))


# --------------------------------------------------------------------------
# PWA: manifest, service worker, icons (all constants in this file)
# --------------------------------------------------------------------------

def _png_chunk(chunk_type, data):
    crc = zlib.crc32(chunk_type)
    crc = zlib.crc32(data, crc)
    return (struct.pack(">I", len(data)) + chunk_type + data
            + struct.pack(">I", crc & 0xFFFFFFFF))


@functools.lru_cache(maxsize=None)
def _icon_png(size):
    """App icon: an "n" over the double rule that closes a ledger total.

    Drawn on a 96-unit square with the stdlib only; everything sits inside
    the middle 60%, so the same file serves as the maskable icon.
    """
    dark, light = (23, 24, 26), (243, 243, 241)
    sub = 4  # rows sampled per pixel row; columns use exact coverage

    def spans(y):
        """Light stretches (x0, x1) of the drawing at height y."""
        if 64.75 <= y < 69.25 or 74.75 <= y < 79.25:
            return [(24, 72)]
        if not 20 <= y < 56:
            return []
        stem = [(28, 38)] if y >= 22 else []
        if y >= 39:
            return stem + [(58, 68)]
        outer = 20 * math.sqrt(1 - ((39 - y) / 19) ** 2)
        inner = (10 * math.sqrt(1 - ((39 - y) / 9) ** 2)
                 if y > 30 else 0)
        arch = [(48 - outer, 48 - inner), (48 + inner, 48 + outer)]
        if not stem:
            return arch
        # The stem and the arch's left leg overlap: join them.
        left = (28, max(38, arch[0][1]))
        return [left, (max(left[1], arch[1][0]), arch[1][1])]

    raw = bytearray()
    for py in range(size):
        cover = [0.0] * size
        for k in range(sub):
            for x0, x1 in spans((py + (k + .5) / sub) * 96 / size):
                a, b = x0 * size / 96, x1 * size / 96
                for px in range(int(a), min(size, math.ceil(b))):
                    cover[px] += max(0.0, min(b, px + 1) - max(a, px)) / sub
        raw.append(0)  # filter: none
        for c in cover:
            raw += bytes(round(d + (l - d) * min(1.0, c))
                         for d, l in zip(dark, light))
    png = bytearray(b"\x89PNG\r\n\x1a\n")
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2,
                                           0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    png += _png_chunk(b"IEND", b"")
    return bytes(png)


MANIFEST = {
    "name": "Nett",
    "short_name": "Nett",
    "description": "Net worth, CPF & HDB, for Singapore — read-only.",
    "icons": [
        {"src": "icons/icon-192.png", "sizes": "192x192",
         "type": "image/png"},
        {"src": "icons/icon-512.png", "sizes": "512x512",
         "type": "image/png"},
        {"src": "icons/icon-512.png", "sizes": "512x512",
         "type": "image/png", "purpose": "maskable"},
    ],
    "theme_color": "#f3f3f1",
    "background_color": "#f3f3f1",
    "display": "standalone",
    "start_url": ".",
}


def manifest_json(dark=False):
    """The manifest in the page's theme.

    A manifest holds one background colour, and Android uses it for the
    start-up screen and for the strip behind the system buttons.
    """
    colour = {"theme_color": "#111113", "background_color": "#111113"}
    return json.dumps(dict(MANIFEST, **colour) if dark else MANIFEST)


SW_TEMPLATE = r"""// Front-end version __VERSION__: any change to the app's files changes
// this file, so the browser sees a new worker and the app can offer it.
const CACHE = "networth-__VERSION__";
// Saved answers belong to this version, whose code knows how to read them.
const DATA = "networth-data-__VERSION__", DATA_MAX = 120;
// Artwork outlives app updates. A picture is shown from the device at once and
// asked for again in the background once its copy is older than this.
const ART = "networth-art", ART_MAX = 200, ART_TTL = 30 * 24 * 3600 * 1000;
const ASSETS = ["./", "./app.css", "./app.js", "./inter.woff2", "./manifest.json",
  "./icons/icon-192.png", "./icons/icon-512.png"];
self.addEventListener("install", (e) => {
  // Cache the new version, then wait: the page decides when to switch
  // (at once when it has just opened, otherwise on the user's tap or when
  // it goes to the background). If a file cannot be read (the server is
  // restarting) the install fails, the working version stays, and the browser
  // tries again at the next update check.
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)));
});
self.addEventListener("message", (e) => {
  if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting();
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter(
    (k) => ![CACHE, DATA, ART].includes(k)).map((k) => caches.delete(k)))).then(
    () => self.clients.claim()));
});
function withTimeout(p, ms) {
  return Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("timeout")), ms))]);
}
const save = (req, res) => {
  if (res && res.ok) {
    const copy = res.clone();
    caches.open(CACHE).then((c) => c.put(req, copy));
  }
  return res;
};
const isType = (res, type) => (res.headers.get("Content-Type") || "").startsWith(type);
// Keep a copy with the time it was saved; the oldest copies go beyond max.
async function keep(name, key, res, max) {
  const body = await res.clone().blob();
  const c = await caches.open(name);
  await c.put(key, new Response(body, {headers: {
    "content-type": res.headers.get("content-type"), "x-saved-at": `${Date.now()}`}}));
  const keys = await c.keys();
  await Promise.all(keys.slice(0, Math.max(0, keys.length - max)).map((k) => c.delete(k)));
}
async function art(e, url) {
  const c = await caches.open(ART), hit = await c.match(url.href);
  const read = () => withTimeout(fetch(e.request, {cache: "no-store"}), 10000).then((res) => {
    if (res.ok && isType(res, "image/")) {
      // ?v= is the file's own version: a new one replaces the old.
      keep(ART, url.href, res, ART_MAX).then(() => c.keys()).then((keys) => Promise.all(keys.filter((k) => {
        const u = new URL(k.url);
        return u.pathname === url.pathname && u.search !== url.search;
      }).map((k) => c.delete(k)))).catch(() => {});
    }
    return res;
  });
  if (hit) {
    if (Date.now() - hit.headers.get("X-Saved-At") > ART_TTL) e.waitUntil(read().catch(() => {}));
    return hit;
  }
  const res = await read().catch(() => null);
  return res && res.ok ? res : (await c.match(url.href, {ignoreSearch: true})) || res || Response.error();
}
// The proxy or tunnel in front answers these when the server itself is down.
const isDown = (s) => (s >= 502 && s <= 504) || (s >= 520 && s <= 530);
async function data(e, url) {
  const key = new URL(url), forced = key.searchParams.has("refresh");
  key.searchParams.delete("refresh");
  const saved = await caches.open(DATA).then((c) => c.match(key.href)).catch(() => null);
  try {
    return await withTimeout(fetch(e.request, {cache: "no-store"}).then((res) => {
      if (isDown(res.status)) throw new Error("server down");
      if (res.ok && isType(res, "application/json") && !key.searchParams.get("q"))
        keep(DATA, key.href, res, DATA_MAX).catch(() => {});
      return res;
    }), saved && !forced ? 20000 : 60000);
  } catch (err) {
    return saved || new Response(JSON.stringify({error: "offline"}), {status: 503,
      headers: {"Content-Type": "application/json"}});
  }
}
// The app itself comes from this version's cache, so it opens at once; a new
// version arrives as a new worker. A page marked ?signin=1 goes to the network
// so the sign-in in front of the app can answer. Data is read from the
// network, with a time limit so a hung connection cannot stick the screen;
// when the server cannot answer, the last saved answer is given instead, and
// its X-Saved-At header tells the app to say so.
self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  const url = new URL(e.request.url);
  const page = e.request.mode === "navigate";
  if (page && url.searchParams.has("signin")) return;
  if (url.pathname.includes("/api/")) { e.respondWith(data(e, url)); return; }
  if (url.pathname.includes("/art/")) { e.respondWith(art(e, url)); return; }
  e.respondWith(caches.open(CACHE).then((c) => c.match(page ? "./" : e.request)).then((hit) =>
    hit || withTimeout(fetch(e.request, {cache: "no-store"}), 10000).then((res) =>
      save(page ? "./" : e.request, res))));
});
"""


def web_version():
    """Short hash of the front-end files and the worker template."""
    h = hashlib.sha256((SW_TEMPLATE + manifest_json()
                        + manifest_json(dark=True)).encode())
    for name in ("index.html", "app.js", "app.css", "inter.woff2"):
        h.update(name.encode() + b"\0" + (_web_file(name) or b""))
    return h.hexdigest()[:12]


def service_worker():
    return SW_TEMPLATE.replace("__VERSION__", web_version())


def _web_file(name):
    """A front-end file from WEB_DIR, falling back to the repo checkout."""
    for base in (WEB_DIR, os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "..", "webui", "networth")):
        try:
            with open(os.path.join(base, name), "rb") as f:
                return f.read()
        except OSError:
            continue
    return None


WEB_FILES = {"/app.css": ("app.css", "text/css; charset=utf-8"),
             "/app.js": ("app.js", "application/javascript; charset=utf-8"),
             "/inter.woff2": ("inter.woff2", "font/woff2")}
# The only shape an artwork file may have; others in the folder are ignored.
ART_PATH = re.compile(r"(?:cards|logos)/[a-z0-9-]+\.(webp|png|jpg)\Z")
ART_TYPES = {"webp": "image/webp", "png": "image/png", "jpg": "image/jpeg"}

# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------

class Handler(http.server.BaseHTTPRequestHandler):
    """Serve the app shell, PWA assets, and the JSON APIs."""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the log quiet
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, body, ctype="application/json", status=200):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # Always revalidate: a stale cached page or script must never
        # outlive a deploy (the phone kept an old copy and stuck).
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(json.dumps(obj), "application/json", status)

    def _drain_body(self):
        # Discard up to MAX_BODY bytes of request body before an error
        # response and close. Closing a socket with unread receive data
        # sends RST, which can destroy the response before the client
        # reads it (#497). ponytail: bounded by bytes and by a 2s total
        # deadline — a larger body still closes with unread data, and
        # a client that never sends its body must not pin the handler.
        # Marks the body consumed so the exception path never re-drains
        # an already-read stream (which would block forever).
        self._body_consumed = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        remaining = min(length, MAX_BODY)
        if remaining <= 0:
            return
        deadline = time.monotonic() + 2.0
        prev_timeout = self.connection.gettimeout()
        try:
            while remaining > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.connection.settimeout(left)
                # read1: at most one raw recv per call, so the deadline
                # is re-checked per chunk. read(n) would loop internally
                # and a trickling client re-arms the per-recv timeout,
                # bypassing the deadline indefinitely.
                chunk = self.rfile.read1(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass
        finally:
            try:
                self.connection.settimeout(prev_timeout)
            except OSError:
                pass

    def _shell(self):
        body = _web_file("index.html")
        if body is None:
            self._send("front end missing", "text/plain", 500)
            return
        self._send(body, "text/html; charset=utf-8")

    def _refresh_flag(self, q):
        return q.get("refresh", [""])[0] == "1"

    def do_GET(self):
        try:
            if not client_allowed(self.client_address[0], ALLOWED_CLIENTS,
                                  default_gateway()):
                self._send("forbidden", "text/plain", 403)
                return
            u = urllib.parse.urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            # The reminders proxy strips /networth; tolerate it if kept.
            if path.startswith("/networth"):
                path = path[len("/networth"):] or "/"
            q = urllib.parse.parse_qs(u.query)
            if path in WEB_FILES:
                name, ctype = WEB_FILES[path]
                body = _web_file(name)
                if body is None:
                    self._send("not found", "text/plain", 404)
                else:
                    self._send(body, ctype)
            elif path.startswith("/art/"):
                # Open what the folder lists, never the requested text.
                wanted = path[len("/art/"):]
                found = next(
                    (os.path.join(ART_DIR, kind, name)
                     for kind in ("cards", "logos")
                     for name in _art_names(kind)
                     if ART_PATH.match("%s/%s" % (kind, name))
                     and "%s/%s" % (kind, name) == wanted), None)
                try:
                    if found is None:
                        raise OSError
                    with open(found, "rb") as f:
                        self._send(f.read(),
                                   ART_TYPES[found.rsplit(".", 1)[1]])
                except OSError:
                    self._send("not found", "text/plain", 404)
            elif path == "/manifest.json":
                self._send(manifest_json(q.get("theme") == ["dark"]),
                           "application/manifest+json")
            elif path == "/sw.js":
                self._send(service_worker(), "application/javascript")
            elif path == "/api/version":
                self._json({"version": web_version()})
            elif path == "/icons/icon-192.png":
                self._send(_icon_png(192), "image/png")
            elif path == "/icons/icon-512.png":
                self._send(_icon_png(512), "image/png")
            elif path == "/api/networth":
                self._send(current_model(refresh=self._refresh_flag(q)),
                           "application/json")
            elif path == "/api/summary":
                model = _current_model_dict(self._refresh_flag(q))
                self._json(summary_projection(model, _cache["details"]))
            elif path == "/api/spending":
                model = _current_model_dict(self._refresh_flag(q))
                try:
                    page = int(q.get("page", ["1"])[0])
                except ValueError:
                    page = 1
                sp = _cache.get("spending") or {"ledger": [], "budgets": [],
                                                 "rates": {}}
                self._json(spending_projection(
                    sp["ledger"], sp["budgets"], sp["rates"],
                    q.get("month", [""])[0],
                    dt.date.fromisoformat(model["as_of"]),
                    q.get("category", [""])[0], q.get("q", [""])[0], page,
                    show=q.get("show", [""])[0],
                    **spending_options(load_config())))
            elif path == "/api/benchmark":
                model = _current_model_dict(self._refresh_flag(q))
                self._json(benchmark_projection(
                    q.get("period", ["1Y"])[0], model))
            elif path == "/api/dividends":
                model = _current_model_dict(self._refresh_flag(q))
                details = _cache.get("details") or {}
                symbols = _held_symbols(details)
                events = {s: [dict(e) for e in fetch_dividend_events(s)]
                          for s in sorted(symbols)}
                for sym, pair in fetch_dividend_pay_dates(
                        sorted(symbols)).items():
                    for ev in events.get(sym) or []:
                        if ev.get("date") == pair["ex_date"]:
                            ev["pay_date"] = pair["pay_date"]
                self._json(dividend_projection(
                    model, details, events,
                    dt.date.fromisoformat(model["as_of"])))
            elif path == "/api/cost-basis":
                model = _current_model_dict(self._refresh_flag(q))
                raw = _cache.get("raw") or (None,) * 3
                sp = _cache.get("spending") or {"rates": {}}
                self._json(cost_basis_projection(
                    raw[1], sp["rates"],
                    dt.date.fromisoformat(model["as_of"])))
            elif path == "/api/forecast":
                model = _current_model_dict(self._refresh_flag(q))
                self._json(forecast_projection(model, load_config(), _savings_per_year(model)))
            elif path == "/api/settings":
                _current_model_dict(self._refresh_flag(q))
                self._json(settings_projection(load_config(),
                                               _cache.get("written")))
            elif path == "/api/account":
                key = q.get("key", [""])[0]
                if not key:
                    self._json({"error": "missing key"}, 400)
                    return
                detail = account_detail(key)
                if detail is None:
                    self._json({"error": "unknown account"}, 404)
                    return
                self._send(detail, "application/json")
            elif path == "/health":
                self._json({"ok": True})
            elif path == "/api/client-log":
                # Errors the page hit on a phone, so they show in the log.
                msg = q.get("m", [""])[0][:400]
                sys.stderr.write("networth client error: %s\n" % msg.replace(
                    "\n", " | "))
                self._send(b"", "text/plain", 204)
            elif path.startswith("/api/") or "." in path.rsplit("/", 1)[-1]:
                self._send("not found", "text/plain", 404)
            else:
                # Every other path is a screen of the single-page app.
                self._shell()
        except Exception as e:  # noqa: BLE001 - never crash the server
            traceback.print_exc()
            try:
                self._json({"error": str(e)}, 500)
            except Exception:
                pass

    def do_POST(self):
        self._body_consumed = False
        try:
            # Error returns below drain (up to MAX_BODY) then close —
            # an unread body would be parsed as the next request line
            # on this keep-alive connection, and closing with unread
            # data sends RST that can destroy the response (#497).
            # Keep-alive is restored once auth passes and body is read.
            keep_alive = self.close_connection
            self.close_connection = True
            if not client_allowed(self.client_address[0], ALLOWED_CLIENTS,
                                  default_gateway()):
                self._drain_body()
                self._send("forbidden", "text/plain", 403)
                return
            u = urllib.parse.urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            # The reminders proxy strips /networth; tolerate it if kept.
            if path.startswith("/networth"):
                path = path[len("/networth"):] or "/"
            if path not in ("/api/forecast", "/api/settings"):
                self._drain_body()
                self._send("method not allowed", "text/plain", 405)
                return
            # Auth before the body is read; fail closed when unset.
            if not editing_enabled():
                self._drain_body()
                self._json({"error": "editing disabled"}, 403)
                return
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                self._drain_body()
                self._json({"error": "token required"}, 401)
                return
            token = header[len("Bearer "):]
            if not edit_key_ok(token):
                sys.stderr.write("networth 403 /api/forecast: bad token\n")
                self._drain_body()
                self._json({"error": "wrong token"}, 403)
                return
            self.close_connection = keep_alive
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.close_connection = True
                self._json({"error": "bad Content-Length"}, 400)
                return
            if length < 0 or length > MAX_BODY:
                self.close_connection = True
                self._drain_body()
                self._json({"error": "body too large"}, 413)
                return
            raw = self.rfile.read(length)
            # Consumed the moment the read returns: a parse failure
            # (incl. RecursionError, not ValueError) must not make the
            # exception path drain an already-read stream (#521 review).
            self._body_consumed = True
            try:
                payload = json.loads(raw)
            except ValueError:
                self._json({"error": "malformed JSON"}, 400)
                return
            if not isinstance(payload, dict):
                self._json({"error": "object expected"}, 400)
                return
            # One edit at a time: the server is threaded. Validate,
            # then re-read strictly, write atomically, and verify by
            # re-reading — a config that cannot be read is never written.
            with _CONFIG_LOCK:
                try:
                    cfg = _read_config_strict()
                except ValueError:
                    self._json({"error": "config unreadable"}, 500)
                    return
                try:
                    if path == "/api/settings":
                        known = {r["key"] for r in
                                 _current_model_dict().get("rows", [])}
                        new = apply_settings_update(cfg, payload, known)
                    else:
                        new = apply_forecast_update(cfg, payload)
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                    return
                try:
                    _atomic_write_json(CONFIG, new)
                    if path == "/api/forecast":
                        fc = (load_config().get("forecast") or {})
                        for key in payload:
                            if fc.get(key) != payload[key]:
                                raise OSError("verify mismatch")
                    elif load_config() != new:
                        raise OSError("verify mismatch")
                except OSError:
                    sys.stderr.write(
                        "networth 500 %s: config write error\n" % path)
                    self._json({"error": "config unwritable"}, 500)
                    return
            if path == "/api/settings":
                # Rebuild from the last fetch: the page shows the change
                # at once, without reading Actual and PP again.
                if _cache.get("raw") is not None:
                    _do_rebuild(time.time(), _cache["raw"])
                else:
                    with _lock:
                        _cache["at"] = 0.0
                self._json({"ok": True})
                return
            model = _current_model_dict()
            self._json(forecast_projection(model, load_config(), _savings_per_year(model)))
        except Exception as e:  # noqa: BLE001 - never crash the server
            traceback.print_exc()
            try:
                if not getattr(self, "_body_consumed", True):
                    self.close_connection = True
                    self._drain_body()
                self._json({"error": str(e)}, 500)
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    server = http.server.ThreadingHTTPServer((args.host, args.port), Handler)
    if not warm_start():
        threading.Thread(target=current_model, daemon=True).start()
    threading.Thread(target=_refresh_loop, daemon=True).start()
    print("networth server on %s:%d" % (args.host, args.port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
