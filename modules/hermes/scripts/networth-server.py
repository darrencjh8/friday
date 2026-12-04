#!/usr/bin/env python3
"""Net worth web app (stdlib only).

Reads Actual Budget (actual-api) and Portfolio Performance (portfolio-tracker
pp-status) live, adds them up in SGD, and shows how fresh each account is and
what to do to refresh it: the last reconciled date of every Actual account
(and whether a statement has closed since), and the price and transaction
dates behind every Portfolio Performance portfolio and account.

Seven screens, Sum's names: Home, Accounts, Activity, Plan, Insights,
To Refresh, Settings; drill-downs: Retirement detail, Portfolio detail,
Allocation. Installable PWA (manifest + service worker + icons).

GET /                      app shell (Home); also /accounts, /accounts/<key>,
                           /activity, /plan, /insights, /refresh, /settings,
                           /retirement, /portfolio, /allocation, /forecast
GET /manifest.json         PWA manifest
GET /sw.js                 service worker
GET /icons/icon-192.png    PWA icon
GET /icons/icon-512.png    PWA icon
GET /api/networth          overview model (cached CACHE_SECONDS; ?refresh=1)
GET /api/summary           Home/Insights projection (small, from one model)
GET /api/activity          paged transactions + category aggregates
GET /api/benchmark         portfolio vs S&P 500, rebased to 100
GET /api/forecast          net worth projections at 5/10/20 years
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
   "pay_from": "actual:My SGD:Bank",           # account bills are paid from
   "pay_day": 25,                              # day of month pay lands
   "friday_app_url": "friday://...?account={key}&reason={reason}",
   "friday_web_url": "https://.../friday",
   "app_links": {"actual:My SGD:Card": "https://bank.example/card"},
   "min_refresh_sgd": 50,                      # smaller accounts never due
   "fresh_days": 30, "stale_days": 90}
Each complete build writes one snapshot a day to $NETWORTH_HISTORY.
The S&P 500 daily closes are cached in $NETWORTH_SPX_CACHE (24 h TTL).
Read-only towards both sources; nothing is logged except errors.
"""
import argparse
import csv
import datetime as dt
import http.server
import io
import json
import os
import struct
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zlib

PORT = int(os.environ.get("NETWORTH_PORT", "8301"))
ACTUAL_URL = os.environ.get("NETWORTH_ACTUAL_URL", "http://actual-api:3000")
PP_STATUS_URL = os.environ.get(
    "NETWORTH_PP_STATUS_URL",
    "http://portfolio-tracker:8081/tools/pp-status")
CONFIG = os.environ.get("NETWORTH_CONFIG", "/opt/data/networth/config.json")
HISTORY = os.environ.get("NETWORTH_HISTORY",
                         "/opt/data/networth/history.json")
SPX_CACHE = os.environ.get("NETWORTH_SPX_CACHE",
                           "/opt/data/networth/spx.json")
SPX_URL = "https://stooq.com/q/d/l/?s=%5Espx&i=d"
SPX_TTL_SECONDS = 24 * 3600
CACHE_SECONDS = int(os.environ.get("NETWORTH_CACHE_SECONDS", "600"))
# Comma-separated client IPs allowed besides loopback and the container's
# default gateway (host-loopback traffic arrives from it). Empty: allow all.
ALLOWED_CLIENTS = {ip.strip() for ip in os.environ.get(
    "NETWORTH_ALLOWED_CLIENTS", "").split(",") if ip.strip()}
HTTP_TIMEOUT = 180
TREND_MONTHS = 24
RECENT_TXNS = 60
HISTORY_MAX = 3660
ACTIVITY_PAGE = 50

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
STEP_PP_ACCOUNT = ("Send Friday the latest statement, or update the balance "
                   "in Portfolio Performance.")


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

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


def actual_rows(budget, currency, accounts, transactions, today, months,
                payees=None, categories=None):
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
        reconciled = max((t["date"] for t in txns if t.get("reconciled")),
                         default=None)
        last = txns[-1]["date"] if txns else None
        key = "actual:%s:%s" % (budget, a["name"])
        rows.append({
            "key": key, "source": "Actual", "name": a["name"],
            "budget": budget, "currency": currency,
            "offbudget": bool(a.get("offbudget")),
            "balance": monthly[-1] if monthly else 0.0,
            "reconciled": reconciled, "last_activity": last,
            "unreconciled": sum(1 for t in txns if not t.get("reconciled")
                                and (reconciled is None
                                     or t["date"] >= reconciled)),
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
            "price_date": None,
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


def default_group(row):
    if row["source"] == "Actual":
        if row["offbudget"]:
            return "Loans" if row["balance"] < 0 else "Other assets"
        return "Credit cards" if row["balance"] < 0 else "Cash"
    return "Investments"


def refresh_action(row, config, today):
    """What to do to refresh this account, and whether it is due now."""
    key = row["key"]
    steps = []
    reason = None
    due = row["fresh"]["level"] != "fresh"
    if row["source"] == "Actual":
        statement_like = (not row["offbudget"]) or row["group"] == "Loans"
        steps.append(STEP_STATEMENT if statement_like else STEP_BALANCE)
        day = (config.get("statement_day") or {}).get(key)
        if day:
            close = last_statement_close(
                int(day), today, int(config.get("statement_lag_days", 3)))
            if close and (row["reconciled"] is None
                          or row["reconciled"] < close.isoformat()):
                due = True
                reason = ("The statement closing %s is not reconciled yet."
                          % close.isoformat())
        if reason is None and due:
            reason = ("Never reconciled." if row["reconciled"] is None else
                      "Last reconciled %d days ago." % row["fresh"]["days"])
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
    custom = (config.get("refresh") or {}).get(key)
    if custom:
        steps = [custom]
    # Near-empty accounts (pass-through, dormant) are not worth a refresh.
    big_enough = abs(row["sgd"]) >= float(config.get("min_refresh_sgd", 50))
    return {"due": bool(due and row["counted"] and big_enough),
            "reason": reason, "steps": steps}


def compute_bills(rows, config, today):
    """Bills due before the next pay day, and whether they are covered.

    Card bills come from card accounts + statement_day config; annual bills
    come from config["bills"]. Returns a dict for the model["plan"].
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
                      "key": r["key"]})
    for b in config.get("bills") or []:
        try:
            due = dt.date.fromisoformat(str(b.get("due"))[:10])
            amount = float(b.get("amount") or 0)
        except (ValueError, TypeError):
            continue
        bills.append({"name": str(b.get("name") or "Bill"),
                      "amount": round(amount, 2), "due": due.isoformat(),
                      "kind": "annual", "key": None})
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
    due_total = round(sum(b["amount"] for b in bills
                          if b["due"] <= horizon.isoformat()), 2)
    pay_from_key = config.get("pay_from")
    pay_from_row = next((r for r in rows if r["key"] == pay_from_key),
                        None) if pay_from_key else None
    if pay_from_row is not None:
        pay_from_name = pay_from_row["name"]
        pay_from_balance = round(pay_from_row["sgd"], 2)
    else:
        labels = config.get("group_labels") or {}
        pay_from_name = labels.get("Cash", "Cash")
        pay_from_balance = round(sum(r["sgd"] for r in rows
                                     if r["group"] == "Cash"
                                     and r["counted"]), 2)
    return {"bills": bills,
            "next_pay_day": horizon.isoformat(),
            "horizon_label": horizon_label,
            "due_total": due_total,
            "covered": pay_from_balance >= due_total,
            "pay_from_name": pay_from_name,
            "pay_from_balance": pay_from_balance}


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
    if today.month == 1:
        last_month = "%d-12" % (today.year - 1)
        next_month = "%d-02" % today.year
    elif today.month == 12:
        last_month = "%d-11" % today.year
        next_month = "%d-01" % (today.year + 1)
    else:
        last_month = "%d-%02d" % (today.year, today.month - 1)
        next_month = "%d-%02d" % (today.year, today.month + 1)
    # Spending by category, this month vs last month.
    spend_this, spend_last = {}, {}
    for d in details.values():
        for t in d.get("transactions", []):
            amt = t.get("amount") or 0
            if amt >= 0:
                continue
            cat = t.get("category") or "Not sorted yet"
            date = t.get("date") or ""
            if date.startswith(this_month):
                spend_this[cat] = spend_this.get(cat, 0.0) + (-amt)
            elif date.startswith(last_month):
                spend_last[cat] = spend_last.get(cat, 0.0) + (-amt)
    total_this = sum(spend_this.values())
    total_last = sum(spend_last.values())
    if total_this > 0 and total_last > 0 and total_this != total_last:
        direction = "up" if total_this > total_last else "down"
        driver, driver_delta = None, 0.0
        for c in set(spend_this) | set(spend_last):
            delta = spend_this.get(c, 0.0) - spend_last.get(c, 0.0)
            if delta > driver_delta:
                driver, driver_delta = c, delta
        if driver:
            notes.append({
                "text": ("Spending was %s this month: S$%.0f against "
                         "S$%.0f last month, driven by %s (S$%.0f vs "
                         "S$%.0f).") % (direction, total_this, total_last,
                                        driver, spend_this.get(driver, 0.0),
                                        spend_last.get(driver, 0.0)),
                "route": "/activity"})
        else:
            notes.append({
                "text": ("Spending was %s this month: S$%.0f against "
                         "S$%.0f last month.") % (direction, total_this,
                                                  total_last),
                "route": "/activity"})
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
                "text": "%s moved your net worth most: %sS$%.0f vs last "
                        "month." % (row["name"],
                                    "+" if best_change >= 0 else "-",
                                    abs(best_change)),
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
                         "month: %s (S$%.0f, due %s).")
                        % (b["name"], b["amount"], b["due"]),
                "route": "/plan"})
            break
    return notes


def build_model(config, actual_data, pp_status, today, errors=()):
    """Combine both sources into (overview model, per-account details).

    actual_data: [(budget, currency, accounts, transactions, payees,
                   categories?)]
    pp_status: pp-status response or None when unavailable.
    """
    fresh_days = int(config.get("fresh_days", 30))
    stale_days = int(config.get("stale_days", 90))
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
    errors = list(errors)
    rows, details, month_labels = [], {}, []
    for entry in actual_data:
        budget, currency, accounts, txns = entry[:4]
        payees = entry[4] if len(entry) > 4 else {}
        categories = entry[5] if len(entry) > 5 else {}
        brows, bdetails, month_labels = actual_rows(
            budget, currency, accounts, txns, today, TREND_MONTHS, payees,
            categories)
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
        if r["source"] == "Actual":
            r["fresh"] = freshness(r["reconciled"], today, fresh_days,
                                   stale_days)
        else:
            r["fresh"] = freshness(r["price_date"] or r["last_activity"],
                                   today, fresh_days, stale_days)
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
    total = sum(groups.values())
    trend = [0.0] * len(month_labels)
    for r in rows:
        if r["source"] == "Actual" and r["counted"]:
            hist = details.get(r["key"], {}).get("history", {})
            for i, v in enumerate(hist.get("values_sgd") or []):
                trend[i] += v
    checks = []
    by_key = {r["key"]: r for r in rows}
    for c in config.get("checks", []):
        missing = [k for k in c.get("a", []) + c.get("b", [])
                   if k not in by_key]
        a = sum(by_key[k]["sgd"] for k in c.get("a", []) if k in by_key)
        b = sum(by_key[k]["sgd"] for k in c.get("b", []) if k in by_key)
        diff = a - b
        tolerance = max(50.0, 0.01 * max(abs(a), abs(b)))
        checks.append({"label": c.get("label", ""), "a": a, "b": b,
                       "a_keys": c.get("a", []), "b_keys": c.get("b", []),
                       "diff": diff, "ok": abs(diff) <= tolerance
                       and not missing, "missing": missing})
    plan = compute_bills(rows, config, today)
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
        "fx": rates,
        "configured": bool(config),
        "complete": pp_status is not None and not errors,
        "errors": errors,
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
            actual_data.append((b["id"], b.get("currency", "SGD"),
                                accounts, txns, payees, categories))
        except Exception as exc:  # noqa: BLE001 - shown on the page
            errors.append("Actual budget %s unavailable: %s"
                          % (b["id"], type(exc).__name__))
    try:
        pp = _get_json(PP_STATUS_URL, b"{}")
        if not isinstance(pp, dict) or pp.get("error"):
            raise ValueError("error response")
    except Exception as exc:  # noqa: BLE001 - shown on the page
        pp = None
        errors.append("Portfolio Performance unavailable: %s"
                      % type(exc).__name__)
    return actual_data, pp, errors


# --------------------------------------------------------------------------
# S&P 500 (Stooq, lazy — never during the model build)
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


def fetch_spx():
    """S&P 500 daily closes (Stooq ^SPX), cached 24 h; None on failure."""
    cached = load_spx_cache()
    if cached is not None:
        return cached
    try:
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
# Model cache (stale-while-revalidate)
# --------------------------------------------------------------------------

_cache = {"at": 0.0, "body": None, "details": {}, "rebuilding": False}
_lock = threading.Lock()


def _do_rebuild(now):
    """Fetch both sources, build the model, store it; returns the JSON body."""
    config = load_config()
    actual_data, pp, errors = fetch_sources(config)
    model, details = build_model(config, actual_data, pp,
                                 dt.date.today(), errors)
    try:
        history = record_snapshot(HISTORY, model)
    except OSError:
        sys.stderr.write("networth: history write failed\n")
        history = load_history(HISTORY)
    model["history"] = history
    model["generated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    body = json.dumps(model)
    with _lock:
        _cache.update(at=now, body=body, details=details)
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
    return _do_rebuild(now)


def account_detail(key):
    """Detail JSON for one account key, or None when unknown."""
    if _cache["body"] is None:
        current_model()
    detail = _cache["details"].get(key)
    if detail is None:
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
    }


def activity_projection(model, details, month, account, page):
    """Paged transactions + per-category aggregates for one month."""
    try:
        today = dt.date.fromisoformat(model["as_of"])
    except ValueError:
        today = dt.date.today()
    this_month = today.strftime("%Y-%m")
    if today.month == 1:
        last_month = "%d-12" % (today.year - 1)
    else:
        last_month = "%d-%02d" % (today.year, today.month - 1)
    if month not in (this_month, last_month):
        month = this_month
    prev_month = last_month if month == this_month else None
    # All transactions across accounts, newest first.
    txns = []
    by_key = {r["key"]: r for r in model["rows"]}
    for key, d in details.items():
        row = by_key.get(key)
        for t in d.get("transactions", []):
            txns.append({
                "date": t["date"], "payee": t.get("payee") or "",
                "category": t.get("category") or "Not sorted yet",
                "notes": t.get("notes") or "", "amount": t["amount"],
                "reconciled": bool(t.get("reconciled")),
                "account_key": key,
                "account_name": row["name"] if row else key})
    if account:
        txns = [t for t in txns if t["account_key"] == account]
    month_txns = [t for t in txns if t["date"].startswith(month)]
    prev_txns = ([t for t in txns if t["date"].startswith(prev_month)]
                 if prev_month else [])
    month_txns.sort(key=lambda t: (t["date"], t["payee"]), reverse=True)
    money_in = round(sum(t["amount"] for t in month_txns
                         if t["amount"] > 0), 2)
    money_out = round(sum(-t["amount"] for t in month_txns
                          if t["amount"] < 0), 2)
    cats = {}
    for t in month_txns:
        if t["amount"] >= 0:
            continue
        c = cats.setdefault(t["category"], {"total": 0.0, "count": 0})
        c["total"] += -t["amount"]
        c["count"] += 1
    prev_cats = {}
    for t in prev_txns:
        if t["amount"] >= 0:
            continue
        prev_cats[t["category"]] = (prev_cats.get(t["category"], 0.0)
                                    + (-t["amount"]))
    categories = []
    for name, c in sorted(cats.items(), key=lambda kv: -kv[1]["total"]):
        prev = prev_cats.get(name, 0.0)
        categories.append({"name": name, "total": round(c["total"], 2),
                           "count": c["count"],
                           "share": (round(c["total"] / money_out, 4)
                                     if money_out else 0.0),
                           "prev_total": round(prev, 2),
                           "change": round(c["total"] - prev, 2)})
    total = len(month_txns)
    pages = max(1, (total + ACTIVITY_PAGE - 1) // ACTIVITY_PAGE)
    page = max(1, min(page, pages))
    start = (page - 1) * ACTIVITY_PAGE
    return {"month": month, "this_month": this_month,
            "last_month": last_month,
            "transactions": month_txns[start:start + ACTIVITY_PAGE],
            "total_count": total, "page": page, "pages": pages,
            "money_in": money_in, "money_out": money_out,
            "ahead": round(money_in - money_out, 2),
            "categories": categories}


def benchmark_projection(period, model, spx=None):
    """Portfolio vs S&P 500, both rebased to 100 at the period start.

    `spx` is the cached/fetched S&P 500 closes (list of {date, close});
    when None it is fetched lazily here. Independent of the model build:
    a Stooq outage returns available=false, never a broken chart.
    """
    history = model.get("history") or []
    if spx is None:
        spx = fetch_spx()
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
        as_of = dt.date.today()
    days = {"1M": 30, "6M": 180, "1Y": 365, "2Y": 730}.get(period)
    if days is not None:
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
            "return_type": "price return", "source": "Stooq ^SPX",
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


def forecast_projection(model, config):
    """Project the net worth total 5/10/20 years out (not advice).

    Compound growth of the current total plus an end-of-year annuity for
    the annual contribution. Pure function (no I/O). `config` carries the
    optional `forecast` key; when it is absent the defaults apply and are
    labelled as assumptions, never presented as fact.
    """
    total = model["total"]
    fc = (config or {}).get("forecast") or {}
    try:
        r = float(fc.get("expected_return", 0.04))
    except (TypeError, ValueError):
        r = 0.04
    # Annual contribution: from config, else the recent net-worth pace
    # (total change over the available daily snapshots, annualised), else 0.
    history = model.get("history") or []
    if fc.get("annual_contribution") is not None:
        try:
            contrib = float(fc["annual_contribution"])
        except (TypeError, ValueError):
            contrib = 0.0
        source = "config"
        window_days = None
    elif len(history) >= 2:
        try:
            first = dt.date.fromisoformat(history[0]["date"])
            last = dt.date.fromisoformat(history[-1]["date"])
            days = (last - first).days
        except (KeyError, ValueError):
            days = 0
        if days > 0:
            contrib = round((history[-1]["total"] - history[0]["total"])
                            * 365 / days, 2)
            source = "history"
            window_days = days
        else:
            contrib = 0.0
            source = "none"
            window_days = None
    else:
        contrib = 0.0
        source = "none"
        window_days = None
    horizons = []
    for n in (5, 10, 20):
        if r != 0:
            value = total * (1 + r) ** n + contrib * (((1 + r) ** n - 1) / r)
        else:
            value = total + contrib * n
        horizons.append({"years": n, "total": round(value, 2)})
    assumptions = {"annual_contribution": contrib,
                   "expected_return": r,
                   "contribution_source": source}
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


def _icon_png(size):
    """Small PNG: blue field, three white bars rising left to right.

    A simple mark for this app (not Sum's Sigma). Built with stdlib only.
    """
    bg = bytes((42, 120, 214))      # app blue
    white = bytes((255, 255, 255))
    bw = max(4, size // 8)
    gap = max(2, size // 16)
    total_w = 3 * bw + 2 * gap
    x0 = (size - total_w) // 2
    baseline = size - size // 8
    bars = []
    for i in range(3):
        h = int(size * (0.35 + 0.2 * i))
        bars.append((x0 + i * (bw + gap), x0 + i * (bw + gap) + bw,
                     baseline - h))
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # filter: none
        row = bytearray(bg * size)
        for (x_start, x_end, top) in bars:
            if top <= y < baseline:
                row[x_start * 3:x_end * 3] = white * (x_end - x_start)
        raw += row
    png = bytearray(b"\x89PNG\r\n\x1a\n")
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2,
                                           0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    png += _png_chunk(b"IEND", b"")
    return bytes(png)


_ICON_192 = _icon_png(192)
_ICON_512 = _icon_png(512)

MANIFEST = {
    "name": "Net Worth",
    "short_name": "Net Worth",
    "description": "Net worth, CPF & HDB, for Singapore — read-only.",
    "icons": [
        {"src": "icons/icon-192.png", "sizes": "192x192",
         "type": "image/png"},
        {"src": "icons/icon-512.png", "sizes": "512x512",
         "type": "image/png"},
        {"src": "icons/icon-512.png", "sizes": "512x512",
         "type": "image/png", "purpose": "maskable"},
    ],
    "theme_color": "#2a78d6",
    "background_color": "#f4f4f2",
    "display": "standalone",
    "start_url": ".",
}
MANIFEST_JSON = json.dumps(MANIFEST)

SW = r"""const CACHE = "networth-v1";
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(["./",
    "./manifest.json", "./icons/icon-192.png",
    "./icons/icon-512.png"])).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter(
    (k) => k !== CACHE).map((k) => caches.delete(k)))).then(
    () => self.clients.claim()));
});
function swr(request) {
  return caches.open(CACHE).then((cache) => cache.match(request).then(
    (cached) => {
      const network = fetch(request).then((res) => {
        if (res && res.ok) cache.put(request, res.clone());
        return res;
      }).catch(() => cached || new Response("offline", {status: 503}));
      return cached || network;
    }));
}
self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  if (e.request.mode === "navigate") {
    // Shell: network first so a bad deploy self-heals within one load;
    // fall back to the cached shell offline.
    e.respondWith(fetch(e.request).then((res) => {
      if (res && res.ok) caches.open(CACHE).then(
        (c) => c.put(e.request, res.clone()));
      return res;
    }).catch(() => caches.match(e.request).then(
      (r) => r || caches.match("./"))));
    return;
  }
  e.respondWith(swr(e.request));
});
"""


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#2a78d6">
<link rel="manifest" href="manifest.json">
<link rel="apple-touch-icon" href="icons/icon-192.png">
<title>Net worth</title>
<style>
:root{color-scheme:light;--bg:#f4f4f2;--surface:#fcfcfb;--ink:#0b0b0b;
--ink2:#52514e;--muted:#7a7974;--line:#e4e3df;--grid:#ecebe7;--hover:#f0f0ec;
--s1:#2a78d6;--s2:#eb6834;--good:#0ca30c;--warn:#fab219;--serious:#ec835a;
--crit:#d03b3b}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])){
color-scheme:dark;--bg:#121211;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;
--muted:#8f8e86;--line:#2e2e2c;--grid:#262624;--hover:#232321;--s1:#3987e5;
--s2:#d95926}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#121211;--surface:#1a1a19;
--ink:#f0efec;--ink2:#c3c2b7;--muted:#8f8e86;--line:#2e2e2c;--grid:#262624;
--hover:#232321;--s1:#3987e5;--s2:#d95926}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
#side{position:fixed;left:0;top:0;bottom:0;width:216px;background:var(--surface);
border-right:1px solid var(--line);padding:16px 12px;display:flex;
flex-direction:column;gap:2px;z-index:6}
#side .brand{font-weight:700;font-size:1.15rem;padding:4px 8px 10px}
#side a.nl{display:flex;justify-content:space-between;align-items:center;
padding:9px 10px;border-radius:9px;color:var(--ink);text-decoration:none;
font-size:14.5px}
#side a.nl:hover{background:var(--hover)}
#side a.nl.on{background:var(--hover);font-weight:600}
#side .badge{background:var(--warn);color:#111;border-radius:10px;
font-size:11.5px;font-weight:700;padding:1px 7px}
#side .foot{margin-top:auto;font-size:12px;color:var(--muted);padding:8px}
#wrap{margin-left:216px;min-height:100vh}
main{max-width:1020px;margin:0 auto;padding:12px 16px 64px}
header{display:flex;justify-content:space-between;align-items:center;gap:8px;
flex-wrap:wrap;position:sticky;top:0;background:var(--bg);padding:8px 0;
z-index:5}
h1{font-size:1.35rem;margin:0}h1 a{color:inherit;text-decoration:none}
h2{font-size:1rem;margin:0 0 10px}
a{color:var(--s1)}
.crumbs{font-size:13px;color:var(--ink2);margin:4px 0 0}
.card{background:var(--surface);border:1px solid var(--line);border-radius:14px;
padding:16px;margin-top:14px}
.hero{font-size:2.3rem;font-weight:700;letter-spacing:-.02em;margin:2px 0}
.sub{color:var(--ink2);font-size:13px}
.muted{color:var(--muted)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.grid2>.card{margin-top:0}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}
table{width:100%;border-collapse:collapse;font-size:13.5px}
.tblwrap{overflow-x:auto}
th,td{text-align:left;padding:7px 6px;border-bottom:1px solid var(--line);
vertical-align:top}
th{color:var(--ink2);font-weight:600;white-space:nowrap}
th.sort{cursor:pointer;user-select:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;
white-space:nowrap}
tr.link{cursor:pointer}tr.link:hover td{background:var(--hover)}
tr.off td{color:var(--muted)}
tr.rec td:first-child{box-shadow:inset 3px 0 var(--good)}
.chip{display:inline-flex;gap:4px;align-items:center;font-size:12px;
font-weight:600;white-space:nowrap}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block}
.banner{border-left:4px solid var(--serious);padding:8px 12px;margin-top:12px;
background:var(--surface);border-radius:8px;font-size:14px}
.note{border-left:4px solid var(--s1);padding:10px 12px;border-radius:8px;
background:var(--hover);margin:8px 0;font-size:14px}
.todo{border-left:4px solid var(--warn);padding:10px 12px;border-radius:8px;
background:var(--hover);margin:8px 0}
.todo.crit{border-left-color:var(--crit)}
.todo b{font-weight:600}
.steps{margin:6px 0 0;padding-left:18px}
button,select,input[type=search]{font:inherit;font-size:14px;
border:1px solid var(--line);background:var(--surface);color:var(--ink);
border-radius:8px;padding:5px 10px}
button{cursor:pointer;min-height:36px}
button.primary{background:var(--s1);border-color:var(--s1);color:#fff;
font-weight:600}
button:disabled{opacity:.55;cursor:default}
.legend{display:flex;gap:14px;font-size:12.5px;color:var(--ink2);
margin-bottom:6px;flex-wrap:wrap}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;
margin-right:5px;vertical-align:-1px}
svg text{fill:var(--ink2);font-size:11px}
svg .bar{cursor:pointer}
.tip{position:fixed;pointer-events:none;background:var(--surface);
color:var(--ink);border:1px solid var(--line);border-radius:8px;
padding:6px 9px;font-size:12.5px;box-shadow:0 4px 14px rgba(0,0,0,.12);
display:none;z-index:9;max-width:320px}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;
margin-bottom:8px}
.kv{display:flex;gap:22px;flex-wrap:wrap;margin-top:6px}
.kv div{min-width:120px}.kv b{display:block;font-size:15px}
.seg{display:inline-flex;gap:2px;border:1px solid var(--line);
border-radius:9px;padding:2px;background:var(--surface)}
.seg button{border:0;background:transparent;padding:4px 10px;min-height:28px;
border-radius:7px}
.seg button.on{background:var(--hover);font-weight:600}
#tabs{display:none}
.skel{border-radius:14px;background:var(--hover);min-height:110px;
margin-top:14px;animation:pl 1.2s ease-in-out infinite}
@keyframes pl{0%,100%{opacity:.55}50%{opacity:1}}
.pill{display:inline-block;border:1px solid var(--line);border-radius:20px;
padding:2px 10px;font-size:12.5px;margin:2px 4px 2px 0}
@media (max-width:760px){
#side{display:none}
#wrap{margin-left:0}
main{padding:10px 12px 96px}
.grid2,.row2{grid-template-columns:1fr}
.hide-sm{display:none}.hero{font-size:1.9rem}
#tabs{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:6;
background:var(--surface);border-top:1px solid var(--line);
padding:4px 2px calc(4px + env(safe-area-inset-bottom))}
#tabs a{flex:1;text-align:center;text-decoration:none;color:var(--ink2);
font-size:11.5px;padding:6px 0 4px;position:relative}
#tabs a.on{color:var(--s1);font-weight:600}
#tabs .tb{display:block;font-size:19px;line-height:1.1}
#tabs .badge{position:absolute;top:2px;right:calc(50% - 22px);
background:var(--warn);color:#111;border-radius:10px;font-size:10.5px;
font-weight:700;padding:0 6px}
#moreMenu{position:fixed;right:8px;bottom:64px;z-index:8;background:
var(--surface);border:1px solid var(--line);border-radius:12px;
box-shadow:0 8px 24px rgba(0,0,0,.16);padding:6px;display:none}
#moreMenu a{display:block;padding:10px 14px;color:var(--ink);
text-decoration:none;border-radius:8px}
#moreMenu a:hover{background:var(--hover)}
}
</style></head><body>
<nav id="side" aria-label="Screens"><div class="brand">Net worth</div>
<div id="sideNav"></div>
<div class="foot" id="sideFoot"></div></nav>
<div id="wrap"><main>
<header><div><h1 id="screenTitle">Net worth</h1>
<div class="crumbs" id="crumbs"></div></div>
<div class="filters"><button id="hideBtn" aria-pressed="false"
title="Hide balances">Hide balances</button>
<select id="theme" aria-label="Theme">
<option value="">Auto</option><option value="light">Light</option>
<option value="dark">Dark</option></select>
<button id="refresh" title="Read both sources again">Reload data</button>
</div></header>
<div id="banners"></div>
<div id="view"></div>
<p class="sub" id="gen"></p>
</main></div>
<nav id="tabs" aria-label="Screens"></nav>
<div id="moreMenu"></div>
<div class="tip" id="tip"></div>
<script>
const $=s=>document.querySelector(s);
// Mount prefix: the path before the app route ("" on :8301, "/networth"
// behind the reminders proxy). All API/asset URLs hang off it.
function mountAndRoute(){
  let p=location.pathname.replace(/\/+$/,"")||"/";
  const suf=["/activity","/plan","/insights","/refresh","/settings",
    "/accounts","/retirement","/portfolio","/allocation","/forecast"];
  for(const s of suf){
    if(p===s)return{mount:"",route:s};
    if(p.endsWith(s))return{mount:p.slice(0,p.length-s.length),route:s};
  }
  const m=p.match(/^(.*)(\/accounts\/.+)$/);
  if(m)return{mount:m[1],route:m[2]};
  return{mount:p==="/"? "":p,route:"/"};
}
const MR=mountAndRoute(),MOUNT=MR.mount;
const BASE=MOUNT+"/api";
const NAV=[["/","Home","⌂"],["/accounts","Accounts","▦"],
  ["/activity","Activity","◔"],["/plan","Plan","☰"],
  ["/insights","Insights","✦"],["/forecast","Forecast","↗"],
  ["/refresh","To refresh","↻"],
  ["/settings","Settings","⚙"]];
const TITLES={"/":"Home","/accounts":"Accounts","/activity":"Activity",
  "/plan":"Plan","/insights":"Insights","/forecast":"Forecast",
  "/refresh":"To refresh",
  "/settings":"Settings","/retirement":"Retirement","/portfolio":"Portfolio",
  "/allocation":"Allocation"};
const fmt=(v,d=0)=>hideBal?"S$ ••••":v==null?"–":(v<0?"-":"")+"S$"+
  Math.abs(v).toLocaleString("en-SG",{minimumFractionDigits:d,
  maximumFractionDigits:d});
const num=(v,d=2)=>hideBal?"••••":v==null?"–":(+v).toLocaleString("en-SG",
  {minimumFractionDigits:d,maximumFractionDigits:d});
const LV={fresh:["var(--good)","✓","Fresh"],aging:["var(--warn)","!",
  "Aging"],stale:["var(--crit)","✕","Stale"],never:["var(--crit)",
  "–","Never"]};
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",
  ">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const enc=encodeURIComponent;
let hideBal=false;
try{hideBal=localStorage.getItem("nw-hide")==="1"}catch(e){}
let M=null,S=null,ACT=null,BENCH=null;
let period="1Y"; // shared Home trend + Insights period state
let actMonth="",actAccount="",actPage=1,actQ="";
const th=(()=>{try{return localStorage.getItem("nw-theme")||""}catch(e){
  return ""}})();
if(th)document.documentElement.dataset.theme=th;$("#theme").value=th;
$("#theme").onchange=e=>{const v=e.target.value;try{localStorage.setItem(
  "nw-theme",v)}catch(_){}if(v)document.documentElement.dataset.theme=v;
  else delete document.documentElement.dataset.theme;};
function setHide(v){hideBal=v;try{localStorage.setItem("nw-hide",
  v?"1":"0")}catch(e){}$("#hideBtn").setAttribute("aria-pressed",
  v?"true":"false");$("#hideBtn").textContent=v?"Show balances":
  "Hide balances";route();}
$("#hideBtn").onclick=()=>setHide(!hideBal);
$("#hideBtn").textContent=hideBal?"Show balances":"Hide balances";
$("#hideBtn").setAttribute("aria-pressed",hideBal?"true":"false");
const tip=$("#tip");
function showTip(e,html){tip.innerHTML=html;tip.style.display="block";
  const x=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8);
  const y=Math.min(e.clientY+14,innerHeight-tip.offsetHeight-8);
  tip.style.left=x+"px";tip.style.top=y+"px";}
function hideTip(){tip.style.display="none";}
function chip(f,label){const l=LV[f.level];return `<span class="chip"><span
  class="dot" style="background:${l[0]}"></span>${l[1]} ${label||l[2]}${
  f.days!=null?" · "+f.days+"d":""}</span>`;}
function freshWords(f){return f.level==="never"?"never updated":
  f.level==="fresh"?`updated ${f.days}d ago`:
  `${f.level} — ${f.days}d`;}
const srcLabel=r=>r.source=="Actual"?"Actual · "+r.budget:
  "Portfolio Performance";
function navHTML(cur, due){
  const items=NAV.map(([r,t])=>{
    const b=r==="/refresh"&&due?` <span class="badge">${due}</span>`:"";
    return `<a class="nl ${cur===r?"on":""}" href="${MOUNT+r}">${t}${b}</a>`;
  }).join("");
  return items;
}
function renderNav(cur){
  const due=S?S.due_refresh_count:(M?M.rows.filter(r=>r.action.due).length:0);
  $("#sideNav").innerHTML=navHTML(cur,due);
  $("#sideFoot").innerHTML=S&&S.generated_at?`Updated ${esc(
    S.generated_at.slice(0,16).replace("T"," "))}`:"";
  const tabs=[["/","Home","⌂"],["/accounts","Accounts","▦"],
    ["/activity","Activity","◔"],["/plan","Plan","☰"]];
  $("#tabs").innerHTML=tabs.map(([r,t,ic])=>
    `<a class="${cur===r?"on":""}" href="${MOUNT+r}"><span
    class="tb">${ic}</span>${t}</a>`).join("")+
    `<a href="#" id="moreTab"><span class="tb">···</span>More${
    due?`<span class="badge">${due}</span>`:""}</a>`;
  $("#moreTab").onclick=e=>{e.preventDefault();
    const mm=$("#moreMenu");
    mm.style.display=mm.style.display==="block"?"none":"block";
    mm.innerHTML=[["/insights","Insights"],["/forecast","Forecast"],
      ["/refresh","To refresh"],
      ["/settings","Settings"]].map(([r,t])=>
      `<a href="${MOUNT+r}">${t}${r==="/refresh"&&due?` (${due})`:""}</a>`)
      .join("");};
}
function go(route){history.pushState(null,"",MOUNT+route);route();
  scrollTo(0,0);$("#moreMenu").style.display="none";}
function skeleton(n){return Array.from({length:n},
  ()=>`<div class="skel"></div>`).join("");}
async function jget(url){
  const r=await fetch(url);
  if(!r.ok)throw new Error("HTTP "+r.status);
  return r.json();
}
async function ensureSummary(){
  if(!S)S=await jget(BASE+"/summary");
  return S;
}
async function ensureModel(){
  if(!M)M=await jget(BASE+"/networth");
  return M;
}
function showBanners(){
  if(!S&&!M)return;
  const errs=[...(S?S.errors:[]),...(M?M.errors:[])];
  const b=[...new Set(errs)];
  if(S&&!S.configured)b.push("No config file yet, so mirrored accounts "+
    "may be counted twice.");
  $("#banners").innerHTML=b.map(x=>`<div class="banner">⚠ ${esc(x)}
    </div>`).join("");
  const gen=S?S.generated_at:(M?M.generated_at:"");
  if(gen)$("#gen").textContent=`Data read ${gen}.`;
}
function errCard(e,retry){
  return `<section class="card"><p>Could not load: ${esc(e.message)}</p>
  <p><button onclick="${retry}">Retry</button></p></section>`;
}

function line(el,labels,values,label,empty){
  if(!values||values.length<2){el.innerHTML=`<p class="muted">${empty}</p>`;
    return;}
  const W=900,H=230,L=72,R=12,T=10,B=26;
  let lo=Math.min(...values),hi=Math.max(...values);
  if(lo>0&&lo<hi*0.5)lo=0;const pad=(hi-lo)*0.08||Math.abs(hi)*0.05||1;
  lo-=pad;hi+=pad;
  const X=i=>L+(W-L-R)*i/(values.length-1),Y=v=>T+(H-T-B)*(hi-v)/(hi-lo);
  const big=Math.max(Math.abs(lo),Math.abs(hi))>=10000;
  let s=`<svg viewBox="0 0 ${W} ${H}" width="100%" role="img"
    aria-label="${esc(label)}">`;
  for(let k=0;k<=4;k++){const v=lo+(hi-lo)*k/4,y=Y(v);s+=`<line x1="${L}"
    x2="${W-R}" y1="${y}" y2="${y}" stroke="var(--grid)"/><text x="${L-6}"
    y="${y+4}" text-anchor="end">${big?fmt(v/1000)+"k":fmt(v)}</text>`;}
  if(lo<0&&hi>0)s+=`<line x1="${L}" x2="${W-R}" y1="${Y(0)}" y2="${Y(0)}"
    stroke="var(--muted)"/>`;
  const step=Math.ceil(labels.length/8);
  labels.forEach((l,i)=>{if(i%step==0||i==labels.length-1)s+=`<text
    x="${X(i)}" y="${H-6}" text-anchor="middle">${esc(l.slice(0,7))}</text>`;});
  s+=`<polyline fill="none" stroke="var(--s1)" stroke-width="2"
    stroke-linejoin="round" points="${values.map((v,i)=>X(i)+","+Y(v))
    .join(" ")}"/><line class="xh" stroke="var(--muted)" stroke-dasharray="3 3"
    y1="${T}" y2="${H-B}" visibility="hidden"/><circle class="xd" r="4.5"
    fill="var(--s1)" stroke="var(--surface)" stroke-width="2"
    visibility="hidden"/><rect x="${L}" y="0" width="${W-L-R}" height="${H}"
    fill="transparent" class="hit"/></svg>`;
  el.innerHTML=s;const svg=el.querySelector("svg"),hit=svg.querySelector(
    ".hit"),xh=svg.querySelector(".xh"),xd=svg.querySelector(".xd");
  const at=e=>{const r=svg.getBoundingClientRect(),x=(e.clientX-r.left)*W/
    r.width;return Math.max(0,Math.min(values.length-1,Math.round((x-L)/
    (W-L-R)*(values.length-1))));};
  hit.addEventListener("pointermove",e=>{const i=at(e);xh.setAttribute("x1",
    X(i));xh.setAttribute("x2",X(i));xd.setAttribute("cx",X(i));
    xd.setAttribute("cy",Y(values[i]));xh.setAttribute("visibility","visible");
    xd.setAttribute("visibility","visible");showTip(e,`<b>${esc(labels[i])}
    </b><br>${fmt(values[i],2)}`);});
  hit.addEventListener("pointerleave",()=>{hideTip();xh.setAttribute(
    "visibility","hidden");xd.setAttribute("visibility","hidden");});
}
const CATCOL=["#2a78d6","#eb6834","#0ca30c","#fab219","#8e44ad","#16a085",
  "#d03b3b","#7a7974"];
function ring(el,items,label){
  if(!items||!items.length){el.innerHTML=`<p class="muted">Nothing here
    yet.</p>`;return;}
  const total=items.reduce((s,x)=>s+x.value,0)||1;
  const cx=100,cy=100,r=80,ir=54;let a0=-Math.PI/2;
  let s=`<svg viewBox="0 0 200 200" width="200" height="200" role="img"
    aria-label="${esc(label)}">`;
  items.forEach((it,i)=>{
    const frac=it.value/total,a1=a0+frac*Math.PI*2;
    const large=frac>0.5?1:0;
    const x0=cx+r*Math.cos(a0),y0=cy+r*Math.sin(a0);
    const x1=cx+r*Math.cos(a1),y1=cy+r*Math.sin(a1);
    const x2=cx+ir*Math.cos(a1),y2=cy+ir*Math.sin(a1);
    const x3=cx+ir*Math.cos(a0),y3=cy+ir*Math.sin(a0);
    s+=`<path d="M ${x0.toFixed(1)} ${y0.toFixed(1)} A ${r} ${r} 0 ${large} 1
      ${x1.toFixed(1)} ${y1.toFixed(1)} L ${x2.toFixed(1)} ${y2.toFixed(1)}
      A ${ir} ${ir} 0 ${large} 0 ${x3.toFixed(1)} ${y3.toFixed(1)} Z"
      fill="${CATCOL[i%CATCOL.length]}"><title>${esc(it.name)}:
      ${fmt(it.value)}</title></path>`;
    a0=a1;
  });
  s+=`<text x="100" y="96" text-anchor="middle" style="font-size:15px;
    font-weight:700;fill:var(--ink)">${fmt(total)}</text><text x="100"
    y="114" text-anchor="middle" style="font-size:11px">spent</text></svg>`;
  el.innerHTML=s;
}
function groupBars(m,onlyCounted){
  const known=[...m.asset_groups,...m.liability_groups];
  const rows=[...m.asset_groups.map(g=>[g,m.groups[g]||0,"a"]),
    ...m.liability_groups.map(g=>[g,m.groups[g]||0,"l"]),
    ...Object.keys(m.groups).filter(g=>!known.includes(g))
    .map(g=>[g,m.groups[g],"a"])].filter(r=>Math.abs(r[1])>=0.5);
  const max=Math.max(1,...rows.map(r=>Math.abs(r[1])));
  const W=470,rowH=32,L=104,R=100,H=rows.length*rowH+4;
  const disp=g=>(m.group_display||{})[g]||g;
  let s=`<div class="legend"><span><i style="background:var(--s1)"></i>What
    you have</span><span><i style="background:var(--s2)"></i>What you
    owe</span></div><svg viewBox="0 0 ${W} ${H}" width="100%" role="img"
    aria-label="Net worth by group">`;
  rows.forEach((r,i)=>{const y=i*rowH+4,w=Math.max(2,(W-L-R)*Math.abs(r[1])
    /max),pct=m.total?(100*r[1]/m.total).toFixed(1):"0";
    s+=`<g class="bar" data-go="/accounts?group=${enc(r[0])}"
      data-tip="${esc(disp(r[0]))}: ${fmt(r[1])} · ${pct}% of net worth">
      <rect x="0" y="${y}" width="${W}" height="${rowH}" fill="transparent"/>
      <text x="0" y="${y+16}" style="fill:var(--ink)">${esc(disp(r[0]))}
      </text><rect x="${L}" y="${y+4}" width="${w}" height="16" rx="4"
      fill="var(--${r[2]=="a"?"s1":"s2"})"/><text x="${L+w+6}" y="${y+16}"
      style="fill:var(--ink)">${fmt(r[1])}</text></g>`;});
  return s+"</svg>";
}
// To Refresh task state (localStorage, per device). A task can only be
// hidden, never marked fresh by dismissal: the stored reason must still
// match the account's current due reason, or the task reappears.
function taskState(){
  try{return JSON.parse(localStorage.getItem("nw-tasks")||"{}")}catch(e){
    return {};}
}
function saveTaskState(st){
  try{localStorage.setItem("nw-tasks",JSON.stringify(st))}catch(e){}
}
function taskHidden(r){
  const st=taskState()[r.key];
  if(!st||st.reason!==r.action.reason)return false;
  if(st.until&&st.until<new Date().toISOString().slice(0,10))return false;
  return true;
}
function taskDone(key,reason){
  const st=taskState();st[key]={reason};saveTaskState(st);route();
}
function taskSnooze(key,reason){
  const st=taskState();const d=new Date(Date.now()+7*864e5);
  st[key]={reason,until:d.toISOString().slice(0,10)};saveTaskState(st);
  route();
}
function fridayAppUrl(key,reason){
  const t=M?M.friday_app_url:"";
  if(!t)return null;
  return t.replace("{key}",enc(key)).replace("{reason}",enc(reason||""));
}
function todoItem(r){
  const crit=["stale","never"].includes(r.fresh.level);
  const appUrl=fridayAppUrl(r.key,r.action.reason);
  const webUrl=M?M.friday_web_url:"";
  const appLink=(M?M.app_links||{}:{})[r.key];
  const primary=appUrl?`<a class="primary" href="${esc(appUrl)}"
    style="display:inline-block;text-decoration:none"><button
    class="primary">Open in Friday</button></a>`
    :webUrl?`<a href="${esc(webUrl)}" target="_blank" rel="noopener"
    style="display:inline-block;text-decoration:none"><button
    class="primary">Open in Friday (web)</button></a>`:"";
  return `<div class="todo ${crit?"crit":""}"><a href="${MOUNT}/accounts/${
    enc(r.key)}"><b>${esc(r.name)}</b></a> <span class="sub">${esc(
    srcLabel(r))}</span> ${chip(r.fresh)}
    <div class="sub">${esc(r.action.reason||"")}</div>
    <div class="sub">Amount affected: ${fmt(r.sgd,2)}</div>
    <div class="sub">${esc((r.action.steps||[])[0]||"")}</div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
    ${primary}${appLink?`<a href="${esc(appLink)}" target="_blank"
    rel="noopener" style="display:inline-block;text-decoration:none">
    <button>Open bank / broker app</button></a>`:""}
    <button onclick="taskDone('${esc(r.key)}','${esc(
      (r.action.reason||"").replace(/'/g,"\\'"))}')">Mark done</button>
    <button onclick="taskSnooze('${esc(r.key)}','${esc(
      (r.action.reason||"").replace(/'/g,"\\'"))}')">Snooze 7 days</button>
    </div></div>`;
}
function acctTable(rows,opts={}){
  const key={name:r=>r.name.toLowerCase(),group:r=>r.display_group||r.group,
    sgd:r=>r.sgd,age:r=>r.fresh.days??1e9,
    last:r=>r.last_activity||""}[opts.sortK||"age"];
  const dir=opts.sortDir||-1;
  rows=[...rows].sort((a,b)=>{const x=key(a),y=key(b);
    return(x<y?-1:x>y?1:0)*dir;});
  const h=(k,t,c="")=>`<th class="sort ${c}" data-sort="${k}">${t}${
    (opts.sortK||"age")==k?(dir>0?" ▲":" ▼"):""}</th>`;
  return `<table><thead><tr>${h("name","Account")}${opts.group===false?"":
    h("group","Group","hide-sm")}${h("sgd","SGD","num")}${h("age","Data age")}
    ${h("last","Last activity","hide-sm")}</tr></thead><tbody>${rows.map(r=>
    `<tr class="link ${r.counted?"":"off"}" data-go="/accounts/${enc(r.key)}">
    <td>${esc(r.name)}<div class="sub">${esc(srcLabel(r))}${r.counted?"":
    " · not counted"}</div></td>${opts.group===false?"":`<td
    class="hide-sm">${esc(r.display_group||r.group)}</td>`}<td
    class="num">${fmt(r.sgd,2)}</td><td>${chip(r.fresh)}${r.action.due?
    `<div class="sub">↻ refresh</div>`:""}</td><td class="hide-sm">${esc(
    r.last_activity||"–")}</td></tr>`).join("")||`<tr><td colspan="5"
    class="muted">No accounts match.</td></tr>`}</tbody></table>`;
}

function spark(values){
  if(!values||values.length<2)return "";
  const w=64,h=20,lo=Math.min(...values),hi=Math.max(...values);
  const pad=(hi-lo)*0.1||1,lo2=lo-pad,hi2=hi+pad;
  const X=i=>w*i/(values.length-1),Y=v=>h-2-(h-4)*(v-lo2)/(hi2-lo2);
  return `<svg viewBox="0 0 ${w} ${h}" width="64" height="20"
    aria-hidden="true"><polyline fill="none" stroke="var(--s1)"
    stroke-width="1.5" points="${values.map((v,i)=>X(i).toFixed(1)+","+
    Y(v).toFixed(1)).join(" ")}"/></svg>`;
}
function groupSeries(m,g){
  return (m.history||[]).map(h=>({date:h.date,
    value:(h.groups||{})[g]||0}));
}
function periodSlice(labels,values,p){
  const n=p==="6M"?6:p==="1Y"?12:p==="2Y"?24:labels.length;
  return{labels:labels.slice(-n),values:values.slice(-n)};
}
function segHTML(opts,cur,fn){
  return `<span class="seg">${opts.map(o=>`<button class="${o===cur?
    "on":""}" onclick="${fn}('${o}')">${o}</button>`).join("")}</span>`;
}
async function viewHome(){
  $("#screenTitle").textContent="Home";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(4);
  renderNav("/");
  try{await ensureSummary();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const s=S,m=s;
  const t=periodSlice(m.trend_monthly.labels,m.trend_monthly.values,period);
  const plan=m.plan||{};
  const dueList=(M?M.rows:[]).filter(r=>r.action.due);
  const worst=dueList.sort((a,b)=>(b.fresh.days??1e9)-(a.fresh.days??1e9))[0];
  const missLabel={oa:"CPF Ordinary Account",ia:"CPF Investment Account"};
  const miss=(s.housing_missing||[]).map(x=>missLabel[x]||x).join(" and ");
  const hp=s.housing_parts||{};
  $("#view").innerHTML=`
  <section class="card"><div class="sub">Net worth (SGD)</div>
  <div class="hero">${fmt(s.total)}</div>
  <div class="kv"><div><span class="sub">What you have</span><b>${fmt(
    s.have)}</b></div><div><span class="sub">What you owe</span><b>${fmt(
    s.owe)}</b></div></div>
  <div class="sub">${s.change_month!=null?`${s.change_month>=0?"+":""}${fmt(
    s.change_month)} since ${esc(s.change_month_since||"")}`:""}${s.change_day
    !=null?` · ${s.change_day>=0?"+":""}${fmt(s.change_day)} since ${
    esc(s.change_day_since||"")}`:""}</div>
  <div class="sub">Updated ${esc((s.generated_at||"").slice(0,16)
    .replace("T"," "))}</div></section>
  <section class="card"><h2>Net worth, month by month</h2>
  <div class="filters">${segHTML(["6M","1Y","2Y","All"],period,
    "setPeriod")}</div><div id="htrend"></div></section>
  <div class="row2"><section class="card" style="margin-top:0">
  <h2>What moved this month</h2>${s.notes.length?s.notes.slice(0,3).map(n=>
    `<div class="note">${esc(n.text)}${n.route?` <a href="${MOUNT}${n.route
    }">See more →</a>`:""}</div>`).join(""):`<p class="muted">Nothing
    to note this month yet.</p>`}</section>
  <section class="card" style="margin-top:0"><h2>Due before pay day</h2>
  <div class="hero" style="font-size:1.6rem">${fmt(plan.due_total||0)}</div>
  <div class="sub">${plan.covered?"Covered":"Not covered"} — from ${esc(
    plan.pay_from_name||"")} (${fmt(plan.pay_from_balance||0)})${plan
    .next_pay_day?` by ${esc(plan.next_pay_day)}`:""}</div>
  <div style="margin-top:8px"><a href="${MOUNT}/plan">See Plan →</a></div>
  </section></div>
  <div class="row2"><section class="card" style="margin-top:0">
  <h2>Liquid cash</h2>
  <div class="hero" style="font-size:1.6rem">${fmt(s.liquid_cash)}</div>
  <div class="sub">Bank accounts (Cash group) — retirement is separate.</div>
  <div style="margin-top:8px"><a href="${MOUNT}/accounts?group=Cash">See
  bank accounts →</a></div></section>
  <section class="card" style="margin-top:0"><h2>Housing budget</h2>
  <div class="hero" style="font-size:1.6rem">${fmt(s.housing_budget)}</div>
  <div class="sub">CPF Ordinary Account ${fmt(hp.oa)} + CPF Investment
  Account ${fmt(hp.ia)} + liquid cash ${fmt(hp.liquid_cash)}</div>
  ${miss?`<div class="sub">${esc(miss)} not mapped in config <span
  class="pill">cpf_accounts</span> — map it to include it.</div>`:""}
  <div style="margin-top:8px"><a href="${MOUNT}/plan">See the affordability
  card →</a></div></section></div>
  <section class="card"><h2>Needs refresh</h2>
  ${s.due_refresh_count?`<p>${s.due_refresh_count} account${s
    .due_refresh_count>1?"s":""} due${worst?` — worst first: ${esc(
    worst.name)} (${freshWords(worst.fresh)})`:""}.</p>
    <a href="${MOUNT}/refresh">Go to To Refresh →</a>`:
    `<p class="muted">Everything is up to date.</p>`}</section>
  <section class="card"><h2>What you have / what you owe</h2>
  <div class="sub"><a href="${MOUNT}/allocation">See Allocation →</a>
  </div><div id="hb"></div></section>`;
  line($("#htrend"),t.labels,t.values,"Net worth by month",
    "The trend fills in from today: one point a day.");
  // Group bars need the full model for group totals; summary has them.
  const fake={groups:s.groups,asset_groups:["Cash","Investments",
    "Retirement","Other assets"],liability_groups:["Credit cards","Loans"],
    total:s.total,group_display:s.group_display};
  $("#hb").innerHTML=groupBars(fake);
  showBanners();renderNav("/");
}
function setPeriod(p){period=p;route();}
function groupChange(m,g){
  const ser=groupSeries(m,g);
  if(ser.length<2)return{change:null,since:null};
  return{change:ser[ser.length-1].value-ser[0].value,
    since:ser[0].date};
}
async function viewAccounts(){
  $("#screenTitle").textContent="Accounts";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(3);
  renderNav("/accounts");
  try{await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const m=M;
  const q=new URLSearchParams(location.search);
  const group=q.get("group")||"",f=q.get("filter")||"all",
    sortK=q.get("sort")||"sgd",qq=(q.get("q")||"").toLowerCase();
  const disp=g=>(m.group_display||{})[g]||g;
  const known=[...m.asset_groups,...m.liability_groups];
  const gnames=[...m.asset_groups,...m.liability_groups,
    ...Object.keys(m.groups).filter(g=>!known.includes(g))]
    .filter(g=>m.rows.some(r=>r.group===g&&r.counted));
  const have=Object.entries(m.groups).filter(([g])=>
    !m.liability_groups.includes(g)).reduce((s,[,v])=>s+v,0);
  const owe=-Object.entries(m.groups).filter(([g])=>
    m.liability_groups.includes(g)).reduce((s,[,v])=>s+v,0);
  let rows=m.rows.filter(r=>{
    if(group&&r.group!==group)return false;
    if(f==="counted"&&!r.counted)return false;
    if(f==="offbudget"&&!(r.source==="Actual"&&r.offbudget))return false;
    if(f==="excluded"&&r.counted)return false;
    if(qq&&!(r.name.toLowerCase().includes(qq)||
      (r.display_group||r.group).toLowerCase().includes(qq)))return false;
    return true;});
  const sortKey={sgd:r=>r.sgd,name:r=>r.name.toLowerCase(),
    age:r=>r.fresh.days??1e9}[sortK]||(r=>r.sgd);
  rows=[...rows].sort((a,b)=>{const x=sortKey(a),y=sortKey(b);
    return(x<y?-1:x>y?1:0)*(sortK==="name"?1:-1);});
  const setParam=(k,v)=>{const u=new URLSearchParams(location.search);
    if(v)u.set(k,v);else u.delete(k);
    history.replaceState(null,"",MOUNT+location.pathname+
    (u.toString()?"?"+u.toString():""));route();};
  window._setParam=setParam;
  $("#view").innerHTML=`
  <div class="filters"><input type="search" id="aq" placeholder="Search
  by name or group" value="${esc(q.get("q")||"")}" style="flex:1;min-width:
  160px"><select id="afilter" aria-label="Filter">
  ${[["all","All"],["counted","Counted"],["offbudget","Off-budget"],
  ["excluded","Excluded"]].map(([v,t])=>`<option value="${v}" ${f===v?
  "selected":""}>${t}</option>`).join("")}</select>
  <select id="asort" aria-label="Sort">
  ${[["sgd","Balance"],["name","Name"],["age","Freshness"]].map(([v,t])=>
  `<option value="${v}" ${sortK===v?"selected":""}>${t}</option>`).join(
  "")}</select></div>
  ${group?`<p><span class="pill">Group: ${esc(disp(group))} <a href="#"
  onclick="_setParam('group','');return false">×</a></span></p>`:""}
  ${gnames.map(g=>{const tot=m.groups[g]||0,gc=groupChange(m,g);
    const drill=g==="Retirement"?`<a href="${MOUNT}/retirement">Retirement
    detail →</a>`:g==="Investments"?`<a href="${MOUNT}/portfolio">Portfolio
    detail →</a>`:"";
    return `<section class="card"><div class="sub">${esc(disp(g))}</div>
    <div class="hero" style="font-size:1.5rem">${fmt(tot)}</div>
    <div class="sub">${gc.change!=null?`${gc.change>=0?"+":""}${fmt(
    gc.change)} since ${esc(gc.since)}`:"No history yet"} · ${m.total?
    (100*tot/m.total).toFixed(1):0}% of net worth ${drill}</div>
    <div style="margin-top:8px">${spark(groupSeries(m,g).map(x=>x.value))}
    </div></section>`;}).join("")}
  <section class="card"><h2>Accounts</h2><div id="atbl"></div>
  <p class="sub" style="margin-top:10px">What you have ${fmt(have)} −
  What you owe ${fmt(owe)} = Net worth ${fmt(m.total)}</p></section>`;
  $("#atbl").innerHTML=acctTable(rows,{sortK,sortDir:sortK==="name"?1:-1});
  // Wire the account table sort headers to the URL sort param.
  $("#atbl").querySelectorAll("th.sort").forEach(th=>{th.onclick=()=>{
    const k=th.dataset.sort;setParam("sort",k);};});
  $("#aq").oninput=e=>{const u=new URLSearchParams(location.search);
    if(e.target.value)u.set("q",e.target.value);else u.delete("q");
    history.replaceState(null,"",MOUNT+location.pathname+
    (u.toString()?"?"+u.toString():""));
    // Live-filter without a full re-render: re-render the table only.
    const qq2=e.target.value.toLowerCase();
    const rows2=m.rows.filter(r=>{
      if(group&&r.group!==group)return false;
      if(f==="counted"&&!r.counted)return false;
      if(f==="offbudget"&&!(r.source==="Actual"&&r.offbudget))return false;
      if(f==="excluded"&&r.counted)return false;
      if(qq2&&!(r.name.toLowerCase().includes(qq2)||
        (r.display_group||r.group).toLowerCase().includes(qq2)))
        return false;
      return true;});
    rows2.sort((a,b)=>{const x=sortKey(a),y=sortKey(b);
      return(x<y?-1:x>y?1:0)*(sortK==="name"?1:-1);});
    $("#atbl").innerHTML=acctTable(rows2,{sortK,sortDir:sortK==="name"?1:-1});
    $("#atbl").querySelectorAll("th.sort").forEach(th2=>{th2.onclick=()=>{
      setParam("sort",th2.dataset.sort);};});
  };
  $("#afilter").onchange=e=>setParam("filter",e.target.value);
  $("#asort").onchange=e=>setParam("sort",e.target.value);
  showBanners();renderNav("/accounts");
}
async function viewAccount(key){
  $("#screenTitle").textContent="Account";
  $("#view").innerHTML=skeleton(3);
  renderNav("/accounts");
  try{await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const r=M.rows.find(x=>x.key==key);
  if(!r){$("#view").innerHTML=`<section class="card"><p class="muted">
    Account not found.</p></section>`;return;}
  $("#crumbs").innerHTML=`<a href="${MOUNT}/accounts">Accounts</a> /
    ${esc(r.display_group||r.group)} / ${esc(r.name)}`;
  const native=r.source=="Actual"?`${num(r.balance)} ${esc(r.currency)}`:
    Object.entries(r.values||{}).map(([c,v])=>`${num(v)} ${esc(c)}`)
    .join(" + ");
  $("#view").innerHTML=`<section class="card"><div class="sub">${esc(
    srcLabel(r))} · ${esc(r.display_group||r.group)}${r.counted?"":
    " · not counted"}</div><div class="hero">${fmt(r.sgd,2)}</div>
    <div class="sub">${native}</div>
    <div class="kv"><div><span class="sub">Data age</span><b>${chip(r.fresh)
    }</b></div>${r.source=="Actual"?`<div><span class="sub">Last reconciled
    </span><b>${esc(r.reconciled||"never")}</b></div><div><span class="sub">
    Not yet reconciled</span><b>${r.unreconciled} transactions</b></div>`:
    `<div><span class="sub">Oldest price</span><b>${esc(r.price_date||
    "–")}</b></div>`}<div><span class="sub">Last activity</span><b>${esc(
    r.last_activity||"–")}</b></div></div></section>
    <section class="card"><h2>${r.action.due?"To refresh":"Refreshing this"}
    </h2>${r.action.reason?`<div class="sub">${esc(r.action.reason)}</div>`:""}
    <ol class="steps">${r.action.steps.map(s=>`<li>${esc(s)}</li>`).join("")}
    </ol><div style="margin-top:8px"><a href="${MOUNT}/refresh?account=${
    enc(r.key)}">Refresh this account →</a></div></section>
    <div id="detail"><section class="card"><p class="muted">Loading
    …</p></section></div>`;
  let d;
  try{d=await jget(BASE+"/account?key="+enc(key));}
  catch(e){$("#detail").innerHTML=`<section class="card"><p class="muted">
    No detail available (${esc(e.message)}).</p></section>`;return;}
  let html="";
  if(d.history)html+=`<section class="card"><h2>Balance, month-end</h2>
    <div id="ahist"></div></section>`;
  if(d.transactions)html+=`<section class="card"><h2>Recent transactions
    </h2><div class="sub">Newest ${d.transactions.length} of ${
    d.transaction_count}.</div><div id="txns"></div>
    <p><button id="moreTx" style="display:none">Show more</button></p>
    </section>`;
  if(d.holdings)html+=`<section class="card"><h2>Holdings (${
    d.holdings.length})</h2><table><thead><tr><th>Security</th><th class="num
    hide-sm">Shares</th><th class="num hide-sm">Price</th><th class="num">SGD
    </th><th>Price date</th></tr></thead><tbody>${[...d.holdings].sort((a,b)=>
    (b.value_sgd||0)-(a.value_sgd||0)).map(h=>{const f=h.price_date?
    freshOf(h.price_date):{level:"never",days:null};return `<tr><td>${esc(
    h.name)}<div class="sub">${esc(h.ticker)} · ${esc(h.currency)}</div>
    </td><td class="num hide-sm">${num(h.shares,4)}</td><td class="num
    hide-sm">${num(h.price!=null?h.price:
    (h.shares&&h.value!=null?h.value/h.shares:null))}</td><td class="num">${fmt(h.value_sgd,2)}</td><td>
    ${chip(f)}<div class="sub">${esc(h.price_date||"")}</div></td></tr>`;})
    .join("")}</tbody></table></section>`;
  $("#detail").innerHTML=html||`<section class="card"><p class="muted">No
    history is kept for this account.</p></section>`;
  if(d.history)line($("#ahist"),d.history.labels,d.history.values_sgd||
    d.history.values,"Balance by month","No history.");
  if(d.transactions){
    const tx=d.transactions;let shown=20;
    const renderTx=()=>{$("#txns").innerHTML=`<table><thead><tr><th>Date
      </th><th>Payee</th><th class="num">Amount</th><th class="num
      hide-sm">Balance</th><th>State</th></tr></thead><tbody>${tx.slice(0,
      shown).map(t=>`<tr class="${t.reconciled?"rec":""}"><td>${esc(t.date)}
      </td><td>${esc(t.payee)}${t.notes?`<div class="sub">${esc(t.notes)}
      </div>`:""}</td><td class="num">${num(t.amount)}</td><td class="num
      hide-sm">${num(t.balance)}</td><td class="sub">${t.reconciled?
      "✓ reconciled":t.cleared?"cleared":"pending"}</td></tr>`).join("")}
      </tbody></table>`;
      const b=$("#moreTx");b.style.display=tx.length>shown?"":"none";
      b.onclick=()=>{shown+=20;renderTx();};};
    renderTx();
  }
  showBanners();renderNav("/accounts");
}
function freshOf(date){
  const days=Math.round((new Date(M.as_of)-new Date(date))/864e5);
  return{days,level:days<M.fresh_days?"fresh":days<M.stale_days?"aging":
    "stale"};
}

async function viewActivity(){
  $("#screenTitle").textContent="Activity";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(3);
  renderNav("/activity");
  const load=async()=>{
    const u=new URLSearchParams(location.search);
    const month=u.get("month")||"",account=u.get("account")||"";
    const qs=new URLSearchParams();
    if(month)qs.set("month",month);
    if(account)qs.set("account",account);
    qs.set("page",actPage);
    return jget(BASE+"/activity?"+qs.toString());
  };
  let data;
  try{data=await load();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  ACT=data;
  try{await ensureModel();}catch(e){}
  const renderList=(list)=>{
    // Group by day, newest first.
    const byDay={};
    list.forEach(t=>{(byDay[t.date]=byDay[t.date]||[]).push(t);});
    return Object.keys(byDay).sort().reverse().map(d=>
      `<h2 style="margin-top:14px">${esc(d)}</h2><table><tbody>${byDay[d]
      .map(t=>`<tr><td>${esc(t.payee)}<div class="sub">${esc(t.category)}
      · ${esc(t.account_name)}</div></td><td class="num">${num(t.amount)}
      </td><td class="sub">${t.reconciled?"✓ reconciled":"pending"}</td>
      </tr>`).join("")}</tbody></table>`).join("");
  };
  const render=()=>{
    const d=ACT;
    const q=actQ.toLowerCase();
    let list=d.transactions;
    if(q)list=list.filter(t=>(t.payee+" "+t.category+" "+t.notes)
      .toLowerCase().includes(q));
    const cats=d.categories;
    $("#view").innerHTML=`
    <div class="filters">${segHTML(["This month","Last month"],
      d.month===d.this_month?"This month":"Last month","setActMonth")}
    <select id="aacct" aria-label="Account"><option value="">All accounts
    </option>${(M&&M.rows?M.rows:[]).map(r=>`<option value="${esc(r.key)}"
    >${esc(r.name)}</option>`).join("")}</select><input type="search" id="aq2" placeholder="Search transactions"
    value="${esc(actQ)}" style="flex:1;min-width:140px"></div>
    <div class="row2"><section class="card" style="margin-top:0">
    <h2>The month in one ring</h2><div id="aring" style="text-align:center">
    </div></section><section class="card" style="margin-top:0">
    <h2>Money in / out</h2><div class="kv"><div><span class="sub">Money in
    </span><b>${fmt(d.money_in)}</b></div><div><span class="sub">Money out
    </span><b>${fmt(d.money_out)}</b></div></div>
    <p>${d.ahead>=0?"Ended ahead by":"Ended behind by"} ${fmt(
    Math.abs(d.ahead))}.</p></section></div>
    <section class="card"><h2>By category</h2>${cats.length?cats.map((c,i)=>
    `<div style="display:flex;justify-content:space-between;gap:8px;
    padding:6px 0;border-bottom:1px solid var(--line)"><span><i
    style="display:inline-block;width:10px;height:10px;border-radius:3px;
    background:${CATCOL[i%CATCOL.length]};margin-right:6px"></i>${esc(
    c.name)}</span><span class="num">${fmt(c.total)} · ${(
    c.share*100).toFixed(0)}%${c.prev_total?` · ${c.change>=0?"+":""}${fmt(
    c.change)} vs last month`:""}</span></div>`).join(""):`<p class="muted">
    No spending in this month yet.</p>`}</section>
    <section class="card"><h2>Transactions</h2><div id="alist"></div>
    ${!q&&d.page<d.pages?`<p><button id="moreAct">Show more</button></p>`:""}
    ${q?`<p class="sub">Searching the loaded transactions.</p>`:""}</section>`;
    ring($("#aring"),cats.map(c=>({name:c.name,value:c.total})),
      "Spending by category");
    $("#alist").innerHTML=renderList(list)||`<p class="muted">No
      transactions match.</p>`;
    const more=$("#moreAct");
    if(more)more.onclick=async()=>{actPage++;
      try{const nd=await load();ACT.transactions=ACT.transactions.concat(
        nd.transactions);ACT.page=nd.page;render();}
      catch(e){actPage--;}};
    $("#aacct").value=new URLSearchParams(location.search).get("account")||"";
    $("#aacct").onchange=e=>{const u=new URLSearchParams(location.search);
      if(e.target.value)u.set("account",e.target.value);else u.delete("account");
      u.delete("month");history.replaceState(null,"",MOUNT+location.pathname+
      "?"+u.toString());actPage=1;route();};
    $("#aq2").oninput=e=>{actQ=e.target.value;render();};
  };
  render();
  showBanners();renderNav("/activity");
}
function setActMonth(label){
  const u=new URLSearchParams(location.search);
  u.set("month",label==="Last month"?(ACT.last_month||""):
    (ACT.this_month||""));
  history.replaceState(null,"",MOUNT+location.pathname+"?"+u.toString());
  actPage=1;route();
}
async function viewPlan(){
  $("#screenTitle").textContent="Plan";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(3);
  renderNav("/plan");
  try{await ensureSummary();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const plan=S.plan||{};
  const aff=S.affordability||{};
  const bills=[...(plan.bills||[])];
  const cards=bills.filter(b=>b.kind==="card").sort((a,b)=>
    a.due<b.due?-1:1);
  const annual=bills.filter(b=>b.kind==="annual").sort((a,b)=>
    a.due<b.due?-1:1);
  const billRow=b=>{const due=new Date(b.due+"T00:00:00");
    const now=new Date();const days=Math.round((due-now)/864e5);
    const state=days<0?"overdue":days<=7?"due soon":"upcoming";
    return `<div style="display:flex;justify-content:space-between;gap:8px;
    padding:8px 0;border-bottom:1px solid var(--line)"><span><b>${esc(
    b.name)}</b><div class="sub">due ${esc(b.due)} · ${state}</div></span>
    <span class="num">${fmt(b.amount)}</span></div>`;};
  $("#view").innerHTML=`
  <section class="card"><div class="sub">Due before ${esc(
    plan.horizon_label||"pay day")}${plan.next_pay_day?` (${esc(
    plan.next_pay_day)})`:""}</div>
  <div class="hero">${fmt(plan.due_total||0)}</div>
  <div class="sub">${plan.covered?"Covered":"Not covered"} — from ${esc(
    plan.pay_from_name||"")} (${fmt(plan.pay_from_balance||0)})</div></section>
  <section class="card"><h2>Card bills</h2>${cards.length?cards.map(billRow)
    .join(""):`<p class="muted">No card bills due.</p>`}</section>
  <section class="card"><h2>Annual bills</h2>${annual.length?annual.map(
    billRow).join(""):`<p class="muted">No annual bills configured. Add them
    in config <span class="pill">bills</span> to see them here.</p>`}</section>
  <section class="card"><h2>Condo affordability</h2>
  ${aff.max_price!=null?`
  <div class="hero" style="font-size:1.6rem">${fmt(aff.max_price)}</div>
  <div class="sub">At 25% down + 6% stamp duty/legal, a housing budget of
  ${fmt(S.housing_budget)} buys at most this much — ${fmt(aff.downpayment)}
  down, ${fmt(aff.costs)} costs, ${fmt(aff.loan)} loan.</div>
  ${aff.debt_asset_ratio!=null?`<div class="sub">Debts ${fmt(aff.debts)} /
  assets ${fmt(aff.assets)} = ${(aff.debt_asset_ratio*100).toFixed(1)}%.
  </div>`:""}
  <div class="sub">A calculator, not advice — 25% is the minimum
  downpayment at 75% LTV; 6% is a planning figure for stamp duty and legal
  fees, assuming no ABSD.</div>`:`
  <p class="muted">${esc(aff.reason||"Housing budget not available yet.")}
  </p>`}</section>
  <section class="card"><h2>Budgets and goals</h2><p class="muted">Not
    available yet — they will appear here once there is a source for them
    (Phase 2).</p></section>`;
  showBanners();renderNav("/plan");
}
let insMode="total",insGroup="";
async function viewInsights(){
  $("#screenTitle").textContent="Insights";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(3);
  renderNav("/insights");
  try{await ensureSummary();await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const s=S,m=M;
  const t=periodSlice(s.trend_monthly.labels,s.trend_monthly.values,period);
  const daily=s.trend_daily||[];
  const dStart=daily.length?daily[0].date:"";
  // Have / owe / group series from the daily snapshots.
  const haveSer=daily.map(h=>{const g=h.groups||{};let v=0;
    for(const[k,val]of Object.entries(g)){if(!m.liability_groups.includes(k)
      &&val>0)v+=val;}return v;});
  const oweSer=daily.map(h=>{const g=h.groups||{};let v=0;
    for(const[k,val]of Object.entries(g)){if(m.liability_groups.includes(k)
      &&val<0)v+=-val;}return v;});
  const gnames=Object.keys(s.groups||{});
  if(!insGroup&&gnames.length)insGroup=gnames[0];
  const gSer=daily.map(h=>((h.groups||{})[insGroup]||0));
  const movers=(s.movers||[]);
  const gmovers=(s.group_movers||[]);
  $("#view").innerHTML=`
  <section class="card"><h2>This month's check-up</h2>${s.notes.length?
    s.notes.map(n=>`<div class="note">${esc(n.text)}${n.route?` <a href="${
    MOUNT}${n.route}">See more →</a>`:""}</div>`).join(""):`<p class="muted">
    Nothing to note this month yet.</p>`}</section>
  <section class="card"><h2>Net worth over time</h2>
  <div class="filters">${segHTML(["1M","6M","1Y","2Y","All"],period,
    "setPeriod")}<span class="seg">${[["total","Total"],["have","What you have"],
    ["owe","What you owe"],["group","By group"]].map(([v,t])=>`<button
    class="${insMode===v?"on":""}" onclick="setInsMode('${v}')">${t}
    </button>`).join("")}</span>${insMode==="group"?`<select id="insG"
    aria-label="Group">${gnames.map(g=>`<option ${g===insGroup?"selected":""
    }>${esc(g)}</option>`).join("")}</select>`:""}</div>
  <div id="ichart"></div>
  <div class="sub">Daily tracking since ${esc(dStart)} · month-end series
  is the 24-month Actual history. The two are never mixed.</div>
  <div style="margin-top:8px"><a href="${MOUNT}/forecast">See the forecast →</a></div></section>
  <section class="card"><h2>What moved the total</h2>
  ${gmovers.length?`<h2 style="margin-top:10px">By group</h2>${gmovers.map(
    g=>`<div style="display:flex;justify-content:space-between;gap:8px;
    padding:6px 0;border-bottom:1px solid var(--line)"><span>${esc(
    g.display||g.group)}</span><span class="num">${g.change>=0?"+":""}${fmt(
    g.change)}</span></div>`).join("")}`:""}
  ${movers.length?`<h2 style="margin-top:14px">By account</h2>${movers.map(
    mv=>`<div style="display:flex;justify-content:space-between;gap:8px;
    padding:6px 0;border-bottom:1px solid var(--line)"><span>${esc(mv.name)}
    </span><span class="num">${mv.change>=0?"+":""}${fmt(mv.change)}</span>
    </div>`).join("")}`:`<p class="muted">No movement to rank yet — the
    history is still filling in.</p>`}</section>`;
  const draw=()=>{
    const el=$("#ichart");
    if(insMode==="total"){
      line(el,t.labels,t.values,"Net worth by month",
        "The trend fills in from today: one point a day.");
    }else if(insMode==="have"){
      line(el,daily.map(h=>h.date),haveSer,"What you have over time",
        "No daily history yet.");
    }else if(insMode==="owe"){
      line(el,daily.map(h=>h.date),oweSer,"What you owe over time",
        "No daily history yet.");
    }else{
      line(el,daily.map(h=>h.date),gSer,insGroup+" over time",
        "No daily history yet.");
    }
  };
  draw();
  const gsel=$("#insG");
  if(gsel)gsel.onchange=e=>{insGroup=e.target.value;route();};
  showBanners();renderNav("/insights");
}
function setInsMode(v){insMode=v;route();}

function dualLine(el,pDates,pVals,sDates,sVals){
  // Align both series on the union of dates (carry forward).
  const dates=[...new Set([...pDates,...sDates])].sort();
  const pm=new Map(pDates.map((d,i)=>[d,pVals[i]]));
  const sm=new Map(sDates.map((d,i)=>[d,sVals[i]]));
  const pv=[],sv=[];let lastP=null,lastS=null;
  for(const d of dates){
    if(pm.has(d))lastP=pm.get(d);if(sm.has(d))lastS=sm.get(d);
    pv.push(lastP);sv.push(lastS);
  }
  const vals=[...pv.filter(v=>v!=null),...sv.filter(v=>v!=null)];
  if(!vals.length||dates.length<2){el.innerHTML=`<p class="muted">Not
    enough history yet.</p>`;return;}
  const W=900,H=230,L=72,R=12,T=10,B=26;
  let lo=Math.min(...vals),hi=Math.max(...vals);
  const pad=(hi-lo)*0.08||1;lo-=pad;hi+=pad;
  const X=i=>L+(W-L-R)*i/(dates.length-1),Y=v=>T+(H-T-B)*(hi-v)/(hi-lo);
  const pts=(arr)=>arr.map((v,i)=>v==null?null:X(i)+","+Y(v)).filter(Boolean)
    .join(" ");
  // Build polylines skipping nulls (gaps) by splitting into segments.
  const segs=(arr)=>{const out=[];let cur=[];
    arr.forEach((v,i)=>{if(v==null){if(cur.length>1)out.push(cur);
      cur=[];}else cur.push(X(i)+","+Y(v));});
    if(cur.length>1)out.push(cur);return out;};
  let s=`<svg viewBox="0 0 ${W} ${H}" width="100%" role="img"
    aria-label="Portfolio vs S&P 500">`;
  for(let k=0;k<=4;k++){const v=lo+(hi-lo)*k/4,y=Y(v);s+=`<line x1="${L}"
    x2="${W-R}" y1="${y}" y2="${y}" stroke="var(--grid)"/><text x="${L-6}"
    y="${y+4}" text-anchor="end">${v.toFixed(0)}</text>`;}
  const step=Math.ceil(dates.length/8);
  dates.forEach((l,i)=>{if(i%step==0||i==dates.length-1)s+=`<text
    x="${X(i)}" y="${H-6}" text-anchor="middle">${esc(l.slice(0,7))}</text>`;});
  for(const seg of segs(pv))s+=`<polyline fill="none" stroke="var(--s1)"
    stroke-width="2" points="${seg}"/>`;
  for(const seg of segs(sv))s+=`<polyline fill="none" stroke="var(--s2)"
    stroke-width="2" points="${seg}"/>`;
  s+=`</svg><div class="legend"><span><i style="background:var(--s1)">
    </i>Your portfolio</span><span><i style="background:var(--s2)"></i>
    S&amp;P 500</span></div>`;
  el.innerHTML=s;
}
async function viewRefresh(){
  $("#screenTitle").textContent="To refresh";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(3);
  renderNav("/refresh");
  try{await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const m=M;
  const due=m.rows.filter(r=>r.action.due&&!taskHidden(r))
    .sort((a,b)=>Math.abs(b.sgd)-Math.abs(a.sgd));
  const coming=m.rows.filter(r=>!r.action.due&&r.fresh.level==="aging"
    &&r.counted).sort((a,b)=>(b.fresh.days??0)-(a.fresh.days??0));
  const fresh=m.rows.filter(r=>!r.action.due&&r.fresh.level==="fresh"
    &&r.counted);
  const q=new URLSearchParams(location.search);
  const focusKey=q.get("account")||"";
  const exp=(title,body)=>`<details style="margin-top:10px"><summary
    style="cursor:pointer;font-weight:600">${title}</summary><div
    class="sub" style="margin-top:6px">${body}</div></details>`;
  $("#view").innerHTML=`
  <section class="card"><h2>Due now (${due.length})</h2>${due.length?
    due.map(r=>`<div id="task-${esc(r.key)}">${todoItem(r)}</div>`).join(""):
    `<p class="muted">Everything is up to date.</p>`}</section>
  <section class="card"><h2>Coming up</h2>${coming.length?coming.map(r=>{
    const staleIn=(m.stale_days-(r.fresh.days||0));
    return `<div style="padding:6px 0;border-bottom:1px solid var(--line)">
    <b>${esc(r.name)}</b> <span class="sub">${esc(srcLabel(r))}</span>
    <div class="sub">Goes stale in about ${staleIn}d (${freshWords(
    r.fresh)}).</div></div>`;}).join(""):`<p class="muted">Nothing coming
    up.</p>`}</section>
  <section class="card"><h2>All fresh (${fresh.length})</h2>
  <details><summary style="cursor:pointer">Show fresh accounts</summary>
  ${fresh.map(r=>`<div style="padding:4px 0;border-bottom:1px solid
  var(--line)"><b>${esc(r.name)}</b> <span class="sub">${esc(srcLabel(r))}
  · ${freshWords(r.fresh)}</span></div>`).join("")||`<p class="muted">None.
  </p>`}</details></section>
  <section class="card"><h2>How does this refresh work?</h2>
  ${exp("Actual Budget","Send the latest statement PDF to Friday, or let the eStatement email arrive. Friday reconciles it in Actual. For a balance-only account, send a screenshot of the balance and ask Friday to update it.")}
  ${exp("Portfolio Performance","Update quotes in Portfolio Performance (Online > Update quotes) and save, so the file syncs through OneDrive. For trades, send Friday the trade confirmations or the broker statement.")}
  <p class="sub" style="margin-top:10px">Mark done and snooze are kept on
  this device only. A task reappears if what it is waiting for changes, so
  it can never be dismissed into a false "fresh".</p></section>`;
  if(focusKey){const el=document.getElementById("task-"+focusKey);
    if(el){el.scrollIntoView({block:"center"});
      el.style.outline="2px solid var(--s1)";
      el.style.borderRadius="8px";}}
  showBanners();renderNav("/refresh");
}
async function viewSettings(){
  $("#screenTitle").textContent="Settings";
  $("#crumbs").innerHTML="";
  $("#view").innerHTML=skeleton(2);
  renderNav("/settings");
  try{await ensureSummary();await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const m=M,s=S;
  const errs=m.errors||[];
  const actualOk=!errs.some(e=>/Actual/i.test(e));
  const ppOk=!errs.some(e=>/Portfolio Performance/i.test(e));
  const gen=m.generated_at||"";
  const ageMin=gen?Math.max(0,Math.round((Date.now()-new Date(gen))/6e4)):"—";
  const installed=window.matchMedia&&matchMedia(
    "(display-mode: standalone)").matches;
  const swActive=!!(navigator.serviceWorker&&navigator.serviceWorker.controller);
  $("#view").innerHTML=`
  <section class="card"><h2>Data health</h2>
  <div class="tblwrap"><table><tbody>
  <tr><td>Actual Budget</td><td>${actualOk?"Connected":"Not connected"}
  </td></tr><tr><td>Portfolio Performance</td><td>${ppOk?"Connected":
  "Not connected"}</td></tr><tr><td>Last successful read</td><td>${esc(
  gen||"—")}</td></tr><tr><td>Accounts read</td><td>${m.rows.length}</td>
  </tr><tr><td>Cache age</td><td>${ageMin} min (refreshes every 10 min)
  </td></tr></tbody></table></div>
  ${m.checks.length?`<h2 style="margin-top:14px">Cross-checks</h2><div class="tblwrap"><table>
  <thead><tr><th>Pair</th><th class="num">A</th><th class="num">B</th><th
  class="num">Difference</th><th>Status</th></tr></thead><tbody>${m.checks
  .map(c=>`<tr><td>${esc(c.label)}</td><td class="num">${fmt(c.a,2)}</td>
  <td class="num">${fmt(c.b,2)}</td><td class="num">${fmt(c.diff,2)}</td>
  <td>${c.ok?"Match":"Mismatch"}</td></tr>`).join("")}</tbody></table></div>`:""}
  </section>
  <section class="card"><h2>Privacy and preferences</h2>
  <div class="filters"><button id="hideBtn2">${hideBal?"Show balances":
  "Hide balances"}</button>
  <label class="sub">Default trend period <select id="defPeriod">
  ${["6M","1Y","2Y","All"].map(p=>`<option ${p===period?"selected":""
  }>${p}</option>`).join("")}</select></label></div>
  <p class="sub">Theme is set from the header (Auto / Light / Dark).</p>
  </section>
  <section class="card"><h2>Install app</h2>
  <p>${installed?"Installed — running full-screen from the home screen.":
  "Not installed yet."} Service worker: ${swActive?"active":"not active"}.
  </p><p><button id="installBtn">Install app</button></p>
  <p class="sub" id="installNote"></p></section>`;
  $("#hideBtn2").onclick=()=>setHide(!hideBal);
  $("#defPeriod").onchange=e=>{period=e.target.value;
    try{localStorage.setItem("nw-period",period)}catch(_){}route();};
  $("#installBtn").onclick=()=>{
    if(window._bip){window._bip.prompt();return;}
    $("#installNote").textContent="On iPhone/iPad: Share → Add to Home Screen. On Android/Chrome: use the browser menu → Install app.";
  };
  showBanners();renderNav("/settings");
}
async function viewRetirement(){
  $("#screenTitle").textContent="Retirement";
  $("#crumbs").innerHTML=`<a href="${MOUNT}/accounts">Accounts</a> / Retirement`;
  $("#view").innerHTML=skeleton(3);
  renderNav("/accounts");
  try{await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const m=M;
  const rows=m.rows.filter(r=>r.group==="Retirement");
  const total=rows.filter(r=>r.counted).reduce((s,r)=>s+r.sgd,0);
  const schemes=["cpf","epf","srs"];
  const sname={cpf:"CPF",epf:"EPF (Malaysia)",srs:"SRS"};
  const subLabel={oa:"Ordinary Account",sa:"Special Account",
    medisave:"MediSave",ia:"Investment Account"};
  const sec=schemes.map(sc=>{
    const srows=rows.filter(r=>r.scheme===sc);
    if(!srows.length)return "";
    const stot=srows.filter(r=>r.counted).reduce((s,r)=>s+r.sgd,0);
    return `<section class="card"><div class="sub">${sname[sc]}</div>
    <div class="hero" style="font-size:1.5rem">${fmt(stot)}</div>
    ${srows.map(r=>`<div style="display:flex;justify-content:space-between;
    gap:8px;padding:7px 0;border-bottom:1px solid var(--line)"><span><a
    href="${MOUNT}/accounts/${enc(r.key)}">${esc(r.name)}</a><div
    class="sub">${r.cpf_sub?esc(subLabel[r.cpf_sub]||r.cpf_sub)+" · ":""}${r.source==="Actual"?`${num(r.balance)} ${esc(r.currency)}
    `:Object.entries(r.values||{}).map(([c,v])=>`${num(v)} ${esc(c)}`)
    .join(" + ")}</div></span><span class="num">${fmt(r.sgd,2)}</span>
    </div>`).join("")}</section>`;
  }).join("");
  const unmapped=rows.filter(r=>!r.scheme);
  $("#view").innerHTML=`
  <section class="card"><div class="sub">Total retirement (SGD)</div>
  <div class="hero">${fmt(total)}</div>
  <div class="sub">${rows.filter(r=>r.counted).length} account${rows.filter(
  r=>r.counted).length===1?"":"s"} counted.
  Each scheme is shown in its own terms; the SGD total is the sum.</div>
  </section>${sec}
  ${unmapped.length?`<section class="card"><h2>Other retirement</h2>${
  unmapped.map(r=>`<div style="display:flex;justify-content:space-between;
  gap:8px;padding:7px 0;border-bottom:1px solid var(--line)"><span><a
  href="${MOUNT}/accounts/${enc(r.key)}">${esc(r.name)}</a></span><span
  class="num">${fmt(r.sgd,2)}</span></div>`).join("")}
  <p class="sub">Not mapped to a scheme in config <span class="pill">
  retirement</span> — shown as a plain row.</p></section>`:""}
  <section class="card"><p class="sub">Splits are shown only where the
  source carries them as separate accounts. A single total renders as a
  single total — never estimated. Full Retirement Sum progress and top-up
  what-ifs are Phase 2.</p>
  <div style="margin-top:8px"><a href="${MOUNT}/forecast">Projected →</a></div></section>`;
  showBanners();renderNav("/accounts");
}
async function viewPortfolio(){
  $("#screenTitle").textContent="Portfolio";
  $("#crumbs").innerHTML=`<a href="${MOUNT}/accounts">Accounts</a> / Investments`;
  $("#view").innerHTML=skeleton(3);
  renderNav("/accounts");
  try{await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const m=M;
  const invTotal=m.groups["Investments"]||0;
  let bench=null;
  try{bench=await jget(BASE+"/benchmark?period=All");BENCH=bench;}
  catch(e){bench={available:false,reason:String(e.message||e)};}
  const pRows=m.rows.filter(r=>r.key.startsWith("pp-portfolio:"));
  let holdings=[];
  for(const pr of pRows){
    try{const d=await jget(BASE+"/account?key="+enc(pr.key));
      holdings=holdings.concat(d.holdings||[]);}catch(e){}
  }
  holdings.sort((a,b)=>(b.value_sgd||0)-(a.value_sgd||0));
  const portTotal=holdings.reduce((s,h)=>s+(h.value_sgd||0),0)||invTotal;
  // Period table from the All series (slice per period).
  const table=()=>{
    if(!bench||!bench.available)return "";
    const per=["1M","6M","1Y","2Y"];
    const days={"1M":30,"6M":180,"1Y":365,"2Y":730};
    const rows=per.map(p=>{
      const cut=new Date(Date.now()-days[p]*864e5).toISOString().slice(0,10);
      const pd=bench.portfolio.dates, pv=bench.portfolio.values;
      const sd=bench.spx.dates, sv=bench.spx.values;
      const pi=pd.findIndex(d=>d>=cut), si=sd.findIndex(d=>d>=cut);
      if(pi<0||si<0||pd.length-pi<2||sd.length-si<2)
        return `<tr><td>${p}</td><td colspan="3" class="muted">since ${
        esc(bench.coverage_start)}</td></tr>`;
      const pr=pv[pv.length-1]/pv[pi]-1, sr=sv[sv.length-1]/sv[si]-1;
      return `<tr><td>${p}</td><td class="num">${(pr*100).toFixed(1)}%</td>
      <td class="num">${(sr*100).toFixed(1)}%</td><td class="num">${((pr-sr)
      *100).toFixed(1)} pts</td></tr>`;
    }).join("");
    return `<table><thead><tr><th>Period</th><th class="num">Portfolio</th>
    <th class="num">S&amp;P 500</th><th class="num">Difference</th></tr>
    </thead><tbody>${rows}</tbody></table>`;
  };
  $("#view").innerHTML=`
  <section class="card"><div class="sub">Total market value</div>
  <div class="hero">${fmt(invTotal)}</div>
  ${bench&&bench.available?`<div class="sub">Your investments returned ${(
  bench.portfolio_return*100).toFixed(1)}% this period; the S&amp;P 500
  returned ${(bench.spx_return*100).toFixed(1)}% — ${bench.gap>=0?"ahead":
  "behind"} by ${(Math.abs(bench.gap)*100).toFixed(1)} points.</div>`:
  `<div class="sub">Benchmark unavailable: ${esc((bench&&bench.reason)||
  "no data")}.</div>`}</section>
  <section class="card"><h2>Vs the S&amp;P 500</h2>
  <div class="filters">${segHTML(["1M","6M","1Y","2Y","All"],period,
  "setPeriod")}</div><div id="benchChart"></div>
  ${bench&&bench.available?`<div class="sub">${esc(bench.return_type)} ·
  ${esc(bench.currency)} · source ${esc(bench.source)} · last ${esc(
  bench.spx_last_date)} · coverage since ${esc(bench.coverage_start)}.
  Cash drag: uninvested cash in the Investments total lags a fully-invested
  index.</div>`:""}</section>
  <section class="card"><h2>Returns by period</h2>${table()||`<p
  class="muted">Benchmark unavailable.</p>`}</section>
  <section class="card"><h2>Holdings (${holdings.length})</h2>
  ${holdings.length?`<table><thead><tr><th>Security</th><th class="num
  hide-sm">Shares</th><th class="num hide-sm">Price</th><th class="num">SGD
  </th><th>Share</th><th>Price date</th></tr></thead><tbody>${holdings.map(h=>{
  const f=h.price_date?freshOf(h.price_date):{level:"never",days:null};
  return `<tr><td>${esc(h.name)}<div class="sub">${esc(h.ticker)} ·
  ${esc(h.currency)}</div></td><td class="num hide-sm">${num(h.shares,4)}
  </td><td class="num hide-sm">${num(h.price!=null?h.price:
  (h.shares&&h.value!=null?h.value/h.shares:null))}</td><td class="num">${fmt(
  h.value_sgd,2)}</td><td class="num">${portTotal?((100*(h.value_sgd||0)/
  portTotal).toFixed(1)):"0"}%</td><td>${chip(f)}<div class="sub">${esc(
  h.price_date||"")}${f.days!=null&&f.days>30?` · Price ${f.days}d old`:""
  }</div></td></tr>`;}).join("")}</tbody></table>`:`<p class="muted">No
  holdings.</p>`}</section>`;
  if(bench&&bench.available){
    // Slice the All series to the selected period for the chart.
    const days={"1M":30,"6M":180,"1Y":365,"2Y":730}[period];
    let pd=bench.portfolio.dates,pv=bench.portfolio.values,
      sd=bench.spx.dates,sv=bench.spx.values;
    if(days){const cut=new Date(Date.now()-days*864e5).toISOString()
      .slice(0,10);
      const pi=pd.findIndex(d=>d>=cut),si=sd.findIndex(d=>d>=cut);
      if(pi>0){pd=pd.slice(pi);pv=pv.slice(pi);}
      if(si>0){sd=sd.slice(si);sv=sv.slice(si);}}
    dualLine($("#benchChart"),pd,pv,sd,sv);
  }else{$("#benchChart").innerHTML=`<p class="muted">Benchmark unavailable:
    ${esc(bench.reason||"")}</p>`;}
  showBanners();renderNav("/accounts");
}
async function viewAllocation(){
  $("#screenTitle").textContent="Allocation";
  $("#crumbs").innerHTML=`<a href="${MOUNT}/">Home</a> / Allocation`;
  $("#view").innerHTML=skeleton(3);
  renderNav("/");
  try{await ensureModel();}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const m=M;
  const have=Object.entries(m.groups).filter(([g])=>
    !m.liability_groups.includes(g));
  const owe=Object.entries(m.groups).filter(([g])=>
    m.liability_groups.includes(g));
  const haveTot=have.reduce((s,[,v])=>s+v,0);
  const oweTot=-owe.reduce((s,[,v])=>s+v,0);
  const byAcct=[...m.rows].filter(r=>r.counted).sort((a,b)=>
    Math.abs(b.sgd)-Math.abs(a.sgd));
  const byCur={};
  for(const r of m.rows){if(!r.counted)continue;
    for(const[c,v]of Object.entries(r.values||{})){
      byCur[c]=(byCur[c]||0)+(v||0);}}
  // Currency SGD equivalents: recompute from values with the model fx.
  const curRows=Object.entries(byCur).map(([c,amount])=>{
    const rate=c==="SGD"?1:(m.fx||{})[c];
    return{cur:c,amount,sgd:rate==null?null:amount*rate};})
    .sort((a,b)=>(b.sgd||0)-(a.sgd||0));
  const disp=g=>(m.group_display||{})[g]||g;
  $("#view").innerHTML=`
  <section class="card"><h2>What you have, by group</h2>
  ${have.sort((a,b)=>b[1]-a[1]).map(([g,v])=>`<div style="display:flex;
  justify-content:space-between;gap:8px;padding:7px 0;border-bottom:1px
  solid var(--line)"><span>${esc(disp(g))}</span><span class="num">${fmt(v)}
  · ${haveTot?(100*v/haveTot).toFixed(1):0}%</span></div>`).join("")}</section>
  <section class="card"><h2>What you owe, by group</h2>
  ${owe.length?owe.sort((a,b)=>a[1]-b[1]).map(([g,v])=>`<div style="display:
  flex;justify-content:space-between;gap:8px;padding:7px 0;border-bottom:1px
  solid var(--line)"><span>${esc(disp(g))}</span><span class="num">${fmt(v)}
  · ${oweTot?(100*(-v)/oweTot).toFixed(1):0}% owed</span></div>`).join(""):`
  <p class="muted">Nothing owed.</p>`}
  <p class="sub">What you owe is ${haveTot?(100*oweTot/haveTot).toFixed(1):
  0}% of what you have.</p></section>
  <section class="card"><h2>By account, largest first</h2>
  ${byAcct.slice(0,12).map(r=>`<div style="display:flex;justify-content:
  space-between;gap:8px;padding:6px 0;border-bottom:1px solid var(--line)">
  <span><a href="${MOUNT}/accounts/${enc(r.key)}">${esc(r.name)}</a> <span
  class="sub">${esc(r.display_group||r.group)}</span></span><span
  class="num">${fmt(r.sgd,2)}</span></div>`).join("")}</section>
  <section class="card"><h2>By currency, before SGD conversion</h2>
  ${curRows.map(c=>`<div style="display:flex;justify-content:space-between;
  gap:8px;padding:7px 0;border-bottom:1px solid var(--line)"><span>${esc(
  c.cur)}</span><span class="num">${num(c.amount)} ${esc(c.cur)}${c.sgd!=null?
  ` · ${fmt(c.sgd)}`:" · no SGD rate"}</span></div>`).join("")}
  <p class="sub">A SGD total never hides FX concentration.</p></section>`;
  showBanners();renderNav("/");
}
async function viewForecast(){
  $("#screenTitle").textContent="Forecast";
  $("#crumbs").innerHTML=`<a href="${MOUNT}/">Home</a> / Forecast`;
  $("#view").innerHTML=skeleton(3);
  renderNav("/forecast");
  let f;
  try{f=await jget(BASE+"/forecast");}catch(e){
    $("#view").innerHTML=errCard(e,"route()");return;}
  const a=f.assumptions||{};
  const contribNote=a.contribution_source==="config"?
    "from config":a.contribution_source==="history"?
    `based on your recent net-worth change over the last ${a.history_days||"—"} days`:
    "no contribution assumed";
  const labels=["Now","5 years","10 years","20 years"];
  const values=[f.current,...f.horizons.map(h=>h.total)];
  $("#view").innerHTML=`
  <section class="card"><div class="sub">Projection, not financial advice</div>
  <div class="hero">${fmt(f.current)}</div>
  <div class="sub">Net worth today. The projections below compound it at
  the assumed return, plus the assumed yearly addition.</div></section>
  <section class="card"><h2>Projected net worth</h2>
  <div id="fchart"></div>
  ${f.horizons.map(h=>`<div style="display:flex;justify-content:space-between;
  gap:8px;padding:7px 0;border-bottom:1px solid var(--line)"><span>In ${h.years}
  years</span><span class="num">${fmt(h.total)}</span></div>`).join("")}
  </section>
  <section class="card"><h2>Assumptions</h2>
  <div class="sub">Assumes ${fmt(a.annual_contribution)}/year added and
  ${(a.expected_return*100).toFixed(1)}%/year return — ${esc(contribNote)}.
  Set them in config <span class="pill">forecast</span>.</div>
  <div class="sub">A projection, not a prediction and not advice. It
  applies one blended return to the whole total; it does not model
  per-group rates, taxes, or fees.</div></section>`;
  line($("#fchart"),labels,values,"Projected net worth",
    "Not enough data to project yet.");
  showBanners();renderNav("/forecast");
}

function route(){
  // Old hash redirect: #/ -> /, #/group/<name> -> /accounts?group=<name>,
  // #/account/<key> -> /accounts/<key>, #/todo -> /refresh.
  const h=location.hash||"";
  if(h.startsWith("#/")){
    let to=null;
    if(h==="#/"||h==="#")to="/";
    else if(h.startsWith("#/group/"))to="/accounts?group="+
      encodeURIComponent(decodeURIComponent(h.slice(8)));
    else if(h.startsWith("#/account/"))to="/accounts/"+h.slice(10);
    else if(h==="#/todo")to="/refresh";
    if(to){history.replaceState(null,"",MOUNT+to+location.search);}
  }
  const p=location.pathname;
  const rel=p.startsWith(MOUNT)?p.slice(MOUNT.length):p;
  const r=rel||"/";
  hideTip();
  if(r==="/")viewHome();
  else if(r==="/accounts")viewAccounts();
  else if(r.startsWith("/accounts/"))viewAccount(decodeURIComponent(r.slice(10)));
  else if(r==="/activity")viewActivity();
  else if(r==="/plan")viewPlan();
  else if(r==="/insights")viewInsights();
  else if(r==="/refresh")viewRefresh();
  else if(r==="/settings")viewSettings();
  else if(r==="/retirement")viewRetirement();
  else if(r==="/portfolio")viewPortfolio();
  else if(r==="/allocation")viewAllocation();
  else if(r==="/forecast")viewForecast();
  else{$("#screenTitle").textContent="Not found";
    $("#view").innerHTML=`<p class="muted">This page does not exist.
    <a href="${MOUNT}/">Go home</a>.</p>`;renderNav("");}
}
function go(route){history.pushState(null,"",MOUNT+route);route();
  window.scrollTo(0,0);}
// PWA: install prompt + service worker.
window.addEventListener("beforeinstallprompt",e=>{e.preventDefault();
  window._bip=e;});
if("serviceWorker" in navigator){
  navigator.serviceWorker.register(MOUNT+"/sw.js").catch(e=>
    console.warn("SW registration failed",e));
}
window.addEventListener("popstate",()=>route());
document.addEventListener("click",e=>{
  const a=e.target.closest("a[data-go]");
  if(a){e.preventDefault();go(a.dataset.go);}
});
document.addEventListener("pointermove",e=>{
  if(!e.target.closest||!e.target.closest("svg"))hideTip();
});
document.addEventListener("click",e=>{
  if(!e.target.closest||!e.target.closest("svg"))hideTip();
});
const refBtn=$("#refresh");
if(refBtn)refBtn.onclick=()=>{location.search="?refresh=1";};
route();
</script>
</body>
</html>
"""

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
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(json.dumps(obj), "application/json", status)

    def _shell(self):
        self._send(PAGE, "text/html; charset=utf-8")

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
            if path == "/":
                self._shell()
            elif path in ("/accounts", "/activity", "/plan", "/insights",
                          "/refresh", "/settings", "/retirement",
                          "/portfolio", "/allocation", "/forecast"):
                self._shell()
            elif path.startswith("/accounts/"):
                self._shell()
            elif path == "/manifest.json":
                self._send(MANIFEST_JSON, "application/manifest+json")
            elif path == "/sw.js":
                self._send(SW, "application/javascript")
            elif path == "/icons/icon-192.png":
                self._send(_ICON_192, "image/png")
            elif path == "/icons/icon-512.png":
                self._send(_ICON_512, "image/png")
            elif path == "/api/networth":
                self._send(current_model(refresh=self._refresh_flag(q)),
                           "application/json")
            elif path == "/api/summary":
                model = _current_model_dict(self._refresh_flag(q))
                self._json(summary_projection(model, _cache["details"]))
            elif path == "/api/activity":
                model = _current_model_dict(self._refresh_flag(q))
                try:
                    page = int(q.get("page", ["1"])[0])
                except ValueError:
                    page = 1
                self._json(activity_projection(
                    model, _cache["details"],
                    q.get("month", [""])[0], q.get("account", [""])[0],
                    page))
            elif path == "/api/benchmark":
                model = _current_model_dict(self._refresh_flag(q))
                self._json(benchmark_projection(
                    q.get("period", ["1Y"])[0], model))
            elif path == "/api/forecast":
                model = _current_model_dict(self._refresh_flag(q))
                self._json(forecast_projection(model, load_config()))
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
            else:
                self._send("not found", "text/plain", 404)
        except Exception as e:  # noqa: BLE001 - never crash the server
            traceback.print_exc()
            try:
                self._json({"error": str(e)}, 500)
            except Exception:
                pass

    def do_POST(self):
        self._send("method not allowed", "text/plain", 405)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    server = http.server.ThreadingHTTPServer((args.host, args.port), Handler)
    print("networth server on %s:%d" % (args.host, args.port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
