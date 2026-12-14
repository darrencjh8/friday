const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../hermes/webui/networth/app.js'), 'utf8');
const fn = src.slice(src.indexOf('function annualBillsTotal('), src.indexOf('async function viewDividends('));

async function render(data, plan = {bills: [], next_pay_day: '2027-01-01'}) {
  const elements = {divRecv: {innerHTML: 'skeleton'}, divVsBills: {innerHTML: 'skeleton'}};
  const context = {
    fetchDividends: async () => data, document: {getElementById: id => elements[id]},
    store: {summary: {plan}},
    esc: x => String(x), icon: () => '', mhtml: x => String(x), money: x => String(x),
    fmtDate: x => x || '', fmtMonth: x => x, amt: x => String(x),
    daysUntil: x => x ? (Date.parse(x) - Date.parse('2026-12-01')) / 86400000 : NaN,
    parseDate: x => new Date(x), MONTHS: Array(12).fill('Jan'),
    dividendTaxNote: () => '',
  };
  await vm.runInNewContext(fn + '\nfillDividendReceivables()', context);
  return elements;
}

test('unavailable and empty forecasts clear the comparison skeleton', async () => {
  for (const data of [{available: false}, {available: true, holdings: []}]) {
    const result = await render(data);
    assert.equal(result.divVsBills.hidden, true);
    assert.match(result.divRecv.innerHTML, /No dividend/i);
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

test('payday comparison describes ex-dates, not cash arrivals', async () => {
  const result = await render({available: true, fx_incomplete: false, expected_12m_sgd: 100,
    holdings: [{ticker: 'TEST', currency: 'SGD', payments: [{date: '2026-12-31', amount_native: 100, amount_sgd: 100}]}]});
  assert.match(result.divVsBills.innerHTML, /ex-date/i);
  assert.doesNotMatch(result.divVsBills.innerHTML, /dividends arriving/i);
});
