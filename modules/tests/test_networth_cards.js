const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../hermes/webui/networth/app.js'), 'utf8');
const part = (from, to) => src.slice(src.indexOf(from), src.indexOf(to, src.indexOf(from)));

function identity() {
  const context = {
    document: {addEventListener: () => {}},
    store: {networth: {plan: {bills: [{key: 'c1', kind: 'card', due: '2027-01-18'}]}}},
    MOUNT: '/networth', enc: encodeURIComponent, icon: () => '',
    esc: (x) => String(x).replace(/</g, '&lt;'), curNow: () => ({cur: 'SGD', rate: 1}),
    mhtml: (v, o = {}) => (o.cur || 'SGD') + ' ' + v, fmtDate: (x) => x,
    snoozed: () => false, freshText: () => 'All reconciled', mirrorText: () => 'Mirror of X',
  };
  vm.runInNewContext(part('/* ---------- identity', '/* ---------- groups') +
    '\nthis.api = {chipTone, cardStack, layStack, mark, isStale, acctName, store};', context);
  return context.api;
}
const card = (over) => ({key: 'c1', name: 'Demo card', sgd: -765, balance: -765,
  currency: 'SGD', counted: true, art: {}, fresh: {level: 'fresh'}, ...over});

function luminance(hex) {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

test('the amount stays readable on a chip of any card colour', () => {
  const {chipTone} = identity();
  for (let r = 0; r <= 255; r += 15) for (let g = 0; g <= 255; g += 15) for (let b = 0; b <= 255; b += 15) {
    const t = chipTone(r, g, b);
    assert.ok(contrast(t.bg, t.ink) >= 4.5, `${r},${g},${b} -> ${JSON.stringify(t)}`);
  }
});

test('an averaged, fractional colour still gives a valid chip colour', () => {
  const t = identity().chipTone(220.53125, 219.25, 218.984375);
  assert.match(t.bg, /^#[0-9a-f]{6}$/);
  assert.equal(t.ink, '#17181a');
});

test('a chip on a black card is lifted off the card colour', () => {
  assert.ok(contrast(identity().chipTone(4, 4, 11).bg, '#04040b') > 1.3);
});

test('a card shows its amount, its details and a link to the account', () => {
  const html = identity().cardStack([card()]);
  assert.match(html, /class="due"[^>]*>SGD 765/);
  assert.match(html, /Statement closes<\/dt><dd>2027-01-18/);
  assert.match(html, /href="\/networth\/accounts\/c1"/);
});

test('zero, foreign, overpaid, stale and uncounted cards say so', () => {
  const {cardStack} = identity();
  assert.match(cardStack([card({sgd: 0})]), /Nothing owed/);
  assert.match(cardStack([card({currency: 'MYR', balance: -2000})]), /In MYR<\/dt><dd>MYR 2000/);
  assert.match(cardStack([card({sgd: 20, balance: 20})]), /In credit<\/dt><dd>SGD/);
  assert.match(cardStack([card({action: {due: true}})]), /needs an update/);
  assert.doesNotMatch(cardStack([card()]), /needs an update/);
  assert.match(cardStack([card({counted: false})]), /Not counted/);
});

test('account names are escaped on drawn cards, art and logos', () => {
  const {cardStack, mark} = identity();
  assert.doesNotMatch(cardStack([card({name: '<img src=x>'})]) + mark({name: '<b>', art: {}}), /<img src=x>|<b>/);
});

test('opening a card pushes the ones below it down, and only one is open', () => {
  const {layStack} = identity();
  const make = () => {
    const pick = {offsetHeight: 200, attrs: {}, setAttribute(k, v) { this.attrs[k] = String(v); }};
    const s = {pick, style: {}, open: false, classList: {toggle: (_, on) => { s.open = on; }},
      querySelector: (q) => q === '.pick' ? pick : {offsetHeight: 100}};
    return s;
  };
  const root = {children: [make(), make(), make()], style: {}, dataset: {}};
  const y = () => root.children.map((s) => +s.style.transform.match(/\(([\d.]+)px/)[1]);
  layStack(root, -1, {peek: 60, wide: false});
  assert.deepEqual(y(), [0, 60, 120]);
  assert.equal(root.style.height, '320px');
  layStack(root, 1, {peek: 60, wide: false});
  assert.deepEqual(y(), [0, 60, 360]);
  assert.deepEqual(root.children.map((s) => s.open), [false, true, false]);
  assert.equal(root.children[1].pick.attrs['aria-expanded'], 'true');
});

test('the Home chart opens on this year, from last year\'s closing value', () => {
  const start = vm.runInNewContext(part('function rangeStart(', '/** What net worth gained') + ';rangeStart');
  assert.equal(start('YTD', '2026-12-29'), '2025-12-31');
  assert.equal(start('YTD', '2027-01-01'), '2026-12-31');
  assert.equal(start('1Y', '2026-12-29'), '2025-12-28');
  assert.equal(start('2Y', '2026-12-29'), '');
  const home = part('async function viewHome(', 'const noteItems');
  assert.match(home, /range = "YTD"/);
  assert.match(home, /\["YTD", "6M", "1Y", "2Y"\] : \["YTD", /);
});

test('the change under the net worth is counted from the first point on the chart', () => {
  const line = vm.runInNewContext(part('function changeLine(', 'async function viewHome(') + ';changeLine',
    {esc: (x) => x, money: (v) => String(v), fmtDate: (d, year) => d + (year ? ' with year' : '')});
  assert.equal(line(150, {date: '2025-12-31', y: 100}, '2026-12-29'), '<b class="pos">50</b> vs 2025-12-31 with year');
  assert.equal(line(80, {date: '2026-06-30', y: 100}, '2026-12-29'), '<b class="neg">-20</b> vs 2026-06-30');
  assert.match(line(80, {date: '2026-12-29', y: 80}, '2026-12-29'), /^Daily history starts/);
  assert.match(line(80, undefined, '2026-12-29'), /^Daily history starts/);
});

test('the chart range includes the comparison line', () => {
  const context = {esc: String, money: String, $: () => ({addEventListener() {}, setAttribute() {}})};
  vm.runInNewContext(part('function lineChart(', '/** Vertical bars') + '\nthis.lineChart = lineChart;', context);
  const el = {clientWidth: 400};
  context.lineChart(el, [{y: 100, xLabel: 'a'}, {y: 110, xLabel: 'b'}, {y: 120, xLabel: 'c'}],
    {compare: [100, 40, 130], height: 190});
  const dashed = el.innerHTML.match(/stroke-dasharray="4 4" d="([^"]+)"/)[1];
  for (const [, , yy] of dashed.matchAll(/([\d.-]+),([\d.-]+)/g)) assert.ok(+yy >= 0 && +yy <= 190 - 24, yy);
});

test('every to-update count uses the same rule as Home', () => {
  const context = {snoozed: (k) => k === 'later', store: {}};
  const rows = [['due', true], ['old', false], ['later', true]].map(([key, due]) =>
    ({key, name: key, counted: true, action: {due}, fresh: {level: 'stale', days: 50}}));
  context.store.networth = {rows};
  vm.runInNewContext(`${part('function isStale(', '\n}')}\n}\n${part('function groupStamp(', '/* ---------- charts')}
    ${part('function dueCount(', '\n')}
    this.api = {isStale, groupStamp, dueCount};`, context);
  const {isStale, groupStamp, dueCount} = context.api;
  // Old but not worth an update, or put off for a week: no warning.
  assert.deepEqual(rows.map((r) => isStale(r)), [true, false, false]);
  assert.match(groupStamp(rows), />1 to update</);
  assert.equal(dueCount(), 1);
  assert.equal(groupStamp(rows.slice(1)), '');
});

test('an old balance that needs nothing shows its date without a warning', () => {
  const context = {snoozed: () => false, icon: (n) => `[${n}]`, esc: String, fmtDate: String,
    parseDate: (s) => new Date(s), freshText: () => 'Not reconciled yet', store: {networth: {as_of: '2026-12-29'}}};
  vm.runInNewContext(`${part('function isStale(', '\n}')}\n}\n${part('const AGING = ', 'function groupStamp(')}
    this.stamp = stamp;`, context);
  const old = {action: {due: false}, fresh: {level: 'stale', days: 50}};
  assert.doesNotMatch(context.stamp(old), /dot aging|tick/);
  assert.match(context.stamp(old), /as of/);
  assert.doesNotMatch(context.stamp({action: {}, fresh: {level: 'never', days: null}}), /dot aging/);
  assert.match(context.stamp({...old, action: {due: true}}), /dot aging/);
  assert.match(context.stamp({action: {}, fresh: {level: 'fresh', days: 1}}), /tick/);
});

const web = (name) => fs.readFileSync(path.join(__dirname, '../hermes/webui/networth', name), 'utf8');

test('one typeface, one text scale, three weights', () => {
  const css = web('app.css'), all = css + src + web('index.html');
  assert.doesNotMatch(all, /monospace|font-family:(?! "inter")/);
  for (const [, px] of all.matchAll(/font(?:-size)?: ?(?:\d{3} )?([\d.]+)px/g)) {
    assert.ok(['11', '12', '13', '15', '17', '20', '24', '32', '36', '48'].includes(px), px + 'px');
  }
  for (const [, w] of all.matchAll(/font(?:-weight)?: ?(\d{3})\b(?! 700;)/g)) assert.ok(['400', '500', '600'].includes(w), w);
});

test('the currency button shows the symbol and offers a list to pick from', () => {
  const sym = {}, select = {parentElement: {}};
  const context = {$: (q) => q === '#curSym' ? sym : select, curNow: () => ({cur: 'MYR'}),
    curChoices: () => ['SGD', 'MYR', 'JPY'], curSymbol: (c) => ({SGD: 'S$', MYR: 'RM'})[c] || c + ' ',
    CUR_SYMBOL: {SGD: 'S$', MYR: 'RM'}};
  vm.runInNewContext(part('function applyCur(', 'function setCur(') + '\napplyCur();', context);
  assert.equal(sym.textContent, 'RM');
  assert.equal(select.value, 'MYR');
  assert.match(select.innerHTML, /<option value="SGD">SGD · S\$<\/option>.*<option value="JPY">JPY<\/option>/);
  assert.equal(select.parentElement.hidden, false);
  assert.match(web('index.html'), /<select id="curBtn" aria-label=/);
  assert.match(src, /\$\("#curBtn"\)\.onchange = \(e\) => setCur\(e\.target\.value\)/);
});

test('account actions say what they do, one row each', () => {
  const context = {store: {networth: {}}, MOUNT: '/networth', enc: encodeURIComponent, icon: (n) => `[${n}]`,
    esc: String, fmtDate: (x) => x, groupName: String};
  vm.runInNewContext(part('function refreshCard(', 'function bindRefreshButtons(') + '\nthis.refreshCard = refreshCard;', context);
  const row = (due, level) => ({key: 'k', source: 'Actual', refresh_mode: 'statement', reconciled: '2026-12-24',
    fresh: {level}, action: {due, reason: due ? 'No statement for 60 days.' : null, steps: ['Send the statement.']}});
  const fresh = context.refreshCard(row(false, 'fresh')), due = context.refreshCard(row(true, 'stale'));
  assert.match(fresh, /Up to date/);
  assert.doesNotMatch(fresh, /Send the statement\.|data-snooze|open friday/i);
  assert.match(due, /Needs an update/);
  assert.match(due, /No statement for 60 days\..*Send the statement\./s);
  assert.match(due, /data-snooze/);
  for (const html of [fresh, due]) {
    const rows = html.match(/<(button|a) class="item".*?<\/\1>/gs);
    assert.ok(rows.length >= 2);
    rows.forEach((r) => assert.match(r, /class="title">[^<]+<\/span><span class="sub wrapok">[^<]+</));
    assert.doesNotMatch(html, /class="btn/);
  }
});

test('only a listed currency can be chosen', () => {
  const saved = [];
  const context = {dispCur: '', curChoices: () => ['SGD', 'MYR'], pref: {set: (k, v) => saved.push(v)}, applyCur() {}, route() {}};
  vm.runInNewContext(part('function setCur(', '\n}') + '\n}\nsetCur("MYR"); setCur("<img>");', context);
  assert.deepEqual(saved, ['MYR', 'SGD']);
});

test('accounts that share a name show their currency', () => {
  const {acctName, store} = identity();
  const sgd = card({key: 'a', name: 'Demo pay'}), myr = card({key: 'b', name: 'Demo pay', currency: 'MYR'});
  store.networth.rows = [sgd, myr, card({key: 'c'})];
  assert.equal(acctName(sgd), 'Demo pay SGD');
  assert.equal(acctName(myr), 'Demo pay MYR');
  assert.equal(acctName(card({key: 'c'})), 'Demo card');
});

test('cash and cards come before what is put away or borrowed', () => {
  const context = {store: {networth: {asset_groups: ['Cash', 'invested'], liability_groups: ['Credit cards', 'loans']}}};
  vm.runInNewContext(part('function groupOrder(', '/* ---------- freshness') + '\nthis.out = groupOrder().join();', context);
  assert.equal(context.out, ['Cash', 'Credit cards', 'invested', 'loans'].join());
});

test('a tab strip opens one section, drops empty ones and remembers the choice', () => {
  const context = {document: {addEventListener: () => {}}, esc: (x) => x};
  vm.runInNewContext(part('const openTab =', 'document.addEventListener("click", (e) => {\n  const b = e.target.closest?.("[data-tab]")') +
    '\nthis.tabs = tabs; this.openTab = openTab;', context);
  const panes = [['a', 'First', 'one'], ['b', 'Second', ''], ['c', 'Third', 'three']];
  let html = context.tabs('demo', panes, {shared: '<i>shared</i>'});
  assert.ok(html.startsWith('<div class="tabs"'), 'the strip comes first');
  assert.doesNotMatch(html, /Second/);
  assert.match(html, /<\/div><i>shared<\/i>/);
  assert.match(html, /class="pane pane-a on"/);
  context.openTab.demo = 'c';
  html = context.tabs('demo', panes);
  assert.match(html, /data-tab="c" aria-selected="true"/);
  assert.equal((html.match(/ on"/g) || []).length, 1);
});

test('links to removed pages open the page that took over', () => {
  const open = (from) => {
    const at = [], context = {MOUNT: '/networth', location: {pathname: '/networth' + from}};
    context.history = {replaceState: (a, b, to) => { at.push(to); context.location.pathname = to.split('?')[0]; }};
    const code = part('const LEGACY =', 'let renderSeq') + part('  let p = currentPath();', '  const seq =');
    vm.runInNewContext(code + '\nthis.p = p;', context);
    return [at[0], context.p];
  };
  assert.deepEqual(open('/refresh'), ['/networth/accounts?filter=due', '/accounts']);
  assert.deepEqual(open('/dividends'), ['/networth/investments?tab=div', '/investments']);
  assert.deepEqual(open('/cost-basis'), ['/networth/investments?tab=cost', '/investments']);
});

test('a page that is a tab of another page has no menu entry of its own', () => {
  const menu = part('const TABS =', 'function dueCount');
  const paths = vm.runInNewContext(menu + ';[...TABS, ...SIDE_EXTRA].map((x) => x[0])');
  const more = [...part('async function viewMore(', '/* ---------- Dividends').matchAll(/item\("([^"]+)"/g)].map((m) => m[1]);
  assert.equal(new Set(paths).size, paths.length);
  assert.deepEqual(more, ['/insights', '/checks', '/settings']);
  assert.ok(paths.includes('/investments') && !paths.includes('/dividends') && !paths.includes('/cost-basis'));
  const inv = part('async function viewInvestments(', '/* ---------- Data');
  for (const k of ['div', 'cost']) assert.match(inv, new RegExp(`\\["${k}", `));
});

test('every page starts with the tab strip', () => {
  for (const [view, next] of [['Home', 'const noteItems'], ['Accounts', 'function acctLabel'], ['Plan', 'async function viewInsights'], ['Insights', 'async function viewMore']]) {
    const body = part(`async function view${view}(`, next);
    assert.match(body, /view\.innerHTML = `\$\{banners\(\)\}\s*(\$\{tabs\(|<div class="tabs)/, view);
  }
  assert.match(part('async function viewSpending(', 'async function viewPlan('), /#spendBody"\)\.innerHTML = `\s*\$\{tabs\(/);
});

function worker({stores = {}, server = {}, now = 1000} = {}) {
  const py = fs.readFileSync(path.join(__dirname, '../hermes/scripts/networth-server.py'), 'utf8');
  const at = py.indexOf('SW_TEMPLATE = r"' + '""') + 18;
  const on = {}, asked = [], clock = {now};
  const strip = (u) => u.split('?')[0], key = (r) => r.url || r;
  const open = async (name) => {
    const m = stores[name] = stores[name] || new Map();
    return {match: async (r, o = {}) => (m.get(key(r)) || (o.ignoreSearch && [...m].find(([k]) => strip(k) === strip(key(r)))?.[1]))?.clone(),
      put: async (r, res) => { m.delete(key(r)); m.set(key(r), res); },
      keys: async () => [...m.keys()].map((url) => ({url})), delete: async (r) => m.delete(key(r)),
      addAll: async (list) => { if (server.down) throw new Error('down'); list.forEach((x) => m.set(x, new Response(x))); }};
  };
  vm.runInNewContext(py.slice(at, py.indexOf('"' + '""', at)), {
    self: {addEventListener: (n, f) => { on[n] = f; }, clients: {claim: () => {}}}, URL, Response, setTimeout: () => 0,
    Date: {now: () => clock.now},
    caches: {open, keys: async () => Object.keys(stores), delete: async (n) => delete stores[n]},
    fetch: async (r) => {
      asked.push(r.url);
      if (server.down) return new Response('bad gateway', {status: 502, headers: {'Content-Type': 'text/html'}});
      const art = r.url.includes('/art/');
      return new Response(art ? 'picture' : '{"n":1}', {headers: {'Content-Type': art ? 'image/webp' : 'application/json'}});
    },
  });
  const settle = () => new Promise((r) => setTimeout(r, 5));
  return {asked, stores, server, clock, settle,
    run: async (name) => { let p; on[name]({waitUntil: (x) => { p = x; }}); await p; },
    get: async (url, mode = 'cors') => {
      let answer = 'left to the browser';
      on.fetch({request: {method: 'GET', url, mode}, respondWith: (p) => { answer = p; }, waitUntil: () => {}});
      const res = await answer;
      await settle();
      return typeof res === 'string' ? res : {status: res.status, saved: res.headers.has('X-Saved-At'), text: await res.text()};
    }};
}
const SITE = 'https://demo.example/networth';
test('the app opens from the cache, data and sign-in come from the network', async () => {
  const w = worker();
  await w.run('install');
  assert.equal((await w.get(SITE + '/accounts', 'navigate')).text, './');
  assert.deepEqual(w.asked, []);
  assert.equal((await w.get(SITE + '/api/networth')).saved, false);
  assert.deepEqual(w.asked, [SITE + '/api/networth']);
  assert.equal(await w.get(SITE + '/?signin=1', 'navigate'), 'left to the browser');
});

test('with the server down, the last data is given and marked as saved', async () => {
  const w = worker();
  await w.get(SITE + '/api/networth?refresh=1');
  w.server.down = true;
  assert.deepEqual(await w.get(SITE + '/api/networth'), {status: 200, saved: true, text: '{"n":1}'});
  assert.equal((await w.get(SITE + '/api/dividends')).status, 503, 'never read before: nothing to show');
  w.server.down = false;
  assert.equal((await w.get(SITE + '/api/networth')).saved, false);
});

test('artwork stays on the device: app updates keep it, a month later it is read again', async () => {
  const w = worker({stores: {'networth-old': new Map()}}), pic = SITE + '/art/cards/demo.webp?v=1';
  await w.get(pic);
  await w.run('activate');
  assert.deepEqual(Object.keys(w.stores), ['networth-art']);
  await w.get(pic);
  assert.equal(w.asked.length, 1, 'second look comes from the device');
  w.clock.now += 31 * 24 * 3600 * 1000;
  assert.equal((await w.get(pic)).text, 'picture');
  assert.equal(w.asked.length, 2, 'old copy shown, and refreshed behind it');
  w.server.down = true;
  assert.equal((await w.get(SITE + '/art/cards/demo.webp?v=2')).text, 'picture', 'the older picture beats none');
  w.server.down = false;
  await w.get(SITE + '/art/cards/demo.webp?v=3');
  assert.deepEqual([...w.stores['networth-art'].keys()], [SITE + '/art/cards/demo.webp?v=3']);
});

test('an update that cannot be read in full is not installed', async () => {
  await assert.rejects(worker({server: {down: true}}).run('install'));
});

test('pulling down from the top reads the latest data, other touches do not', async () => {
  const run = async (moves, {scrollY = 0, loading = null, inMenu = false} = {}) => {
    const on = {}, els = {}, el = () => ({style: {}, className: 'pull', classList: {add() {}}});
    let reads = 0;
    const context = {Math, scrollY, icon: () => '', $: (q) => els[q] || (els[q] = el()),
      store: {networth: {}, loading}, reload: async () => { reads++; return true; }, setTimeout: (f) => f(), Promise,
      addEventListener: (n, f) => { on[n] = f; }, removeEventListener: (n) => { delete on[n]; }};
    vm.runInNewContext(part('const PULL =', '\nmatchMedia('), context);
    const at = ([x, y]) => ({touches: [{clientX: x, clientY: y}], target: {closest: () => inMenu}, preventDefault() {}});
    on.touchstart(at([100, 100]));
    for (const m of moves) on.touchmove?.(at(m));
    await on.touchend?.();
    assert.equal(els['#view']?.style.transform || '', '');
    assert.equal(on.touchmove, undefined);
    return reads;
  };
  assert.equal(await run([[100, 150], [100, 260]]), 1);
  assert.equal(await run([[100, 150]]), 0);
  assert.equal(await run([[160, 130], [160, 300]]), 0);
  assert.equal(await run([[100, 40], [100, 300]]), 0);
  assert.equal(await run([[100, 260]], {scrollY: 40}), 0);
  assert.equal(await run([[100, 260]], {loading: {}}), 0);
  assert.equal(await run([[100, 260]], {inMenu: true}), 0);
  assert.match(web('app.css'), /overscroll-behavior-y: contain/);
});

test('every function the app calls exists', () => {
  const browser = ['PasswordCredential', 'getComputedStyle', 'matchMedia', 'addEventListener', 'removeEventListener', 'IntersectionObserver'];
  const css = ['var', 'translate', 'translateY', 'rotate'], method = ['get', 'set', 'onPick', '$', '$$'];
  const names = new Set([...src.matchAll(/(?<![.\w$#-])([A-Za-z_][\w$]*)\(/g)].map((m) => m[1]));
  const known = (n) => n in globalThis || [...browser, ...css, ...method].includes(n) ||
    new RegExp(`(?:function|const|let|var)\\s+${n}\\b|[[({,]\\s*${n}\\s*(?:[,)}\\]=]|=>)`).test(src);
  assert.deepEqual([...names].filter((n) => !known(n)), []);
});
