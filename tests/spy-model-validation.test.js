const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('spy-risk-metric.html', 'utf8');
const context = vm.createContext({});
function extract(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0, name);
  let i = source.indexOf('{', start), depth = 1, end = i + 1;
  while (depth && end < source.length) { if (source[end] === '{') depth++; if (source[end] === '}') depth--; end++; }
  return source.slice(start, end);
}
vm.runInContext(['upperBound', 'assignTrailingPercentiles', 'buildDataset', 'riskForCurrentPrice', 'simulateFundedDCA'].map(extract).join('\n'), context);
const rows = fs.readFileSync('data_spy.csv', 'utf8').trim().split('\n').slice(1).map(r => { const [d,p,tr] = r.split(','); return [d,+p,+tr]; });
const full = context.buildDataset(rows, {}).pts;

test('SPY historical data uses actual ETF history, consistent raw close and return index', () => {
  assert.equal(rows[0][0], '1993-01-29');
  assert.ok(Math.abs(rows[0][1] - 43.9375) < 0.00001);
  assert.equal(rows[0][2], 100);
  assert.ok(rows.every((p, i) => p[1] > 0 && p[2] > 0 && (!i || p[0] > rows[i-1][0])));
  const march = rows.find(r => r[0] === '2020-03-23');
  assert.ok(Math.abs(march[1] - 222.95) < 0.01);
  // Dividend reinvestment must increase cumulative return relative to raw prices.
  const last = rows[rows.length-1];
  assert.ok(last[2] / rows[0][2] > last[1] / rows[0][1]);
});

test('all completed and midweek historical prefixes reproduce the same signal', () => {
  for (const date of ['1996-12-03','2000-03-10','2020-03-23','2020-03-25','2020-03-27','2026-09-02','2026-09-04']) {
    const index = rows.findIndex(r => r[0] === date);
    const prefix = context.buildDataset(rows.slice(0,index+1), {}).pts.at(-1);
    assert.equal(prefix.riskCombo, full[index].riskCombo, date);
    assert.equal(prefix.ma200W, full[index].ma200W, date);
    assert.ok(prefix.signalWeekMs < prefix.ms);
  }
});

test('first 200 weeks are marked warmup, not eligible for model allocation', () => {
  assert.equal(full[0].modelWarmup, true);
  const first = full.find(p => !p.modelWarmup);
  assert.ok(first.date >= '1996-11-01');
  assert.ok(Number.isFinite(first.riskCombo));
});

function historicEventRows(raw) {
  const model = context.buildDataset(raw, {});
  const before = JSON.stringify(model);
  const rendered = [];
  const document = {
    getElementById: () => ({ appendChild: row => rendered.push(row.innerHTML) }),
    createElement: () => ({}),
  };
  const tableStart = source.indexOf('  // Historical Market Bottoms');
  const tableEnd = source.indexOf('  // Zoom/pan state', tableStart);
  assert.ok(tableStart >= 0 && tableEnd > tableStart);
  vm.runInNewContext(source.slice(tableStart, tableEnd), {
    ...model, n: model.pts.length, last: model.pts.at(-1), document,
    riskForCurrentPrice: context.riskForCurrentPrice,
    riskTextColor: risk => `score-${risk.toFixed(3)}`,
    vixColor: () => 'gray',
  });
  assert.equal(JSON.stringify(model), before, 'event display must not change weekly signals or backtest inputs');
  return rendered.map(html => ({
    html,
    cells: [...html.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map(match => match[1].replace(/<[^>]*>/g, '')),
  }));
}

test('historic event risk and color reflect the listed closing price, not the prior weekly close', () => {
  const events = historicEventRows(rows);
  for (const [date, expected] of [['2020-03-16', '0.183'], ['2020-03-23', '0.114'], ['2026-11-20', '0.505']]) {
    const event = events.find(row => row.cells[0] === date);
    assert.ok(event, date);
    assert.equal(event.cells[3], expected, date);
    assert.ok(event.html.includes(`color:score-${expected}`), `${date} risk color`);
    assert.notEqual(event.cells[3], full.find(point => point.date === date).riskCombo.toFixed(3));
  }
});

test('historic event close risk is unchanged by later observations', () => {
  const events = historicEventRows(rows);
  // Monday, Thursday, and Friday cover both midweek and completed-week prefixes.
  for (const date of ['2008-11-20', '2020-03-23', '2026-03-27']) {
    const prefix = rows.slice(0, rows.findIndex(row => row[0] === date) + 1);
    const event = historicEventRows(prefix).find(row => row.cells[0] === date);
    const fullEvent = events.find(row => row.cells[0] === date);
    assert.equal(event.cells[3], fullEvent.cells[3], date);
  }
});

function point(date, tr, priorRisk, currentRisk = 0) {
  return { date, totalReturnIndex: tr, price: 100, executionRisk: priorRisk, riskCombo: currentRisk };
}
test('equal funding and cash limits prevent borrowing; skipped cash is retained', () => {
  const p = [point('2020-01-01',100,0.9),point('2020-02-01',100,0.1),point('2020-03-01',110,0.9)];
  const r = context.simulateFundedDCA(p,[0,1,2],100,0.5,'linear');
  assert.equal(r.totalInvested,300);
  assert.equal(r.trades.length,1);
  assert.equal(r.trades[0].unitValue,100);
  assert.equal(r.trades[0].usd,200); // nominal 4x request constrained to funded cash
  assert.equal(r.cash,100);
  assert.equal(r.portfolioValue,320);
  assert.equal(r.lumpSumValue,320);
  assert.ok(r.timeline.every(p => p.cash >= 0));
});
test('execution uses prior signal, and all-skipped strategy still reports funded cash', () => {
  const r = context.simulateFundedDCA([point('2020-01-01',100,0.9,0.01),point('2020-02-01',120,0.9,0.01)],[0,1],100,0.5,'linear');
  assert.equal(r.buyCount,0);
  assert.equal(r.timeline[0].risk,0.9); // chart must show the signal actually used
  assert.equal(r.strategy,'linear');
  assert.equal(r.amount,100);
  assert.equal(r.threshold,0.5);
  assert.equal(r.portfolioValue,200);
  assert.equal(r.cash,200);
  assert.ok(Math.abs(r.lumpSumValue-220)<1e-9);
});
test('fixed DCA matches benchmark exactly and counts distributions once through return index', () => {
  const p = [point('2020-01-01',100,0),point('2020-02-01',110,0)];
  const r = context.simulateFundedDCA(p,[0],100,0.5,'fixed');
  assert.ok(Math.abs(r.portfolioValue-110)<1e-9);
  assert.equal(r.portfolioValue,r.lumpSumValue);
  assert.equal(r.cash,0);
});

test('SPY risk colors switch at the displayed band boundaries', () => {
  const scale = source.match(/const SPY_RISK_ZONES = \[[\s\S]*?\n\];/);
  assert.ok(scale, 'shared SPY display scale');
  const colors = vm.createContext({});
  vm.runInContext(scale[0] + '\n' + extract('riskZoneForScore') + '\n' + extract('riskColor'), colors);
  for (const [score, name, rgb] of [
    [0, 'Generational', '91,158,209'],
    [0.099999, 'Generational', '91,158,209'],
    [0.10, 'Accumulate', '98,181,130'],
    [0.299999, 'Accumulate', '98,181,130'],
    [0.30, 'Neutral', '212,185,79'],
    [0.499999, 'Neutral', '212,185,79'],
    [0.50, 'Elevated', '217,144,72'],
    [0.749999, 'Elevated', '217,144,72'],
    [0.75, 'Caution', '213,115,80'],
    [0.899999, 'Caution', '213,115,80'],
    [0.90, 'Euphoria', '214,93,101'],
    [1, 'Euphoria', '214,93,101'],
  ]) {
    assert.equal(colors.riskZoneForScore(score).name, name);
    assert.equal(colors.riskColor(score), `rgba(${rgb},1)`);
    assert.equal(colors.riskColor(score, 0.1), `rgba(${rgb},0.1)`);
  }
});

test('live quotes update risk and price together without changing historical signals', () => {
  const elements = new Map();
  const document = { getElementById(id) {
    if (!elements.has(id)) elements.set(id, { dataset: {}, style: { setProperty() {} } });
    return elements.get(id);
  } };
  const model = context.buildDataset(rows, {});
  const last = model.pts.at(-1);
  const before = JSON.stringify(model);
  const live = vm.createContext({ document, model, last, riskGradientColor: () => 'orange', renderRiskScale: () => {} });
  vm.runInContext(extract('upperBound') + '\n' + extract('riskForCurrentPrice') + '\n' + extract('valuationFreshness') + '\n' + extract('renderForwardPE') + '\n' + extract('applyCurrentQuote') + '\nlet liveRiskContext = { last, weekly: model.weekly, price: last.price, valuation: null, timestamp: 0 };', live);
  const timestamp = last.ms / 1000 + 3600;
  assert.equal(live.applyCurrentQuote({ c: last.ma200W * 0.5, t: timestamp }), true);
  const low = Number(elements.get('vRisk').textContent);
  assert.equal(live.applyCurrentQuote({ c: last.ma200W * 1.5, t: timestamp + 60 }), true);
  assert.ok(Number(elements.get('vRisk').textContent) > low);
  assert.equal(elements.get('vRisk').dataset.risk200w, elements.get('vRisk').textContent);
  const displayedPrice = elements.get('vPrice').textContent;
  assert.equal(live.applyCurrentQuote({ c: 1, t: timestamp }), false);
  assert.equal(elements.get('vPrice').textContent, displayedPrice);
  assert.equal(JSON.stringify(model), before);
});

function valuationHarness(path, fetch = async () => { throw new Error('offline'); }) {
  const engine = fs.readFileSync(path, 'utf8');
  const elements = new Map();
  const document = { getElementById(id) {
    if (!elements.has(id)) elements.set(id, { dataset: {}, style: { setProperty() {} } });
    return elements.get(id);
  } };
  const live = vm.createContext({ document, fetch, AbortSignal, riskGradientColor: () => 'orange', renderRiskScale: () => {} });
  const start = engine.indexOf('async function loadValuation(');
  const end = engine.indexOf('function upperBound(', start);
  const quoteStart = engine.indexOf('function applyCurrentQuote(');
  const quoteEnd = engine.indexOf('// ====== MAIN ======', quoteStart);
  assert.ok(start >= 0 && end > start && quoteStart >= 0 && quoteEnd > quoteStart);
  vm.runInContext(engine.slice(start, end) + '\n' + engine.slice(quoteStart, quoteEnd) +
    '\nlet liveRiskContext; function setContext(context) { liveRiskContext = context; } function riskForCurrentPrice() { return 0.5; }', live);
  return { live, elements };
}
const decemberAnchor = { as_of: '2026-12-04', forward_12m_eps_spy: 42.32 };
const decemberNow = Date.parse('2026-12-06T12:00:00Z');
for (const path of ['spy-risk-metric.html', 'spy-risk-engine.js']) {
  test(path + ': dated current EPS and stale/invalid input suppression', () => {
    const { live, elements } = valuationHarness(path);
    live.renderForwardPE(740, decemberAnchor, decemberNow);
    const el = elements.get('vFwdPE');
    assert.equal(el.dataset.valuationStatus, 'fresh');
    assert.match(el.textContent, /17\.5×.*\$42\.32 SPY-equivalent EPS as of 2026-12-04/);
    live.renderForwardPE(740, { as_of: '2026-09-04', forward_12m_eps_spy: 39.732 }, decemberNow);
    assert.equal(el.dataset.valuationStatus, 'stale');
    assert.match(el.textContent, /unavailable.*stale EPS as of 2026-09-04/);
    assert.doesNotMatch(el.textContent, /[\d.]×|NaN|Infinity/);
    for (const value of [null, 0, -1, '', '42.32', undefined, NaN, Infinity, true]) {
      live.renderForwardPE(740, { ...decemberAnchor, forward_12m_eps_spy: value }, decemberNow);
      assert.equal(el.dataset.valuationStatus, 'invalid');
      assert.doesNotMatch(el.textContent, /[\d.]×|NaN|Infinity/);
    }
    for (const as_of of [undefined, '', '2026-11-31', '2026-12-07', 'not-a-date']) {
      live.renderForwardPE(740, { ...decemberAnchor, as_of }, decemberNow);
      assert.equal(el.dataset.valuationStatus, 'invalid');
    }
    assert.equal(live.valuationFreshness(decemberAnchor, Date.parse('2026-12-18T23:59:59Z')).status, 'fresh');
    assert.equal(live.valuationFreshness(decemberAnchor, Date.parse('2026-12-19T00:00:00Z')).status, 'stale');
    for (const price of [0, -1, NaN, Infinity]) {
      live.renderForwardPE(price, decemberAnchor, decemberNow);
      assert.match(el.textContent, /unavailable/);
      assert.doesNotMatch(el.textContent, /[\d.]×|NaN|Infinity/);
    }
  });
  test(path + ': HTTP, network, abort and JSON failures suppress P/E', async () => {
    for (const fetch of [
      async () => ({ ok: false, status: 503 }),
      async () => { throw new Error('network'); },
      async () => { throw new Error('TimeoutError'); },
      async () => ({ ok: true, json: async () => { throw new SyntaxError('bad JSON'); } }),
    ]) {
      const { live, elements } = valuationHarness(path, fetch);
      assert.equal(await live.loadValuation('/valuation.json'), null);
      live.renderForwardPE(740, null, decemberNow);
      assert.equal(elements.get('vFwdPE').dataset.valuationStatus, 'unavailable');
      assert.doesNotMatch(elements.get('vFwdPE').textContent, /[\d.]×|NaN|Infinity/);
    }
    const { live } = valuationHarness(path, async (url, options) => {
      assert.equal(options.cache, 'no-store');
      assert.ok(options.signal instanceof AbortSignal);
      return { ok: true, json: async () => decemberAnchor };
    });
    assert.equal((await live.loadValuation('/valuation.json')).forward_12m_eps_spy, 42.32);
  });
  test(path + ': pending/failed EPS does not block quote updates; late EPS uses latest price', async () => {
    const { live, elements } = valuationHarness(path);
    const last = { ms: 0, ma200W: 500, signalWeekMs: 0 };
    const context = { last, weekly: [], timestamp: 0, price: 740, valuation: undefined };
    live.setContext(context);
    let resolve;
    const pending = live.attachValuation(context, new Promise(r => { resolve = r; }));
    assert.equal(live.applyCurrentQuote({ c: 750, t: 1 }), true);
    assert.equal(elements.get('vFwdPE').dataset.valuationStatus, 'loading');
    assert.match(elements.get('vPrice').textContent, /750/);
    assert.equal(elements.get('vRisk').textContent, '0.500');
    resolve({ ...decemberAnchor, as_of: new Date().toISOString().slice(0, 10) });
    await pending;
    assert.match(elements.get('vFwdPE').textContent, /17\.7×/);
    assert.equal(live.applyCurrentQuote({ c: 760, t: 2 }), true);
    assert.match(elements.get('vFwdPE').textContent, /18\.0×/);
    await live.attachValuation(context, Promise.resolve(null));
    assert.equal(live.applyCurrentQuote({ c: 770, t: 3 }), true);
    assert.equal(elements.get('vFwdPE').dataset.valuationStatus, 'unavailable');
    assert.doesNotMatch(elements.get('vFwdPE').textContent, /[\d.]×|NaN|Infinity/);
    assert.match(elements.get('vPrice').textContent, /770/);
  });
}
