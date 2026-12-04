#!/usr/bin/env python3
"""Net worth dashboard (stdlib only).

Reads Actual Budget (actual-api) and Portfolio Performance (portfolio-tracker
pp-status) live, adds them up in SGD, and shows how fresh each source is:
the last reconciled date of every Actual account, and the price and
transaction dates behind every Portfolio Performance portfolio and account.

GET /                page
GET /api/networth    model JSON (cached CACHE_SECONDS; ?refresh=1 rebuilds)
GET /health          ok

Personal settings (budget names, which accounts mirror each other) live in
$NETWORTH_CONFIG, never in this repo. Keys used there:
  actual:<budget>:<account>   an Actual account
  pp:<account>                a Portfolio Performance deposit account
  pp-portfolio:<portfolio>    a Portfolio Performance securities portfolio
Config shape:
  {"budgets": [{"id": "My SGD", "currency": "SGD"}],
   "exclude": ["pp:Cash mirror"],              # shown, but not counted
   "groups": {"pp:CPF OA": "Retirement"},      # override the default group
   "checks": [{"label": "CPF", "a": [keys], "b": [keys]}],
   "fresh_days": 30, "stale_days": 90}
Each counted day writes one snapshot to $NETWORTH_HISTORY so the trend grows.
Read-only towards both sources; nothing is logged except errors.
"""
import datetime as dt
import http.server
import json
import os
import sys
import tempfile
import threading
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
HISTORY_MAX = 3660

ASSET_GROUPS = ["Cash", "Investments", "Retirement", "Other assets"]
LIABILITY_GROUPS = ["Credit cards", "Loans"]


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


def month_ends(today, months):
    """Last day of each of the `months` months up to today's (today itself last)."""
    out = []
    y, m = today.year, today.month
    for _ in range(months):
        if (y, m) == (today.year, today.month):
            end = today
        else:
            nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
            end = nxt - dt.timedelta(days=1)
        out.append(end)
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))


def actual_rows(budget, currency, accounts, transactions, today, months):
    """One row per open account: balance, reconcile/activity dates, monthly balances."""
    ends = month_ends(today, months)
    per = {}
    for a in accounts:
        if a.get("closed"):
            continue
        per[a["id"]] = {"account": a, "txns": []}
    for t in transactions:
        if t.get("tombstone") or t.get("is_child"):
            continue
        acc = per.get(t.get("account"))
        if acc is None or t["date"] > today.isoformat():
            continue
        acc["txns"].append(t)
    rows = []
    for item in per.values():
        a, txns = item["account"], item["txns"]
        txns.sort(key=lambda t: t["date"])
        balance = 0
        reconciled = None
        last = None
        monthly = []
        i = 0
        for end in ends:
            end_s = end.isoformat()
            while i < len(txns) and txns[i]["date"] <= end_s:
                balance += txns[i]["amount"]
                i += 1
            monthly.append(balance / 100.0)
        for t in txns:
            last = t["date"]
            if t.get("reconciled"):
                reconciled = t["date"] if reconciled is None else max(
                    reconciled, t["date"])
        rows.append({
            "key": "actual:%s:%s" % (budget, a["name"]),
            "source": "Actual",
            "name": a["name"],
            "budget": budget,
            "currency": currency,
            "offbudget": bool(a.get("offbudget")),
            "balance": monthly[-1] if monthly else 0.0,
            "monthly": monthly,
            "reconciled": reconciled,
            "last_activity": last,
        })
    return rows, [e.isoformat() for e in ends]


def pp_rows(status):
    """Rows for PP securities portfolios and non-zero deposit accounts."""
    portfolios = {}
    for h in status.get("holdings", []):
        # Older pp-cli builds have no per-portfolio split: one bucket.
        splits = h.get("by_portfolio")
        if splits is None:
            splits = [{"portfolio_name": "All securities",
                       "market_value": h.get("market_value") or 0.0}]
        for split in splits:
            p = portfolios.setdefault(split["portfolio_name"], {
                "values": {}, "oldest_price": None, "holdings": 0})
            cc = h.get("currency") or "SGD"
            p["values"][cc] = p["values"].get(cc, 0.0) + split["market_value"]
            p["holdings"] += 1
            pd_ = h.get("price_date")
            if pd_ and (p["oldest_price"] is None or pd_ < p["oldest_price"]):
                p["oldest_price"] = pd_
    last_txn = {p["name"]: p.get("last_transaction_date")
                for p in status.get("portfolios", [])}
    rows = []
    for name, p in sorted(portfolios.items()):
        rows.append({
            "key": "pp-portfolio:%s" % name,
            "source": "Portfolio Performance",
            "name": name,
            "values": p["values"],
            "holdings": p["holdings"],
            "price_date": p["oldest_price"],
            "last_activity": last_txn.get(name),
        })
    for a in status.get("accounts", []):
        if abs(a.get("balance") or 0) < 0.005:
            continue
        rows.append({
            "key": "pp:%s" % a["name"],
            "source": "Portfolio Performance",
            "name": a["name"],
            "values": {a.get("currency") or "SGD": a["balance"]},
            "price_date": None,
            "last_activity": a.get("last_transaction_date"),
        })
    return rows


def to_sgd(values, rates):
    """Sum a {currency: amount} map in SGD; unknown currencies are reported."""
    total, missing = 0.0, []
    for cc, amount in values.items():
        rate = 1.0 if cc == "SGD" else rates.get(cc)
        if rate is None:
            missing.append(cc)
            continue
        total += amount * rate
    return total, missing


def default_group(row):
    if row["source"] == "Actual":
        if row["offbudget"]:
            return "Loans" if row["balance"] < 0 else "Other assets"
        return "Credit cards" if row["balance"] < 0 else "Cash"
    return "Investments"


def build_model(config, actual_data, pp_status, today, errors=()):
    """Combine both sources into the page model.

    actual_data: [(budget, currency, accounts, transactions)]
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
    rows = []
    month_labels = []
    for budget, currency, accounts, txns in actual_data:
        brows, month_labels = actual_rows(budget, currency, accounts, txns,
                                          today, TREND_MONTHS)
        for r in brows:
            r["values"] = {currency: r["balance"]}
        rows.extend(brows)
    if pp_status is not None:
        rows.extend(pp_rows(pp_status))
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
    if missing_fx:
        errors.append("No exchange rate for %s; those amounts are left out."
                      % ", ".join(sorted(missing_fx)))
    groups = {}
    for r in rows:
        if r["counted"]:
            groups[r["group"]] = groups.get(r["group"], 0.0) + r["sgd"]
    total = sum(groups.values())
    # Actual-only monthly trend at today's rates (PP history is not kept).
    trend = [0.0] * len(month_labels)
    for r in rows:
        if r["source"] == "Actual" and r["counted"]:
            cc = r["currency"]
            rate = 1.0 if cc == "SGD" else rates.get(cc)
            if rate is None:
                continue
            for i, v in enumerate(r["monthly"]):
                trend[i] += v * rate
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
                       "diff": diff, "ok": abs(diff) <= tolerance
                       and not missing, "missing": missing})
    for r in rows:
        r.pop("monthly", None)
        if r["source"] == "Actual":
            r.pop("values", None)
    return {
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
    }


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
            actual_data.append((b["id"], b.get("currency", "SGD"),
                                accounts, txns))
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


_cache = {"at": 0.0, "body": None}
_lock = threading.Lock()


def current_model(refresh=False, clock=None):
    import time
    now = (clock or time.time)()
    with _lock:
        if (not refresh and _cache["body"] is not None
                and now - _cache["at"] < CACHE_SECONDS):
            return _cache["body"]
        config = load_config()
        actual_data, pp, errors = fetch_sources(config)
        model = build_model(config, actual_data, pp, dt.date.today(), errors)
        try:
            history = record_snapshot(HISTORY, model)
        except OSError:
            sys.stderr.write("networth: history write failed\n")
            history = load_history(HISTORY)
        model["history"] = history
        model["generated_at"] = dt.datetime.now().isoformat(timespec="seconds")
        body = json.dumps(model)
        _cache.update(at=now, body=body)
        return body


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Net worth</title>
<style>
:root{color-scheme:light;--bg:#f4f4f2;--surface:#fcfcfb;--ink:#0b0b0b;
--ink2:#52514e;--muted:#7a7974;--line:#e4e3df;--grid:#ecebe7;
--s1:#2a78d6;--s2:#eb6834;--good:#0ca30c;--warn:#fab219;--serious:#ec835a;
--crit:#d03b3b;--soft:#eef4fc}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])){
color-scheme:dark;--bg:#121211;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;
--muted:#8f8e86;--line:#2e2e2c;--grid:#262624;--s1:#3987e5;--s2:#d95926;
--soft:#1d2635}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#121211;--surface:#1a1a19;
--ink:#f0efec;--ink2:#c3c2b7;--muted:#8f8e86;--line:#2e2e2c;--grid:#262624;
--s1:#3987e5;--s2:#d95926;--soft:#1d2635}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1040px;margin:0 auto;padding:16px 16px 64px}
header{display:flex;justify-content:space-between;align-items:center;gap:8px;
flex-wrap:wrap}
h1{font-size:1.4rem;margin:0}
h2{font-size:1rem;margin:0 0 10px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:14px;
padding:16px;margin-top:14px}
.hero{font-size:2.3rem;font-weight:700;letter-spacing:-.02em;margin:4px 0}
.sub{color:var(--ink2);font-size:13px}
.muted{color:var(--muted)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media (max-width:760px){.grid2{grid-template-columns:1fr}
.hide-sm{display:none}.hero{font-size:1.9rem}}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{text-align:left;padding:6px 6px;border-bottom:1px solid var(--line);
vertical-align:top}
th{color:var(--ink2);font-weight:600;cursor:pointer;user-select:none;
white-space:nowrap}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
tr.off td{color:var(--muted)}
.chip{display:inline-flex;gap:4px;align-items:center;font-size:12px;
font-weight:600;white-space:nowrap}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block}
.banner{border-left:4px solid var(--serious);padding:8px 12px;margin-top:12px;
background:var(--surface);border-radius:8px;font-size:14px}
button,select{font:inherit;font-size:14px;border:1px solid var(--line);
background:var(--surface);color:var(--ink);border-radius:8px;padding:5px 10px}
.legend{display:flex;gap:14px;font-size:12.5px;color:var(--ink2);
margin-bottom:6px;flex-wrap:wrap}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;
margin-right:5px;vertical-align:-1px}
svg text{fill:var(--ink2);font-size:11px}
.tip{position:fixed;pointer-events:none;background:var(--surface);
color:var(--ink);border:1px solid var(--line);border-radius:8px;
padding:6px 9px;font-size:12.5px;box-shadow:0 4px 14px rgba(0,0,0,.12);
display:none;z-index:9}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;
margin-bottom:8px}
</style></head><body><main>
<header><h1>Net worth</h1>
<div class="filters"><select id="theme" aria-label="Theme">
<option value="">Auto</option><option value="light">Light</option>
<option value="dark">Dark</option></select>
<button id="refresh">Refresh</button></div></header>
<div id="banners"></div>
<section class="card"><div class="sub">Net worth (SGD)</div>
<div class="hero" id="total">…</div>
<div class="sub" id="totalsub"></div></section>
<div class="grid2">
<section class="card"><h2>What makes it up</h2><div id="groups"></div></section>
<section class="card"><h2>Data age</h2><div id="ages"></div></section>
</div>
<section class="card"><h2>Net worth over time</h2>
<div class="sub" id="histnote"></div><div id="hist"></div></section>
<section class="card"><h2>Accounts in Actual, month-end</h2>
<div class="sub">Cash, cards, loans and other accounts counted from Actual,
at today's exchange rates.</div><div id="trend"></div></section>
<section class="card"><h2>Accounts</h2>
<div class="filters"><select id="src"><option value="">All sources</option>
<option>Actual</option><option>Portfolio Performance</option></select>
<select id="lvl"><option value="">Any age</option>
<option value="stale">Stale or never</option><option value="aging">Aging
</option><option value="fresh">Fresh</option></select>
<label class="sub"><input type="checkbox" id="showoff"> show not-counted
</label></div>
<table id="acct"><thead><tr><th data-k="name">Account</th>
<th data-k="group" class="hide-sm">Group</th>
<th data-k="sgd" class="num">SGD</th>
<th data-k="age">Data age</th>
<th data-k="last" class="hide-sm">Last activity</th></tr></thead>
<tbody></tbody></table></section>
<section class="card" id="checkcard" hidden><h2>Cross-checks</h2>
<table id="checks"><thead><tr><th>Pair</th><th class="num">A</th>
<th class="num">B</th><th class="num">Difference</th><th>Status</th></tr>
</thead><tbody></tbody></table></section>
<p class="sub" id="gen"></p>
</main><div class="tip" id="tip"></div>
<script>
const $=s=>document.querySelector(s);
// Served under a path prefix (tailscale --set-path /networth).
const BASE=location.pathname.replace(/\/+$/,"");
const fmt=(v,d=0)=>(v<0?"-":"")+"S$"+Math.abs(v).toLocaleString("en-SG",
{minimumFractionDigits:d,maximumFractionDigits:d});
const LV={fresh:["var(--good)","✓","Fresh"],aging:["var(--warn)","!",
"Aging"],stale:["var(--crit)","✕","Stale"],never:["var(--crit)",
"–","Never"]};
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",
">":"&gt;",'"':"&quot;"}[c]));
const th=localStorage.getItem("nw-theme")||"";
if(th)document.documentElement.dataset.theme=th;$("#theme").value=th;
$("#theme").onchange=e=>{const v=e.target.value;localStorage.setItem(
"nw-theme",v);if(v)document.documentElement.dataset.theme=v;
else delete document.documentElement.dataset.theme;};
const tip=$("#tip");
function showTip(e,html){tip.innerHTML=html;tip.style.display="block";
const x=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8);
tip.style.left=x+"px";tip.style.top=(e.clientY+14)+"px";}
function hideTip(){tip.style.display="none";}
function chip(f){const l=LV[f.level];return `<span class="chip"><span
class="dot" style="background:${l[0]}"></span>${l[1]} ${l[2]}${f.days!=null?
" · "+f.days+"d":""}</span>`;}
let M=null,sortK="age",sortDir=-1;

function groups(m){
 const rows=[...m.asset_groups.map(g=>[g,m.groups[g]||0,"a"]),
  ...m.liability_groups.map(g=>[g,m.groups[g]||0,"l"])]
  .concat(Object.keys(m.groups).filter(g=>!m.asset_groups.includes(g)&&
  !m.liability_groups.includes(g)).map(g=>[g,m.groups[g],"a"]))
  .filter(r=>Math.abs(r[1])>=0.5);
 const max=Math.max(1,...rows.map(r=>Math.abs(r[1])));
 const W=460,rowH=30,L=110,R=96,H=rows.length*rowH+4;
 let s=`<div class="legend"><span><i style="background:var(--s1)"></i>Assets
</span><span><i style="background:var(--s2)"></i>Debts</span></div>
<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Net worth
by group">`;
 rows.forEach((r,i)=>{const y=i*rowH+4,w=Math.max(2,(W-L-R)*Math.abs(r[1])
 /max);s+=`<text x="0" y="${y+15}">${esc(r[0])}</text>
<rect x="${L}" y="${y+3}" width="${w}" height="16" rx="4"
fill="var(--${r[2]=="a"?"s1":"s2"})" data-tip="${esc(r[0])}: ${fmt(r[1])}"/>
<text x="${L+w+6}" y="${y+15}" style="fill:var(--ink)">${fmt(r[1])}</text>
<rect x="0" y="${y}" width="${W}" height="${rowH}" fill="transparent"
data-tip="${esc(r[0])}: ${fmt(r[1])} (${(100*r[1]/m.total).toFixed(1)}% of
net worth)"/>`;});
 $("#groups").innerHTML=s+"</svg>";
}

function ages(m){
 const c={fresh:0,aging:0,stale:0,never:0};
 m.rows.filter(r=>r.counted).forEach(r=>c[r.fresh.level]++);
 const worst=m.rows.filter(r=>r.counted&&Math.abs(r.sgd)>=1)
  .sort((a,b)=>(b.fresh.days??1e9)-(a.fresh.days??1e9)).slice(0,6);
 $("#ages").innerHTML=`<div class="sub" style="margin-bottom:8px">Actual:
 last reconciled. Portfolio Performance: oldest price, else last
 transaction. Fresh &lt; ${m.fresh_days} days, stale ≥ ${m.stale_days}.
 </div><div class="legend">${Object.keys(c).map(k=>`<span>${chip({level:k,
 days:null})} ${c[k]}</span>`).join("")}</div><table><tbody>${worst.map(r=>
 `<tr><td>${esc(r.name)}<div class="sub">${esc(r.source)}</div></td><td>
 ${chip(r.fresh)}</td></tr>`).join("")}</tbody></table>`;
}

function line(el,labels,values,label,note){
 if(values.length<2){el.innerHTML=`<p class="muted">${note}</p>`;return;}
 const W=900,H=240,L=70,R=12,T=10,B=26;
 let lo=Math.min(...values),hi=Math.max(...values);
 if(lo>0&&lo<hi*0.5)lo=0;const pad=(hi-lo)*0.08||1;lo-=pad;hi+=pad;
 const X=i=>L+(W-L-R)*i/(values.length-1),Y=v=>T+(H-T-B)*(hi-v)/(hi-lo);
 let s=`<svg viewBox="0 0 ${W} ${H}" width="100%" role="img"
 aria-label="${esc(label)}">`;
 for(let k=0;k<=4;k++){const v=lo+(hi-lo)*k/4,y=Y(v);s+=`<line x1="${L}"
 x2="${W-R}" y1="${y}" y2="${y}" stroke="var(--grid)"/><text x="${L-6}"
 y="${y+4}" text-anchor="end">${fmt(v/1000)}k</text>`;}
 const step=Math.ceil(labels.length/8);
 labels.forEach((l,i)=>{if(i%step==0||i==labels.length-1)s+=`<text
 x="${X(i)}" y="${H-6}" text-anchor="middle">${esc(l.slice(0,7))}</text>`;});
 s+=`<polyline fill="none" stroke="var(--s1)" stroke-width="2"
 stroke-linejoin="round" points="${values.map((v,i)=>X(i)+","+Y(v))
 .join(" ")}"/><line id="xh" stroke="var(--muted)" stroke-dasharray="3 3"
 y1="${T}" y2="${H-B}" visibility="hidden"/><circle id="xd" r="4.5"
 fill="var(--s1)" stroke="var(--surface)" stroke-width="2"
 visibility="hidden"/><rect x="${L}" y="0" width="${W-L-R}" height="${H}"
 fill="transparent" class="hit"/></svg>`;
 el.innerHTML=s;const svg=el.querySelector("svg"),hit=svg.querySelector(
 ".hit"),xh=svg.querySelector("#xh"),xd=svg.querySelector("#xd");
 hit.addEventListener("mousemove",e=>{const r=svg.getBoundingClientRect(),
 x=(e.clientX-r.left)*W/r.width,i=Math.max(0,Math.min(values.length-1,
 Math.round((x-L)/(W-L-R)*(values.length-1))));xh.setAttribute("x1",X(i));
 xh.setAttribute("x2",X(i));xd.setAttribute("cx",X(i));xd.setAttribute("cy",
 Y(values[i]));xh.setAttribute("visibility","visible");xd.setAttribute(
 "visibility","visible");showTip(e,`<b>${esc(labels[i])}</b><br>
 ${fmt(values[i])}`);});
 hit.addEventListener("mouseleave",()=>{hideTip();xh.setAttribute(
 "visibility","hidden");xd.setAttribute("visibility","hidden");});
}

function table(){
 const src=$("#src").value,lvl=$("#lvl").value,off=$("#showoff").checked;
 const key={name:r=>r.name.toLowerCase(),group:r=>r.group,sgd:r=>r.sgd,
 age:r=>r.fresh.days??1e9,last:r=>r.last_activity||""}[sortK];
 const rows=M.rows.filter(r=>(off||r.counted)&&(!src||r.source==src)&&(!lvl
 ||(lvl=="stale"?["stale","never"].includes(r.fresh.level):r.fresh.level==
 lvl))).sort((a,b)=>{const x=key(a),y=key(b);return(x<y?-1:x>y?1:0)*
 sortDir;});
 $("#acct tbody").innerHTML=rows.map(r=>`<tr class="${r.counted?"":"off"}">
 <td>${esc(r.name)}<div class="sub">${esc(r.source=="Actual"?r.budget:
 "Portfolio Performance")}${r.counted?"":" · not counted"}${r.price_date
 ?" · prices "+r.price_date:""}</div></td><td class="hide-sm">
 ${esc(r.group)}</td><td class="num">${fmt(r.sgd,2)}</td><td>${chip(
 r.fresh)}<div class="sub">${r.fresh.date||""}</div></td><td
 class="hide-sm">${esc(r.last_activity||"–")}</td></tr>`).join("");
}

function render(m){
 M=m;$("#total").textContent=fmt(m.total);
 const h=m.history||[],prev=h.filter(x=>x.date<m.as_of).slice(-1)[0];
 $("#totalsub").textContent=prev?`${m.total-prev.total>=0?"+":""}${fmt(
 m.total-prev.total)} since ${prev.date}`:"Daily history starts today.";
 const b=[];m.errors.forEach(e=>b.push(e));
 if(!m.configured)b.push("No config file yet, so mirrored accounts may be"+
 " counted twice.");
 $("#banners").innerHTML=b.map(x=>`<div class="banner">⚠ ${esc(x)}
 </div>`).join("");
 groups(m);ages(m);
 line($("#hist"),h.map(x=>x.date),h.map(x=>x.total),"Net worth by day",
 "The trend fills in from today: one point a day.");
 $("#histnote").textContent=h.length>1?`${h.length} daily snapshots`:"";
 line($("#trend"),m.trend_actual.labels,m.trend_actual.values,
 "Actual accounts by month","No Actual data.");
 table();
 const cs=m.checks;$("#checkcard").hidden=!cs.length;
 $("#checks tbody").innerHTML=cs.map(c=>`<tr><td>${esc(c.label)}${c.missing
 .length?`<div class="sub">missing: ${esc(c.missing.join(", "))}</div>`:""}
 </td><td class="num">${fmt(c.a,2)}</td><td class="num">${fmt(c.b,2)}</td>
 <td class="num">${fmt(c.diff,2)}</td><td>${chip({level:c.ok?"fresh":
 "stale",days:null}).replace("Fresh","Match").replace("Stale","Mismatch")}
 </td></tr>`).join("");
 $("#gen").textContent=`Built ${m.generated_at}. FX to SGD: ${Object.entries(
 m.fx).filter(([k])=>k!="SGD").map(([k,v])=>k+" "+(+v).toFixed(4)).join(
 ", ")}`;
}

document.addEventListener("mousemove",e=>{const t=e.target.closest&&
e.target.closest("[data-tip]");if(t)showTip(e,esc(t.dataset.tip));
else if(!e.target.classList.contains("hit"))hideTip();});
document.querySelectorAll("#acct th").forEach(t=>t.onclick=()=>{
const k=t.dataset.k;sortDir=k==sortK?-sortDir:(k=="name"||k=="group"?1:-1);
sortK=k;table();});
["#src","#lvl","#showoff"].forEach(s=>$(s).onchange=table);
async function load(refresh){$("#refresh").disabled=true;
try{const r=await fetch(BASE+"/api/networth"+(refresh?"?refresh=1":""));
render(await r.json());}catch(e){$("#banners").innerHTML=
`<div class="banner">⚠ Could not load: ${esc(e.message)}</div>`;}
$("#refresh").disabled=false;}
$("#refresh").onclick=()=>load(true);load(false);
</script></body></html>
"""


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


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "networth/1"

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
        if path == "/":
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/api/networth":
            refresh = "refresh=1" in query.split("&")
            try:
                self._send(200, current_model(refresh), "application/json")
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write("networth 500: %s\n" % type(exc).__name__)
                self._send(500, '{"error":"build failed"}',
                           "application/json")
        elif path == "/health":
            self._send(200, '{"ok":true}', "application/json")
        else:
            self._send(404, "not found", "text/plain")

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
