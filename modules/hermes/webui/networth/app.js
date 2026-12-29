/* Net worth app — single-page front end (no dependencies).
   Screens: Home, Accounts (+ account), Spending, Plan, More,
   To update, Investments, Data & checks, Settings. */
"use strict";

const MOUNT = window.MOUNT || "";
const API = MOUNT + "/api";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const enc = encodeURIComponent;

/* ---------- icons (24px stroke) ---------- */

const ICON_PATHS = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z",
  accounts: "M3 7a2 2 0 0 1 2-2h12a1 1 0 0 1 1 1v2M3 7v11a2 2 0 0 0 2 2h14a1 1 0 0 0 1-1v-3M3 7h17a1 1 0 0 1 1 1v3m0 0h-4a2 2 0 0 0 0 4h4z",
  spending: "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6M9 16h3",
  plan: "M4 6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM4 10h16M8 2v4M16 2v4",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  eyeOff: "M3 3l18 18M10.6 5.1A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6C3.8 8.5 2 12 2 12s3.5 7 10 7a9.7 9.7 0 0 0 5.4-1.6M9.9 9.9a3 3 0 0 0 4.2 4.2",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  back: "M15 18l-6-6 6-6",
  chev: "M9 18l6-6-6-6",
  left: "M15 18l-6-6 6-6",
  right: "M9 18l6-6-6-6",
  alert: "M12 9v4M12 17h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  check: "M22 11.1V12a10 10 0 1 1-5.9-9.1M22 4 12 14l-3-3",
  tick: "M20 6 9 17l-5-5",
  info: "M12 16v-4M12 8h.01M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3",
  trend: "M3 17l6-6 4 4 8-8M14 7h7v7",
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10zM9 12l2 2 4-4",
  sliders: "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6",
  upload: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12",
  card: "M2 7a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2zM2 10h20",
  bank: "M3 21h18M5 21V11M19 21V11M9 21V11M15 21V11M2 10l10-6 10 6",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 6v6l4 2",
  loan: "M12 1v22M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6",
  box: "M21 16V8a2 2 0 0 0-1-1.7l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.7l7 4a2 2 0 0 0 2 0l7-4a2 2 0 0 0 1-1.7z",
  send: "M22 2 11 13M22 2l-7 20-4-9-9-4z",
  x: "M18 6 6 18M6 6l12 12",
  link: "M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1",
  pie: "M21.2 15.9A10 10 0 1 1 8 2.8M22 12A10 10 0 0 0 12 2v10z",
  bulb: "M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.1V17h6v-.2c0-.8.4-1.6 1-2.1A7 7 0 0 0 12 2z",
  share: "M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8M16 6l-4-4-4 4M12 2v13",
  key: "M21 2l-2 2m-7.6 7.6a5.5 5.5 0 1 1-7.8 7.8 5.5 5.5 0 0 1 7.8-7.8zm0 0L15.5 7.5m0 0 3 3L22 7l-3-3m-3.5 3.5L19 4",
};
function icon(name, cls = "") {
  const sw = name === "more" ? 3 : 1.5;
  return `<svg class="${cls}" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round"
    aria-hidden="true"><path d="${ICON_PATHS[name]}"/></svg>`;
}

/* ---------- formatting ---------- */

/* Display currency. Every amount the server sends is in SGD unless the
   caller passes opts.cur (a native amount, shown as is). SGD amounts are
   converted to the chosen display currency at the server's rates (fx:
   1 unit = n SGD); without a rate for it the app falls back to SGD. */
const CUR_SYMBOL = {SGD: "S$", MYR: "RM", USD: "US$", GBP: "£", EUR: "€"};
const CUR_ORDER = ["SGD", "MYR", "USD", "GBP", "EUR"];
let dispCur = "SGD";
function curSymbol(c) { return CUR_SYMBOL[c] || (c + " "); }
function curRates() { return (typeof store !== "undefined" && store.networth && store.networth.fx) || {}; }
/** Currencies the switch offers: SGD plus every currency with a rate. */
function curChoices() {
  const fx = curRates();
  const have = Object.keys(fx).filter((c) => c !== "SGD" && +fx[c] > 0);
  return ["SGD", ...CUR_ORDER.filter((c) => have.includes(c)), ...have.filter((c) => !CUR_ORDER.includes(c)).sort()];
}
/** The display currency in effect and its rate (SGD per unit). */
function curNow() {
  const r = +curRates()[dispCur];
  return dispCur !== "SGD" && r > 0 ? {cur: dispCur, rate: r} : {cur: "SGD", rate: 1};
}
/** Rewrite "S$1,234" amounts inside server-written sentences. */
function fxText(s) {
  const {cur, rate} = curNow();
  if (cur === "SGD" || s == null) return s;
  return String(s).replace(/S\$(-?[\d,]+(?:\.\d+)?)/g, (m, n) => {
    const v = parseFloat(n.replace(/,/g, "")) / rate;
    const dp = n.includes(".") ? n.split(".")[1].length : 0;
    return curSymbol(cur) + v.toLocaleString("en-SG", {minimumFractionDigits: dp, maximumFractionDigits: dp});
  });
}

function money(v, opts = {}) {
  if (v == null || Number.isNaN(v)) return "–";
  let cur = opts.cur;
  if (!cur) { const d = curNow(); cur = d.cur; v = v / d.rate; }
  const dp = opts.dp ?? 0;
  const abs = Math.abs(v);
  let body;
  if (opts.compact && abs >= 1e6) body = (abs / 1e6).toFixed(abs >= 1e7 ? 1 : 2) + "M";
  else if (opts.compact && abs >= 1e4) body = (abs / 1e3).toFixed(abs >= 1e5 ? 0 : 1) + "k";
  else body = abs.toLocaleString("en-SG", {minimumFractionDigits: dp, maximumFractionDigits: dp});
  const sign = v < 0 ? "-" : opts.sign && v > 0 ? "+" : "";
  return sign + curSymbol(cur) + body;
}
/** Money as markup: quiet currency prefix and cents, tabular digits. */
function mhtml(v, opts = {}) {
  if (v == null || Number.isNaN(v)) return '<span class="money">–</span>';
  const txt = money(v, opts);
  const m = txt.match(/^([+-]?)(S\$|RM|US\$|£|€|[A-Z]{3} )(.*?)(\.\d+)?$/);
  if (!m) return `<span class="money">${esc(txt)}</span>`;
  return `<span class="money">${m[1]}<span class="cur">${m[2]}</span>${m[3]}${m[4] ? `<span class="dec">${m[4]}</span>` : ""}</span>`;
}
const amt = (v, opts) => mhtml(v, opts);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function parseDate(s) { const [y, m, d] = s.slice(0, 10).split("-").map(Number); return new Date(y, m - 1, d || 1); }
function fmtDate(s, withYear) {
  if (!s) return "–";
  const d = parseDate(s);
  return d.getDate() + " " + MONTHS[d.getMonth()] + (withYear ? " " + d.getFullYear() : "");
}
function fmtMonth(m, long) {
  const d = parseDate(m + "-01");
  return (long ? d.toLocaleString("en-SG", {month: "long"}) : MONTHS[d.getMonth()]) + " " + d.getFullYear();
}
function daysAgo(n) {
  if (n == null) return null;
  if (n <= 0) return "today";
  if (n === 1) return "yesterday";
  if (n < 45) return n + " days ago";
  if (n < 365) return Math.round(n / 30) + " months ago";
  return Math.round(n / 365 * 10) / 10 + " years ago";
}
function daysUntil(s) {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  return Math.round((parseDate(s) - today) / 864e5);
}
function inDays(s) {
  const n = daysUntil(s);
  return n < 0 ? "overdue" : n === 0 ? "today" : n === 1 ? "tomorrow" : "in " + n + " days";
}

/* ---------- data ---------- */

const store = {networth: null, summary: null, loading: null};

// The sign-in in front of the app answers an expired session with a redirect
// to its own site, which a fetch cannot follow. Reloading the page can, so the
// owner gets the login instead of an app that looks down. At most once a
// minute, so a sign-in that keeps failing cannot reload forever.
function signInAgain() {
  const now = Date.now();
  if (now - pref.get("signin", 0) > 60000) {
    pref.set("signin", now);
    // The worker serves the page from its cache, except with this mark.
    const u = new URL(location.href);
    u.searchParams.set("signin", "1");
    location.replace(u);
  }
  throw new Error("sign-in expired");
}
const savedCopies = new WeakSet();  // answers that came from this device
async function getJSON(path) {
  let res;
  try { res = await fetch(API + path, {cache: "no-store", redirect: "manual"}); }
  catch (e) { setOffline(true); throw new Error(offlineText); }
  if (res.type === "opaqueredirect") signInAgain();
  // The worker answers with its saved copy, marked, when the server cannot.
  // Only loadCore clears the notice, once the main figures are fresh.
  const saved = res.headers.has("X-Saved-At");
  if (saved || isDown(res.status)) setOffline(true);
  if (!res.ok) throw new Error(isDown(res.status) ? offlineText : "HTTP " + res.status);
  const body = await res.json();
  if (saved) savedCopies.add(body);
  return body;
}

/* ---------- offline ---------- */

const offlineText = "Server is offline", RETRY_MS = 20 * 1000;
const isDown = (s) => (s >= 502 && s <= 504) || (s >= 520 && s <= 530);
let offline = false, retryTimer = null;
function setOffline(on) {
  offline = on;
  clearTimeout(retryTimer);
  if (on) retryTimer = setTimeout(reconnect, RETRY_MS);
  drawOffline();
}
/** The strip under the title: what is wrong and how old the figures are. */
function drawOffline() {
  const el = $("#offline"), n = store.networth;
  const text = !offline ? "" : `<b>${navigator.onLine === false ? "You are offline" : "Server is offline"}.</b> ${n
    ? "Showing data from " + esc(fmtStamp(n.generated_at)) : "Trying again by itself"}.`;
  el.hidden = !offline;
  if (el.dataset.text !== text) { el.dataset.text = text; el.innerHTML = text; }
}
/** Ask again; the page is redrawn as soon as the server answers. */
async function reconnect() {
  if (!offline || document.hidden) return;
  try { await loadCore("soft"); } catch (e) { setOffline(true); return; }
  if (!offline) await redraw();
}
/** Keep every page and picture on this device, so all of them open offline. */
async function saveForOffline() {
  if (!navigator.serviceWorker?.controller) return;
  const now = store.networth?.as_of || "";
  for (const p of [...["", now.slice(0, 7), now.slice(0, 4)].map((month) => spendQuery({month})), "/spending",
    "/dividends", "/cost-basis", "/forecast", "/categories", "/benchmark?period=1Y", "/benchmark?period=YTD"]) {
    if (offline) return;
    await getJSON(p).catch(() => {});
  }
  const files = new Set((store.networth?.rows || []).flatMap((r) => [r.art?.card, r.art?.logo]).filter(Boolean));
  for (const f of files) {
    if (offline) return;
    await fetch(MOUNT + "/art/" + f).catch(() => {});
  }
}
// force: true reads the sources now (slow); "soft" asks the server again.
async function loadCore(force) {
  if (!force && store.networth && store.summary) return;
  if (store.loading) return store.loading;
  store.loading = (async () => {
    setReloading(true);
    try {
      // A forced read changes what the summary is made from, so it goes first.
      const main = getJSON("/networth" + (force === true ? "?refresh=1" : ""));
      if (force === true) await main;
      const [n, s] = await Promise.all([main, getJSON("/summary")]);
      store.networth = n;
      store.summary = s;
      setOffline(savedCopies.has(n) || savedCopies.has(s));
    } finally {
      setReloading(false);
      store.loading = null;
    }
  })();
  return store.loading;
}

/* Data read before this long ago is read again when the owner opens the app
   or comes back to it. The server answers at once with what it has and reads
   the sources in the background, so a second look picks up the new figures. */
const DATA_MAX_AGE = 10 * 60 * 1000, REBUILD_WAIT = 40 * 1000;
let secondLook = null;
const dataIsOld = () => !!store.networth &&
  !(Date.now() - Date.parse(store.networth.generated_at) < DATA_MAX_AGE);
async function freshen(again = true) {
  if (document.hidden || !dataIsOld()) return;
  if (store.loading) await store.loading.catch(() => {});
  const before = store.networth;
  try { await loadCore("soft"); }
  catch (e) { return; }  // offline: keep showing what is there
  if (store.networth.generated_at !== before.generated_at) await redraw();
  if (again && dataIsOld()) {
    clearTimeout(secondLook);
    secondLook = setTimeout(() => freshen(false), REBUILD_WAIT);
  }
}
// Never redraw under the owner's hands: an open sheet or a field in use waits
// for the next page they open, which shows the new data anyway.
async function redraw() {
  const el = document.activeElement;
  if (!$("#sheetWrap").hidden || (el && /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName))) return;
  const y = window.scrollY;
  await route();
  window.scrollTo(0, y);
}

/* ---------- editing (token kept on this device) ---------- */

function editToken() { return pref.get("token", ""); }
// The key a person just typed: offered to the browser's password manager
// once the server accepts it.
let typedKey = "";
/* A real sign-in form (username + current-password inside a <form>) so
   password managers offer the saved router manager key and save a new one. */
function askToken(note) {
  return new Promise((resolve) => {
    const d = document.createElement("dialog");
    d.className = "keydlg";
    d.setAttribute("aria-labelledby", "keyTitle");
    d.innerHTML = `<form method="dialog" autocomplete="on">
      <h2 id="keyTitle">Editing key</h2>
      <p class="small muted">${note ? `<span class="neg">${esc(note)}</span> ` : ""}Enter the router manager key. It is kept on this device only.</p>
      <input class="vh" type="text" name="username" autocomplete="username" value="router-manager" tabindex="-1" aria-hidden="true" readonly>
      <label class="search keyfield"><input id="editKey" type="password" name="password" autocomplete="current-password" required autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="Router manager key" aria-label="Router manager key"></label>
      <div class="row" style="gap:10px;justify-content:flex-end;margin-top:14px">
        <button class="btn" type="button" id="keyCancel">Cancel</button>
        <button class="btn primary" type="submit">Use key</button></div></form>`;
    document.body.appendChild(d);
    const form = d.querySelector("form"), input = d.querySelector("#editKey");
    let value = "";
    form.addEventListener("submit", () => { value = input.value.trim(); });
    d.querySelector("#keyCancel").onclick = () => d.close();
    d.addEventListener("close", () => {
      d.remove();
      if (value) { pref.set("token", value); typedKey = value; }
      resolve(value);
    });
    d.showModal();
    input.focus();
  });
}
function rememberKey(token) {
  if (token !== typedKey) return;
  typedKey = "";
  // Chrome and Android offer to save through this; other browsers save
  // from the form submit above.
  if (window.PasswordCredential && navigator.credentials) {
    try {
      navigator.credentials.store(new PasswordCredential({
        id: "router-manager", password: token, name: "Router manager key"})).catch(() => {});
    } catch (e) {}
  }
}
async function postJSON(path, body) {
  let token = editToken() || await askToken();
  if (!token) throw new Error("No editing key");
  for (let attempt = 0; attempt < 2; attempt++) {
    const res = await fetch(API + path, {method: "POST", headers: {
      "Content-Type": "application/json", "Authorization": "Bearer " + token},
      body: JSON.stringify(body)}).catch(() => null);
    if (!res || isDown(res.status)) {
      setOffline(true);
      throw new Error(offlineText + ". Try this change again later");
    }
    const data = await res.json().catch(() => ({}));
    if (res.status === 403 && data.error === "editing disabled")
      throw new Error("Editing is turned off on the server");
    if (res.status === 401 || res.status === 403) {
      pref.set("token", "");
      typedKey = "";
      if (attempt === 0 && (token = await askToken("That key was not accepted."))) continue;
      throw new Error("The editing key was not accepted");
    }
    if (!res.ok) throw new Error(data.error || "HTTP " + res.status);
    rememberKey(token);
    return data;
  }
}
async function saveSetting(body, msg) {
  try {
    await postJSON("/settings", body);
    store.networth = null; store.summary = null;
    await loadCore(false);
    toast(msg || "Saved");
    route();
  } catch (e) { toast(e.message); }
}
function shareToFriday(text) {
  if (!text) { toast("Nothing to fix any more. Refresh to see the latest."); return; }
  if (navigator.share) {
    navigator.share({text}).catch(() => {});
  } else if (navigator.clipboard) {
    navigator.clipboard.writeText(text).then(() => toast("Message copied. Paste it to Friday."));
  } else {
    window.prompt("Send this to Friday:", text);
  }
}
function plainAmt(v, cur) {
  return cur + " " + (+v).toLocaleString("en-SG", {minimumFractionDigits: 2, maximumFractionDigits: 2});
}
function acctFacts(r) {
  if (!r) return "missing from the latest data";
  const vals = Object.entries(r.values || {}).map(([c, v]) => plainAmt(v, c)).join(" + ");
  if (r.source === "Actual") {
    return `${r.name} (\`${r.key}\`): Actual, ${r.budget} budget${r.offbudget ? ", off-budget" : ""}, ${vals}; last reconciled ${r.reconciled || "never"}, last transaction ${r.last_activity || "none"}${r.counted ? ", counted" : ", not counted"}`;
  }
  return `${r.name} (\`${r.key}\`): Portfolio Performance ${r.kind === "portfolio" ? "portfolio" : "account"}, ${vals}; ${r.price_date ? "prices as of " + r.price_date : "last transaction " + (r.last_activity || "none")}${r.counted ? ", counted" : ", not counted"}`;
}
function expectedOf(x) {
  return x && (x.expected || (x.drift ? "market" : null));
}
function expectedLabel(kind) {
  return kind === "fx" ? "exchange-rate drift" : "price drift";
}
function mismatches(only) {
  const n = store.networth;
  const bad = n.rows.filter((r) => r.mirror && r.mirror.ok === false && !expectedOf(r.mirror) && (!only || r.key === only));
  const covered = new Set(bad.map((r) => r.key));
  const other = only ? [] : (n.checks || []).filter((c) => !c.ok && !expectedOf(c) && !c.label.startsWith("Mirror: ")
    && !c.a_keys.concat(c.b_keys).some((k) => covered.has(k)));
  return {bad, other, count: bad.length + other.length};
}
function mismatchItem() {
  const c = mismatches().count;
  if (!c) return "";
  return `<a class="item" href="${MOUNT}/checks" data-link><span class="tile">${icon("alert")}</span>
    <span class="body"><span class="title">${c} cop${c > 1 ? "ies don't" : "y doesn't"} match</span>
    <span class="sub">See what differs</span></span>${icon("chev", "chev")}</a>`;
}
function mismatchPrompt(only) {
  const n = store.networth;
  const byKey = Object.fromEntries(n.rows.map((r) => [r.key, r]));
  const {bad, other} = mismatches(only);
  if (!bad.length && !other.length) return "";
  const lines = [
    "Use your networth-mirrors skill.",
    "",
    `The net worth app (data read ${n.generated_at || n.as_of}) found ${bad.length + other.length} mismatch${bad.length + other.length > 1 ? "es" : ""} between copies of the same money. Rule: money counts from its own currency, in the app made for that kind of account (Portfolio Performance for holdings, the Actual budget in that currency for balances).`,
    "",
  ];
  bad.forEach((r, i) => {
    const m = r.mirror;
    const gap = m.missing && m.missing.length ? "an account it copies is missing: " + m.missing.join(", ")
      : `the copy is ${plainAmt(Math.abs(m.diff), m.currency)} ${m.diff < 0 ? "lower" : "higher"} (${plainAmt(m.value, m.currency)} vs ${plainAmt(m.target, m.currency)})`;
    lines.push(`${i + 1}. Not counted: ${acctFacts(r)}`);
    m.of.forEach((k) => lines.push(`   Copies: ${acctFacts(byKey[k])}`));
    lines.push(`   Gap: ${gap}`);
    if (m.why) lines.push(`   Why not counted: ${m.why}`);
    lines.push("");
  });
  if (other.length) {
    lines.push("Other cross-checks that disagree (SGD):");
    other.forEach((c) => lines.push(`- ${c.label}: ${plainAmt(c.a, "SGD")} [${c.a_keys.join(", ")}] vs ${plainAmt(c.b, "SGD")} [${c.b_keys.join(", ")}]`));
    lines.push("");
  }
  lines.push("Don't guess which side is right or why. Check the wiki for what you already know about these accounts, then ask me for the statements or figures you need, all in one message. Once I've answered, propose the fixes as one table and wait for my OK before writing anything. For wiki changes, raise an agent:hermes board issue with the source, what was checked live, and when; never write the wiki from this chat. Then refresh the app and tell me what is still off.");
  return lines.join("\n");
}
function askFriday(r) {
  const a = r.action || {};
  const text = r.refresh_mode === "manual"
    ? `Please help me reconcile ${r.name} in Actual. The balance in the app today is S$… (I will send a screenshot).`
    : r.source === "Actual"
      ? `Please reconcile ${r.name} in Actual${a.reason ? " (" + a.reason.replace(/\.$/, "") + ")" : ""}. I am sending the statement now.`
      : `Please update ${r.name} in Portfolio Performance${a.reason ? " (" + a.reason.replace(/\.$/, "") + ")" : ""}.`;
  shareToFriday(text);
}

/* ---------- preferences ---------- */

const pref = {
  get(k, d) { try { return localStorage.getItem("nw-" + k) ?? d; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("nw-" + k, v); } catch (e) {} },
};
let hidden = pref.get("hide", "0") === "1";
dispCur = pref.get("cur", "SGD");
function applyCur() {
  const b = $("#curBtn");
  if (!b) return;
  const {cur} = curNow(), list = curChoices();
  $("#curSym").textContent = curSymbol(cur).trim();
  b.innerHTML = list.map((c) => `<option value="${c}">${c}${CUR_SYMBOL[c] ? " · " + CUR_SYMBOL[c] : ""}</option>`).join("");
  b.value = cur;
  b.parentElement.hidden = list.length < 2;
}
function setCur(c) {
  dispCur = curChoices().find((x) => x === c) || "SGD";
  pref.set("cur", dispCur);
  applyCur();
  route();
}
function applyHidden() {
  document.body.classList.toggle("hide-amounts", hidden);
  const b = $("#hideBtn");
  b.innerHTML = icon(hidden ? "eyeOff" : "eye");
  b.setAttribute("aria-pressed", hidden ? "true" : "false");
  b.title = hidden ? "Show amounts" : "Hide amounts";
}
function applyTheme(t) {
  if (t) document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  pref.set("theme", t || "");
}

/* ---------- identity: app mark, card faces, bank logos ---------- */

const APP = "Nett";
const LOGO = `<svg class="mark" viewBox="0 0 96 96" aria-hidden="true"><rect width="96" height="96" rx="22" fill="var(--ink)"/>
  <g fill="none" stroke="var(--surface)"><path stroke-width="10" d="M33 56V22M33 39c0-9 6-14 15-14s15 5 15 14v17"/><path stroke-width="4.5" d="M24 67h48M24 77h48"/></g></svg>`;

const artImg = (file, name = "") => `<img src="${MOUNT}/art/${esc(file)}" data-art="${esc(name)}" alt="" decoding="async">`;
const initials = (name) => esc(name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase());
const drawnCard = (name) => `<span class="drawn"><span>${esc(name)}</span><span class="chip"></span></span>`;
/** A picture that cannot be read shows its plain version instead of a broken
 *  image, and is tried again with longer and longer waits. */
function artFailed(img) {
  const plain = document.createElement("span");
  plain.className = "art-plain";
  plain.innerHTML = img.closest(".face") ? drawnCard(img.dataset.art) : initials(img.dataset.art);
  img.replaceWith(plain);
  const again = (wait) => setTimeout(() => {
    if (!plain.isConnected) return;
    const next = img.cloneNode();
    next.onload = () => {
      next.onload = null;
      const pick = plain.closest(".pick");
      plain.replaceWith(next);
      if (pick) toneChip(pick);
    };
    next.onerror = () => { if (wait < 3e5) again(wait * 2); };
    next.src = img.src;
  }, wait);
  again(5000);
}
document.addEventListener("error", (e) => {
  if (e.target.tagName === "IMG" && "art" in e.target.dataset) artFailed(e.target);
}, true);
/** A card's face: its artwork when the server has it, else a plain drawn card. */
function face(r) {
  return r.art?.card ? `<span class="face">${artImg(r.art.card, acctName(r))}</span>`
    : `<span class="face">${drawnCard(acctName(r))}</span>`;
}
/** An account's name, with its currency when another account shares the name. */
function acctName(r) {
  const twin = (store.networth?.rows || []).some((x) => x.key !== r.key && x.counted && x.name === r.name && x.currency !== r.currency);
  return twin ? `${r.name} ${r.currency}` : r.name;
}
/** The bank or broker behind an account: its logo, else its initials. */
function mark(r) {
  return `<span class="logo">${r.art?.logo ? artImg(r.art.logo, r.name) : initials(r.name)}</span>`;
}
/** A group on Home: its three biggest cards fanned, or up to four logos. */
function groupMark(g) {
  const kind = g === "Credit cards" ? "card" : "logo";
  const files = [...new Set(store.networth.rows.filter((r) => r.group === g && r.counted && r.art?.[kind])
    .sort((a, b) => Math.abs(b.sgd) - Math.abs(a.sgd)).map((r) => r.art[kind]))];
  if (!files.length) return `<span class="tile">${icon(GROUP_META[g]?.icon || "box")}</span>`;
  if (kind === "card") return `<span class="fan">${files.slice(0, 3).map((f) => `<span class="face">${artImg(f)}</span>`).join("")}</span>`;
  if (files.length === 1) return `<span class="logo">${artImg(files[0])}</span>`;
  return `<span class="folder">${files.slice(0, 4).map((f) => artImg(f)).join("")}</span>`;
}
function isStale(r) {
  return !!r.action?.due && !snoozed(r.key);
}

/** Chip colours for a card whose main colour is r, g, b (0-255): near-black
 *  is lifted so the chip still shows, and the ink always reads at 4.5:1. */
function chipTone(r, g, b) {
  const lum = (c) => c.map((v) => v / 255).map((v) => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((a, v, i) => a + v * [.2126, .7152, .0722][i], 0);
  const mix = (c, to, k) => c.map((v) => Math.round(v + (to - v) * k));
  let c = [r, g, b].map(Math.round);
  if (lum(c) < .02) c = mix(c, 255, .17);
  const dark = lum(c) > .19;
  for (let i = 0; i < 20 && (dark ? (lum(c) + .05) / .0585 : 1.05 / (lum(c) + .05)) < 4.6; i++) c = mix(c, dark ? 255 : 0, .06);
  return {bg: "#" + c.map((v) => v.toString(16).padStart(2, "0")).join(""), ink: dark ? "#17181a" : "#ffffff"};
}
/** Colour a card's chip from the part of the artwork it floats over. */
function toneChip(pick) {
  const img = pick.querySelector("img"), due = pick.querySelector(".due");
  if (!img) return;
  const run = () => {
    const c = document.createElement("canvas"), W = img.naturalWidth, H = img.naturalHeight;
    c.width = c.height = 8;
    const x = c.getContext("2d");
    x.drawImage(img, W * .6, H * .02, W * .38, H * .26, 0, 0, 8, 8);
    const d = [...x.getImageData(0, 0, 8, 8).data];
    // The median is the card's own colour; a mean would mix in its logo.
    const t = chipTone(...[0, 1, 2].map((k) => d.filter((_, i) => i % 4 === k).sort((a, b) => a - b)[32]));
    due.style.background = t.bg;
    due.style.color = t.ink;
  };
  if (img.complete && img.naturalWidth) run(); else img.onload = run;
}

/** Credit cards as a wallet: every card shows its top and what it owes;
 *  tapping one opens it in full with its details. */
function cardStack(list) {
  const bills = store.networth.plan?.bills || [];
  return `<div class="wallet"><div class="stack" data-stack>${list.map((r) => {
    const owed = Math.abs(r.sgd) >= .5, close = bills.find((b) => b.key === r.key && b.kind === "card");
    const rows = [[r.sgd > 0 && owed ? "In credit" : "Owed", owed ? mhtml(Math.abs(r.sgd)) : "Nothing"]];
    if (r.currency && r.currency !== curNow().cur && owed) rows.push(["In " + r.currency, mhtml(Math.abs(r.balance), {cur: r.currency})]);
    if (close) rows.push(["Statement closes", esc(fmtDate(close.due))]);
    if (!r.counted) rows.push(["Not counted", esc(mirrorText(r) || "Same money as another account")]);
    rows.push(["Status", esc(freshText(r))]);
    return `<div class="slot"><button class="pick" aria-expanded="false" aria-label="${esc(acctName(r))}${isStale(r) ? ", needs an update" : ""}">${face(r)}
      <span class="due">${isStale(r) ? '<i class="dot aging"></i>' : ""}${owed ? (r.sgd > 0 ? "+" : "") + mhtml(Math.abs(r.sgd)) : "Nothing owed"}</span></button>
      <div class="info"><h3>${esc(acctName(r))}</h3><dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>
      <a class="btn" href="${MOUNT}/accounts/${enc(r.key)}" data-link>Open account</a></div></div>`;
  }).join("")}</div></div>`;
}
/** Place the cards. open = the expanded card, or -1: the last one shows in full. */
function layStack(root, open, {peek, wide}) {
  let y = 0, height = 0;
  [...root.children].forEach((slot, i) => {
    const pick = slot.querySelector(".pick"), face = pick.offsetHeight, info = slot.querySelector(".info").offsetHeight;
    const on = i === open, full = !on ? face : wide ? Math.max(face, info) + 16 : face + info;
    slot.style.transform = `translateY(${y}px)`;
    slot.classList.toggle("open", on);
    pick.setAttribute("aria-expanded", on);
    height = Math.max(height, y + full);
    y += on ? full : peek;
  });
  root.style.height = height + "px";
  root.dataset.open = open;
}
function bindStacks(view) {
  $$("[data-stack]", view).forEach((root) => {
    const lay = (open) => layStack(root, open, {
      peek: parseFloat(getComputedStyle(root).getPropertyValue("--peek")),
      wide: matchMedia("(min-width: 960px)").matches});
    [...root.children].forEach((slot, i) => {
      const pick = slot.querySelector(".pick");
      pick.onclick = () => lay(+root.dataset.open === i ? -1 : i);
      toneChip(pick);
    });
    lay(+(root.dataset.open ?? -1));
  });
}

/* ---------- groups ---------- */
let openGroup = null;

const GROUP_META = {
  "Cash": {icon: "bank"},
  "Investments": {icon: "trend"},
  "Retirement": {icon: "clock"},
  "Other assets": {icon: "box"},
  "Credit cards": {icon: "card"},
  "Loans": {icon: "loan"},
};
function groupName(g) { return (store.networth?.group_display || {})[g] || g; }
function groupOrder() {
  const n = store.networth;
  const all = [...(n?.asset_groups || []), ...(n?.liability_groups || [])];
  // Everyday money first: cash and cards, then what is put away or borrowed.
  const daily = [
    "Cash",
    "Credit cards",
  ].filter((g) => all.includes(g));
  return [...daily, ...all.filter((g) => !daily.includes(g))];
}

/* ---------- freshness ---------- */

function freshText(r) {
  const f = r.fresh || {};
  if (r.source === "Actual") {
    if (r.refresh_mode === "manual") return f.days == null ? "Not checked yet" : "Checked " + daysAgo(f.days);
    if (f.basis === "all_reconciled") return "All reconciled";
    if (f.basis === "waiting") return `${r.unreconciled} to reconcile, oldest ${fmtDate(r.oldest_unreconciled)}`;
    return f.days == null ? "Not reconciled yet" : "Reconciled " + daysAgo(f.days);
  }
  if (r.price_date) return "Prices from " + daysAgo(f.days);
  return f.days == null ? "No updates recorded" : "Updated " + daysAgo(f.days);
}
const AGING = '<i class="dot aging"></i>';
const isOld = (r) => ["stale", "never"].includes((r.fresh || {}).level);
/** The as-of stamp: a tick when current, an amber dot when it needs an update,
 *  and only the date when it is old but too small to matter or put off. */
function stamp(r) {
  const f = r.fresh || {};
  const mark = isStale(r) ? AGING : isOld(r) ? "" : icon("tick");
  if (r.price_date) return `<span class="asof">${mark}prices ${esc(fmtDate(r.price_date))}</span>`;
  if (f.days == null) return `<span class="asof">${mark}${esc(freshText(r))}</span>`;
  // The as-of date is the data date minus the age in days.
  const base = store.networth?.as_of ? parseDate(store.networth.as_of) : new Date();
  base.setDate(base.getDate() - f.days);
  const ds = base.getFullYear() + "-" + String(base.getMonth() + 1).padStart(2, "0") + "-" + String(base.getDate()).padStart(2, "0");
  return `<span class="asof">${mark}as of ${esc(fmtDate(ds))}</span>`;
}
/** How many counted accounts in a group need an update; each account's own
 *  row says why. Not-counted mirror copies never count here: they can sit
 *  stale for years while the counted money is fresh. */
function groupStamp(rows) {
  const due = (rows || []).filter((r) => r.counted && isStale(r)).length;
  return due ? `<span class="asof"><i class="dot aging"></i>${due} to update</span>` : "";
}

/* ---------- charts ---------- */

/** Line chart with an area fill and a touch/hover crosshair. */
function lineChart(el, points, opts = {}) {
  if (!points || points.length < 2) {
    el.innerHTML = `<div class="empty">${esc(opts.empty || "Not enough history yet.")}</div>`;
    return;
  }
  const W = Math.max(280, Math.round(el.clientWidth || 640)), H = opts.height || 190, L = opts.left ?? 54, R = 12, T = 10, B = 24;
  const ys = points.map((p) => p.y);
  const all = ys.concat((opts.compare || []).filter(Number.isFinite));
  let lo = Math.min(...all), hi = Math.max(...all);
  if (opts.zero && lo > 0) lo = 0;
  const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.05 || 1;
  lo -= pad; hi += pad;
  const X = (i) => L + (W - L - R) * i / (points.length - 1);
  const Y = (v) => T + (H - T - B) * (hi - v) / (hi - lo);
  const fy = opts.fmtY || ((v) => money(v, {compact: true}));
  const color = opts.color || "var(--accent)";
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "chart")}">`;
  for (let k = 0; k <= 3; k++) {
    const v = lo + (hi - lo) * k / 3, y = Y(v);
    s += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="var(--rule)"/>
      <text x="${L - 8}" y="${y + 4}" text-anchor="end">${esc(fy(v))}</text>`;
  }
  if (lo < 0 && hi > 0) s += `<line x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--ink-3)" stroke-dasharray="2 3"/>`;
  const step = Math.max(1, Math.ceil(points.length / Math.max(3, Math.floor(W / 90))));
  points.forEach((p, i) => {
    if (i === points.length - 1 || (i % step === 0 && points.length - 1 - i >= step * .8)) {
      s += `<text x="${X(i)}" y="${H - 4}" text-anchor="${i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}">${esc(p.xLabel)}</text>`;
    }
  });
  const path = smoothPath(points.map((p, i) => [X(i), Y(p.y)]));
  const base = Y(Math.max(lo, Math.min(0, hi)));
  if (opts.area !== false) {
    s += `<path fill="var(--accent-soft)" d="${path} L${X(points.length - 1)},${base} L${X(0)},${base} Z"/>`;
  }
  if (opts.compare) {
    s += `<path fill="none" stroke="var(--ink-3)" stroke-width="1.75" stroke-dasharray="4 4" d="${smoothPath(opts.compare.map((v, i) => [X(i), Y(v)]))}"/>`;
  }
  const lx = X(points.length - 1), ly = Y(points[points.length - 1].y);
  s += `<path fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" d="${path}"/>
    <circle cx="${lx}" cy="${ly}" r="4" fill="var(--surface)" stroke="${color}" stroke-width="2"/>
    <line class="xh" y1="${T}" y2="${H - B}" stroke="var(--ink-3)" stroke-dasharray="3 3" visibility="hidden"/>
    <circle class="xd" r="5" fill="${color}" stroke="var(--surface)" stroke-width="2.5" visibility="hidden"/>
    <rect class="hit" x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent"/></svg>
    <div class="tip" hidden></div>`;
  el.innerHTML = s;
  const svg = $("svg", el), tip = $(".tip", el), xh = $(".xh", el), xd = $(".xd", el);
  const show = (e) => {
    const r = svg.getBoundingClientRect();
    const x = (e.clientX - r.left) * W / r.width;
    const i = Math.max(0, Math.min(points.length - 1, Math.round((x - L) / (W - L - R) * (points.length - 1))));
    const p = points[i];
    xh.setAttribute("x1", X(i)); xh.setAttribute("x2", X(i));
    xd.setAttribute("cx", X(i)); xd.setAttribute("cy", Y(p.y));
    xh.setAttribute("visibility", "visible"); xd.setAttribute("visibility", "visible");
    tip.hidden = false;
    tip.innerHTML = `<b>${esc(p.tip || money(p.y))}</b><br>${esc(p.tipLabel || p.xLabel)}`;
    tip.style.left = Math.min(Math.max(X(i), 70), W - 70) + "px";
    tip.style.top = Y(p.y) + "px";
  };
  const hide = () => { tip.hidden = true; xh.setAttribute("visibility", "hidden"); xd.setAttribute("visibility", "hidden"); };
  const hit = $(".hit", el);
  hit.addEventListener("pointermove", show);
  hit.addEventListener("pointerdown", show);
  hit.addEventListener("pointerleave", hide);
}

/** Monotone cubic path through [x, y] points (no overshoot). */
function smoothPath(pts) {
  const n = pts.length;
  if (n < 3) return "M" + pts.map((p) => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" L");
  const dx = [], dy = [], m = [], t = [];
  for (let i = 0; i < n - 1; i++) { dx[i] = pts[i + 1][0] - pts[i][0]; dy[i] = pts[i + 1][1] - pts[i][1]; m[i] = dy[i] / dx[i]; }
  t[0] = m[0]; t[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (m[i] === 0) { t[i] = t[i + 1] = 0; continue; }
    const a = t[i] / m[i], b = t[i + 1] / m[i], h = a * a + b * b;
    if (h > 9) { const k = 3 / Math.sqrt(h); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
  }
  let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += ` C${(pts[i][0] + h).toFixed(1)},${(pts[i][1] + t[i] * h).toFixed(1)} ${(pts[i + 1][0] - h).toFixed(1)},${(pts[i + 1][1] - t[i + 1] * h).toFixed(1)} ${pts[i + 1][0].toFixed(1)},${pts[i + 1][1].toFixed(1)}`;
  }
  return d;
}

/** Vertical bars, one per item; click calls onPick(item). */
function barChart(el, items, opts = {}) {
  const W = Math.max(280, Math.round(el.clientWidth || 640)), H = opts.height || 140, B = 22, T = 18;
  const max = Math.max(1, ...items.map((i) => i.value));
  const bw = (W / items.length) * 0.62;
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "bars")}">`;
  items.forEach((it, i) => {
    const cx = (i + 0.5) * W / items.length;
    const h = Math.max(3, (H - B - T) * it.value / max);
    const y = H - B - h;
    s += `<g class="bar" data-i="${i}" style="cursor:pointer">
      <rect x="${cx - W / items.length / 2}" y="0" width="${W / items.length}" height="${H}" fill="transparent"/>
      <rect x="${cx - bw / 2}" y="${y}" width="${bw}" height="${h}" rx="5"
        fill="${it.on ? "var(--accent)" : "var(--bar)"}"/>
      <text x="${cx}" y="${H - 6}" text-anchor="middle" style="${it.on ? "fill:var(--ink);font-weight:500" : ""}">${esc(it.label)}</text>
      ${it.on ? `<text x="${cx}" y="${y - 5}" text-anchor="middle" style="fill:var(--ink);font-weight:500">${esc(money(it.value, {compact: true}))}</text>` : ""}
    </g>`;
  });
  el.innerHTML = s + "</svg>";
  $$(".bar", el).forEach((g) => g.addEventListener("click", () => opts.onPick?.(items[+g.dataset.i])));
}

/* ---------- shell: nav, title, router ---------- */

const TABS = [
  ["/", "Home", "home"], ["/accounts", "Accounts", "accounts"],
  ["/spending", "Spending", "spending"], ["/plan", "Calendar", "plan"],
  ["/insights", "Insights", "bulb"],
];
const SIDE_EXTRA = [
  ["/refresh", "To update", "upload"], ["/investments", "Investments", "trend"],
  ["/dividends", "Dividends", "bank"],
  ["/cost-basis", "Cost basis", "trend"],
  ["/categories", "Categories", "spending"],
  ["/checks", "Data & checks", "shield"], ["/settings", "Settings", "sliders"],
];
function dueCount() { return (store.networth?.rows || []).filter(isStale).length; }
function renderNav(active) {
  const badge = dueCount();
  const tab = ([p, label, ic]) => {
    const on = p === active || (p !== "/" && active.startsWith(p));
    const b = "";
    return `<a class="tab ${on ? "active" : ""}" href="${MOUNT}${p}" data-link ${on ? 'aria-current="page"' : ""}>${icon(ic)}<span>${label}</span>${b}</a>`;
  };
  $("#tabbar").innerHTML = TABS.map(tab).join("");
  const mb = $("#moreBtn");
  if (mb) mb.innerHTML = icon("more") + (badge ? `<span class="badge">${badge}</span>` : "");
  const here = currentPath();
  $("#sheetGrid").innerHTML = SIDE_EXTRA.map(([p, label, ic]) =>
    `<a class="sheet-item ${p === here ? "on" : ""}" href="${MOUNT}${p}" data-link><span class="tile sheet-ic">${icon(ic)}</span><span>${esc(label)}</span>${p === "/refresh" && badge ? `<span class="badge">${badge}</span>` : ""}</a>`).join("");
  const side = ([p, label, ic]) => {
    const on = p === active || (p !== "/" && active.startsWith(p));
    const b = p === "/refresh" && badge ? `<span class="count">${badge}</span>` : "";
    return `<a class="nav-item ${on ? "active" : ""}" href="${MOUNT}${p}" data-link>${icon(ic)}<span>${label}</span>${b}</a>`;
  };
  $("#sidebar").innerHTML = `<div class="brand">${LOGO}${APP}</div>` +
    `<div class="nav-label">Overview</div>` + TABS.map(side).join("") +
    `<div class="nav-label">Tools</div>` + SIDE_EXTRA.map(side).join("") +
    `<div class="spacer"></div><div class="foot">${store.networth ? "Data read " + esc(fmtStamp(store.networth.generated_at)) : ""}</div>`;
}
function fmtStamp(s) {
  if (!s) return "";
  const d = new Date(s);
  return fmtDate(s) + ", " + d.toLocaleTimeString("en-SG", {hour: "numeric", minute: "2-digit"});
}
function openSheet() {
  $("#sheetWrap").hidden = false;
  $("#moreBtn").setAttribute("aria-expanded", "true");
}
function closeSheet() {
  const w = $("#sheetWrap");
  if (w) w.hidden = true;
  $("#moreBtn")?.setAttribute("aria-expanded", "false");
}
/* Breadcrumbs only where the parent is a place, not the tools overflow. */
const PARENT = {"/": "Home", "/accounts": "Accounts"};
function setTitle(t, back) {
  $("#title").textContent = t;
  drawOffline();
  document.title = t === "Home" ? APP : t + " · " + APP;
  $("#back").innerHTML = back ? `<a class="icon-btn back" href="${MOUNT}${back}" data-link data-back aria-label="Back">${icon("back")}</a>` : "";
  document.body.classList.toggle("no-back", !back);
  document.body.classList.toggle("sub", !!back && !PARENT[back]);
  const crumbs = $("#crumbs");
  const parent = back && PARENT[back];
  crumbs.hidden = !parent;
  crumbs.innerHTML = parent ? `<a href="${MOUNT}${back}" data-link>${esc(parent)}</a>` : "";
}
function setReloading(on) {
  const b = $("#reloadBtn");
  b.classList.toggle("spin", on);
  b.disabled = on;
}

const ROUTES = [
  [/^\/$/, viewHome, "/"],
  [/^\/accounts$/, viewAccounts, "/accounts"],
  [/^\/accounts\/(.+)$/, viewAccount, "/accounts"],
  [/^\/spending$/, viewSpending, "/spending"],
  [/^\/plan$/, viewPlan, "/plan"],
  [/^\/more$/, viewMore, "/more"],
  [/^\/insights$/, viewInsights, "/insights"],
  [/^\/refresh$/, viewRefresh, "/more"],
  [/^\/investments$/, viewInvestments, "/more"],
  [/^\/dividends$/, viewDividends, "/more"],
  [/^\/cost-basis$/, viewCostBasis, "/more"],
  [/^\/checks$/, viewChecks, "/more"],
  [/^\/settings$/, viewSettings, "/more"],
  [/^\/categories$/, viewCategories, "/more"],
];
const LEGACY = {"/activity": "/spending", "/forecast": "/insights",
  "/retirement": "/accounts", "/portfolio": "/investments", "/allocation": "/investments"};

function currentPath() {
  let p = location.pathname;
  if (MOUNT && p.startsWith(MOUNT)) p = p.slice(MOUNT.length);
  p = p.replace(/\/+$/, "") || "/";
  return p;
}
let renderSeq = 0;
async function route() {
  closeSheet();
  let p = currentPath();
  if (LEGACY[p]) { history.replaceState(null, "", MOUNT + LEGACY[p]); p = LEGACY[p]; }
  const seq = ++renderSeq;
  window.nwStarted = true;
  const view = $("#view");
  const match = ROUTES.find(([re]) => re.test(p));
  if (!match) {
    setTitle("Not found", "/");
    view.innerHTML = `<div class="card empty-state">This page does not exist. <a class="link" href="${MOUNT}/" data-link>Go home</a></div>`;
    return;
  }
  const [re, fn, nav] = match;
  const args = p.match(re).slice(1).map(decodeURIComponent);
  renderNav(nav);
  if (!store.networth) view.innerHTML = SKELETON;
  try {
    await loadCore(false);
  } catch (e) {
    try { fetch(MOUNT + "/api/client-log?m=" + enc("data load: " + e.message)); } catch (x) {}
    view.innerHTML = offline
      ? `<div class="card empty-state"><b>Nothing saved on this device yet</b>Your figures appear here as soon as the server answers.</div>`
      : `<div class="notice crit">${icon("alert")}<div><b>Could not load your data.</b><br>${esc(e.message)}. Try reloading.</div></div>`;
    return;
  }
  if (seq !== renderSeq) return;
  renderNav(nav);
  applyCur();
  view.classList.remove("page-enter");
  void view.offsetWidth;
  view.classList.add("page-enter");
  await fn(view, ...args);
}
function go(path) {
  // depth counts pages opened inside the app, so Back can return to the
  // page you came from instead of a fixed parent.
  history.pushState({depth: ((history.state && history.state.depth) || 0) + 1}, "", MOUNT + path);
  window.scrollTo(0, 0);
  route();
}
// The page ships with its loading placeholder in place; later loads reuse it.
const SKELETON = $("#view").innerHTML;

/** Sections of a page as tabs on a phone, one at a time, so a page is a tap
 *  away instead of a long scroll. The strip is always the first thing under the
 *  title, so it never moves between pages; what all its tabs share (a month, a
 *  total) goes below it. From 960px every section shows and the strip is hidden.
 *  panes: [key, label, html]; empty html drops the tab. */
const openTab = {};
function tabs(id, panes, {cls = "", shared = ""} = {}) {
  const list = panes.filter((p) => p[2]);
  const on = list.some((p) => p[0] === openTab[id]) ? openTab[id] : list[0][0];
  return `<div class="tabs" role="tablist" data-tabs="${id}">${list.map(([k, label]) =>
    `<button role="tab" id="tab-${id}-${k}" data-tab="${k}" aria-selected="${k === on}" aria-controls="pane-${id}-${k}">${esc(label)}</button>`).join("")}</div>${shared}
    <div class="panes ${cls}">${list.map(([k, , html]) =>
    `<div class="pane pane-${k}${k === on ? " on" : ""}" role="tabpanel" id="pane-${id}-${k}" aria-labelledby="tab-${id}-${k}">${html}</div>`).join("")}</div>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest?.("[data-tab]");
  if (!b) return;
  const id = b.parentElement.dataset.tabs;
  openTab[id] = b.dataset.tab;
  $$("[data-tab]", b.parentElement).forEach((x) => {
    x.setAttribute("aria-selected", x === b);
    document.getElementById(`pane-${id}-${x.dataset.tab}`).classList.toggle("on", x === b);
  });
  window.scrollTo(0, 0);
});
function banners() {
  const n = store.networth;
  const out = [];
  (n.errors || []).forEach((e) => out.push(`<div class="notice crit">${icon("alert")}<div>${esc(e)}</div></div>`));
  (n.bill_errors || []).forEach((e) => out.push(`<div class="notice warn">${icon("alert")}<div>${esc(e)}</div></div>`));
  if (!n.configured) out.push(`<div class="notice warn">${icon("alert")}<div>No settings file yet, so mirrored accounts may be counted twice.</div></div>`);
  return out.join("");
}
function toast(msg) {
  const t = document.createElement("div");
  t.className = "toast"; t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 2600);
}

/* ---------- snooze (local only) ---------- */

function snoozes() { try { return JSON.parse(pref.get("snooze", "{}")); } catch (e) { return {}; } }
function snoozed(key) {
  const until = snoozes()[key];
  return until && until >= new Date().toISOString().slice(0, 10);
}
function snooze(key, days) {
  const s = snoozes();
  s[key] = new Date(Date.now() + days * 864e5).toISOString().slice(0, 10);
  pref.set("snooze", JSON.stringify(s));
}

/* ---------- Home ---------- */

async function viewHome(view) {
  setTitle("Home");
  const n = store.networth, s = store.summary;
  const daily = (s.trend_daily || []).map((h) => ({xLabel: fmtDate(h.date), tipLabel: fmtDate(h.date, true), y: h.total, date: h.date}));
  const tn = s.trend_networth;
  const monthly = tn ? tn.labels.map((l, i) => ({xLabel: MONTHS[+l.slice(5, 7) - 1] + " '" + l.slice(2, 4),
    tipLabel: i === tn.labels.length - 1 ? "Today" : "End of " + fmtMonth(l.slice(0, 7), true), y: tn.values[i], date: l})) : null;
  const series = monthly || daily;
  const due = dueCount();
  const mism = mismatchItem();
  const plan = s.plan || {};
  const soon = (plan.bills || []).filter((b) => daysUntil(b.due) >= 0 && daysUntil(b.due) <= 14 && !b.paid_by_cpf
    && b.kind !== "card" && b.handling !== "not-mine");  // a closing statement is not due yet
  const soonTotal = soon.reduce((a, b) => a + (b.amount || 0), 0);
  const tnv = s.trend_networth?.values || [];
  const change = tnv.length >= 2 ? s.total - tnv[tnv.length - 2] : s.change_month;
  const changeSince = tnv.length >= 2 ? s.trend_networth.labels[tnv.length - 2] : s.change_month_since;
  const groups = groupOrder().filter((g) => Math.abs(n.groups[g] || 0) >= 1);
  const assets = groups.filter((g) => (n.groups[g] || 0) > 0);
  const assetTotal = assets.reduce((a, g) => a + n.groups[g], 0);
  // Composition: neutral steps by share, the biggest share gets the accent.
  const byShare = [...assets].sort((a, b) => n.groups[b] - n.groups[a]);
  const steps = ["var(--accent)", "var(--ink-2)", "var(--ink-3)", "var(--rule-2)"];
  const stepColor = (g) => steps[Math.min(byShare.indexOf(g), 3)];

  const todo = [
    due ? `<a class="item" href="${MOUNT}/refresh" data-link><span class="tile warn">${icon("upload")}</span>
      <span class="body"><span class="title">${due} account${due > 1 ? "s" : ""} to update</span>
      <span class="sub">Send statements to Friday</span></span>${icon("chev", "chev")}</a>` : "",
    mism,
    soon.length ? `<a class="item" href="${MOUNT}/plan" data-link><span class="tile">${icon("plan")}</span>
      <span class="body"><span class="title">${soon.length} bill${soon.length > 1 ? "s" : ""} due in 2 weeks</span>
      <span class="sub"><span class="ell">${esc(soon.slice(0, 3).map((b) => b.name).join(", "))}</span></span></span>
      <span class="trail">${amt(soonTotal)}</span>${icon("chev", "chev")}</a>` : ""].filter(Boolean);
  view.innerHTML = `${banners()}
    ${tabs("home", [
      ["main", "Overview", `<section class="card hero">
        <div class="hero-label">Net worth <span class="stamp">as of ${esc(fmtStamp(n.generated_at))}</span></div>
        <div class="hero-value total">${mhtml(s.total)}</div>
        ${change != null && changeSince && changeSince < n.as_of ? `<div class="change"><b class="${change >= 0 ? "pos" : "neg"}">${money(change, {sign: true})}</b> vs ${esc(fmtDate(changeSince))}</div>` : `<div class="change">Daily history starts ${esc(fmtDate((s.trend_daily[0] || {}).date || n.as_of))}</div>`}
        <div class="split">
          <div><span>You have</span>${mhtml(s.have)}</div>
          <div><span>You owe</span>${mhtml(s.owe)}</div>
          <div class="segmented" id="rangeSeg" aria-label="Chart range">
            ${(monthly ? ["6M", "1Y", "2Y"] : ["1M", "3M", "All"]).map((r, i, a) => `<button data-r="${r}" class="${i === a.length - 1 ? "on" : ""}">${r}</button>`).join("")}</div>
        </div>
        <div class="chart" id="nwChart"></div>
        ${monthly ? `<p class="foot wide-only">Month-end values; foreign currencies at today's rates.</p>` : daily.length < 8 ? `<p class="foot">The monthly history appears once Portfolio Performance sends it. Until then one point is added each day.</p>` : ""}
      </section>
      <section class="card flush todo"><div class="card-head wide-only"><h2>To do</h2></div>
        <div id="todoList">${todo.join("") || `<div class="empty-state"><div class="ok">${icon("tick")}</div><b>All up to date</b><span class="small">No accounts need updating and no bills are due in the next two weeks.</span></div>`}</div></section>`],
      ["own", "You own", `<section class="card">
        <div class="card-head wide-only"><h2>What you own</h2><a class="link" href="${MOUNT}/accounts" data-link>Accounts${icon("chev")}</a></div>
        <div class="composition">${assets.map((g) => `<span style="width:${100 * n.groups[g] / assetTotal}%;background:${stepColor(g)}" title="${esc(groupName(g))}"></span>`).join("")}</div>
        <div class="list" style="margin-top:6px">${groups.map((g) => `<a class="item" href="${MOUNT}/accounts?group=${enc(g)}" data-link>
          ${groupMark(g)}
          <span class="body"><span class="title">${esc(groupName(g))}</span>
          <span class="sub">${n.groups[g] > 0 && assetTotal ? Math.round(100 * n.groups[g] / assetTotal) + "% of assets" : "Owed"}</span></span>
          <span class="trail">${amt(n.groups[g])}<span class="sub">${groupStamp(n.rows.filter((r) => r.group === g))}</span></span></a>`).join("")}</div>
      </section>`],
      ["spend", "Spending", `<section class="card" id="homeSpend"><div class="skeleton"></div><div class="skeleton" style="height:38px;width:60%"></div>${'<div class="skeleton"></div>'.repeat(3)}</section>`],
      ["news", "Changes", (s.notes || []).length ? `<section class="card flush"><div class="card-head wide-only"><h2>What changed</h2></div>${noteItems(s.notes)}</section>` : ""],
    ], {cls: "home"})}`;

  let nwChartH = 190, range = monthly ? "2Y" : "All";
  const drawNw = () => {
    const days = {"1M": 31, "3M": 92, "6M": 183, "1Y": 366}[range];
    let pts = series;
    if (days) { const cut = new Date(Date.now() - days * 864e5).toISOString().slice(0, 10); pts = series.filter((p) => p.date >= cut); }
    lineChart($("#nwChart"), pts, {label: "Net worth", height: nwChartH, empty: "The trend starts today. Come back tomorrow to see a line."});
  };
  // The chart takes the room that is left: on a phone what the first screen
  // has above the tab bar, on a wide screen the height of the right column.
  const fit = () => {
    if (!$("#nwChart")) return;
    const wide = innerWidth >= 960;
    const bottom = (sel) => $(sel).getBoundingClientRect().bottom;
    const spare = wide ? bottom(".pane-own") - bottom(".home .hero")
      : $("#tabbar").getBoundingClientRect().top - 12 - bottom(".todo");
    nwChartH = Math.round(Math.min(wide ? 600 : 260, Math.max(wide ? 190 : 104, nwChartH + spare)));
    drawNw();
  };
  drawNw();
  fit();
  fillDividendNotice().then(fit);
  $$("#rangeSeg button").forEach((b) => b.onclick = () => {
    $$("#rangeSeg button").forEach((x) => x.classList.toggle("on", x === b));
    range = b.dataset.r;
    drawNw();
  });
  try {
    const sp = await getJSON("/spending");
    if (!$("#homeSpend")) return;
    const pct = sp.budgeted ? Math.min(100, 100 * sp.spent / sp.budgeted) : 0;
    $("#homeSpend").innerHTML = `<div class="card-head"><h2>Day-to-day in ${esc(fmtMonth(sp.month, true).split(" ")[0])}</h2><a class="link" href="${MOUNT}/spending" data-link>Details${icon("chev")}</a></div>
      <div class="row between"><div class="hero-value md" style="margin:0">${mhtml(sp.spent)}</div>
      ${sp.budgeted ? `<div class="small muted">of ${amt(sp.budgeted)} budgeted</div>` : ""}</div>
      ${sp.budgeted ? `<div class="progress ${sp.spent > sp.budgeted ? "over" : ""}"><span style="width:${pct}%"></span></div>` : ""}
      ${topCats("mon", sp.categories.filter((c) => (c.spent > 0 || c.budgeted > 0.5) && (c.kind || "variable") === "variable").slice(0, 8), "Nothing spent yet this month.",
        [{label: "Budget", get: (c) => c.budgeted, muted: true, blankZero: true}, {label: "Spent", get: (c) => c.spent}])}`;
    wireTopCats("mon");
  } catch (e) {
    if ($("#homeSpend")) $("#homeSpend").innerHTML = `<div class="card-head"><h2>Spending</h2></div><p class="muted small">Could not load spending (${esc(e.message)}).</p>`;
  }
}
const noteItems = (notes) => notes.map((nt) => `<a class="item note" href="${MOUNT}${esc(nt.route || "/")}" data-link>
  <span class="body">${esc(fxText(nt.text)).replace(/[-+]?(?:S\$|US\$|RM|£|€)[\d,.]*\d/g, '<span class="nowrap">$&</span>')}</span>${icon("chev", "chev")}</a>`).join("");

/** Home spending cards: an aligned category table (name + two amount
   columns), the top 4 rows first and the rest behind "Show all". */
function topCats(id, rows, empty, cols) {
  if (!rows.length) return `<p class="muted small" style="margin-top:12px">${esc(empty)}</p>`;
  const cell = (c, col) => {
    const v = col.get(c);
    return `<span class="v${col.muted ? " dim" : ""}">${v == null || (col.blankZero && !v) ? "–" : esc(money(v))}</span>`;
  };
  const head = `<div class="cat-row head"><span>Category</span>${cols.map((col) => `<span class="v">${esc(col.label)}</span>`).join("")}</div>`;
  const body = rows.map((c, i) => `<div class="cat-row${i >= 4 ? " more-cat" : ""}"${i >= 4 ? " hidden" : ""}>
      <span class="n" title="${esc(c.name)}">${esc(c.name)}</span>${cols.map((col) => cell(c, col)).join("")}</div>`).join("");
  return `<div class="cat-table" id="${id}Cats">${head}${body}</div>
    ${rows.length > 4 ? `<button class="cat-more" id="${id}All" data-n="${rows.length}" aria-expanded="false">Show all ${rows.length}</button>` : ""}`;
}
function wireTopCats(id) {
  const b = $("#" + id + "All");
  if (!b) return;
  b.onclick = () => {
    const open = b.getAttribute("aria-expanded") !== "true";
    $$("#" + id + "Cats .more-cat").forEach((el) => { el.hidden = !open; });
    b.setAttribute("aria-expanded", open ? "true" : "false");
    b.textContent = open ? "Show fewer" : `Show all ${b.dataset.n}`;
  };
}

/* ---------- Accounts ---------- */

async function viewAccounts(view) {
  setTitle("Accounts");
  const n = store.networth;
  const params = new URLSearchParams(location.search);
  if (params.get("group")) openGroup = params.get("group");
  const wide = matchMedia("(min-width: 960px)").matches;
  let showOff = pref.get("showOff", "0") === "1";
  let filter = params.get("filter") || "all";
  let q = "";

  const draw = () => {
    const rows = n.rows.filter((r) => (showOff || r.counted) &&
      (filter !== "due" || isStale(r)) &&
      (!q || r.name.toLowerCase().includes(q)));
    const groups = groupOrder().concat(Object.keys(n.groups).filter((g) => !groupOrder().includes(g)));
    const sections = groups.map((g) => {
      const list = rows.filter((r) => r.group === g).sort((a, b) => Math.abs(b.sgd) - Math.abs(a.sgd));
      if (!list.length) return "";
      const total = list.filter((r) => r.counted).reduce((a, r) => a + r.sgd, 0);
      // One group open at a time on a phone; all of them when looking for something.
      const all = wide || q || filter === "due";
      return `<details class="card flush group" data-g="${esc(g)}" ${all ? "open" : `name="acct"${g === openGroup ? " open" : ""}`}>
        <summary class="item">${groupMark(g)}<span class="body"><span class="title">${esc(groupName(g))}</span>
          <span class="sub">${groupStamp(list) || `${list.length} account${list.length > 1 ? "s" : ""}`}</span></span>
          <span class="trail">${amt(total)}</span>${icon("chev", "chev")}</summary>
        ${g === "Credit cards" ? cardStack(list) : list.map(accountItem).join("")}</details>`;
    }).join("");
    const mism = filter === "due" ? mismatchItem() : "";
    $("#acctList").innerHTML = (mism ? `<section class="card flush">${mism}</section>` : "") + (sections || `<div class="card empty-state"><div class="ok">${icon("tick")}</div><p>${filter === "due" ? "Every account is up to date." : "No accounts match."}</p></div>`);
    // Cards can only be placed once their group is open and has a size.
    $$("details.group").forEach((d) => { d.ontoggle = () => {
      if (d.open) { openGroup = d.dataset.g; bindStacks(d); } else if (openGroup === d.dataset.g) openGroup = null;
    }; });
  };

  view.innerHTML = `${banners()}
    <div class="tabs keep" id="acctSeg">${[["all", "All"], ["due", "To update"]].map(([f, l]) => `<button data-f="${f}" aria-pressed="${f === filter}">${l}</button>`).join("")}</div>
    <div class="search">${icon("search")}<input id="acctQ" type="search" placeholder="Search accounts" aria-label="Search accounts"></div>
    <div id="acctList"></div>
    <label class="row small muted" style="margin:16px 4px;cursor:pointer"><input type="checkbox" id="showOff" ${showOff ? "checked" : ""}> Show mirrored accounts that are not counted</label>`;
  $("#acctQ").oninput = (e) => { q = e.target.value.toLowerCase(); draw(); };
  $$("#acctSeg button").forEach((b) => b.onclick = () => {
    filter = b.dataset.f; $$("#acctSeg button").forEach((x) => x.setAttribute("aria-pressed", x === b)); draw();
  });
  $("#showOff").onchange = (e) => { showOff = e.target.checked; pref.set("showOff", showOff ? "1" : "0"); draw(); };
  draw();
}

function acctLabel(k) {
  const m = store.networth.rows.find((x) => x.key === k);
  if (!m) return k.replace(/^[^:]+:(?:[^:]+:)?/, "");
  return m.name + " (" + (m.source === "Actual" ? m.currency + " budget" : "PP") + ")";
}
function mirrorText(r) {
  const m = r.mirror;
  if (!m) return "";
  const what = m.of.length ? m.of.map(acctLabel).join(", ") : m.note;
  return what ? "Mirror of " + what : "";
}
function mirrorDiffText(m) {
  if (!m || m.ok !== false) return "";
  if (m.missing && m.missing.length) return "an account it copies is missing";
  return "differs by " + money(Math.abs(m.diff), {cur: m.currency});
}
function mirrorNotice(r) {
  const m = r.mirror;
  if (!r.counted) {
    const names = m && m.of.length ? m.of.map(acctLabel).join(" + ") : "";
    const why = m && m.why ? m.why
      : names ? `It is the same money as ${names}, which is counted instead. Counting both would count it twice.`
      : m && m.note ? `It copies ${m.note}, which is already counted.` : "It copies money that is counted in another account.";
    const exp = expectedOf(m);
    const cmp = m && m.value !== null && m.value !== undefined
      ? `<div class="small" style="margin-top:6px">This account ${money(m.value, {cur: m.currency, dp: 2})} · ${esc(names)} ${money(m.target, {cur: m.currency, dp: 2})} · ${m.ok ? (m.fx && Math.abs(m.diff) >= 0.005 ? `<b>matches</b>, apart from ${esc(money(Math.abs(m.diff), {cur: m.currency}))} of exchange-rate drift (copies in another currency may drift up to 3% until revalued)` : "<b>matches</b>") : exp === "fx" ? `<span class="muted">exchange-rate drift since the last revaluation; this copy is revalued at the monthly review.</span>` : exp ? `<span class="muted">price drift since the last monthly sync — PP is the source of truth; this copy is re-synced at the monthly mirror review.</span>` : `<b class="crit-text">${esc(mirrorDiffText(m))}</b>. Update whichever is out of date (this one was last updated ${esc(r.fresh?.date || "never")}).`}</div>` : "";
    return `<div class="notice ${m && m.ok === false && !expectedOf(m) ? "warn" : "info"}">${icon(m && m.ok === false && !expectedOf(m) ? "alert" : "info")}<div><b>Not counted.</b> ${esc(why)}${cmp}${m && m.ok === false && !expectedOf(m) ? `<div style="margin-top:8px"><button class="btn" data-fixmirror="${esc(r.key)}">${icon("send")}Ask Friday to fix this</button></div>` : ""}</div></div>`;
  }
  const by = r.mirrored_by || [];
  if (!by.length) return "";
  const rows = store.networth.rows;
  const items = by.map((k) => {
    const x = rows.find((y) => y.key === k);
    const d = x && mirrorDiffText(x.mirror);
    const exp = x && expectedOf(x.mirror);
    return `<li><a class="link" href="${MOUNT}/accounts/${enc(k)}" data-link>${esc(acctLabel(k))}</a>${exp ? ` · <span class="muted">${expectedLabel(exp)}</span>` : d ? ` · <span class="crit-text">${esc(d)}</span>` : " · matches"}</li>`;
  }).join("");
  const bad = by.some((k) => { const x = rows.find((y) => y.key === k); return x && x.mirror && x.mirror.ok === false && !expectedOf(x.mirror); });
  return `<div class="notice ${bad ? "warn" : "info"}">${icon(bad ? "alert" : "link")}<div>This is the counted copy. The same money is also recorded in:<ul style="margin:4px 0 0;padding-left:18px">${items}</ul></div></div>`;
}
function accountItem(r) {
  const native = r.source === "Actual" && r.currency !== "SGD" ? `<span class="sub">${money(r.balance, {cur: r.currency})}</span>` : "";
  return `<a class="item" href="${MOUNT}/accounts/${enc(r.key)}" data-link>
    ${mark(r)}
    <span class="body"><span class="title">${esc(acctName(r))}${r.counted ? "" : ' <span class="pill" style="padding:0 6px">not counted</span>'}</span>
    <span class="sub${!r.counted && r.mirror && r.mirror.ok === false && !expectedOf(r.mirror) ? " crit-text" : ""}">${!r.counted && mirrorText(r) ? `${icon(r.mirror.ok === false && !expectedOf(r.mirror) ? "alert" : "link")}<span class="ell">${esc(mirrorText(r))}${expectedOf(r.mirror) ? ` · <span class="muted">${expectedLabel(expectedOf(r.mirror))}</span>` : r.mirror.ok === false ? " · " + esc(mirrorDiffText(r.mirror)) : ""}</span>` : isStale(r) || isOld(r) ? stamp(r) : ""}</span></span>
    <span class="trail">${amt(r.sgd)}${native}</span></a>`;
}

async function viewAccount(view, key) {
  const n = store.networth;
  const r = n.rows.find((x) => x.key === key);
  if (!r) { setTitle("Account", "/accounts"); view.innerHTML = `<div class="card empty-state">This account is not in the latest data.</div>`; return; }
  setTitle(acctName(r), "/accounts");
  const src = r.source === "Actual" ? `Actual · ${r.currency} budget` : "Portfolio Performance";
  view.innerHTML = `
    <section class="card${r.group === "Credit cards" ? " with-face" : ""}">${r.group === "Credit cards" ? face(r) : ""}<div>
      <div class="row between"><div class="hero-label">${esc(groupName(r.group))} · ${esc(src)}</div>${stamp(r)}</div>
      <div class="hero-value">${mhtml(r.sgd, {dp: 2})}</div>
      ${r.source === "Actual" && r.currency !== "SGD" ? `<div class="small muted">${money(r.balance, {cur: r.currency, dp: 2})}</div>` : ""}
      ${mirrorNotice(r)}</div>
    </section>
    ${refreshCard(r)}
    <div id="acctDetail"><section class="card"><div class="skeleton"></div><div class="skeleton"></div></section></div>`;
  bindRefreshButtons(view);
  let d;
  try { d = await getJSON("/account?key=" + enc(key)); } catch (e) {
    $("#acctDetail").innerHTML = `<p class="small muted" style="margin:16px 4px">Could not load the history and transactions: ${esc(e.message)}.</p>` + settingsCard(r);
    bindSettings(r);
    return;
  }
  if (currentPath() !== "/accounts/" + key && decodeURIComponent(currentPath()) !== "/accounts/" + key) return;
  let html = "";
  if (d.history) {
    html += `<section class="card"><div class="card-head"><h2>Balance by month</h2></div><div class="chart" id="acctChart"></div></section>`;
  }
  if (d.transactions) {
    const byDate = {};
    d.transactions.forEach((t) => (byDate[t.date] = byDate[t.date] || []).push(t));
    let shown = 0;
    html += `<section class="card flush" id="acctTx"><div class="card-head"><h2>Recent transactions</h2><span class="small muted">${d.transactions.length} of ${d.transaction_count}</span></div>
      ${Object.entries(byDate).map(([date, ts]) => `<div class="day"${(shown += ts.length) > ts.length + 7 ? " hidden" : ""}><div class="date-head">${esc(fmtDate(date, true))}</div>` + ts.map((t) => `<div class="item plain">
        <span class="body"><span class="title">${esc(t.payee || t.notes || "Transaction")}</span>
        <span class="sub">${t.reconciled ? `<span class="pos" title="Reconciled">${icon("tick")}</span> Reconciled` : t.cleared ? "Cleared" : "Pending"}${t.category ? " · " + esc(t.category) : ""}</span></span>
        <span class="trail"><span class="amount ${t.amount > 0 ? "pos" : ""}">${money(t.amount, {dp: 2, sign: true, cur: r.currency})}</span>
        <span class="sub">${money(t.balance, {dp: 2, cur: r.currency})}</span></span></div>`).join("") + "</div>").join("")}
      ${shown > 8 ? `<button class="cat-more" id="acctTxAll">Show all ${shown}</button>` : ""}</section>`;
  }
  if (d.holdings) {
    const total = d.holdings.reduce((a, h) => a + (h.value_sgd || 0), 0);
    html += `<section class="card flush"><div class="card-head"><h2>Holdings</h2><span class="small muted">${d.holdings.length}</span></div>
      ${[...d.holdings].sort((a, b) => (b.value_sgd || 0) - (a.value_sgd || 0)).map((h) => {
        const days = h.price_date ? Math.round((parseDate(n.as_of) - parseDate(h.price_date)) / 864e5) : null;
        return `<div class="item"><span class="tile">${esc((h.ticker || h.name || "?").replace(/\..*$/, "").slice(0, 4))}</span>
        <span class="body"><span class="title">${esc(h.name)}</span>
        <span class="sub">${h.shares != null ? esc((+h.shares).toLocaleString("en-SG", {maximumFractionDigits: 4})) + " × " + esc((+h.price).toLocaleString("en-SG", {maximumFractionDigits: 2})) + " " + esc(h.currency) : esc(h.currency)}</span></span>
        <span class="trail">${amt(h.value_sgd)}<span class="sub"><span class="dot ${days == null ? "never" : days < n.fresh_days ? "fresh" : days < n.stale_days ? "aging" : "stale"}"></span>${total ? Math.round(100 * (h.value_sgd || 0) / total) + "% · " : ""}${h.price_date ? esc(fmtDate(h.price_date)) : "no price"}</span></span></div>`;
      }).join("")}</section>`;
  }
  $("#acctDetail").innerHTML = html + settingsCard(r);
  if ($("#acctTxAll")) $("#acctTxAll").onclick = (e) => { $$("#acctTx .day").forEach((x) => { x.hidden = false; }); e.target.remove(); };
  bindSettings(r);
  if (d.history) {
    const vals = d.history.values_sgd || d.history.values;
    lineChart($("#acctChart"), d.history.labels.map((l, i) => ({xLabel: fmtMonth(l.slice(0, 7)).replace(" 20", " '"), tipLabel: "End of " + fmtMonth(l.slice(0, 7), true), y: vals[i]})), {label: "Balance by month"});
  }
}

function refreshCard(r) {
  const n = store.networth;
  const a = r.action || {};
  const friday = n.friday_app_url ? n.friday_app_url.replace("{key}", enc(r.key)).replace("{reason}", enc(a.reason || "")) : n.friday_web_url || "";
  const appLink = (n.app_links || {})[r.key];
  const settled = r.refresh_mode !== "manual" && r.statement_end > (r.reconciled || "") ? r.statement_end : r.reconciled;
  const last = r.source === "Actual" ? (settled ? `Reconciled up to ${fmtDate(settled, true)}` : "Not reconciled yet")
    : r.price_date ? `Oldest price ${fmtDate(r.price_date, true)}` : r.last_activity ? `Last transaction ${fmtDate(r.last_activity, true)}` : "No updates recorded";
  const fresh = !a.due && (r.fresh || {}).level === "fresh";
  const viaFriday = "Update with Friday";
  // A row says what will happen; `to` is a link's address, else a button's data attribute.
  const act = (ic, title, sub, attr, to) => {
    const inner = `<span class="tile">${icon(ic)}</span><span class="body"><span class="title">${title}</span><span class="sub wrapok">${sub}</span></span>${icon("chev", "chev")}`;
    return to ? `<a class="item" href="${esc(to)}">${inner}</a>` : `<button class="item" ${attr}="${esc(r.key)}">${inner}</button>`;
  };
  return `<section class="card flush upkeep">
    <div class="upkeep-head"><h2>${a.due ? `<i class="dot aging"></i>Needs an update` : fresh ? `${icon("tick")}Up to date` : "Last update"}</h2>
      <p class="small muted">${esc(last)}${a.due && a.reason ? ". " + esc(a.reason) : ""}</p>
      ${fresh ? "" : (a.steps || []).map((s) => `<p>${esc(s)}</p>`).join("")}
      ${r.source === "Actual" && r.unreconciled ? `<p class="small muted">${r.unreconciled} transaction${r.unreconciled > 1 ? "s" : ""} not reconciled yet${r.oldest_unreconciled ? ", oldest " + esc(fmtDate(r.oldest_unreconciled, true)) : ""}.</p>` : ""}</div>
    ${friday ? act("send", viaFriday, n.friday_app_url ? "Opens the Friday app with this account filled in" : "Opens the Friday app, where you can send the statement", "", friday)
      : act("send", viaFriday, "Writes the message for you. Add the statement and send", "data-ask")}
    ${r.kind !== "portfolio" ? act("tick", "The balance is correct", "Marks the account as checked today", "data-checked") : ""}
    ${appLink ? act("link", "Open the bank app", "To check the balance or get a statement", "", appLink) : ""}
    ${a.due ? act("clock", "Remind me in a week", "Hides it from To update until then", "data-snooze") : ""}
  </section>`;
}
function bindRefreshButtons(root) {
  $$("[data-snooze]", root).forEach((b) => b.onclick = () => {
    snooze(b.dataset.snooze, 7); toast("Hidden for 7 days"); route();
  });
  $$("[data-checked]", root).forEach((b) => b.onclick = () => {
    const d = new Date(), today = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    saveSetting({action: "account", key: b.dataset.checked, checked: today}, "Marked as checked today");
  });
  $$("[data-fixmirror]", root).forEach((b) => b.onclick = () => shareToFriday(mismatchPrompt(b.dataset.fixmirror)));
  $$("[data-ask]", root).forEach((b) => b.onclick = () => {
    const r = store.networth.rows.find((x) => x.key === b.dataset.ask);
    if (r) askFriday(r);
  });
}
function settingsCard(r) {
  const groups = store.networth.groups_all || groupOrder();
  const modes = r.source === "Actual"
    ? [["statement", "Statement to Friday"], ["manual", "I check the balance"]]
    : [["auto", "Updates itself"], ["manual", "I check the balance"]];
  return `<section class="card">
    <div class="card-head"><h2>Account settings</h2><span class="small muted">${icon("key")} saved for everyone</span></div>
    <div class="row between wrap" style="gap:12px"><div><b>Group</b><div class="small muted">Where it counts on Home and Accounts</div></div>
      <select class="search" style="height:40px;width:auto;padding:0 10px" id="setGroup">${groups.map((g) => `<option value="${esc(g)}" ${g === r.group ? "selected" : ""}>${esc(groupName(g))}</option>`).join("")}</select></div>
    <div class="divider"></div>
    <div class="row between wrap" style="gap:12px"><div><b>Count in net worth</b><div class="small muted">Turn off for accounts that mirror another</div></div>
      <div class="segmented" id="setCounted"><button data-v="1" class="${r.counted ? "on" : ""}">Yes</button><button data-v="0" class="${r.counted ? "" : "on"}">No</button></div></div>
    ${!r.counted ? (() => {
      const mm = r.mirror || {of: [], note: "", why: ""};
      const keys = mm.of;
      const choices = store.networth.rows.filter((x) => x.counted && x.key !== r.key && !keys.includes(x.key))
        .sort((a, b) => a.name.localeCompare(b.name));
      return `<div class="divider"></div>
    <div><b>Mirror of</b><div class="small muted">Which counted account${keys.length > 1 ? "s" : ""} it copies, shown in Accounts</div></div>
    <div class="chips" style="flex-wrap:wrap;margin-top:8px">${keys.map((k) => {
      const m = store.networth.rows.find((x) => x.key === k);
      return `<button class="chip-btn on" data-unmirror="${esc(k)}">${esc(m ? m.name : k)} ${icon("x")}</button>`;
    }).join("")}</div>
    <div class="row wrap" style="gap:8px;margin-top:8px">
      <select class="search" id="setMirror" style="height:40px;flex:1;min-width:180px"><option value="">Add an account…</option>${choices.map((x) => `<option value="${esc(x.key)}">${esc(acctLabel(x.key))}</option>`).join("")}</select></div>
    <input class="search" id="setMirrorNote" style="height:40px;width:100%;margin-top:8px" placeholder="…or describe what it copies" value="${esc(mm.note || "")}" maxlength="300">
    <textarea class="search" id="setMirrorWhy" style="width:100%;margin-top:8px;min-height:60px;padding:8px 10px" placeholder="Why it is not counted (optional)" maxlength="300">${esc(mm.why || "")}</textarea>
    <div style="margin-top:8px;text-align:right"><button class="btn" id="setMirrorNoteSave">Save</button></div>`;
    })() : ""}
    ${r.group === "Retirement" ? `<div class="divider"></div>
    <div class="row between wrap" style="gap:12px"><div><b>Retirement scheme</b><div class="small muted">Used by the retirement plan</div></div>
      <div class="segmented" id="setScheme">${[["cpf", "CPF"], ["epf", "EPF"], ["srs", "SRS"], ["", "None"]].map(([v, l]) => `<button data-v="${v}" class="${(r.scheme || "") === v ? "on" : ""}">${l}</button>`).join("")}</div></div>` : ""}
    ${r.source === "Actual" ? (() => {
      const on = (store.networth.funding_accounts || []).includes(r.key);
      return `<div class="divider"></div>
    <div class="row between wrap" style="gap:12px"><div><b>Spending booked in your other budget</b><div class="small muted">For an account that stands for money spent from the other budget: its spending is not counted again here</div></div>
      <div class="segmented" id="setFunding"><button data-v="1" class="${on ? "on" : ""}">Yes</button><button data-v="0" class="${on ? "" : "on"}">No</button></div></div>`;
    })() : ""}
    ${r.group === "Loans" ? `<div class="divider"></div>
    <div class="row between wrap" style="gap:12px"><div><b>Monthly instalment</b><div class="small muted">What you must pay each month; used for the emergency fund</div></div>
      <input class="search" style="height:40px;width:130px" id="setInst" type="number" min="0" step="10" placeholder="S$ a month" value="${esc((store.networth.loan_instalments || {})[r.key] ?? "")}"></div>
    <div class="row between wrap" style="gap:12px;margin-top:10px"><div><b>Ends on</b><div class="small muted">Last payment date. With no instalment, the whole balance is due then</div></div>
      <input class="search" style="height:40px;width:160px" id="setEnds" type="date" value="${esc((store.networth.loan_ends || {})[r.key] ?? "")}"></div>
    <div style="margin-top:10px;text-align:right"><button class="btn" id="setInstSave">Save loan terms</button></div>` : ""}
    <div class="divider"></div>
    <div class="row between wrap" style="gap:12px"><div><b>How it is updated</b><div class="small muted">Decides when it shows as out of date</div></div>
      <div class="segmented" id="setMode">${modes.map(([v, l]) => `<button data-v="${v}" class="${r.refresh_mode === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
  </section>`;
}
function bindSettings(r) {
  const g = $("#setGroup");
  if (!g) return;
  g.onchange = () => saveSetting({action: "account", key: r.key, group: g.value}, "Moved to " + groupName(g.value));
  $$("#setCounted button").forEach((b) => b.onclick = () => saveSetting({action: "account", key: r.key, counted: b.dataset.v === "1"}, b.dataset.v === "1" ? "Counted in net worth" : "No longer counted"));
  $$("#setMode button").forEach((b) => b.onclick = () => saveSetting({action: "account", key: r.key, refresh_mode: b.dataset.v}, "Update method saved"));
  const mirrorKeys = () => (r.mirror ? r.mirror.of : []);
  $$("#setScheme button").forEach((b) => b.onclick = () => saveSetting({action: "account", key: r.key, scheme: b.dataset.v || null}, b.dataset.v ? "Counted as " + b.dataset.v.toUpperCase() : "Not a retirement scheme"));
  if ($("#setMirror")) $("#setMirror").onchange = (e) => {
    if (e.target.value) saveSetting({action: "mirror", key: r.key, of: [...mirrorKeys(), e.target.value]}, "Mirror saved");
  };
  $$("[data-unmirror]").forEach((b) => b.onclick = () => {
    const rest = mirrorKeys().filter((k) => k !== b.dataset.unmirror);
    saveSetting({action: "mirror", key: r.key, of: rest.length ? rest : null}, "Mirror removed");
  });
  if ($("#setMirrorNoteSave")) $("#setMirrorNoteSave").onclick = () => {
    saveSetting({action: "mirror", key: r.key, note: $("#setMirrorNote").value.trim(), why: $("#setMirrorWhy").value.trim()}, "Saved");
  };
  $$("#setFunding button").forEach((b) => b.onclick = () => saveSetting({action: "funding_account", key: r.key, funding: b.dataset.v === "1"}, b.dataset.v === "1" ? "Its spending is counted in the other budget" : "Its spending counts here"));
  if ($("#setInstSave")) $("#setInstSave").onclick = () => {
    const v = $("#setInst").value.trim(), e = $("#setEnds").value;
    saveSetting({action: "account", key: r.key, instalment: v === "" ? null : +v, ends_on: e || null}, "Loan terms saved");
  };
}

/* ---------- Spending ---------- */

/** One period's spending. A search or a chosen category looks through every
    kind of payment; otherwise the list keeps to one kind, so it adds up to
    that kind's total. */
const spendQuery = ({month = "", category = "", q = "", page = 1, show = "variable"} = {}) =>
  "/spending?" + new URLSearchParams({month, category, q, page, show: category || q ? "" : show});

async function viewSpending(view) {
  setTitle("Spending");
  const params = new URLSearchParams(location.search);
  // month: "2026-12" for a month, "2026" for a year, "" for this month.
  const state = {month: params.get("month") || "", category: params.get("category") || "", q: "", page: 1, show: "variable"};
  let lastMonth = "", shown = null;
  if (state.category) openTab.spend = "tx";
  view.innerHTML = `<div id="spendBody"><section class="card"><div class="skeleton"></div><div class="skeleton" style="height:38px"></div></section></div>`;
  let searchTimer = null;

  const load = async () => {
    let sp;
    try { sp = await getJSON(spendQuery(state)); } catch (e) {
      if (shown) { Object.assign(state, shown); toast(e.message); return; }
      $("#spendBody").innerHTML = `<div class="notice crit">${icon("alert")}<div>Could not load spending: ${esc(e.message)}</div></div>`;
      return;
    }
    state.month = sp.month;
    shown = {...state};
    if (sp.month.length > 4) lastMonth = sp.month;
    const url = MOUNT + "/spending?month=" + sp.month + (state.category ? "&category=" + enc(state.category) : "");
    history.replaceState(null, "", url);
    render(sp);
  };

  const render = (sp) => {
    const year = sp.month.length === 4, per = year ? "year" : "month";
    const label = year ? sp.month : fmtMonth(sp.month);
    const thisPer = sp.month_running ? "this " + per : "in " + (year ? sp.month : fmtMonth(sp.month, true));
    const short = (m) => fmtMonth(m).split(" ")[0];
    const idx = sp.months.indexOf(sp.month);
    const older = sp.months[idx + 1], newer = sp.months[idx - 1];
    const pct = sp.budgeted ? 100 * sp.spent / sp.budgeted : 0;
    const gaps = year && sp.budget_months < sp.trend.length;  // a budget for some months only
    const base = sp.month_running ? sp.prev_spent_to_date : sp.prev_spent;
    const diff = sp.spent - base;
    const variable = sp.categories.filter((c) => (c.kind || "variable") === "variable");
    const commitments = sp.categories.filter((c) => c.kind === "commitment");
    const cats = variable.filter((c) => c.spent > 0 || c.count);
    const idle = variable.filter((c) => !(c.spent > 0 || c.count));
    const catRow = (c) => {
      const p = c.budgeted ? 100 * c.spent / c.budgeted : (c.spent > 0 ? 100 : 0);
      const over = c.budgeted && c.spent > c.budgeted;
      return `<button class="item plain" data-cat="${esc(c.name)}" style="display:block;${state.category === c.name ? "background:var(--accent-soft)" : ""}">
        <div class="row between"><span class="title">${esc(c.name)}${(sp.shared || []).includes(c.name) ? ' <span class="pill accent" style="padding:1px 7px">shared</span>' : ""}</span>
        <span class="amount strong">${money(c.spent)}<span class="muted" style="font-weight:500">${c.budgeted ? " / " + money(c.budgeted) : ""}</span></span></div>
        <div class="progress ${over ? "over" : ""}"><span style="width:${Math.min(100, p)}%;${c.budgeted ? "" : "background:var(--ink-3)"}"></span></div>
        <div class="sub" style="margin-top:4px">${year ? `${amt(c.avg)} a month` : `${c.count} transaction${c.count === 1 ? "" : "s"}`}${over ? ` · <span class="neg">${money(c.spent - c.budgeted)} over</span>` : c.budgeted ? ` · ${money(c.budgeted - c.spent)} left` : " · no budget"}</div></button>`;
    };
    const left = sp.budgeted && !gaps ? [[sp.spent <= sp.budgeted ? "Left to spend" : "Over budget", mhtml(Math.abs(sp.budgeted - sp.spent))]] : [];
    const stats = year ? [...left,
      ["Per month", mhtml(sp.avg_month)],
      ["Income", mhtml(sp.income)],
    ] : [...left,
      ...(older ? [["vs " + short(older), money(diff, {sign: true}), diff > 0 ? "neg" : "pos"]] : []),
      ["Income", mhtml(sp.income)]];
    const avgNote = !year ? "" : (sp.avg_basis === "completed"
      ? `Average of ${short(sp.avg_from)}${sp.avg_months > 1 ? "–" + short(sp.avg_to) : ""}` : "Average uses the month so far")
      + (sp.avg_budget_month ? `, against a budget of ${amt(sp.avg_budget_month)} a month` : "")
      + (sp.month_running ? `. At this pace the year comes to ${amt(sp.avg_month * 12)}` : "") + ". Tap a month to open it.";
    const notCounted = (sp.excluded_categories || []).reduce((a, c) => a + c.amount, 0);
    const kinds = [["variable", "Day-to-day", 1], ["commitment", "Commitments", sp.commitments], ["investment", "Investments", sp.invested],
      ["excluded", "Not counted", notCounted], ["income", "Income", sp.income], ["", "Everything", 1]].filter((k) => k[2] || k[0] === state.show);
    const cPct = sp.budgeted_commitments ? 100 * sp.commitments / sp.budgeted_commitments : 0;
    const byDate = {};
    sp.transactions.forEach((t) => (byDate[t.date] = byDate[t.date] || []).push(t));
    const listName = state.category || state.q ? "Transactions" : (kinds.find((k) => k[0] === state.show) || ["", "Transactions"])[1];
    const catLabel = state.category === "__uncategorised__" ? "Not categorised" : state.category;
    const month = `<section class="card">
        <div class="period">
          <div class="month-switch">
            <button class="icon-btn" id="mPrev" ${older ? "" : "disabled"} aria-label="Previous ${per}">${icon("left")}</button>
            <div class="label" aria-live="polite">${esc(label)}</div>
            <button class="icon-btn" id="mNext" ${newer ? "" : "disabled"} aria-label="Next ${per}">${icon("right")}</button>
          </div>
          <div class="segmented" id="perSeg" role="group" aria-label="Period">${["month", "year"].map((p) =>
            `<button data-per="${p}" class="${p === per ? "on" : ""}" aria-pressed="${p === per}">${p === "month" ? "Month" : "Year"}</button>`).join("")}</div>
        </div>
        <div class="hero-label">Day-to-day spending</div>
        <div class="row between" style="align-items:flex-end">
          <div class="hero-value" style="margin-bottom:0">${mhtml(sp.spent)}</div>
          ${sp.budgeted ? `<div class="small muted" style="text-align:right;padding-bottom:6px">of ${amt(sp.budgeted)} budgeted${gaps ? `<br>(${sp.budget_months} of ${sp.trend.length} months)` : ""}</div>` : ""}
        </div>
        ${sp.budgeted && !gaps ? `<div class="progress ${pct > 100 ? "over" : ""}"><span style="width:${Math.min(100, pct)}%"></span></div>` : ""}
      </section>
      ${sp.uncategorised.count ? `<button class="notice warn" id="uncat">${icon("alert")}<div><b>${sp.uncategorised.count} transaction${sp.uncategorised.count > 1 ? "s" : ""} not categorised</b> (${amt(sp.uncategorised.total)}), so not in the totals</div></button>` : ""}`;
    $("#spendBody").innerHTML = `
      ${tabs("spend", [
        ["month", "Overview", `<section class="card">
        <div class="stats">${stats.map(([l, v, tone = ""]) => `<div class="stat"><div class="label">${esc(l)}</div><div class="value ${tone}">${v}</div></div>`).join("")}</div>
        <div class="chart" id="spendBars" style="margin-top:14px"></div>
        ${year ? `<p class="tiny muted" style="margin:8px 0 0">${avgNote}</p>` : ""}
        <details class="explain"><summary>About these totals</summary><p class="tiny muted">Day-to-day spending only. Commitments are counted separately below; money put into investments, categories marked "Not spending", transfers between your accounts and money sent to your other budget are left out. Ringgit amounts are converted to SGD.${sp.month_running && !year ? " The month so far is compared with the same days last month." : ""}</p></details>
      </section>`],
        ["cats", "Categories", `<section class="card flush"><div class="card-head"><h2>By category</h2><span class="small muted">spent / budget</span></div>
          ${cats.length ? cats.map(catRow).join("") : `<p class="muted small" style="padding:0 20px">No spending ${esc(thisPer)}.</p>`}
          ${idle.length ? `<div class="group-head"><span>Budgeted, nothing spent yet</span>${amt(idle.reduce((a, c) => a + c.budgeted, 0))}</div>
            <div class="chips" style="padding:0 20px 14px;flex-wrap:wrap">${idle.map((c) => `<span class="pill">${esc(c.name)} · ${amt(c.budgeted)}</span>`).join("")}</div>` : ""}
        </section>`],
        ["other", "Other", `<section class="card">
          <div class="card-head"><h2>Commitments</h2><span class="small muted">insurance, fixed costs, debt</span></div>
          <div class="row between" style="align-items:flex-end"><div class="hero-value md" style="margin:0">${mhtml(sp.commitments)}</div>
            ${sp.budgeted_commitments ? `<div class="small muted" style="text-align:right;padding-bottom:4px">of ${amt(sp.budgeted_commitments)} expected</div>` : ""}</div>
          ${sp.budgeted_commitments ? `<div class="progress"><span style="width:${Math.min(100, cPct)}%;background:var(--ink-3)"></span></div>` : ""}
          <div class="list" style="margin-top:10px">${commitments.filter((c) => c.spent || c.budgeted).map(catRow).join("") || `<p class="muted small" style="padding:0 20px">No commitments ${esc(thisPer)}.</p>`}</div>
        </section>
<section class="card">
          <div class="card-head"><h2>Put into investments</h2><span class="small muted">not spending</span></div>
          <div class="hero-value md" style="margin:0">${mhtml(sp.invested)}</div>
          <p class="small muted" style="margin:8px 0 0">Money moved into investment accounts, plus categories that count as investments. Total going out ${esc(thisPer)}: ${amt(sp.total_spent)} spent plus ${amt(sp.invested)} invested.</p>
          ${(sp.investment_categories || []).length ? `<div class="list" style="margin-top:8px">${sp.investment_categories.map((c) => `<button class="item plain" data-cat="${esc(c.name)}" style="min-height:44px;padding-top:8px;padding-bottom:8px">
            <span class="body"><span class="title">${esc(c.name)}</span></span><span class="trail">${amt(c.amount)}</span></button>`).join("")}</div>` : ""}
          ${(sp.excluded_categories || []).length ? `<div class="divider"></div>
          <div class="card-head" style="margin-bottom:4px"><h2>Not counted</h2><span class="small muted">money that funds spending booked elsewhere</span></div>
          <div class="list">${sp.excluded_categories.map((c) => `<button class="item plain" data-cat="${esc(c.name)}" style="min-height:44px;padding-top:8px;padding-bottom:8px">
            <span class="body"><span class="title">${esc(c.name)}</span></span><span class="trail">${amt(c.amount)}</span></button>`).join("")}</div>` : ""}
          ${Object.keys(sp.merged || {}).length ? `<div class="divider"></div>
          <div class="card-head" style="margin-bottom:4px"><h2>Merged categories</h2></div>
          ${Object.entries(sp.merged).map(([from, into]) => `<div class="row between wrap" style="padding:6px 0;gap:8px"><span class="small">${esc(from)} → <b>${esc(into)}</b></span>
            <button class="btn" data-unmerge="${esc(from)}" style="min-height:34px">Unmerge</button></div>`).join("")}` : ""}
          <div class="divider"></div>
          <div class="card-head" style="margin-bottom:6px"><h2>How groups count</h2><a class="link" href="${MOUNT}/categories" data-link>All categories${icon("chev")}</a></div>
          ${(sp.groups || []).map((g) => `<div class="row between wrap" style="padding:6px 0;gap:8px"><span class="small">${esc(g.name)}</span>
            <div class="segmented" data-group="${esc(g.name)}">${[["variable", "Variable"], ["commitment", "Commitment"], ["investment", "Investment"]].map(([v, l]) => `<button data-kind="${v}" class="${g.kind === v ? "on" : ""}">${l}</button>`).join("")}</div></div>`).join("")}
        </section>`],
        ["tx", "Payments", `<section class="card flush">
          <div class="card-head"><h2>${esc(listName)}</h2><span class="small muted">${sp.total_count} · ${money(sp.listed_total)}</span></div>
          <div style="padding:0 20px 8px">
            <div class="search">${icon("search")}<input id="spQ" type="search" placeholder="Search payee or note" value="${esc(state.q)}" aria-label="Search transactions"></div>
            ${!state.category && !state.q ? `<div class="chips wrap" role="group" aria-label="Kind of payment">${kinds.map(([k, l]) =>
              `<button class="chip-btn" data-show="${k}" aria-pressed="${k === state.show}">${l}</button>`).join("")}</div>` : ""}
            ${state.category ? `<div class="chips" style="margin-top:10px"><button class="chip-btn on" id="clearCat">${esc(catLabel)} ${icon("x").replace("<svg", '<svg width="12" height="12"')}</button></div>` : ""}
            ${state.category && state.category !== "__uncategorised__" ? (() => {
              const c = sp.categories.find((x) => x.name === state.category) ||
                (sp.investment_categories || []).find((x) => x.name === state.category) ||
                (sp.excluded_categories || []).find((x) => x.name === state.category);
              const others = [...new Set([...sp.categories, ...(sp.investment_categories || []), ...(sp.excluded_categories || [])]
                .map((x) => x.name))].filter((x) => x !== state.category && !(sp.merged || {})[x]).sort();
              const k = c ? c.kind : "variable";
              return `<div class="row between wrap" style="margin-top:12px;gap:8px"><span class="small"><b>Counts as</b>${c && c.kind_set ? "" : ` <span class="muted">(from its group ${esc(c ? c.group : "")})</span>`}</span>
                <div class="segmented" id="catKind">${[["variable", "Variable"], ["commitment", "Commitment"], ["investment", "Investment"], ["excluded", "Not spending"]].map(([v, l]) => `<button data-kind="${v}" class="${k === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
                ${c && c.kind_set ? `<button class="btn" id="catKindReset" style="margin-top:8px;min-height:34px">Use its group's setting</button>` : ""}
                ${c && !Object.values(sp.merged || {}).includes(state.category) ? `<div class="row between wrap" style="margin-top:12px;gap:8px"><span class="small"><b>Merge into</b> <span class="muted">(same bill under another name)</span></span>
                  <select class="search" id="catMerge" style="height:38px;max-width:220px"><option value="">Choose a category…</option>${others.map((o) => `<option>${esc(o)}</option>`).join("")}</select></div>` : ""}`;
            })() : ""}
            ${state.category && state.category !== "__uncategorised__" ? `<label class="row small" style="margin-top:10px;cursor:pointer"><input type="checkbox" id="sharedCat" ${(sp.shared || []).includes(state.category) ? "checked" : ""}> Shared with housemates: count their repayments in the month of the bill</label>` : ""}
          </div>
          ${Object.entries(byDate).map(([date, ts]) => `<div class="date-head">${esc(fmtDate(date, true))}</div>` + ts.map((t) => `<div class="item plain">
            <span class="body"><span class="title">${esc(t.payee || t.notes || "Transaction")}</span>
            <span class="sub">${t.kind === "uncategorised" ? '<span class="pill warn" style="padding:0 6px">No category</span>' : esc(t.category || "Investment")} · ${esc(t.account)}${t.month && t.month !== t.date.slice(0, 7) ? ` · counted in ${short(t.month)}` : ""}</span></span>
            <span class="trail"><span class="amount ${t.amount > 0 ? "pos" : ""}">${money(t.sgd, {dp: 2, sign: t.amount > 0})}</span>
            ${t.currency !== "SGD" ? `<span class="sub">${money(t.amount, {dp: 2, cur: t.currency})}</span>` : ""}</span></div>`).join("")).join("") || `<p class="muted small" style="padding:0 20px 12px">No transactions match.</p>`}
          ${sp.pages > 1 ? `<div class="pager"><button class="btn" id="pgPrev" ${sp.page <= 1 ? "disabled" : ""}>Newer</button><span class="small muted">Page ${sp.page} of ${sp.pages}</span><button class="btn" id="pgNext" ${sp.page >= sp.pages ? "disabled" : ""}>Older</button></div>` : ""}
        </section>`],
      ], {cls: "two", shared: month})}`;
    barChart($("#spendBars"), sp.trend.map((t) => ({label: MONTHS[+t.month.slice(5) - 1], value: t.spent, on: t.month === sp.month, month: t.month})),
      {label: "Day-to-day spending by month", onPick: (it) => { state.month = it.month; state.page = 1; load(); }});
    const setCatKind = async (kind) => {
      try {
        await postJSON("/settings", {action: "category_kind", name: state.category, kind});
        toast(kind ? state.category + " counts as " + kind : state.category + " follows its group");
        load();
      } catch (e) { toast(e.message); }
    };
    $$("#catKind button").forEach((b) => b.onclick = () => setCatKind(b.dataset.kind));
    const setMerge = async (name, into) => {
      try {
        await postJSON("/settings", {action: "category_merge", name, into});
        toast(into ? name + " now counts as " + into : name + " is its own category again");
        if (into && state.category === name) state.category = into;
        load();
      } catch (e) { toast(e.message); }
    };
    if ($("#catMerge")) $("#catMerge").onchange = (e) => { if (e.target.value) setMerge(state.category, e.target.value); };
    $$("[data-unmerge]").forEach((b) => b.onclick = () => setMerge(b.dataset.unmerge, null));
    if ($("#catKindReset")) $("#catKindReset").onclick = () => setCatKind(null);
    $$("[data-group] button").forEach((b) => b.onclick = async () => {
      const group = b.parentElement.dataset.group;
      try {
        await postJSON("/settings", {action: "group_kind", group, kind: b.dataset.kind});
        toast(group + " counts as " + b.textContent.toLowerCase());
        load();
      } catch (e) { toast(e.message); }
    });
    $$("#perSeg button").forEach((b) => b.onclick = () => {
      if (b.dataset.per === per) return;
      state.month = b.dataset.per === "year" ? sp.month.slice(0, 4) : lastMonth.startsWith(sp.month) || !lastMonth ? lastMonth : sp.trend[sp.trend.length - 1].month;
      state.page = 1; load();
    });
    $$("[data-show]").forEach((b) => b.onclick = () => { state.show = b.dataset.show; state.page = 1; load(); });
    $("#mPrev").onclick = () => { state.month = older; state.page = 1; load(); };
    $("#mNext").onclick = () => { state.month = newer; state.page = 1; load(); };
    $$("[data-cat]").forEach((b) => b.onclick = () => { state.category = state.category === b.dataset.cat ? "" : b.dataset.cat; if (state.category) openTab.spend = "tx"; state.page = 1; load(); });
    if ($("#uncat")) $("#uncat").onclick = () => { state.category = "__uncategorised__"; openTab.spend = "tx"; state.page = 1; load(); };
    if ($("#clearCat")) $("#clearCat").onclick = () => { state.category = ""; state.page = 1; load(); };
    if ($("#sharedCat")) $("#sharedCat").onchange = async (e) => {
      try {
        await postJSON("/settings", {action: "shared_category", name: state.category, shared: e.target.checked});
        toast(e.target.checked ? state.category + " is shared" : state.category + " is yours alone");
        load();
      } catch (err) { e.target.checked = !e.target.checked; toast(err.message); }
    };
    if ($("#pgPrev")) $("#pgPrev").onclick = () => { state.page--; load(); };
    if ($("#pgNext")) $("#pgNext").onclick = () => { state.page++; load(); };
    const qi = $("#spQ");
    qi.oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { state.q = qi.value; state.page = 1; load().then(() => { const el = $("#spQ"); el.focus(); el.setSelectionRange(el.value.length, el.value.length); }); }, 300); };
  };
  await load();
}

/* ---------- Plan ---------- */

async function viewPlan(view) {
  setTitle("Calendar");
  const n = store.networth, s = store.summary;
  const plan = s.plan || n.plan || {};
  view.innerHTML = `${banners()}
    ${tabs("plan", [
      ["dates", "Coming up", `<section class="card flush" id="combinedCal"><div class="skeleton" style="margin:20px"></div></section>`],
      ["cash", "Cash for bills", `<section class="card">
      <div class="hero-label">Due before ${esc(plan.horizon_label === "pay day" ? "pay day" : plan.horizon_label || "next pay day")} (${esc(fmtDate(plan.next_pay_day))})</div>
      <div class="hero-value md">${mhtml(plan.due_total)}</div>
      ${(plan.pots || []).map((p) => `<div class="pot"><div class="row between"><b>${esc(p.name)} in ${esc(curSymbol(p.currency).trim())}</b>
        <span class="pill ${!p.covered ? "crit" : p.unknown.length ? "" : "good"}">${!p.covered ? "Not enough" : p.unknown.length ? "Enough so far" : "Enough"}</span></div>
        <div class="small muted">${amt(p.due)} due, ${amt(p.have)} available</div>
        ${p.unknown.length ? `<div class="small muted">Amount not known yet: ${esc(p.unknown.join(", "))}</div>` : ""}</div>`).join("")}
      <p class="foot">Bills charged to a card are left out here. They are paid with that card's bill.</p>
    </section>
    ${(plan.duplicates || []).length ? `<section class="card"><div class="card-head"><h2>Possible duplicate bills</h2></div>
      <div class="small muted">These look like the same bill listed twice, so the totals above may count them twice. Ask Friday to check the wiki's recurring payments page.</div>
      <ul class="small" style="margin:10px 0 0;padding-left:18px">${plan.duplicates.map((d) => `<li>${esc(d.a)} and ${esc(d.b)} <span class="muted">(${esc(d.reasons.join(", "))})</span></li>`).join("")}</ul></section>` : ""}`],
    ], {cls: "side"})}`;
  fillCombinedCalendar();
}

/* ---------- Categories ---------- */

const KIND_LABELS = {variable: "Variable", commitment: "Commitment", investment: "Investment", excluded: "Not spending"};
async function viewCategories(view) {
  setTitle("Categories", "/more");
  view.innerHTML = SKELETON;
  let data;
  try { data = await getJSON("/categories"); } catch (e) {
    view.innerHTML = `<div class="notice crit">${icon("alert")}<div>Could not load categories (${esc(e.message)}).</div></div>`;
    return;
  }
  const cats = data.categories;
  const targets = cats.filter((c) => !c.merged_into).map((c) => c.name).sort((a, b) => a.localeCompare(b));
  const row = (c) => `<details class="catrow" data-name="${esc(c.name)}">
    <summary class="item plain"><span class="body"><span class="title">${esc(c.name)}${c.shared ? ' <span class="pill accent" style="padding:1px 7px">shared</span>' : ""}</span>
      <span class="sub">${c.merged_into ? `Counted as <b>${esc(c.merged_into)}</b>` : esc(KIND_LABELS[c.kind] || c.kind) + (c.kind_set ? "" : " (from group)")}${c.merged_from.length ? " · includes " + esc(c.merged_from.join(", ")) : ""} · ${esc(c.currencies.join(" + "))}</span></span>
      <span class="trail">${amt(c.spent_12m)}<span class="sub">12 months</span></span></summary>
    <div class="catctl">
      <label class="small"><b>Counts as</b>
        <select class="search" data-kind-of="${esc(c.name)}">
          <option value="" ${c.kind_set ? "" : "selected"}>Same as group (${esc(KIND_LABELS[c.group_kind])})</option>
          ${Object.entries(KIND_LABELS).map(([v, l]) => `<option value="${v}" ${c.kind_set && c.kind === v ? "selected" : ""}>${l}</option>`).join("")}
        </select></label>
      ${c.merged_from.length ? "" : `<label class="small"><b>Merge into</b>
        <select class="search" data-merge-of="${esc(c.name)}">
          <option value="">Not merged</option>
          ${targets.filter((t) => t !== c.name).map((t) => `<option ${c.merged_into === t ? "selected" : ""}>${esc(t)}</option>`).join("")}
        </select></label>`}
      <label class="row small" style="cursor:pointer;gap:8px"><input type="checkbox" data-shared-of="${esc(c.name)}" ${c.shared ? "checked" : ""}> Shared with housemates</label>
    </div></details>`;
  const groups = [...new Set(cats.map((c) => c.group))];
  view.innerHTML = `<section class="card">
      <p class="small muted" style="margin:0">How each category counts in Spending and Insights. Tap a category to change it. Changes are saved for everyone and need the editing key. To move an <b>account</b> to another group, open it in <a class="link" href="${MOUNT}/accounts" data-link>Accounts</a> and use its Account settings.</p>
    </section>
    ${groups.map((g) => {
      const gk = (data.groups.find((x) => x.name === g) || {}).kind;
      return `<section class="card flush"><div class="group-head"><span>${esc(g || "No group")}</span>
        ${g ? `<select class="search mini" data-group-kind="${esc(g)}" aria-label="How ${esc(g)} counts">${["variable", "commitment", "investment"].map((v) => `<option value="${v}" ${gk === v ? "selected" : ""}>${KIND_LABELS[v]}</option>`).join("")}</select>` : ""}</div>
        ${cats.filter((c) => c.group === g).map(row).join("")}</section>`;
    }).join("")}`;
  const done = async (body, msg) => {
    try {
      await postJSON("/settings", body);
      toast(msg);
      store.networth = null; store.summary = null;
      const open = [...$$("details.catrow[open]", view)].map((d) => d.dataset.name);
      await viewCategories(view);
      open.forEach((n) => { const d = $$("details.catrow", view).find((x) => x.dataset.name === n); if (d) d.open = true; });
    } catch (e) { toast(e.message); viewCategories(view); }
  };
  $$("[data-kind-of]", view).forEach((s) => s.onchange = () => done(
    {action: "category_kind", name: s.dataset.kindOf, kind: s.value || null},
    s.value ? s.dataset.kindOf + " counts as " + KIND_LABELS[s.value].toLowerCase() : s.dataset.kindOf + " follows its group"));
  $$("[data-merge-of]", view).forEach((s) => s.onchange = () => done(
    {action: "category_merge", name: s.dataset.mergeOf, into: s.value || null},
    s.value ? s.dataset.mergeOf + " is counted as " + s.value : s.dataset.mergeOf + " is its own category again"));
  $$("[data-shared-of]", view).forEach((b) => b.onchange = () => done(
    {action: "shared_category", name: b.dataset.sharedOf, shared: b.checked},
    b.checked ? b.dataset.sharedOf + " is shared" : b.dataset.sharedOf + " is yours alone"));
  $$("[data-group-kind]", view).forEach((s) => s.onchange = () => done(
    {action: "group_kind", group: s.dataset.groupKind, kind: s.value},
    s.dataset.groupKind + " counts as " + KIND_LABELS[s.value].toLowerCase()));
}

/* ---------- Insights ---------- */

async function viewInsights(view) {
  setTitle("Insights");
  const s = store.summary, n = store.networth;
  const ins = s.insights || {};
  const aff = s.affordability || {};
  const pct = (v) => v == null ? "–" : (v * 100).toFixed(1) + "%";
  const ratio = ins.debt_asset_ratio;
  const ratioPill = ratio == null ? "" : ratio < 0.3 ? '<span class="pill good">Low</span>' : ratio < 0.5 ? '<span class="pill warn">Moderate</span>' : '<span class="pill crit">High</span>';
  const runway = ins.runway_months;
  const emTarget = ins.emergency_target;
  const emPct = emTarget ? Math.min(100, 100 * ins.liquid_cash / emTarget) : 0;
  view.innerHTML = `${banners()}
  ${tabs("ins", [
    ["now", "Overview", `<section class="card">
    <div class="stats tiles">
      <div class="stat"><div class="label">Investable cash</div><div class="value big">${mhtml(ins.investable_cash)}</div><div class="tiny muted">after bills due</div></div>
      <div class="stat"><div class="label">Emergency fund</div><div class="value big">${runway == null ? "–" : runway + " mo"}</div><div class="tiny muted">spending covered</div></div>
      <div class="stat"><div class="label">Saving rate</div><div class="value big">${pct(ins.savings_rate)}</div><div class="tiny muted">of income kept</div></div>
      <div class="stat"><div class="label">Debt</div><div class="value big">${ratio == null ? "–" : pct(ratio)} ${ratioPill}</div><div class="tiny muted">of assets owed</div></div>
    </div>
  </section>
<details class="card">
    <summary class="card-head"><h2>How it adds up</h2></summary>
    <div class="small muted" style="margin-bottom:6px">Investable cash — cash after keeping ${ins.emergency_months ?? 6} months of costs aside, paying the bills due before pay day${ins.loan_payoffs_soon ? " and the loans due within 3 months" : ""}.</div>
    <dl class="kv">
      <dt>Cash</dt><dd>${mhtml(ins.liquid_cash)}</dd>
      <dt>Emergency fund (${ins.emergency_months ?? 6} months)</dt><dd>−${mhtml(emTarget)}</dd>
      <dt>Bills before pay day</dt><dd>−${mhtml(ins.due_before_pay_day)}</dd>
      ${ins.loan_payoffs_soon ? `<dt>Loans due later, within 3 months</dt><dd>−${mhtml(ins.loan_payoffs_soon)}</dd>` : ""}
      <dt><b>Investable cash</b></dt><dd>${mhtml(ins.investable_cash)}</dd>
    </dl>
    <p class="tiny muted" style="margin:12px 0 0">Liquid cash ${mhtml(ins.liquid_cash)} · Liquid assets ${mhtml(ins.liquid_assets)} (cash, investments and other assets; CPF, SRS and EPF left out because you cannot draw them now).</p>
    <div class="divider"></div>
    <div class="card-head"><h2>Emergency fund</h2><div class="segmented" id="emSeg">${[3, 6, 9, 12].map((m) => `<button data-m="${m}" class="${(ins.emergency_months ?? 6) == m ? "on" : ""}">${m}m</button>`).join("")}</div></div>
    <div class="row between"><div class="hero-value md" style="margin:0">${runway == null ? "–" : runway + " months"}</div><span class="small muted" style="text-align:right">of spending<br>covered by cash</span></div>
    <div class="progress ${emPct < 100 ? "over" : ""}" style="--c:var(--good)"><span style="width:${emPct}%;${emPct >= 100 ? "background:var(--good)" : ""}"></span></div>
    <p class="small muted" style="margin:10px 0 0">Target ${mhtml(emTarget)}: ${ins.emergency_months ?? 6} × (living costs ${mhtml(ins.avg_spend)}${ins.loan_instalments ? ` + loan instalments ${mhtml(ins.loan_instalments)}` : ""} a month). Extra loan paydowns are left out${ins.loan_instalments ? "" : "; add each loan's monthly instalment on its account page"}.</p>
    <div class="divider"></div>
    <div class="card-head"><h2>Saving</h2><span class="small muted">last 3 full months</span></div>
    <div class="hero-value md">${pct(ins.savings_rate)}</div>
    <div class="small muted">of income kept</div>
    <div class="stats"><div class="stat"><div class="label">Income a month</div><div class="value">${mhtml(ins.avg_income)}</div></div>
      <div class="stat"><div class="label">Living costs a month</div><div class="value">${mhtml(ins.avg_spend)}</div></div></div>
    ${ins.avg_loan_repayments ? `<p class="small muted" style="margin:10px 0 0">Loan repayments (${mhtml(ins.avg_loan_repayments)} a month) count as saving: they cut your debt by the same amount.</p>` : ""}
    <div class="divider"></div>
    <div class="card-head"><h2>Debt</h2>${ratioPill}</div>
    <div class="hero-value md">${ratio == null ? "–" : pct(ratio)}</div>
    <div class="small muted">of what you have is owed</div>
    <div class="stats"><div class="stat"><div class="label">You owe</div><div class="value">${mhtml(s.owe)}</div></div>
      <div class="stat"><div class="label">You have</div><div class="value">${mhtml(s.have)}</div></div></div>
    <div class="divider"></div>
    <div class="card-head"><h2>Growth</h2></div>
    <div class="hero-value md">${ins.growth_12m == null ? "–" : mhtml(ins.growth_12m, {sign: true})}</div>
    <div class="small muted">net worth change over 12 months</div>
    <div class="stats"><div class="stat"><div class="label">Retirement share</div><div class="value">${pct(ins.retirement_share)}</div></div>
      <div class="stat"><div class="label">vs S&amp;P 500</div><div class="value"><a class="link" href="${MOUNT}/investments" data-link>See chart</a></div></div></div>
  </details>`],
    ["plan", "Plans", `<section class="card" id="fcCard"><div class="skeleton"></div></section>
  <section class="card">
    <div class="card-head"><h2>Home affordability</h2></div>
    ${aff.max_price ? `<div class="grid-2" style="margin-top:0;gap:16px">
      <div><div class="hero-label">Highest price you could buy at</div><div class="hero-value md">${mhtml(aff.max_price)}</div>
        <details class="explain"><summary>How the housing budget is worked out</summary><p class="small muted" style="margin:0">Housing budget ${mhtml(s.housing_budget)}: CPF OA ${mhtml(s.housing_parts?.oa)} + CPF IA ${mhtml(s.housing_parts?.ia)} + cash ${mhtml(s.housing_parts?.liquid_cash)}. ${Math.round(aff.downpayment_pct * 100)}% down payment and ${Math.round(aff.costs_pct * 100)}% stamp duty and fees; the rest is a loan at 75% of the price.</p></details></div>
      <dl class="kv"><dt>Down payment</dt><dd>${mhtml(aff.downpayment)}</dd><dt>Stamp duty and fees</dt><dd>${mhtml(aff.costs)}</dd><dt>Loan</dt><dd>${mhtml(aff.loan)}</dd><dt>Debt to assets now</dt><dd>${pct(ratio)}</dd></dl>
    </div>` : `<p class="small muted">${esc(aff.reason || "Not available yet.")}</p>`}
  </section>`],
    ["div", "Dividends", `<section class="card" id="divVsBills"><div class="skeleton"></div></section>`],
    ["news", "Changes", (s.notes || []).length ? `<section class="card flush"><div class="card-head wide-only"><h2>What changed</h2></div>${noteItems(s.notes)}</section>` : ""],
  ], {cls: "two"})}
  <p class="tiny muted" style="margin:14px 6px">Facts from your own figures, not advice.</p>`;
  $$("#emSeg button").forEach((b) => b.onclick = () => saveSetting({action: "insights", emergency_months: +b.dataset.m}, "Emergency fund: " + b.dataset.m + " months"));
  const drawFc = async () => {
    let f;
    try { f = await getJSON("/forecast"); } catch (e) { $("#fcCard").innerHTML = `<p class="muted small">Forecast not available.</p>`; return; }
    const a = f.assumptions || {};
    $("#fcCard").innerHTML = `<div class="card-head"><h2>Forecast</h2><span class="small muted">a projection, not a promise</span></div>
      <div class="stats">${(f.horizons || []).map((h) => `<div class="stat"><div class="label">In ${h.years} years</div><div class="value">${mhtml(h.total, {compact: true})}</div></div>`).join("")}</div>
      <div class="row fc-form">
        <label class="small muted">S$ added a year<br><input class="search" id="fcContrib" type="number" min="0" step="1" value="${a.annual_contribution != null ? Math.round(a.annual_contribution) : ""}"></label>
        <label class="small muted">% growth a year<br><input class="search" id="fcReturn" type="number" step="0.5" value="${esc(a.expected_return != null ? (a.expected_return * 100).toFixed(1) : "")}"></label>
        <button class="btn" id="fcSave" style="align-self:flex-end">Save</button>
      </div>`;
    $("#fcSave").onclick = async () => {
      try {
        await postJSON("/forecast", {annual_contribution: +$("#fcContrib").value, expected_return: +$("#fcReturn").value / 100});
        toast("Forecast updated"); drawFc();
      } catch (e) { toast(e.message); }
    };
  };
  drawFc();
  fillCombinedCalendar();
}

/* ---------- More ---------- */

async function viewMore(view) {
  setTitle("More");
  const due = dueCount();
  const item = (p, ic, title, sub, badge) => `<a class="item" href="${MOUNT}${p}" data-link><span class="tile">${icon(ic)}</span>
    <span class="body"><span class="title">${title}</span><span class="sub wrapok">${sub}</span></span>${badge ? `<span class="badge">${badge}</span>` : ""}${icon("chev", "chev")}</a>`;
  view.innerHTML = `<section class="card flush">
    ${item("/refresh", "upload", "To update", due ? due + (due === 1 ? " account needs" : " accounts need") + " a fresh statement or price" : "Everything is up to date", due)}
    ${item("/investments", "trend", "Investments", "Portfolios, holdings and the S&amp;P 500")}
    ${item("/dividends", "bank", "Dividends", "Expected payouts, ex-dates and forecast")}
    ${item("/cost-basis", "trend", "Cost basis", "Effective cost and lifetime profit per holding")}
    ${item("/categories", "spending", "Categories", "How each category counts, merges, shared costs")}
    ${item("/checks", "shield", "Data &amp; checks", "Sources, exchange rates and cross-checks")}
    ${item("/settings", "sliders", "Settings", "Theme, hidden amounts, install")}
  </section>
  <p class="tiny muted" style="margin:14px 4px">Data read ${esc(fmtStamp(store.networth.generated_at))}. Read-only: this app never changes Actual or Portfolio Performance.</p>`;
}

/* ---------- To update ---------- */

async function viewRefresh(view) {
  setTitle("To update", "/more");
  const rows = store.networth.rows.filter((r) => r.action?.due);
  const active = rows.filter((r) => !snoozed(r.key));
  const later = rows.filter((r) => snoozed(r.key));
  const kinds = [
    ["Statements to send", (r) => r.source === "Actual" && (r.action.reason || "").includes("statement")],
    ["Accounts to reconcile", (r) => r.source === "Actual" && !(r.action.reason || "").includes("statement")],
    ["Investments to update", (r) => r.source !== "Actual"],
  ];
  const order = (a, b) => (b.fresh.days ?? 1e9) - (a.fresh.days ?? 1e9);
  const item = (r) => `<a class="item" href="${MOUNT}/accounts/${enc(r.key)}" data-link>
    ${mark(r)}
    <span class="body"><span class="title">${esc(r.name)}</span><span class="sub" style="white-space:normal">${esc(r.action.reason || freshText(r))}</span></span>
    <span class="trail">${amt(r.sgd)}</span>${icon("chev", "chev")}</a>`;
  const mism = mismatchItem();
  const mismCard = mism ? `<h3 class="section-title">Copies that don't match</h3><section class="card flush">${mism}</section>` : "";
  view.innerHTML = active.length ? `
    <section class="card"><div class="row">${icon("info")}<div class="small ink2">Most updates mean sending Friday the latest statement (or letting the eStatement email arrive). Friday then reconciles the account in Actual. Open an account for its exact steps.</div></div></section>
    ${kinds.map(([title, fn]) => {
      const list = active.filter(fn).sort(order);
      return list.length ? `<h3 class="section-title">${title} · ${list.length}</h3><section class="card flush">${list.map(item).join("")}</section>` : "";
    }).join("")}
    ${mismCard}
    ${later.length ? `<h3 class="section-title">Reminded later · ${later.length}</h3><section class="card flush">${later.map(item).join("")}</section>` : ""}`
    : `<section class="card empty-state"><div class="ok">${icon("tick")}</div><b>Everything is up to date</b><p class="small">Every account has a recent statement or price.</p>${later.length ? `<p class="small">${later.length} hidden for now.</p>` : ""}</section>${mismCard}`;
}

/* ---------- Investments ---------- */

/* ---------- Dividends ---------- */

let _dividends = null;
async function fetchDividends() {
  if (!_dividends) {
    try { _dividends = await getJSON("/dividends"); }
    catch (e) { _dividends = {available: false}; }
  }
  return _dividends;
}

async function fillDividendNotice() {
  const d = await fetchDividends();
  const el = document.getElementById("todoList");
  if (!el || !d || !d.available || !(d.holdings || []).length) return;
  const next = d.holdings[0];
  const days = daysUntil(next.next_date);
  if (!(days >= 0) || days > 14) return;
  const when = days === 0 ? "today" : days === 1 ? "tomorrow" : "in " + days + " days";
  if ($(".empty-state", el)) el.innerHTML = "";
  el.insertAdjacentHTML("beforeend", `<a class="item" href="${MOUNT}/dividends" data-link><span class="tile">${icon("trend")}</span>
    <span class="body"><span class="title">${esc(next.ticker)} goes ex-dividend ${when}</span>
    <span class="sub">Expected ${esc(money(next.next_amount_native, {cur: next.currency}))}${esc(dividendTaxNote(next.payments[0]))}</span></span>${icon("chev", "chev")}</a>`);
}

function dividendTaxNote(p) {
  return p && p.withholding_pct ? ` after ${p.withholding_pct}% US tax` : "";
}

async function fillDividendCard(expanded) {
  const d = await fetchDividends();
  const el = document.getElementById("divBody");
  if (!el) return;
  if (!d || !d.available) {
    el.innerHTML = `<p class="small muted" style="margin:0">${esc((d && d.reason) || "Dividend data is not available yet.")}</p>`;
    return;
  }
  const byMonth = Object.fromEntries((d.monthly || []).map((m) => [m.month, m.amount_sgd]));
  const partialMonths = new Set((d.monthly || []).filter((m) => m.partial).map((m) => m.month));
  const max = Math.max(0, ...Object.values(byMonth)) || 1;
  // Full 12-month axis from the data's as-of month; empty months are gaps.
  // A payment on day 365 can land in a 13th calendar month: extend to it.
  const lastM = (d.monthly || []).map((m) => m.month).sort().at(-1) || "";
  const axis = [];
  let y = +(d.as_of || "").slice(0, 4), mo = +(d.as_of || "").slice(5, 7) - 1;
  for (let i = 0; ; i++) {
    const key = y + "-" + String(mo + 1).padStart(2, "0");
    axis.push({month: key, amount_sgd: byMonth[key] || 0, partial: partialMonths.has(key)});
    if (i >= 11 && (!lastM || key >= lastM)) break;
    if (++mo > 11) { mo = 0; y++; }
  }
  const bars = axis.map((m, i) =>
    `<div class="div-bar${m.amount_sgd && i > 0 ? " dim" : ""}" title="${esc(m.month)} · ${esc(money(m.amount_sgd))}${m.partial ? " · incomplete (missing exchange rate)" : ""}"><span class="amt">${esc(money(m.amount_sgd))}</span><div class="col" style="height:${Math.max(3, Math.round(100 * m.amount_sgd / max))}%;${m.amount_sgd ? "" : "opacity:0"}"></div><span class="lbl">${MONTHS[+m.month.slice(5, 7) - 1]}</span></div>`).join("");
  const rows = d.holdings.map((h) => {
    const first = h.payments[0];
    const pays = expanded ? `<div class="div-pays">${h.payments.map((p) =>
      `<span class="pill" title="${esc(fmtDate(p.date, true))} · ${esc(money(p.gross_native, {cur: h.currency}))} gross${dividendTaxNote(p)}${p.announced ? " · announced" : " · expected"}">${esc(fmtDate(p.date))} · ${esc(money(p.amount_native, {cur: h.currency}))}${p.withholding_pct ? " net" : ""}</span>`).join("")}</div>` : "";
    const ports = expanded && h.portfolios && h.portfolios.length
      ? `<span class="sub wrapok">${esc(h.portfolios.join(", "))}</span>` : "";
    return `<div class="item">
    <span class="tile">${esc((h.ticker || "?").slice(0, 4))}</span>
    <span class="body"><span class="title">${esc(h.name || h.ticker)}</span>
    ${expanded ? "" : `<span class="sub wrapok">Next ex ${esc(fmtDate(h.next_date, true))} · ${esc(money(h.next_amount_native, {cur: h.currency}))}${first.withholding_pct ? " net" : ""}</span>`}${ports}${pays}</span>
    <span class="trail">${mhtml(h.expected_12m_sgd)}<span class="sub">${h.payments.length} payments · 12 mo</span></span></div>`;
  }).join("");
  el.innerHTML = `
    <div class="hero-label">Expected in the next 12 months</div>
    <div class="hero-value md">${mhtml(d.expected_12m_sgd)}</div>
    ${d.fx_incomplete ? `<p class="small muted" style="margin:-4px 0 8px">Total incomplete — some currencies have no exchange rate. Native amounts per holding still shown.</p>` : ""}
    ${d.monthly && d.monthly.length ? `<div class="div-bars">${bars}</div>` : ""}
    <div class="divider"></div>
    ${rows}
    <details class="explain"><summary>About these amounts</summary><p class="foot">The right-hand total is every expected payout from today through the next 12 months added up, in S$ after withholding tax (US listings: 30% taken at source). The amount on the left is the next single payout. Dates are ex-dates — announced where known, otherwise repeating last cycle. Foreign amounts at today's rates.</p></details>`;
  // Tapping a bar reveals its amount; the title attribute only helps on hover.
  $$(".div-bar", el).forEach((b) => b.addEventListener("click", () => {
    const was = b.classList.contains("on");
    $$(".div-bar.on", el).forEach((x) => x.classList.remove("on"));
    if (!was) b.classList.add("on");
  }));
}

/* A year's bills from the plan, known amounts only: monthly bills
   annualised plus annual/quarterly occurrences in the next 12 months.
   Rows sorted biggest first so the total's makeup is obvious. */
function annualBillsBreakdown(plan) {
  const rows = [];
  for (const b of (plan && plan.bills) || []) {
    if (b.amount == null || b.paid_by_cpf) continue;
    const base = {name: b.name || "Bill", group: b.group || "Other",
                  shared_repaid: !!b.shared_repaid, own_share: !!b.own_share};
    if (b.kind === "monthly") {
      rows.push({...base, detail: `${amt(b.amount, {dp: 2})} × 12`,
                 annual: b.amount * 12});
    } else if (b.kind === "annual") {
      const occ = (b.occurrences && b.occurrences.length ? b.occurrences : [b.due])
        .filter((dt) => daysUntil(dt) >= 0 && daysUntil(dt) <= 366);
      if (occ.length) rows.push({...base,
        detail: occ.length === 1 ? `${amt(b.amount, {dp: 2})} once` : `${amt(b.amount, {dp: 2})} × ${occ.length}`,
        annual: b.amount * occ.length});
    }
  }
  for (const r of rows) {
    if (r.shared_repaid) r.detail += " · net after repayment";
    else if (r.own_share) r.detail += " · own share";
  }
  return rows.sort((a, b) => b.annual - a.annual || a.name.localeCompare(b.name));
}

function annualBillsTotal(plan) {
  return annualBillsBreakdown(plan).reduce((a, b) => a + b.annual, 0);
}

/* Folded-by-default makeup of the bills-a-year total, one card per
   bill group (from the wiki `group` column); group totals sum to the
   headline total. Biggest group first, rows biggest first within it. */
function annualBillsDetails(plan) {
  const rows = annualBillsBreakdown(plan);
  if (!rows.length) return "";
  const groups = new Map();
  for (const r of rows) {
    const g = groups.get(r.group) || {name: r.group, total: 0, rows: []};
    g.total += r.annual;
    g.rows.push(r);
    groups.set(r.group, g);
  }
  const cards = [...groups.values()]
    .sort((a, b) => b.total - a.total || a.name.localeCompare(b.name))
    .map((g) => `<div class="bill-group"><div class="group-head" style="padding:12px 0 4px"><span>${esc(g.name)}</span><span class="money">${amt(g.total, {dp: 2})}</span></div><dl class="kv">${g.rows.map((r) => `<dt>${esc(r.name)}</dt><dd>${amt(r.annual, {dp: 2})}</dd><dt class="bd-detail">${r.detail}</dt><dd></dd>`).join("")}</dl></div>`)
    .join("");
  return `<details class="explain"><summary><span>What makes up ${mhtml(annualBillsTotal(plan))} a year?</span></summary>${cards}<p class="tiny muted">Known amounts only — bills paid from CPF and amounts that vary are left out.</p></details>`;
}

/* Fills whichever of the two dividend/bill blocks the current page has:
   the "Dividends vs bills" comparison on Insights, and Calendar's combined
   "Coming up" list — bills, dividend ex-dates and other dated events in one
   chronological run over the next 12 months (overdue loans first), each
   tagged by category colour: bill, dividend ex-date, or other. */
async function fillCombinedCalendar() {
  const d = await fetchDividends();
  const vsCard = document.getElementById("divVsBills");
  const calEl = document.getElementById("combinedCal");
  const plan = (store.summary && store.summary.plan) || {};
  const pays = [];
  if (d && d.available) (d.holdings || []).forEach((h) => (h.payments || []).forEach((p) => pays.push({date: p.date, h, p})));
  pays.sort((a, b) => a.date.localeCompare(b.date));
  if (vsCard && pays.length) {
    const dueBy = pays.filter((x) => plan.next_pay_day && x.date <= plan.next_pay_day);
    const dueKnown = dueBy.reduce((a, x) => a + (x.p.amount_sgd || 0), 0);
    const dueIncomplete = dueBy.some((x) => x.p.amount_sgd == null);
    const annualBills = annualBillsTotal(plan);
    const coverage = (!d.fx_incomplete && d.expected_12m_sgd != null && annualBills > 0)
      ? Math.round(100 * d.expected_12m_sgd / annualBills) : null;
    vsCard.innerHTML = `<div class="card-head"><h2>Dividends vs bills</h2></div>
    <div class="stats tiles">
      <div class="stat"><div class="label">Expected · 12 mo</div><div class="value big">${mhtml(d.expected_12m_sgd)}</div><div class="tiny muted">${d.fx_incomplete ? "Incomplete — missing exchange rates · " : ""}after US tax</div></div>
      <div class="stat"><div class="label">Bills covered</div><div class="value big">${coverage == null ? "–" : coverage + "%"}</div><div class="tiny muted">of a year's known bills</div></div>
      <div class="stat"><div class="label">Bills a year</div><div class="value big">${mhtml(annualBills)}</div><div class="tiny muted">about ${amt(annualBills / 12)} a month · incl. rent share</div></div>
      <div class="stat"><div class="label">${plan.next_pay_day ? `Ex-dates by ${esc(fmtDate(plan.next_pay_day))}` : "Ex-dates by payday"}</div><div class="value big">${plan.next_pay_day ? esc(money(dueKnown, {dp: 2})) : "–"}</div><div class="tiny muted">${plan.next_pay_day ? `${dueIncomplete ? "plus missing-rate amounts · " : ""}cash arrives later` : "Payday unavailable"}</div></div>
    </div>
    ${annualBillsDetails(plan)}`;
  } else if (vsCard) vsCard.hidden = true;
  if (!calEl) return;
  const events = [];
  // The date is on the row already; say how close it is only when it is near.
  const soonText = (dt) => daysUntil(dt) <= 7 ? " · " + esc(inDays(dt)) : "";
  const inWindow = (dt, overdue) => dt && (overdue || daysUntil(dt) >= 0) && daysUntil(dt) <= 366;
  for (const b of (plan.bills || [])) {
    if (b.handling === "not-mine") continue;
    const kindText = b.kind === "loan" ? (b.overdue ? '<span class="neg">Loan payoff overdue</span>' : "Loan payoff")
      : b.kind === "card" ? "Statement closes"
      : b.cadence === "quarterly" ? "Every 3 months" : b.cadence === "monthly" ? "Monthly" : "Yearly";
    const dates = (b.occurrences && b.occurrences.length ? b.occurrences : [b.due])
      .filter((dt) => dt !== b.paid_due && inWindow(dt, b.overdue));
    for (const dt of dates) events.push({date: dt, title: esc(b.name || "Bill"),
      sub: b.kind === "card" ? `${kindText}${soonText(dt).replace(" · ", " ")}` : `${kindText}${b.payer ? ` · paid by ${esc(b.payer)}` : ""}${b.paid_by_cpf ? " · paid from CPF" : ""}${b.approx_date ? " · date approximate" : ""}${soonText(dt)}`,
      trail: `${b.amount != null ? amt(b.amount, {dp: 2}) : '<span class="muted small">varies</span>'}${b.kind === "card" ? '<span class="sub">so far</span>' : ""}${b.currency === "MYR" && b.amount_native != null ? `<span class="sub">${money(b.amount_native, {cur: "MYR", dp: 2})}</span>` : ""}`});
  }
  const ord = (n) => n + (n % 10 === 1 && n % 100 !== 11 ? "st"
    : n % 10 === 2 && n % 100 !== 12 ? "nd" : n % 10 === 3 && n % 100 !== 13 ? "rd" : "th");
  for (const f of (plan.card_fees || [])) {
    const dates = (f.occurrences && f.occurrences.length ? f.occurrences : [f.due])
      .filter((dt) => inWindow(dt, false));
    for (const dt of dates) events.push({date: dt, title: esc(f.name || "Annual fee"),
      sub: `Annual fee${f.statement_day ? ` · statement out ${ord(f.statement_day)}` : ""}${soonText(dt)}`,
      trail: `${f.amount != null ? amt(f.amount, {dp: 2}) : '<span class="muted small">varies</span>'}${f.currency === "MYR" && f.amount_native != null ? `<span class="sub">${money(f.amount_native, {cur: "MYR", dp: 2})}</span>` : ""}`});
  }
  for (const {date, h, p} of pays) {
    if (!inWindow(date, false)) continue;
    const trail = `${esc(money(p.amount_native, {cur: h.currency, dp: 2}))}${p.amount_sgd != null ? `<span class="sub">${esc(money(p.amount_sgd, {dp: 2}))}</span>` : ""}`;
    const title = `${esc(h.name || h.ticker)} · ${esc(h.ticker)}`;
    const where = esc((h.portfolios || []).join(", ") || "—");
    events.push({date, title,
      sub: `${where} · Dividend ex-date${p.announced ? " · announced" : ""}${esc(dividendTaxNote(p))}${soonText(date)}`,
      trail});
    if (p.pay_date && inWindow(p.pay_date, false))
      events.push({date: p.pay_date, title,
        sub: `${where} · Dividend payment${esc(dividendTaxNote(p))}${soonText(p.pay_date)}`,
        trail});
  }
  const payLabel = {"pay day": "Pay day", "next statement close": "Next statement close"}[plan.horizon_label];
  if (payLabel && inWindow(plan.next_pay_day, false))
    events.push({date: plan.next_pay_day, title: payLabel,
      sub: esc(inDays(plan.next_pay_day)), trail: '<span class="muted small">—</span>'});
  events.sort((a, b) => a.date.localeCompare(b.date) || a.title.localeCompare(b.title));
  if (!events.length) {
    calEl.innerHTML = `<div class="empty-state"><p>Nothing coming up in the next 12 months.</p></div>`;
    return;
  }
  const item = (e) => `<div class="item">
    <span class="cal"><div class="m">${MONTHS[parseDate(e.date).getMonth()]}</div><div class="d">${parseDate(e.date).getDate()}</div></span>
    <span class="body"><span class="title">${e.title}</span><span class="sub wrapok">${e.sub}</span></span>
    <span class="trail">${e.trail}</span></div>`;
  const byMonth = {};
  events.forEach((e) => { (byMonth[e.date.slice(0, 7)] = byMonth[e.date.slice(0, 7)] || []).push(e); });
  const months = Object.keys(byMonth);
  const show = (i) => {
    calEl.innerHTML = `<div class="month-switch">
      <button class="icon-btn" ${i ? "" : "disabled"} aria-label="Previous month">${icon("left")}</button>
      <div class="label">${esc(fmtMonth(months[i], true))}</div>
      <button class="icon-btn" ${i < months.length - 1 ? "" : "disabled"} aria-label="Next month">${icon("right")}</button></div>`
    + byMonth[months[i]].map(item).join("")
    + (pays.length ? `<details class="explain" style="padding:0 20px 12px"><summary>About ex-dates and tax</summary><p class="foot">Dates are ex-dates — buy before this date to receive the dividend. Cash arrives on the green payment date once the company has announced it; until then only the ex-date is shown. US amounts are after 30% withholding tax. Schedules refresh automatically (at most once a day, when you open the app) and follow your latest Portfolio Performance holdings.</p></details>` : "");
    const [prev, next] = $$(".month-switch button", calEl);
    prev.onclick = () => show(i - 1);
    next.onclick = () => show(i + 1);
  };
  show(0);
}

async function viewDividends(view) {
  setTitle("Dividends", "/more");
  view.innerHTML = `<section class="card"><div id="divBody"><div class="skeleton"></div></div></section>`;
  fillDividendCard(true);
}

/* ---------- Cost basis ---------- */

/** "Held since Mar 2022 · 3 yrs" from a yyyy-mm-dd first-buy date. */
function sinceLabel(s) {
  if (!s) return "";
  const d = parseDate(s), now = new Date();
  const mo = (now.getFullYear() - d.getFullYear()) * 12 + now.getMonth() - d.getMonth();
  const span = mo >= 12 ? Math.round(mo / 12 * 10) / 10 + " yrs" : Math.max(mo, 0) + " mo";
  return `Held since ${MONTHS[d.getMonth()]} ${d.getFullYear()} · ${span}`;
}

async function viewCostBasis(view) {
  setTitle("Cost basis", "/more");
  view.innerHTML = `<section class="card"><div class="skeleton"></div><div class="skeleton"></div></section>`;
  let cb;
  try { cb = await getJSON("/cost-basis"); }
  catch (e) { view.innerHTML = `<div class="notice crit">${icon("alert")}<div>Could not load cost basis: ${esc(e.message)}</div></div>`; return; }
  if (!cb.available) { view.innerHTML = `<section class="card empty-state">${esc(cb.reason || "No cost data yet.")}</section>`; return; }
  const cls = (v) => (v > 0 ? "pos" : v < 0 ? "neg" : "");
  const stat = (label, v, cur, sub) => `<div class="stat"><div class="label">${label}</div><div class="value big ${cls(v)}">${mhtml(v, {cur, sign: true})}</div>${sub ? `<div class="tiny muted">${sub}</div>` : ""}</div>`;
  const gstat = (label, v, cur) => `<div class="cb-gs"><span class="cb-k">${label}</span><span class="cb-gv ${cls(v)}">${mhtml(v, {cur, sign: true})}</span></div>`;
  const tile = (h, cur) => {
    const cell = (k, v, vcls = "") => `<span class="cb-cell"><span class="cb-k">${k}</span><span class="cb-v ${vcls}">${v}</span></span>`;
    const pct = (h.pct_vs_eff >= 0 ? "+" : "") + (h.pct_vs_eff * 100).toFixed(1) + "%";
    const ret = h.all_cash_out
      ? `<span class="pill good">All cash out</span>`
      : `<span class="cb-ret"><b class="${cls(h.pct_vs_eff)}">${pct}</b><i>vs eff</i></span>`;
    const reentered = h.run_start && h.run_start !== h.first_buy
      ? `<span class="pill accent cb-tag">Re-entered ${MONTHS[parseDate(h.run_start).getMonth()]} ${parseDate(h.run_start).getFullYear()}</span>` : "";
    const realized = Math.round(h.realized), unrealized = Math.round(h.unrealized);
    const extraVal = (v) => v ? mhtml(v, {cur, dp: 2}) : '<span class="muted">–</span>';
    return `<div class="stat cb-tile" title="${esc(h.name)}">
      <div class="cb-top"><span class="cb-ticker">${esc(h.ticker || h.name)}</span>${ret}</div>
      <div class="cb-cells">
        ${cell("Eff", mhtml(h.effective_cost, {cur, dp: 2}))}
        ${cell("Price", mhtml(h.price, {cur, dp: 2}))}
        ${cell("Avg", mhtml(h.avg_cost, {cur, dp: 2}))}
        ${cell("Shares", esc(String(+h.shares.toFixed(4))))}
      </div>
      <div class="cb-cells cb-pnl">
        ${cell("Realized", mhtml(realized, {cur, sign: true}), cls(realized))}
        ${cell("Unrealized", mhtml(unrealized, {cur, sign: true}), cls(unrealized))}
      </div>
      <div class="cb-cells cb-extra">
        ${cell("Dividends", extraVal(h.dividends))}
        ${cell("Premiums", extraVal(h.premiums))}
      </div>
      <div class="cb-foot">${reentered}<span>${esc(sinceLabel(h.first_buy))}</span></div>
    </div>`;
  };
  const rates = Object.entries(cb.rates || {}).filter(([c]) => c !== "SGD").map(([c, r]) => `${c} ${(+r).toFixed(4)}`).join(" · ");
  const missing = (cb.sgd.missing || []).length
    ? `<p class="cb-warn tiny">Not counted (no rate): ${esc(cb.sgd.missing.join(", "))}</p>` : "";
  view.innerHTML = `
    <section class="card">
      <div class="card-head"><h2>All currencies in SGD</h2><span class="small muted">today's rates</span></div>
      <div class="stats tiles cb-sgd-stats">
        ${stat("Total lifetime P&amp;L", cb.sgd.total)}
        ${stat("Unrealized", cb.sgd.unrealized)}
        ${stat("Lifetime realized", cb.sgd.realized, undefined, "incl. closed positions")}
      </div>
      ${missing}
      <details class="explain" style="margin-top:10px"><summary>Rates &amp; method</summary>
        <p class="tiny muted" style="margin:0">At today's rates (${esc(rates || "SGD only")}), an approximation. Prices from Portfolio Performance; updated with every portfolio sync.</p>
        <p class="tiny muted" style="margin:6px 0 0">Effective cost = (buys incl. fees − sales − dividends − option premiums + taxes) ÷ shares held; below 0 means all cash is out. Avg cost is the moving average incl. fees (sales don't change it). Each holding in its own currency.</p>
      </details>
    </section>
    ${(cb.warnings || []).length ? `<div class="notice warn">${icon("alert")}<div><b>Data warnings</b><br>${cb.warnings.map(esc).join("<br>")}</div></div>` : ""}
    ${cb.groups.map((g) => `
      <section class="card">
        <div class="card-head cb-cur-head">
          <div class="cb-cur-title"><h2>${esc(g.currency)}</h2>${g.closed_realized ? `<span class="cb-closed">incl. ${esc(money(g.closed_realized, {cur: g.currency, sign: true}))} from closed positions</span>` : ""}</div>
          <div class="cb-gstats">
            ${gstat("Total lifetime P&amp;L", g.total, g.currency)}
            ${gstat("Unrealized", g.unrealized, g.currency)}
            ${gstat("Lifetime realized", g.realized, g.currency)}
          </div>
        </div>
        ${g.holdings.length ? `<div class="cb-holdings">${g.holdings.map((h) => tile(h, g.currency)).join("")}</div>` : `<p class="small muted" style="margin:4px 2px 0">Only closed positions.</p>`}
      </section>`).join("")}`;
}

async function viewInvestments(view) {
  setTitle("Investments", "/more");
  const n = store.networth;
  const ports = n.rows.filter((r) => r.source !== "Actual" && r.counted && (r.group === "Investments" || r.group === "Retirement")).sort((a, b) => b.sgd - a.sgd);
  const total = ports.reduce((a, r) => a + r.sgd, 0);
  const byCur = {};
  ports.forEach((r) => Object.entries(r.values || {}).forEach(([c, v]) => {
    const rate = c === "SGD" ? 1 : (n.fx || {})[c];
    if (rate) byCur[c] = (byCur[c] || 0) + v * rate;
  }));
  const curs = Object.entries(byCur).sort((a, b) => b[1] - a[1]);
  // Currency composition: neutral steps by share, the biggest share gets the accent.
  const steps = ["var(--accent)", "var(--ink-2)", "var(--ink-3)", "var(--rule-2)"];
  const stepColor = (i) => steps[Math.min(i, 3)];
  const securities = ports.filter((r) => r.kind === "portfolio").reduce((a, r) => a + r.sgd, 0);
  const ppCash = total - securities;
  const divYtdNative = Object.entries(n.dividends_ytd || {})
    .filter(([, v]) => v).map(([c, v]) => money(v, {cur: c, dp: 2})).join(" · ");
  view.innerHTML = `
    <section class="card"><div class="hero-label">Held in Portfolio Performance</div>
      <div class="hero-value">${mhtml(total)}</div>
      <div class="small muted">${mhtml(securities)} in holdings${ppCash > 0.5 ? ` · ${mhtml(ppCash)} cash in PP accounts (incl. CPF recorded there)` : ""}</div>
      <div class="stats tiles" style="margin-top:14px">
        <div class="stat"><div class="label">Return ${esc(n.dividends_ytd_year || "")} YTD</div><div class="value big" id="ytdRet">–</div><div class="tiny muted">time-weighted, excl. retirement</div></div>
        <div class="stat"><div class="label">Dividends received YTD</div><div class="value big">${mhtml(n.dividends_ytd_sgd)}</div><div class="tiny muted">${esc(divYtdNative || (n.dividends_ytd_sgd == null ? "rate missing" : "none recorded"))}</div></div>
      </div>
      <div class="composition" style="margin-top:14px">${curs.map(([c, v], i) => `<span style="width:${100 * v / total}%;background:${stepColor(i)}"></span>`).join("")}</div>
      <div class="legend" style="margin-top:8px">${curs.map(([c, v], i) => `<span><i style="background:${stepColor(i)}"></i>${esc(c)} ${Math.round(100 * v / total)}%</span>`).join("")}</div>
    </section>
    <section class="card"><div class="card-head"><h2>Against the S&amp;P 500</h2>
      <div class="segmented" id="bSeg"><button data-p="YTD">YTD</button><button data-p="1Y" class="on">1Y</button><button data-p="All">All</button></div></div>
      <div class="legend"><span><i style="background:var(--accent)"></i>Your investment return</span><span><i style="background:var(--ink-3)"></i>S&amp;P 500 (in SGD)</span></div>
      <div class="chart" id="bChart"><div class="skeleton"></div></div><div id="bNote" class="small muted"></div></section>
    <section class="card"><div class="card-head"><h2>Dividend forecast</h2><a class="link" href="${MOUNT}/dividends" data-link>Details${icon("chev")}</a></div><div id="divBody"><div class="skeleton"></div></div></section>
    <h3 class="section-title">Portfolios and accounts</h3>
    <section class="card flush">${ports.map(accountItem).join("")}</section>`;
  const drawB = async (p) => {
    try {
      const b = await getJSON("/benchmark?period=" + p);
      if (!b.available) { $("#bChart").innerHTML = `<div class="empty">${esc(b.reason || "Not enough history yet.")}</div>`; $("#bNote").textContent = ""; return; }
      const sDates = b.spx.dates, sVals = b.spx.values;
      const cmp = b.portfolio.dates.map((d) => { let j = sDates.findIndex((x) => x >= d); if (j < 0) j = sVals.length - 1; return sVals[j]; });
      lineChart($("#bChart"), b.portfolio.dates.map((d, i) => ({xLabel: fmtDate(d), tipLabel: fmtDate(d, true) + " · S&P " + cmp[i].toFixed(1), y: b.portfolio.values[i], tip: "You " + b.portfolio.values[i].toFixed(1)})),
        {compare: cmp, area: false, fmtY: (v) => v.toFixed(0), left: 40, label: "Investments vs S&P 500, rebased to 100"});
      $("#bNote").innerHTML = `You ${(b.portfolio_return * 100).toFixed(1)}% · S&amp;P 500 ${(b.spx_return * 100).toFixed(1)}% since ${esc(fmtDate(b.coverage_start, true))}, both rebased to 100. ${/time-weighted/.test(b.return_type || "") ? "Yours is a time-weighted return: money you added or took out is left out, so only investment gains count." : "Yours is the change in value, so it still includes money you added."} The S&amp;P 500 is price only, in SGD.`;
    } catch (e) { $("#bChart").innerHTML = `<div class="empty">Benchmark not available.</div>`; }
  };
  drawB("1Y");
  getJSON("/benchmark?period=YTD").then((b) => {
    const el = $("#ytdRet");
    if (el && b.available) el.innerHTML = `<span class="${b.portfolio_return >= 0 ? "pos" : "neg"}">${b.portfolio_return >= 0 ? "+" : ""}${(b.portfolio_return * 100).toFixed(1)}%</span>`;
  }).catch(() => {});
  fillDividendCard();
  $$("#bSeg button").forEach((x) => x.onclick = () => { $$("#bSeg button").forEach((y) => y.classList.toggle("on", y === x)); drawB(x.dataset.p); });
}

/* ---------- Data & checks ---------- */

async function viewChecks(view) {
  setTitle("Data & checks", "/more");
  const n = store.networth;
  const rows = n.rows;
  const src = (name, list) => {
    const c = {fresh: 0, aging: 0, stale: 0, never: 0};
    list.filter((r) => r.counted).forEach((r) => c[r.fresh.level]++);
    return `<div class="item"><span class="tile">${icon(name === "Actual Budget" ? "bank" : "trend")}</span>
      <span class="body"><span class="title">${name}</span><span class="sub">${list.filter((r) => r.counted).length} counted · ${c.fresh} fresh · ${c.aging} aging · ${c.stale + c.never} stale</span></span></div>`;
  };
  const expectedChecks = (n.checks || []).filter((c) => !c.ok && expectedOf(c));
  const restChecks = (n.checks || []).filter((c) => c.ok || !expectedOf(c));
  const checkRow = (c) => {
    const exp = expectedOf(c);
    return `<div class="item"><span class="tile">${icon(c.ok ? "tick" : exp ? "info" : "alert")}</span>
      <span class="body"><span class="title">${esc(c.label)}</span><span class="sub">${amt(c.a)} vs ${amt(c.b)}${c.missing.length ? " · missing " + esc(c.missing.join(", ")) : ""}${exp ? " · " + expectedLabel(exp) : ""}</span></span>
      <span class="trail"><span class="amount ${c.ok || exp ? "" : "neg"}">${money(c.diff, {sign: true})}</span></span></div>`;
  };
  const rates = (list) => `<dl class="kv">${list.filter((c) => c !== "SGD").map((c) => `<dt>1 ${esc(c)}</dt><dd>S$${(+n.fx[c]).toFixed(4)}</dd>`).join("")}</dl>`;
  view.innerHTML = `${banners()}
    <section class="card flush"><div class="card-head"><h2>Sources</h2><span class="small muted">read ${esc(fmtStamp(n.generated_at))}</span></div>
      ${src("Actual Budget", rows.filter((r) => r.source === "Actual"))}
      ${src("Portfolio Performance", rows.filter((r) => r.source !== "Actual"))}</section>
    ${n.checks.length ? `${restChecks.length ? `<h3 class="section-title">Cross-checks</h3>
    <section class="card flush">${restChecks.map(checkRow).join("")}</section>` : ""}${expectedChecks.length ? `<h3 class="section-title">Expected drift (FX / market movement)</h3>
    <section class="card flush">${expectedChecks.map(checkRow).join("")}</section>` : ""}
    <details class="explain" style="margin:8px 4px"><summary>What mismatches mean</summary><p class="tiny muted" style="margin:0">A mismatch usually means one side has older figures. The side counted in your net worth is the one marked "counted" on the account.</p></details>
    ${mismatches().count ? `<div style="margin:4px 4px 12px"><button class="btn primary" id="fixAll">${icon("send")}Ask Friday to fix these mismatches</button>
      <div class="tiny muted" style="margin-top:6px">Copies a message with every mismatch and its figures. Friday proposes the fixes and waits for your OK.</div></div>` : ""}` : ""}
    <h3 class="section-title">Exchange rates</h3>
    <section class="card">${rates(curChoices().filter((c) => CUR_ORDER.includes(c)))}
      <details class="explain" style="margin-top:10px"><summary>Other currencies</summary>${rates(curChoices().filter((c) => !CUR_ORDER.includes(c)))}</details><p class="tiny muted" style="margin:8px 0 0">${n.fx_as_of ? `ECB rates as of ${esc(fmtDate(n.fx_as_of, true))}` : "Fallback rates (ECB unavailable)"}</p></section>`;
  if ($("#fixAll")) $("#fixAll").onclick = () => shareToFriday(mismatchPrompt());
}

/* ---------- Settings ---------- */

async function viewSettings(view) {
  setTitle("Settings", "/more");
  const theme = pref.get("theme", "");
  view.innerHTML = `<section class="card">
      <div class="row between"><div><b>Appearance</b><div class="small muted">Follow the phone, or pick one</div></div>
      <div class="segmented" id="thSeg">${[["", "Auto"], ["light", "Light"], ["dark", "Dark"]].map(([v, l]) => `<button data-t="${v}" class="${theme === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
      <div class="divider"></div>
      <div class="row between"><div><b>Hide amounts</b><div class="small muted">Blur figures when someone is looking</div></div>
      <div class="segmented" id="hdSeg"><button data-h="0" class="${hidden ? "" : "on"}">Show</button><button data-h="1" class="${hidden ? "on" : ""}">Hide</button></div></div>
      <div class="divider"></div>
      <div><b>Currency</b><div class="small muted">Amounts shown in this currency, at today's rates</div>
      <div class="segmented cur-seg" id="curSeg">${curChoices().map((c) => `<button data-c="${c}" class="${curNow().cur === c ? "on" : ""}">${c}</button>`).join("")}</div></div>
      <div class="divider"></div>
      <div class="row between"><div><b>Install as an app</b><div class="small muted" id="installSub">Add it to your home screen</div></div>
      <button class="btn" id="installBtn">Install</button></div>
      <p class="small muted install-help" id="installHelp" hidden>Open your browser's menu (⋮) and choose <b>Add page to Home screen</b> or <b>Install app</b>. In Samsung Internet: menu → <b>Add page to</b> → <b>Home screen</b>.</p>
      <div class="divider"></div>
      <div class="row between"><div><b>App version</b><div class="small muted" id="appVersion">…</div></div>
      <button class="btn" id="checkUpd">Check for updates</button></div>
      <div class="divider"></div>
      <div class="row between"><div><b>Editing key</b><div class="small muted">${editToken() ? "Saved on this device" : "Needed to change settings from the app"}</div></div>
      <button class="btn" id="tokenBtn">${editToken() ? "Forget" : "Add"}</button></div>
    </section>
    <p class="tiny muted" style="margin:12px 4px">Accounts, statement days, bills to skip and forecast assumptions live in the settings file Friday keeps for this app. Ask Friday to change them; the savings rate and expected return can also be saved from the forecast card on Insights.</p>`;
  $$("#thSeg button").forEach((b) => b.onclick = () => { applyTheme(b.dataset.t); $$("#thSeg button").forEach((x) => x.classList.toggle("on", x === b)); });
  $$("#hdSeg button").forEach((b) => b.onclick = () => { hidden = b.dataset.h === "1"; pref.set("hide", hidden ? "1" : "0"); applyHidden(); $$("#hdSeg button").forEach((x) => x.classList.toggle("on", x === b)); });
  $$("#curSeg button").forEach((b) => b.onclick = () => setCur(b.dataset.c));
  getJSON("/version").then((v) => { $("#appVersion").textContent = v.version + " · updates install by themselves"; }).catch(() => { $("#appVersion").textContent = "unknown"; });
  $("#checkUpd").onclick = () => checkForUpdate(true);
  $("#tokenBtn").onclick = async () => {
    if (editToken()) { pref.set("token", ""); toast("Editing key removed"); }
    else if (await askToken()) toast("Editing key saved");
    route();
  };
  const standalone = matchMedia("(display-mode: standalone)").matches || !!window.navigator.standalone;
  const installBtn = $("#installBtn");
  if (standalone) {
    installBtn.textContent = "Installed";
    installBtn.disabled = true;
    $("#installSub").textContent = "You're running the installed app";
  }
  installBtn.onclick = async () => {
    if (window._bip) {
      const bip = window._bip;
      window._bip = null;
      bip.prompt();
      const choice = await bip.userChoice.catch(() => null);
      if (choice && choice.outcome === "accepted") {
        installBtn.textContent = "Installed";
        installBtn.disabled = true;
        $("#installSub").textContent = "You're running the installed app";
        toast("App installed");
      }
    } else {
      $("#installHelp").hidden = !$("#installHelp").hidden;
    }
  };
}

/* ---------- app updates ---------- */

// A new front end is a new service worker (its file carries the version).
// It waits until we say: at once if the app has just opened, on the user's
// tap, or when the app goes to the background, so nothing is interrupted.
const BOOT_AT = Date.now();
let swReg = null, interacted = false, reloading = false;
const hadController = !!(navigator.serviceWorker && navigator.serviceWorker.controller);
["pointerdown", "keydown"].forEach((ev) => addEventListener(ev, () => { interacted = true; }, {once: true, capture: true}));

function applyUpdate() {
  const w = swReg && swReg.waiting;
  if (w) w.postMessage({type: "SKIP_WAITING"});
}
function updateReady() {
  if (!(swReg && swReg.waiting)) return;
  if (document.hidden || (!interacted && Date.now() - BOOT_AT < 8000)) { applyUpdate(); return; }
  if ($("#updateBar")) return;
  const bar = document.createElement("div");
  bar.id = "updateBar"; bar.className = "update-bar"; bar.setAttribute("role", "status");
  bar.innerHTML = `${icon("refresh")}<span>A new version is ready</span>
    <button class="btn primary" id="updNow">Update</button><button class="icon-btn" id="updLater" aria-label="Later">${icon("x")}</button>`;
  document.body.appendChild(bar);
  $("#updNow").onclick = () => { $("#updNow").disabled = true; applyUpdate(); };
  $("#updLater").onclick = () => bar.remove();
}
async function checkForUpdate(manual) {
  if (!swReg) return false;
  try { await swReg.update(); } catch (e) { if (manual) toast("Could not check for updates"); return false; }
  if (swReg.waiting) { updateReady(); return true; }
  if (manual) toast("You have the latest version");
  return false;
}
async function setupUpdates() {
  if (!("serviceWorker" in navigator)) return;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    // First install also takes control; only a replaced version reloads.
    if (!hadController || reloading) return;
    reloading = true;
    location.reload();
  });
  try {
    swReg = await navigator.serviceWorker.register(MOUNT + "/sw.js", {updateViaCache: "none"});
  } catch (e) { return; }
  if (swReg.waiting && hadController) applyUpdate();
  swReg.addEventListener("updatefound", () => {
    const w = swReg.installing;
    if (!w) return;
    w.addEventListener("statechange", () => {
      if (w.state === "installed" && navigator.serviceWorker.controller) updateReady();
    });
  });
  setInterval(() => checkForUpdate(false), 15 * 60 * 1000);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { if (swReg.waiting) applyUpdate(); }
    else checkForUpdate(false);
  });
}

/* ---------- boot ---------- */

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-link]");
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey || a.target === "_blank") return;
  e.preventDefault();
  if (a.hasAttribute("data-back") && history.state && history.state.depth > 0) {
    history.back();
    return;
  }
  const url = new URL(a.href);
  go(url.pathname.slice(MOUNT.length) + url.search);
});
window.addEventListener("popstate", route);
/* The back circle appears once scrolling puts content under the
   pinned toolbar. IntersectionObserver on a top sentinel is
   viewport-proof (visual-viewport scrolling included); a plain
   scroll listener is the fallback where IO is unavailable. */
function setScrolled(on) { $("#topbar").classList.toggle("scrolled", on); }
if ("IntersectionObserver" in window) {
  new IntersectionObserver(([e]) => setScrolled(!e.isIntersecting))
    .observe($("#topSentinel"));
}
else {
  addEventListener("scroll", () => setScrolled(window.scrollY > 4 ||
    ((window.visualViewport && visualViewport.offsetTop) || 0) > 4), {passive: true});
}
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); window._bip = e; });
$("#moreBtn").onclick = () => $("#sheetWrap").hidden ? openSheet() : closeSheet();
document.addEventListener("click", (e) => { if (e.target.closest("[data-close-sheet]")) closeSheet(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
$("#hideBtn").onclick = () => { hidden = !hidden; pref.set("hide", hidden ? "1" : "0"); applyHidden(); };
$("#curBtn").onchange = (e) => setCur(e.target.value);
addEventListener("resize", () => bindStacks(document));
$("#reloadBtn").innerHTML = icon("refresh");
$("#reloadBtn").onclick = async () => {
  try { await loadCore(true); toast(offline ? "Server is offline. This is saved data" : "Data read just now"); route(); }
  catch (e) { toast("Could not read the data: " + e.message); }
};
matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => route());
document.addEventListener("visibilitychange", () => offline ? reconnect() : freshen());
addEventListener("online", reconnect);
applyHidden();
setupUpdates();
route().then(() => { freshen(); setTimeout(saveForOffline, 3000); });
