const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../hermes/webui/networth/app.js'), 'utf8');
const breakdownAt = src.indexOf('function annualBillsBreakdown(');
const fn = src.match(/^const fromNett = .*\nconst CADENCES = .*$/m)[0] + '\n' + src.slice(breakdownAt >= 0 ? breakdownAt : src.indexOf('function annualBillsTotal('), src.indexOf('/* ---------- Cost basis'));

async function render(data, plan = {bills: [], next_pay_day: '2027-01-01'}, networth = {}) {
  const elements = {combinedCal: {innerHTML: 'skeleton'}, divVsBills: {innerHTML: 'skeleton'}};
  const arrows = [{}, {}];
  const context = {
    fetchDividends: async () => data, document: {getElementById: id => elements[id]},
    store: {summary: {plan}, networth},
    esc: x => String(x), icon: () => '', mhtml: x => String(x), money: x => String(x),
    fmtDate: x => x || '', fmtMonth: x => x, amt: x => String(x),
    daysUntil: x => x ? (Date.parse(x) - Date.parse('2026-12-01')) / 86400000 : NaN,
    inDays: x => x, parseDate: x => new Date(x), MONTHS: Array(12).fill('Jan'),
    dividendTaxNote: () => '', $$: () => arrows,
  };
  await vm.runInNewContext(fn + '\nfillCombinedCalendar()', context);
  // The calendar shows one month at a time: page through it and keep each one.
  const cal = elements.combinedCal;
  const pages = [cal.innerHTML];
  while (/<button class="icon-btn"  aria-label="Next month">/.test(cal.innerHTML)) {
    arrows[1].onclick();
    pages.push(cal.innerHTML);
  }
  cal.innerHTML = pages.join('');
  elements.pages = pages;
  return elements;
}

test('unavailable and empty forecasts clear the comparison but bills still list', async () => {
  const plan = {next_pay_day: '2027-01-01', bills: [
    {kind: 'monthly', amount: 10, name: 'Phone', due: '2026-12-10', cadence: 'monthly'}]};
  for (const data of [{available: false}, {available: true, holdings: []}]) {
    const result = await render(data, plan);
    assert.equal(result.divVsBills.hidden, true);
    assert.match(result.combinedCal.innerHTML, /Phone/);
  }
});

test('partial FX marks the comparison total incomplete and suppresses coverage', async () => {
  const result = await render({available: true, fx_incomplete: true, expected_12m_sgd: 100,
    holdings: [{ticker: 'TEST', currency: 'USD', payments: [{date: '2026-12-31', amount_native: 10, amount_sgd: null}]}]});
  assert.match(result.divVsBills.innerHTML, /incomplete/i);
  assert.match(result.divVsBills.innerHTML, /Bills covered<\/div><div class="value big">–/);
  assert.match(result.divVsBills.innerHTML, /ex-date/i);
  assert.doesNotMatch(result.divVsBills.innerHTML, /dividends arriving/i);
});

test('missing payday shows an unavailable amount instead of zero', async () => {
  const result = await render({available: true, expected_12m_sgd: 100,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [{date: '2026-12-31', amount_native: 100, amount_sgd: 100}]}]}, {bills: []});
  assert.match(result.divVsBills.innerHTML, /payday unavailable/i);
  assert.doesNotMatch(result.divVsBills.innerHTML, /Ex-dates by <\/div><div class="value big">0/);
});

test('payday boundary and annual bills produce the correct totals and coverage', async () => {
  const result = await render({available: true, expected_12m_sgd: 150,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [
      {date: '2027-01-01', amount_native: 100, amount_sgd: 100},
      {date: '2027-01-02', amount_native: 50, amount_sgd: 50},
    ]}]}, {next_pay_day: '2027-01-01', bills: [
      {kind: 'monthly', amount: 100},
      {kind: 'annual', amount: 150, occurrences: ['2026-12-01', '2027-12-02', '2027-12-03']},
      {kind: 'monthly', amount: 900, paid_by_cpf: true},
    ]});
  assert.match(result.divVsBills.innerHTML, /Bills a year<\/div><div class="value big">1500/);
  assert.match(result.divVsBills.innerHTML, /Bills covered<\/div><div class="value big">10%/);
  assert.match(result.divVsBills.innerHTML, /Ex-dates by 2027-01-01<\/div><div class="value big">100/);
});

test('bills-a-year breakdown is folded, sorted, and excludes CPF bills', async () => {
  const result = await render({available: true, expected_12m_sgd: 162,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [
      {date: '2026-12-31', amount_native: 100, amount_sgd: 100},
    ]}]}, {next_pay_day: '2027-01-01', bills: [
      {kind: 'monthly', amount: 10, name: 'Phone'},
      {kind: 'annual', amount: 150, name: 'Insurance', cadence: 'quarterly',
        occurrences: ['2027-01-01', '2027-04-01', '2025-01-01']},
      {kind: 'monthly', amount: 100, name: 'Rent share'},
      {kind: 'monthly', amount: 900, name: 'CPF bill', paid_by_cpf: true},
      {kind: 'card', amount: 500, name: 'Card bill'},
    ]});
  const html = result.divVsBills.innerHTML;
  assert.match(html, /Bills a year<\/div><div class="value big">1620/);
  assert.match(html, /<details class="explain"><summary><span>What makes up 1620 a year\?<\/span><\/summary>/);
  assert.doesNotMatch(html, /<details class="explain" open/);
  assert.doesNotMatch(html, /CPF bill/);
  assert.doesNotMatch(html, /Card bill/);
  const rent = html.indexOf('Rent share'), insurance = html.indexOf('Insurance'), phone = html.indexOf('Phone');
  assert.ok(rent >= 0 && insurance > rent && phone > insurance, 'breakdown sorted desc by annual amount');
  assert.match(html, /Rent share/);
  assert.match(html, /1200/);
  assert.match(html, /300/);
  assert.match(html, /120/);
});

test('breakdown groups bills into cards with reconciling group totals', async () => {
  const result = await render({available: true, expected_12m_sgd: 100,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [
      {date: '2026-12-31', amount_native: 100, amount_sgd: 100},
    ]}]}, {next_pay_day: '2027-01-01', bills: [
      {kind: 'monthly', amount: 100, name: 'Parent plan', group: 'Family support'},
      {kind: 'monthly', amount: 10, name: 'Parent fibre', group: 'Family support'},
      {kind: 'monthly', amount: 50, name: 'Own insurance', group: 'Insurance'},
    ]});
  const html = result.divVsBills.innerHTML;
  // Group cards: biggest group first, group total = its rows' annual sum.
  assert.match(html, /Family support/);
  assert.match(html, /Insurance/);
  assert.ok(html.indexOf('Family support') < html.indexOf('Insurance'));
  assert.match(html, /1320/); // 1200 + 120
  assert.match(html, /600/);  // insurance group
  assert.match(html, /1920/); // grand total
});

test('stat labels wrap instead of clipping, spending note folded, no duplicate bills tile', () => {
  const css = fs.readFileSync(path.join(__dirname, '../hermes/webui/networth/app.css'), 'utf8');
  assert.doesNotMatch(css, /\.stat \.label \{[^}]*white-space: nowrap/);
  assert.match(src, /<details class="explain"><summary>About these totals<\/summary>/);
  assert.equal((src.match(/Bills covered/g) || []).length, 1);
  assert.equal((src.match(/\$\{annualBillsDetails\(plan\)\}/g) || []).length, 1);
});

test('transactions sit below commitments and investments on Spending', () => {
  const tx = src.indexOf('<h2>${esc(listName)}</h2>');
  assert.ok(tx > src.indexOf('<h2>Commitments</h2>'), 'transactions below commitments');
  assert.ok(tx > src.indexOf('<h2>Put into investments</h2>'), 'transactions below investments');
  assert.match(src, /id="pgPrev"/);
  assert.match(src, /id="pgNext"/);
});

test('dividends vs bills lives on Insights, big bills-a-year hero gone from Calendar', () => {
  const plan = src.slice(src.indexOf('async function viewPlan('), src.indexOf('/* ---------- Insights'));
  const insights = src.slice(src.indexOf('async function viewInsights('), src.indexOf('/* ---------- More'));
  assert.match(insights, /id="divVsBills"/);
  assert.doesNotMatch(plan, /id="divVsBills"/);
  assert.doesNotMatch(plan, /Bills in a year/);
  assert.doesNotMatch(src, /id="divRecv"/);
  assert.match(plan, /id="combinedCal"/);
  assert.match(plan, /fillCombinedCalendar\(\)/);
  assert.match(insights, /fillCombinedCalendar\(\)/);
});

test('bills-a-year tile keeps the monthly average', async () => {
  const result = await render({available: true, expected_12m_sgd: 150,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [
      {date: '2026-12-31', amount_native: 100, amount_sgd: 100}]}]},
    {next_pay_day: '2027-01-01', bills: [{kind: 'monthly', amount: 100}]});
  assert.match(result.divVsBills.innerHTML, /about 100 a month · incl\. rent share/);
});

test('breakdown rows always span two lines: name plus amount, then detail', async () => {
  const result = await render({available: true, expected_12m_sgd: 162,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [
      {date: '2026-12-31', amount_native: 100, amount_sgd: 100}]}]},
    {next_pay_day: '2027-01-01', bills: [
      {kind: 'monthly', amount: 10, name: 'Phone'},
      {kind: 'monthly', amount: 100, name: 'Rent share'},
    ]});
  const html = result.divVsBills.innerHTML;
  assert.match(html, /<dt>Rent share<\/dt><dd>1200<\/dd><dt class="bd-detail">100 × 12<\/dt><dd><\/dd>/);
  assert.equal((html.match(/<dt class="bd-detail">/g) || []).length, 2, 'every bill row has a detail line');
});

test('combined calendar is chronological after today, one month at a time', async () => {
  const result = await render({available: true, expected_12m_sgd: 30,
    holdings: [{ticker: 'TEST', name: 'Test Co', currency: 'SGD', payments: [
      {date: '2026-12-05', amount_native: 10, amount_sgd: 10},
      {date: '2027-02-01', amount_native: 20, amount_sgd: 20},
    ]}]}, {next_pay_day: '2027-01-01', horizon_label: 'pay day', bills: [
      {kind: 'monthly', amount: 50, name: 'Phone', due: '2027-01-10', cadence: 'monthly'},
      {kind: 'annual', amount: 300, name: 'Insurance', due: '2026-12-20', cadence: 'annual',
        occurrences: ['2026-12-20', '2027-12-20']},
      {kind: 'annual', amount: 75, name: 'Past bill', due: '2026-11-15', cadence: 'annual',
        occurrences: ['2026-11-15']},
      {kind: 'loan', amount: 1000, name: 'Car payoff', due: '2026-11-01', overdue: true},
      {kind: 'card', amount: 200, name: 'Card', due: '2026-12-15'},
    ], card_fees: [
      {name: 'Test Card annual fee', amount: 80, amount_native: 300, currency: 'MYR',
        due: '2026-12-28', occurrences: ['2026-12-28', '2027-12-28'], statement_day: 28},
    ]});
  const html = result.combinedCal.innerHTML;
  const order = ['Car payoff', 'Test Co', 'Card', 'Insurance', 'Test Card annual fee', 'Pay day', 'Phone'];
  const at = order.map((n) => html.indexOf(n));
  assert.ok(at.every((i) => i >= 0), 'all coming events listed');
  assert.deepEqual(at, [...at].sort((a, b) => a - b), 'chronological, overdue first');
  assert.ok(html.indexOf('2027-02-01') > html.indexOf('Phone') || html.lastIndexOf('Test Co') > html.indexOf('Phone'),
    'later dividend ex-date after January bill');
  assert.doesNotMatch(html, /Past bill/, 'past non-overdue bills excluded');
  assert.doesNotMatch(html, /2027-12-20/, 'occurrences beyond 12 months excluded');
  assert.equal(result.pages.length, 4, 'overdue and three months');
  assert.match(result.pages[1], /<button class="icon-btn"  aria-label="Previous month">/);
  assert.match(result.pages[2], /<div class="d">1<\/div><\/div>|Pay day/);
  assert.doesNotMatch(result.pages[1], /Phone/, 'a January bill is not on the December page');
  assert.match(html, /Dividend ex-date/);
  assert.match(html, /Test Card annual fee<\/span><span class="sub wrapok">Annual fee · statement out 28th/,
    'card fee listed as a bill on its statement-out date');
});

test('calendar hides not-mine bills and says which dividend date is which', async () => {
  const result = await render({available: true, expected_12m_sgd: 10,
    holdings: [{ticker: 'TEST', name: 'Test Co', currency: 'SGD', payments: [
      {date: '2027-01-10', pay_date: '2027-01-31', amount_native: 10, amount_sgd: 10, announced: true},
      {date: '2027-04-10', amount_native: 10, amount_sgd: 10, announced: false},
    ]}]}, {next_pay_day: '2027-02-01', horizon_label: 'pay day', bills: [
      {kind: 'monthly', amount: 9, name: 'Utility bill', due: '2027-01-05', cadence: 'monthly', handling: 'not-mine'},
      {kind: 'monthly', amount: 50, name: 'Phone', due: '2027-01-12', cadence: 'monthly', handling: 'manual-pay'},
    ]});
  const html = result.combinedCal.innerHTML;
  assert.doesNotMatch(html, /Utility bill/, 'not-mine bill hidden from calendar');
  assert.match(html, /Phone/);
  assert.match(html, /· Dividend ex-date/);
  assert.equal((html.match(/· Dividend payment/g) || []).length, 1,
    'only the announced cycle gets a payment row');
});

test('tab switch during refresh renders from cache without waiting for the refresh', async () => {
  const src2 = src.slice(src.indexOf('const store ='), src.indexOf('/* ---------- editing'));
  const driver = `
    ;(async () => {
      store.networth = {rows: []}; store.summary = {};
      let release; store.loading = new Promise((r) => {release = r;});
      const race = (p) => Promise.race([p.then(() => 'done'),
        new Promise((r) => setTimeout(() => r('blocked'), 30))]);
      const nonForced = await race(loadCore(false));
      const forced = await race(loadCore(true));
      store.networth = null; store.summary = null;
      const noCache = await race(loadCore(false));
      release();
      return {nonForced, forced, noCache};
    })()`;
  const result = await vm.runInNewContext(src2 + driver, {
    API: '/api', fetch: async () => { throw new Error('must not fetch'); },
    setReloading: () => {}, setTimeout,
  });
  assert.equal(result.nonForced, 'done', 'cached non-forced load must not wait for in-flight refresh');
  assert.equal(result.forced, 'blocked', 'forced refresh still joins the in-flight refresh');
  assert.equal(result.noCache, 'blocked', 'no-cache load still waits for data');
});

async function data(driver, ctx = {}) {
  const src2 = src.slice(src.indexOf('const store ='), src.indexOf('/* ---------- editing'));
  const saved = {};
  return vm.runInNewContext(src2 + ';(async () => {' + driver + '})()', {
    API: '/api', setReloading: () => {}, clearTimeout: () => {}, setTimeout: () => 0, window: {scrollY: 0, scrollTo: () => {}},
    document: {hidden: false, activeElement: null}, $: () => ({hidden: true, dataset: {}}), Date, navigator: {onLine: true},
    esc: (x) => x, fmtStamp: (x) => 'at ' + x,
    pref: {get: (k, d) => saved[k] ?? d, set: (k, v) => { saved[k] = v; }}, ...ctx,
  });
}
const answer = (body, headers = {}) => ({ok: true, status: 200, type: 'basic', headers: new Headers(headers), json: async () => body});

test('an expired sign-in reloads the page once, not in a loop', async () => {
  const opened = [];
  const messages = await data(`
    const out = [];
    for (let i = 0; i < 3; i++) await loadCore(false).catch((e) => out.push(e.message));
    return out.join();`, {
    fetch: async (url, opts) => { assert.equal(opts.redirect, 'manual'); return {ok: false, type: 'opaqueredirect'}; },
    URL, location: {href: 'https://demo.example/networth/plan', replace: (u) => { opened.push(String(u)); }},
  });
  // The mark makes the worker fetch the page, so the sign-in can answer.
  assert.deepEqual(opened, ['https://demo.example/networth/plan?signin=1']);
  assert.match(messages, /sign-in expired/);
});

test('coming back to old data reads it again and redraws', async () => {
  const now = Date.now(), at = (min) => new Date(now - min * 60000).toISOString();
  const calls = [];
  let timers = 0, served = at(30);
  const ctx = {
    setTimeout: () => { timers++; return 1; },
    fetch: async (url) => { calls.push(url); return answer({generated_at: served}); },
    route: async () => { calls.push('route'); },
  };
  const run = (age, more = {}) => {
    calls.length = 0; timers = 0;
    return data(`store.networth = {generated_at: "${at(age)}"}; store.summary = {}; await freshen();`, {...ctx, ...more});
  };
  await run(5);
  assert.deepEqual(calls, [], 'recent data is left alone');
  await run(50);
  assert.deepEqual(calls, ['/api/networth', '/api/summary', 'route']);
  assert.equal(timers, 1, 'server still had old data: look again once');
  served = at(0);
  await run(50);
  assert.equal(timers, 0);
  await run(50, {document: {hidden: false, activeElement: {tagName: 'INPUT'}}});
  assert.ok(!calls.includes('route'), 'never redraw while typing');
  await run(50, {document: {hidden: true}});
  assert.deepEqual(calls, []);
  const kept = await data(`store.networth = {generated_at: "${at(50)}"}; store.summary = {a: 1};
    await freshen(); return store.summary.a;`, {fetch: async () => { throw new Error('offline'); }});
  assert.equal(kept, 1, 'offline keeps the page that is there');
});

test('saved answers are shown with a notice until the server is back', async () => {
  const strip = {hidden: true, dataset: {}};
  let down = true, drawn = 0;
  const told = await data(`
    const out = [];
    await loadCore(false); out.push($('#offline').hidden, $('#offline').innerHTML);
    await reconnect(); out.push($('#offline').hidden);
    up(); await reconnect(); out.push($('#offline').hidden);
    return out;`, {
    $: (q) => q === '#offline' ? strip : {hidden: true}, up: () => { down = false; }, route: async () => { drawn++; },
    fetch: async () => answer({generated_at: 'noon'}, down ? {'X-Saved-At': '1'} : {}),
  });
  assert.equal(told[0], false);
  assert.match(told[1], /Server is offline.*Showing data from at noon/);
  assert.deepEqual([told[2], told[3]], [false, true]);
  assert.equal(drawn, 1, 'redrawn once, when the server answered');
});

test('only fresh main figures clear the offline notice', async () => {
  const strip = {hidden: true, dataset: {}};
  let mode = 'saved', timers = 0;
  const hidden = await data(`
    const out = [], look = () => out.push($('#offline').hidden);
    await loadCore(false); look();
    set('fresh page'); await getJSON('/dividends'); look();
    set('error'); await getJSON('/dividends').catch(() => {}); look();
    const before = armed(); await reconnect(); look(); out.push(armed() > before);
    set('fresh'); await reconnect(); look();
    return out;`, {
    $: (q) => q === '#offline' ? strip : {hidden: true}, route: async () => {},
    set: (m) => { mode = m; }, armed: () => timers, setTimeout: () => ++timers,
    fetch: async () => mode === 'error' ? {ok: false, status: 500, headers: new Map()}
      : answer({generated_at: 'noon'}, mode === 'saved' ? {'X-Saved-At': '1'} : {}),
  });
  assert.deepEqual([...hidden], [false, false, false, false, true, true]);
});

test('payday comparison describes ex-dates, not cash arrivals', async () => {
  const result = await render({available: true, fx_incomplete: false, expected_12m_sgd: 100,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [{date: '2026-12-31', amount_native: 100, amount_sgd: 100}]}]});
  assert.match(result.divVsBills.innerHTML, /ex-date/i);
  assert.doesNotMatch(result.divVsBills.innerHTML, /dividends arriving/i);
});

test('dividend forecast bars reveal their amount on tap (mobile has no hover)', async () => {
  const fnSrc = src.slice(src.indexOf('function dividendTaxNote'), src.indexOf('function annualBillsBreakdown('));
  const makeBar = () => {
    const classes = new Set(['div-bar']);
    return {dataset: {}, _on: {},
      classList: {contains: (c) => classes.has(c), add: (c) => classes.add(c), remove: (c) => classes.delete(c)},
      addEventListener(ev, fn) { this._on[ev] = fn; },
      click() { this._on.click && this._on.click(); }};
  };
  const el = {_html: '', bars: null,
    get innerHTML() { return this._html; },
    set innerHTML(v) { this._html = v; this.bars = null; },
    querySelectorAll(sel) {
      if (!this.bars) {
        const n = (this._html.match(/class="div-bar[" ]/g) || []).length;
        this.bars = Array.from({length: n}, makeBar);
      }
      return sel.includes('.on') ? this.bars.filter((b) => b.classList.contains('on')) : this.bars;
    }};
  const context = {
    fromNett: () => false, fetchDividends: async () => ({available: true, expected_12m_sgd: 300, as_of: '2026-12-01',
      monthly: [{month: '2026-12', amount_sgd: 100}, {month: '2027-01', amount_sgd: 200}],
      holdings: []}),
    document: {getElementById: () => el},
    esc: (x) => String(x), money: (x) => String(x), mhtml: (x) => String(x),
    fmtDate: (x) => x || '', dividendTaxNote: () => '',
    MONTHS: Array(12).fill('Jan'),
    $$: (s, root) => [...root.querySelectorAll(s)],
  };
  await vm.runInNewContext(fnSrc + '\nfillDividendCard()', context);
  assert.match(el.innerHTML, /<span class="amt">200<\/span>/, 'each bar carries its amount label');
  assert.ok(el.bars && el.bars.length >= 12, 'bars wired after render');
  el.bars[1].click();
  assert.ok(el.bars[1].classList.contains('on'), 'tapped bar shows its amount');
  assert.ok(!el.bars[0].classList.contains('on'), 'only one bar shows its amount');
  el.bars[2].click();
  assert.ok(el.bars[2].classList.contains('on') && !el.bars[1].classList.contains('on'),
    'tapping another bar moves the amount');
  el.bars[2].click();
  assert.ok(!el.bars[2].classList.contains('on'), 'tapping the same bar again hides the amount');
  const css = fs.readFileSync(path.join(__dirname, '../hermes/webui/networth/app.css'), 'utf8');
  assert.match(css, /\.div-bar \.amt \{[^}]*display: none/, 'amount hidden until tapped');
  assert.match(css, /\.div-bar\.on \.amt \{[^}]*display: block/, 'amount visible on tapped bar');
});

test('a paid date leaves the calendar and a closing statement is not worded as a bill', async () => {
  const {combinedCal} = await render({available: false}, {next_pay_day: '2027-01-01', bills: [
    {kind: 'monthly', cadence: 'monthly', amount: 10, name: 'Radio', due: '2027-01-02', paid_due: '2026-12-02'},
    {kind: 'annual', cadence: 'annual', amount: 90, name: 'Cover', due: '2027-12-03',
      occurrences: ['2026-12-03'], paid_due: '2026-12-03'},
    {kind: 'card', cadence: 'monthly', amount: 55, name: 'Demo card', due: '2026-12-04'}]});
  const html = combinedCal.innerHTML;
  assert.match(html, /Radio/);
  assert.doesNotMatch(html, /Cover/);
  assert.match(html, /Statement closes 2026-12-04/);
  assert.match(html, /55<span class="sub">so far<\/span>/);
});

test("figures from Nett's own server speak of payment days, and name every cadence", async () => {
  const data = {available: true, expected_12m_sgd: 100, holdings: [{ticker: 'TEST', currency: 'SGD', payments: [{date: '2026-12-31', amount_native: 100, amount_sgd: 100}]}]};
  const plan = {next_pay_day: '2027-01-01', bills: ['weekly', 'once', 'annual'].map((cadence) => ({kind: 'monthly', amount: 10, name: 'Bill', due: '2026-12-10', cadence}))};
  const nett = await render(data, plan, {home_currency: 'SGD'}), all = nett.divVsBills.innerHTML + nett.combinedCal.innerHTML;
  assert.match(all, /Dividends by 2027-01-01/);
  assert.match(all, /Dividend expected/);
  assert.doesNotMatch(all, /ex-date|US tax/i);
  assert.match((await render(data, plan)).combinedCal.innerHTML, /Dividend ex-date/);
  for (const text of ['Weekly', 'Once', 'Yearly']) assert.ok(all.includes(text), text);
});
