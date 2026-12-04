#!/usr/bin/env python3
"""Net worth web app (stdlib only).

Reads Actual Budget (actual-api) and Portfolio Performance (portfolio-tracker
pp-status) live, adds them up in SGD, and shows how fresh each account is and
what to do to refresh it: the last reconciled date of every Actual account
(and whether a statement has closed since), and the price and transaction
dates behind every Portfolio Performance portfolio and account.

GET /                      single-page app (overview, group, account views)
GET /api/networth          overview model (cached CACHE_SECONDS; ?refresh=1)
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
   "checks": [{"label": "Pension", "a": [keys], "b": [keys]}],
   "statement_day": {"actual:My SGD:Card": 25},  # day the statement closes
   "statement_lag_days": 3,                    # days until it is available
   "refresh": {"pp:Pension": "Upload the yearly pension statement."},
   "friday_url": "https://t.me/<your bot>",    # link shown with each step
   "min_refresh_sgd": 50,                      # smaller accounts never due
   "fresh_days": 30, "stale_days": 90}
Each complete build writes one snapshot a day to $NETWORTH_HISTORY.
Read-only towards both sources; nothing is logged except errors.
"""
import datetime as dt
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

PORT = int(os.environ.get("NETWORTH_PORT", "8301"))
ACTUAL_URL = os.environ.get("NETWORTH_ACTUAL_URL", "http://actual-api:3000")
PP_STATUS_URL = os.environ.get(
    "NETWORTH_PP_STATUS_URL",
    "http://portfolio-tracker:8081/tools/pp-status")
CONFIG = os.environ.get("NETWORTH_CONFIG", "/opt/data/networth/config.json")
HISTORY = os.environ.get("NETWORTH_HISTORY",
                         "/opt/data/networth/history.json")
CACHE_SECONDS = int(os.environ.get("NETWORTH_CACHE_SECONDS", "600"))
# Comma-separated client IPs allowed besides loopback and the container's
# default gateway (host-loopback traffic arrives from it). Empty: allow all.
ALLOWED_CLIENTS = {ip.strip() for ip in os.environ.get(
    "NETWORTH_ALLOWED_CLIENTS", "").split(",") if ip.strip()}
HTTP_TIMEOUT = 180
TREND_MONTHS = 24
RECENT_TXNS = 60
HISTORY_MAX = 3660

ASSET_GROUPS = ["Cash", "Investments", "Retirement", "Other assets"]
LIABILITY_GROUPS = ["Credit cards", "Loans"]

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


def actual_rows(budget, currency, accounts, transactions, today, months,
                payees=None):
    """Rows for open accounts plus per-row detail (history, recent txns)."""
    payees = payees or {}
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


def build_model(config, actual_data, pp_status, today, errors=()):
    """Combine both sources into (overview model, per-account details).

    actual_data: [(budget, currency, accounts, transactions, payees)]
    pp_status: pp-status response or None when unavailable.
    """
    fresh_days = int(config.get("fresh_days", 30))
    stale_days = int(config.get("stale_days", 90))
    exclude = set(config.get("exclude", []))
    groups_cfg = config.get("groups", {})
    rates = dict((pp_status or {}).get("summary", {}).get("fx_rates_used")
                 or {})
    rates.update(config.get("fx_fallback", {}))
    errors = list(errors)
    rows, details, month_labels = [], {}, []
    for entry in actual_data:
        budget, currency, accounts, txns = entry[:4]
        payees = entry[4] if len(entry) > 4 else {}
        brows, bdetails, month_labels = actual_rows(
            budget, currency, accounts, txns, today, TREND_MONTHS, payees)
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
    model = {
        "as_of": today.isoformat(),
        "total": total,
        "groups": groups,
        "asset_groups": ASSET_GROUPS,
        "liability_groups": LIABILITY_GROUPS,
        "rows": rows,
        "checks": checks,
        "trend_actual": {"labels": month_labels, "values": trend},
        "fx": rates,
        "configured": bool(config),
        "complete": pp_status is not None and not errors,
        "errors": errors,
        "fresh_days": fresh_days,
        "stale_days": stale_days,
        "friday_url": config.get("friday_url") or "",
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
            actual_data.append((b["id"], b.get("currency", "SGD"),
                                accounts, txns, payees))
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


_cache = {"at": 0.0, "body": None, "details": {}}
_lock = threading.Lock()


def current_model(refresh=False, clock=time.time):
    """Overview JSON; rebuilds both sources when stale or asked to."""
    now = clock()
    with _lock:
        if (not refresh and _cache["body"] is not None
                and now - _cache["at"] < CACHE_SECONDS):
            return _cache["body"]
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
        _cache.update(at=now, body=body, details=details)
        return body


def account_detail(key):
    """Detail JSON for one account key, or None when unknown."""
    if _cache["body"] is None:
        current_model()
    detail = _cache["details"].get(key)
    if detail is None:
        return None
    return json.dumps(detail)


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


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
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
main{max-width:1080px;margin:0 auto;padding:12px 16px 64px}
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
@media (max-width:760px){.grid2,.row2{grid-template-columns:1fr}
.hide-sm{display:none}.hero{font-size:1.9rem}}
table{width:100%;border-collapse:collapse;font-size:13.5px}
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
.todo{border-left:4px solid var(--warn);padding:10px 12px;border-radius:8px;
background:var(--hover);margin:8px 0}
.todo.crit{border-left-color:var(--crit)}
.todo b{font-weight:600}
.steps{margin:6px 0 0;padding-left:18px}
button,select,input[type=search]{font:inherit;font-size:14px;
border:1px solid var(--line);background:var(--surface);color:var(--ink);
border-radius:8px;padding:5px 10px}
button{cursor:pointer}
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
</style></head><body><main>
<header><div><h1><a href="#/">Net worth</a></h1>
<div class="crumbs" id="crumbs"></div></div>
<div class="filters"><select id="theme" aria-label="Theme">
<option value="">Auto</option><option value="light">Light</option>
<option value="dark">Dark</option></select>
<button id="refresh" title="Read both sources again">Reload data</button>
</div></header>
<div id="banners"></div>
<div id="view"></div>
<p class="sub" id="gen"></p>
</main><div class="tip" id="tip"></div>
<script>
const $=s=>document.querySelector(s);
// Served under a path prefix (tailscale --set-path /networth).
const BASE=location.pathname.replace(/\/+$/,"");
const fmt=(v,d=0)=>v==null?"–":(v<0?"-":"")+"S$"+Math.abs(v)
.toLocaleString("en-SG",{minimumFractionDigits:d,maximumFractionDigits:d});
const num=(v,d=2)=>v==null?"–":(+v).toLocaleString("en-SG",
{minimumFractionDigits:d,maximumFractionDigits:d});
const LV={fresh:["var(--good)","✓","Fresh"],aging:["var(--warn)","!",
"Aging"],stale:["var(--crit)","✕","Stale"],never:["var(--crit)",
"–","Never"]};
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",
">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const enc=encodeURIComponent;
const th=(()=>{try{return localStorage.getItem("nw-theme")||""}catch(e){
return ""}})();
if(th)document.documentElement.dataset.theme=th;$("#theme").value=th;
$("#theme").onchange=e=>{const v=e.target.value;try{localStorage.setItem(
"nw-theme",v)}catch(_){}if(v)document.documentElement.dataset.theme=v;
else delete document.documentElement.dataset.theme;};
const tip=$("#tip");
function showTip(e,html){tip.innerHTML=html;tip.style.display="block";
const x=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8);
const y=Math.min(e.clientY+14,innerHeight-tip.offsetHeight-8);
tip.style.left=x+"px";tip.style.top=y+"px";}
function hideTip(){tip.style.display="none";}
function chip(f,label){const l=LV[f.level];return `<span class="chip"><span
class="dot" style="background:${l[0]}"></span>${l[1]} ${label||l[2]}${
f.days!=null?" · "+f.days+"d":""}</span>`;}
const srcLabel=r=>r.source=="Actual"?"Actual · "+r.budget:
"Portfolio Performance";
let M=null,state={sortK:"age",sortDir:-1,src:"",lvl:"",off:false,q:""};

function groupBars(m,onlyCounted){
 const known=[...m.asset_groups,...m.liability_groups];
 const rows=[...m.asset_groups.map(g=>[g,m.groups[g]||0,"a"]),
  ...m.liability_groups.map(g=>[g,m.groups[g]||0,"l"]),
  ...Object.keys(m.groups).filter(g=>!known.includes(g))
  .map(g=>[g,m.groups[g],"a"])].filter(r=>Math.abs(r[1])>=0.5);
 const max=Math.max(1,...rows.map(r=>Math.abs(r[1])));
 const W=470,rowH=32,L=104,R=100,H=rows.length*rowH+4;
 let s=`<div class="legend"><span><i style="background:var(--s1)"></i>Assets
 </span><span><i style="background:var(--s2)"></i>Debts</span><span
 class="muted">Click a bar to see its accounts</span></div><svg viewBox="0 0
 ${W} ${H}" width="100%" role="img" aria-label="Net worth by group">`;
 rows.forEach((r,i)=>{const y=i*rowH+4,w=Math.max(2,(W-L-R)*Math.abs(r[1])
 /max),pct=m.total?(100*r[1]/m.total).toFixed(1):"0";
 s+=`<g class="bar" data-go="#/group/${enc(r[0])}" data-tip="${esc(r[0])}:
 ${fmt(r[1])} · ${pct}% of net worth"><rect x="0" y="${y}" width="${W}"
 height="${rowH}" fill="transparent"/><text x="0" y="${y+16}"
 style="fill:var(--ink)">${esc(r[0])}</text><rect x="${L}" y="${y+4}"
 width="${w}" height="16" rx="4" fill="var(--${r[2]=="a"?"s1":"s2"})"/>
 <text x="${L+w+6}" y="${y+16}" style="fill:var(--ink)">${fmt(r[1])}</text>
 </g>`;});
 return s+"</svg>";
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

function todoItem(r){
 const crit=["stale","never"].includes(r.fresh.level);
 return `<div class="todo ${crit?"crit":""}"><a href="#/account/${enc(
 r.key)}"><b>${esc(r.name)}</b></a> <span class="sub">${esc(srcLabel(r))}
 </span> ${chip(r.fresh)}<div class="sub">${esc(r.action.reason||"")}</div>
 <ol class="steps">${r.action.steps.map(s=>`<li>${esc(s)}</li>`).join("")}
 </ol>${M.friday_url?`<div style="margin-top:6px"><a href="${esc(
 M.friday_url)}" target="_blank" rel="noopener">Open Friday</a></div>`:""}
 </div>`;
}

function acctTable(rows,opts={}){
 const key={name:r=>r.name.toLowerCase(),group:r=>r.group,sgd:r=>r.sgd,
 age:r=>r.fresh.days??1e9,last:r=>r.last_activity||""}[state.sortK];
 rows=[...rows].sort((a,b)=>{const x=key(a),y=key(b);return(x<y?-1:x>y?1:0)
 *state.sortDir;});
 const h=(k,t,c="")=>`<th class="sort ${c}" data-sort="${k}">${t}${
 state.sortK==k?(state.sortDir>0?" ▲":" ▼"):""}</th>`;
 return `<table><thead><tr>${h("name","Account")}${opts.group===false?"":
 h("group","Group","hide-sm")}${h("sgd","SGD","num")}${h("age","Data age")}
 ${h("last","Last activity","hide-sm")}</tr></thead><tbody>${rows.map(r=>`<tr
 class="link ${r.counted?"":"off"}" data-go="#/account/${enc(r.key)}"><td>
 ${esc(r.name)}<div class="sub">${esc(srcLabel(r))}${r.counted?"":
 " · not counted"}</div></td>${opts.group===false?"":`<td
 class="hide-sm">${esc(r.group)}</td>`}<td class="num">${fmt(r.sgd,2)}</td>
 <td>${chip(r.fresh)}${r.action.due?`<div class="sub">↻ refresh
 </div>`:""}</td><td class="hide-sm">${esc(r.last_activity||"–")}</td>
 </tr>`).join("")||`<tr><td colspan="5" class="muted">No accounts match.
 </td></tr>`}</tbody></table>`;
}

function filteredRows(){
 const q=state.q.toLowerCase();
 return M.rows.filter(r=>(state.off||r.counted)&&(!state.src||r.source==
 state.src)&&(!state.lvl||(state.lvl=="due"?r.action.due:state.lvl==
 "stale"?["stale","never"].includes(r.fresh.level):r.fresh.level==
 state.lvl))&&(!q||r.name.toLowerCase().includes(q)));
}

function viewOverview(){
 const m=M,h=m.history||[],prev=h.filter(x=>x.date<m.as_of).slice(-1)[0];
 const due=m.rows.filter(r=>r.action.due).sort((a,b)=>(b.fresh.days??1e9)-
 (a.fresh.days??1e9));
 const c={fresh:0,aging:0,stale:0,never:0};
 m.rows.filter(r=>r.counted).forEach(r=>c[r.fresh.level]++);
 $("#crumbs").innerHTML="";
 $("#view").innerHTML=`
 <section class="card"><div class="sub">Net worth (SGD)</div>
 <div class="hero">${fmt(m.total)}</div><div class="sub">${prev?`${
 m.total-prev.total>=0?"+":""}${fmt(m.total-prev.total)} since ${prev.date}`:
 "Daily history starts today."}</div>
 <div class="legend" style="margin-top:10px">${Object.keys(c).map(k=>
 `<span>${chip({level:k,days:null})} ${c[k]}</span>`).join("")}</div></section>
 <div class="row2"><section class="card" style="margin-top:0"><h2>What makes
 it up</h2>${groupBars(m)}</section>
 <section class="card" style="margin-top:0"><h2>To refresh (${due.length})
 </h2>${due.length?due.slice(0,6).map(todoItem).join("")+(due.length>6?
 `<a href="#/todo">All ${due.length} →</a>`:""):
 `<p class="muted">Everything is up to date.</p>`}</section></div>
 <section class="card"><h2>Net worth over time</h2><div id="hist"></div>
 </section>
 <section class="card"><h2>Accounts in Actual, month-end</h2><div
 class="sub">Cash, cards, loans and other accounts counted from Actual, at
 today's exchange rates.</div><div id="trend"></div></section>
 <section class="card"><h2>All accounts</h2><div class="filters">
 <input type="search" id="q" placeholder="Search" value="${esc(state.q)}">
 <select id="src"><option value="">All sources</option><option>Actual
 </option><option>Portfolio Performance</option></select>
 <select id="lvl"><option value="">Any age</option><option value="due">
 Needs refresh</option><option value="stale">Stale or never</option>
 <option value="aging">Aging</option><option value="fresh">Fresh</option>
 </select><label class="sub"><input type="checkbox" id="off"> show
 not-counted</label></div><div id="tbl"></div></section>
 ${m.checks.length?`<section class="card"><h2>Cross-checks</h2><table>
 <thead><tr><th>Pair</th><th class="num">A</th><th class="num">B</th><th
 class="num">Difference</th><th>Status</th></tr></thead><tbody>${m.checks
 .map(c=>`<tr><td>${esc(c.label)}<div class="sub">A: ${c.a_keys.map(k=>`<a
 href="#/account/${enc(k)}">${esc(k.split(":").slice(-1)[0])}</a>`).join(", ")}
 · B: ${c.b_keys.map(k=>`<a href="#/account/${enc(k)}">${esc(k.split(
 ":").slice(-1)[0])}</a>`).join(", ")}${c.missing.length?
 ` · missing: ${esc(c.missing.join(", "))}`:""}</div></td><td
 class="num">${fmt(c.a,2)}</td><td class="num">${fmt(c.b,2)}</td><td
 class="num">${fmt(c.diff,2)}</td><td>${chip({level:c.ok?"fresh":"stale",
 days:null},c.ok?"Match":"Mismatch")}</td></tr>`).join("")}</tbody></table>
 </section>`:""}`;
 line($("#hist"),h.map(x=>x.date),h.map(x=>x.total),"Net worth by day",
 "The trend fills in from today: one point a day.");
 line($("#trend"),m.trend_actual.labels,m.trend_actual.values,
 "Actual accounts by month","No Actual data.");
 $("#src").value=state.src;$("#lvl").value=state.lvl;$("#off").checked=
 state.off;
 const upd=()=>{state.q=$("#q").value;state.src=$("#src").value;state.lvl=
 $("#lvl").value;state.off=$("#off").checked;$("#tbl").innerHTML=
 acctTable(filteredRows());};
 ["#src","#lvl","#off"].forEach(s=>$(s).onchange=upd);$("#q").oninput=upd;
 upd();
}

function viewTodo(){
 const due=M.rows.filter(r=>r.action.due).sort((a,b)=>(b.fresh.days??1e9)-
 (a.fresh.days??1e9));
 $("#crumbs").innerHTML=`<a href="#/">Overview</a> / To refresh`;
 $("#view").innerHTML=`<section class="card"><h2>To refresh (${due.length})
 </h2>${due.map(todoItem).join("")||`<p class="muted">Everything is up to
 date.</p>`}</section>`;
}

function viewGroup(g){
 const rows=M.rows.filter(r=>r.group==g&&(r.counted||state.off));
 const total=rows.filter(r=>r.counted).reduce((s,r)=>s+r.sgd,0);
 $("#crumbs").innerHTML=`<a href="#/">Overview</a> / ${esc(g)}`;
 const top=[...rows].filter(r=>r.counted).sort((a,b)=>Math.abs(b.sgd)-
 Math.abs(a.sgd));
 const max=Math.max(1,...top.map(r=>Math.abs(r.sgd)));
 const W=470,rowH=28,L=150,R=100;
 const bars=`<svg viewBox="0 0 ${W} ${top.length*rowH+4}" width="100%"
 role="img" aria-label="${esc(g)} by account">${top.map((r,i)=>{const y=i*
 rowH+2,w=Math.max(2,(W-L-R)*Math.abs(r.sgd)/max);return `<g class="bar"
 data-go="#/account/${enc(r.key)}" data-tip="${esc(r.name)}: ${fmt(r.sgd,2)}">
 <rect x="0" y="${y}" width="${W}" height="${rowH}" fill="transparent"/>
 <text x="0" y="${y+15}" style="fill:var(--ink)">${esc(r.name.length>22?
 r.name.slice(0,21)+"…":r.name)}</text><rect x="${L}" y="${y+4}"
 width="${w}" height="14" rx="4" fill="var(--${r.sgd<0?"s2":"s1"})"/><text
 x="${L+w+6}" y="${y+15}" style="fill:var(--ink)">${fmt(r.sgd)}</text></g>`;})
 .join("")}</svg>`;
 $("#view").innerHTML=`<section class="card"><div class="sub">${esc(g)}</div>
 <div class="hero">${fmt(total)}</div><div class="sub">${top.length}
 counted accounts · ${M.total?(100*total/M.total).toFixed(1):0}% of net
 worth</div></section><div class="row2"><section class="card"
 style="margin-top:0"><h2>By account</h2>${bars}</section><section
 class="card" style="margin-top:0"><h2>To refresh</h2>${rows.filter(r=>
 r.action.due).map(todoItem).join("")||`<p class="muted">Everything here is up
 to date.</p>`}</section></div><section class="card"><h2>Accounts</h2>
 <label class="sub"><input type="checkbox" id="off"> show not-counted
 </label><div id="tbl">${acctTable(rows,{group:false})}</div></section>`;
 $("#off").checked=state.off;$("#off").onchange=()=>{state.off=
 $("#off").checked;route();};
}

async function viewAccount(key){
 const r=M.rows.find(x=>x.key==key);
 if(!r){$("#view").innerHTML=`<section class="card"><p class="muted">Account
 not found.</p></section>`;return;}
 $("#crumbs").innerHTML=`<a href="#/">Overview</a> / <a href="#/group/${enc(
 r.group)}">${esc(r.group)}</a> / ${esc(r.name)}`;
 const native=r.source=="Actual"?`${num(r.balance)} ${esc(r.currency)}`:
 Object.entries(r.values||{}).map(([c,v])=>`${num(v)} ${esc(c)}`)
 .join(" + ");
 $("#view").innerHTML=`<section class="card"><div class="sub">${esc(
 srcLabel(r))} · ${esc(r.group)}${r.counted?"":" · not counted"}
 </div><div class="hero">${fmt(r.sgd,2)}</div><div class="sub">${native}</div>
 <div class="kv"><div><span class="sub">Data age</span><b>${chip(r.fresh)}
 </b></div>${r.source=="Actual"?`<div><span class="sub">Last reconciled
 </span><b>${esc(r.reconciled||"never")}</b></div><div><span class="sub">
 Not yet reconciled</span><b>${r.unreconciled} transactions</b></div>`:
 `<div><span class="sub">Oldest price</span><b>${esc(r.price_date||
 "–")}</b></div>`}<div><span class="sub">Last activity</span><b>${esc(
 r.last_activity||"–")}</b></div></div></section>
 <section class="card"><h2>${r.action.due?"To refresh":"Refreshing this"}
 </h2>${r.action.reason?`<div class="sub">${esc(r.action.reason)}</div>`:""}
 <ol class="steps">${r.action.steps.map(s=>`<li>${esc(s)}</li>`).join("")}
 </ol>${M.friday_url?`<div style="margin-top:6px"><a href="${esc(
 M.friday_url)}" target="_blank" rel="noopener">Open Friday</a></div>`:""}
 </section><div id="detail"><section class="card"><p class="muted">Loading
 …</p></section></div>`;
 let d;
 try{const res=await fetch(BASE+"/api/account?key="+enc(key));
 if(!res.ok)throw new Error("HTTP "+res.status);d=await res.json();}
 catch(e){$("#detail").innerHTML=`<section class="card"><p class="muted">
 No detail available (${esc(e.message)}).</p></section>`;return;}
 if(location.hash!="#/account/"+enc(key))return;
 let html="";
 if(d.history)html+=`<section class="card"><h2>Balance, month-end</h2><div
 id="ahist"></div></section>`;
 if(d.transactions)html+=`<section class="card"><h2>Recent transactions
 </h2><div class="sub">Newest ${d.transactions.length} of ${
 d.transaction_count}. A green edge marks reconciled rows.</div><table>
 <thead><tr><th>Date</th><th>Payee</th><th class="num">Amount</th><th
 class="num hide-sm">Balance</th><th>State</th></tr></thead><tbody>${
 d.transactions.map(t=>`<tr class="${t.reconciled?"rec":""}"><td>${esc(
 t.date)}</td><td>${esc(t.payee)}${t.notes?`<div class="sub">${esc(t.notes)}
 </div>`:""}</td><td class="num">${num(t.amount)}</td><td class="num
 hide-sm">${num(t.balance)}</td><td class="sub">${t.reconciled?
 "✓ reconciled":t.cleared?"cleared":"pending"}</td></tr>`).join("")}
 </tbody></table></section>`;
 if(d.holdings)html+=`<section class="card"><h2>Holdings (${
 d.holdings.length})</h2><table><thead><tr><th>Security</th><th class="num
 hide-sm">Shares</th><th class="num hide-sm">Price</th><th class="num">SGD
 </th><th>Price date</th></tr></thead><tbody>${[...d.holdings].sort((a,b)=>
 (b.value_sgd||0)-(a.value_sgd||0)).map(h=>{const f=h.price_date?
 freshOf(h.price_date):{level:"never",days:null};return `<tr><td>${esc(
 h.name)}<div class="sub">${esc(h.ticker)} · ${esc(h.currency)}</div>
 </td><td class="num hide-sm">${num(h.shares,4)}</td><td class="num
 hide-sm">${num(h.price)}</td><td class="num">${fmt(h.value_sgd,2)}</td><td>
 ${chip(f)}<div class="sub">${esc(h.price_date||"")}</div></td></tr>`;})
 .join("")}</tbody></table></section>`;
 $("#detail").innerHTML=html||`<section class="card"><p class="muted">No
 history is kept for this account.</p></section>`;
 if(d.history)line($("#ahist"),d.history.labels,d.history.values_sgd||
 d.history.values,"Balance by month","No history.");
}

function freshOf(date){
 const days=Math.round((new Date(M.as_of)-new Date(date))/864e5);
 return{days,level:days<M.fresh_days?"fresh":days<M.stale_days?"aging":
 "stale"};
}

function route(){
 hideTip();if(!M)return;
 const h=decodeURIComponent(location.hash.slice(1));
 if(h.startsWith("/group/"))viewGroup(h.slice(7));
 else if(h.startsWith("/account/"))viewAccount(h.slice(9));
 else if(h=="/todo")viewTodo();
 else viewOverview();
}

document.addEventListener("pointermove",e=>{const t=e.target.closest&&
e.target.closest("[data-tip]");if(t)showTip(e,esc(t.dataset.tip));
else if(!(e.target.classList&&e.target.classList.contains("hit")))hideTip();});
document.addEventListener("click",e=>{const s=e.target.closest("th.sort");
if(s){const k=s.dataset.sort;state.sortDir=k==state.sortK?-state.sortDir:
(k=="name"||k=="group"?1:-1);state.sortK=k;route();return;}
const g=e.target.closest("[data-go]");if(g&&!e.target.closest("a"))
location.hash=g.dataset.go;});
addEventListener("hashchange",()=>{route();scrollTo(0,0);});

async function load(refresh){
 $("#refresh").disabled=true;$("#refresh").textContent="Loading…";
 try{const r=await fetch(BASE+"/api/networth"+(refresh?"?refresh=1":""));
 if(!r.ok)throw new Error("HTTP "+r.status);M=await r.json();
 const b=[...M.errors];if(!M.configured)b.push("No config file yet, so "+
 "mirrored accounts may be counted twice.");
 $("#banners").innerHTML=b.map(x=>`<div class="banner">⚠ ${esc(x)}
 </div>`).join("");
 $("#gen").textContent=`Data read ${M.generated_at}. FX to SGD: ${
 Object.entries(M.fx).filter(([k])=>k!="SGD").map(([k,v])=>k+" "+(+v)
 .toFixed(4)).join(", ")}`;
 route();}
 catch(e){$("#banners").innerHTML=`<div class="banner">⚠ Could not
 load: ${esc(e.message)}</div>`;}
 $("#refresh").disabled=false;$("#refresh").textContent="Reload data";
}
$("#refresh").onclick=()=>load(true);load(false);
</script></body></html>
"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "networth/2"

    def _send(self, status, body, content_type):
        encoded = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self):  # noqa: N802
        if not client_allowed(self.client_address[0], ALLOWED_CLIENTS,
                              default_gateway()):
            sys.stderr.write("networth 403: client not allowed\n")
            self._send(403, "forbidden", "text/plain")
            return
        path, _, query = self.path.partition("?")
        params = urllib.parse.parse_qs(query)
        try:
            if path == "/":
                self._send(200, PAGE, "text/html; charset=utf-8")
            elif path == "/api/networth":
                refresh = params.get("refresh") == ["1"]
                self._send(200, current_model(refresh), "application/json")
            elif path == "/api/account":
                body = account_detail((params.get("key") or [""])[0])
                if body is None:
                    self._send(404, '{"error":"unknown account"}',
                               "application/json")
                else:
                    self._send(200, body, "application/json")
            elif path == "/health":
                self._send(200, '{"ok":true}', "application/json")
            else:
                self._send(404, "not found", "text/plain")
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write("networth 500: %s\n" % type(exc).__name__)
            self._send(500, '{"error":"build failed"}', "application/json")

    def log_message(self, *args):
        pass


def main():
    # 0.0.0.0 inside the container; compose publishes loopback only and
    # Tailscale serve maps /networth to it.
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    sys.stderr.write("networth listening on :%d\n" % PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
