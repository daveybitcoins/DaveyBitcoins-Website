const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { test } = require('node:test');

const ROOT = resolve(__dirname, '..');
const ENGINE_PATH = resolve(ROOT, 'btc-risk-engine.js');
const DATA_PATH = resolve(ROOT, 'data.csv');
// Freeze the dataset before the actively revised recent-price window so daily
// market-data updates do not change these regression fixtures.
const FIXTURE_CUTOFF = '2025-12-31';
const NEXT_HALVING_ESTIMATE = Date.parse('2028-04-13T00:00:00Z');
const PROJECTION_END = Date.parse('2040-12-01T00:00:00Z');

function extractFunction(source, name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `Could not find ${name} in ${ENGINE_PATH}`);

  const bodyStart = source.indexOf('{', start);
  let depth = 0;
  for (let index = bodyStart; index < source.length; index += 1) {
    if (source[index] === '{') depth += 1;
    if (source[index] === '}') depth -= 1;
    if (depth === 0) return source.slice(start, index + 1);
  }
  throw new Error(`Could not parse ${name} in ${ENGINE_PATH}`);
}

function loadProductionModel() {
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const constants = source.match(
    /const GENESIS =[^]*?const FAIR_VALUE_PROJECTION_END_MS = Date\.UTC\(2040, 11, 1\);/,
  );
  assert.ok(constants, 'Could not load BTC risk model constants');
  const zones = source.match(/const RISK_ZONES = \[[^]*?\n\];/);
  assert.ok(zones, 'Could not load BTC risk zones');

  const functions = [
    'buildDampedFairValuePath',
    'dampedFairValueAt',
    'structuralRiskForResidual',
    'combinedRiskForResidual',
    'buildDataset',
    'normCdf',
    'dateMs',
    'priceAtRiskForDate',
    'priceAtRiskForPoint',
    'projectedRiskPriceAtDate',
    'riskZoneForScore',
    'median',
    'buildRiskBacktest',
  ].map(name => extractFunction(source, name));

  return new Function(
    `${constants[0]}\n${zones[0]}\n${functions.join('\n')}\nreturn { buildDataset, buildDampedFairValuePath, dampedFairValueAt, priceAtRiskForDate, priceAtRiskForPoint, projectedRiskPriceAtDate, structuralRiskForResidual, combinedRiskForResidual, dateMs, buildRiskBacktest };`,
  )();
}

function fixtureData() {
  return readFileSync(DATA_PATH, 'utf8')
    .trim()
    .split('\n')
    .slice(1)
    .map(row => {
      const [date, price] = row.split(',');
      return [date, Number(price)];
    })
    .filter(([date, price]) => date <= FIXTURE_CUTOFF && Number.isFinite(price));
}

function pointForDate(points, date) {
  const point = points.find(candidate => candidate.date === date);
  assert.ok(point, `Missing fixture point for ${date}`);
  return point;
}

function approximately(actual, expected, tolerance = 1e-9) {
  assert.ok(
    Math.abs(actual - expected) <= tolerance,
    `Expected ${actual} to be within ${tolerance} of ${expected}`,
  );
}

test('historical halving risk readings remain unchanged', () => {
  const { buildDataset } = loadProductionModel();
  const { pts } = buildDataset(fixtureData());
  const fixtures = {
    '2012-11-28': 0.1920494599469015,
    '2016-07-09': 0.20664905039520842,
    '2020-05-11': 0.2607545106705342,
    '2024-04-20': 0.5150876309313476,
  };

  for (const [date, expectedRisk] of Object.entries(fixtures)) {
    approximately(pointForDate(pts, date).riskCombo, expectedRisk);
  }
});

test('backtest captures a crash from an interim peak even above the entry price', () => {
  const { buildRiskBacktest } = loadProductionModel();
  const points = [
    { date: '2024-01-01', price: 100, riskCombo: 0.1 },
    { date: '2024-06-01', price: 300, riskCombo: 0.6 },
    { date: '2024-09-01', price: 150, riskCombo: 0.3 },
    { date: '2025-01-01', price: 200, riskCombo: 0.3 },
  ];
  const result = buildRiskBacktest(points).find(result => result.zone.name === 'Accumulate');
  assert.equal(result.observations, 1);
  assert.equal(result.medianReturn, 100);
  assert.equal(result.medianDrawdown, -50);
  assert.equal(buildRiskBacktest(points.slice(0, -1)).find(result => result.zone.name === 'Accumulate').observations, 0);
});

test('gold damping keeps a fixed end-2025 anchor when projection start moves', () => {
  const { buildDampedFairValuePath } = loadProductionModel();
  const start = Date.UTC(2026, 8, 7);
  const value = 150000;
  const slope = 5;
  const scenario = { marketCap: 23e12 };
  const path = buildDampedFairValuePath(start, value, slope, start + 864e5, scenario);
  const years = (start - Date.UTC(2025, 11, 31)) / 864e5 / 365.2425;
  const days = (start - Date.UTC(2009, 0, 3)) / 864e5;
  const rawGrowth = slope * Math.log((days + 1) / days);
  const terminalGrowth = Math.log1p(0.06) / 365.2425;
  const threshold = 23e12 * Math.pow(1.052, years);
  const expected = value * Math.exp(terminalGrowth + (rawGrowth - terminalGrowth) /
    (1 + Math.pow(value * 20.8e6 / threshold, 2)));
  approximately(path[1].value, expected, 1e-9);
});

test('momentum baseline contains exactly the prior 1,460 observations', () => {
  const { buildDataset } = loadProductionModel();
  const { pts } = buildDataset(fixtureData());
  const point = pts.at(-1);
  const pointIndex = pts.length - 1;
  const priorWindow = pts.slice(pointIndex - 1460, pointIndex);
  const expectedMean = priorWindow.reduce((sum, candidate) => sum + candidate.residual, 0) / 1460;
  const expectedVariance = Math.max(
    0.0001,
    priorWindow.reduce((sum, candidate) => sum + candidate.residual ** 2, 0) / 1460 - expectedMean ** 2,
  );

  approximately(point.rollMean, expectedMean, 1e-12);
  approximately(point.rollStd, Math.sqrt(expectedVariance), 1e-12);
});

test('next-halving price-at-risk fixture remains deterministic', () => {
  const { buildDataset, priceAtRiskForDate } = loadProductionModel();
  const { pts, slope, intercept } = buildDataset(fixtureData());
  const last = pts.at(-1);
  const priceAtHalfRisk = priceAtRiskForDate(
    NEXT_HALVING_ESTIMATE,
    slope,
    intercept,
    last.rollMean,
    last.rollStd,
    0.5,
  );

  approximately(priceAtHalfRisk, 201654.91385283033, 0.01);
});

test('forecast path, tooltip lookup, and projection dates agree', () => {
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const {
    buildDataset,
    buildDampedFairValuePath,
    dampedFairValueAt,
    dateMs,
  } = loadProductionModel();
  const { pts, slope } = buildDataset(fixtureData());
  const last = pts.at(-1);
  const path = buildDampedFairValuePath(
    dateMs(last.date),
    last.trendPrice,
    slope,
    PROJECTION_END,
      { marketCap: 23e12 },
  );
  const dateIndex = Math.round((NEXT_HALVING_ESTIMATE - path[0].ms) / 864e5);

  approximately(path[dateIndex].value, 250117.36277442117, 0.01);
  approximately(
    dampedFairValueAt(path, NEXT_HALVING_ESTIMATE),
    path[dateIndex].value,
    1e-9,
  );

  assert.match(source, /dampedFairValueAt\(dampedFairValuePath,\s*futureMs\)/);
  assert.match(source, /dampedFairValueAt\(dampedFairValuePath,\s*hoverMs\)/);
  assert.match(source, /for\(let i=0;i<dampedFairValuePath\.length;i\+\+\)/);

  const scenarioValues = [15e12, 23e12, 31e12].map(marketCap =>
    buildDampedFairValuePath(
      dateMs(last.date),
      last.trendPrice,
      slope,
      PROJECTION_END,
      { marketCap },
    ).at(-1).value,
  );
  assert.ok(scenarioValues[0] < scenarioValues[1]);
  assert.ok(scenarioValues[1] < scenarioValues[2]);
  assert.match(source, /data-fair-value-scenario/);
  assert.match(source, /renderFairValueProjectionTable\(\);\s*renderPriceChart\(\);/);
});

test('projected risk bands remain ordered around their independent 0.50-risk path', () => {
  const {
    buildDataset,
    buildDampedFairValuePath,
    dampedFairValueAt,
    priceAtRiskForDate,
    priceAtRiskForPoint,
    projectedRiskPriceAtDate,
    dateMs,
  } = loadProductionModel();
  const { pts, slope, intercept } = buildDataset(fixtureData());
  const last = pts.at(-1);
  const currentHalfRiskPrice = priceAtRiskForDate(
    dateMs(last.date),
    slope,
    intercept,
    last.rollMean,
    last.rollStd,
    0.50,
  );
  const path = buildDampedFairValuePath(
    dateMs(last.date),
    currentHalfRiskPrice,
    slope,
    PROJECTION_END,
    { marketCap: 23e12 },
  );
  const levels = [0.005, 0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90];
  const prices = levels.map(risk =>
    projectedRiskPriceAtDate(
      PROJECTION_END,
      path,
      slope,
      intercept,
      last.rollMean,
      last.rollStd,
      risk,
    ),
  );

  assert.ok(prices.every((price, i) => price > (prices[i-1] || 0)));
  approximately(prices[levels.indexOf(0.50)], dampedFairValueAt(path, PROJECTION_END), 1e-9);
  for (const risk of levels) {
    approximately(
      priceAtRiskForPoint(last, risk),
      priceAtRiskForDate(
        dateMs(last.date),
        slope,
        intercept,
        last.rollMean,
        last.rollStd,
        risk,
      ),
      1e-9,
    );
    approximately(
      projectedRiskPriceAtDate(
        dateMs(last.date),
        path,
        slope,
        intercept,
        last.rollMean,
        last.rollStd,
        risk,
      ),
      priceAtRiskForDate(
        dateMs(last.date),
        slope,
        intercept,
        last.rollMean,
        last.rollStd,
        risk,
      ),
      1e-9,
    );
  }
  const source = readFileSync(ENGINE_PATH, 'utf8');
  assert.match(source, /projectedRiskBoundaries/);
  assert.match(source, /Fair value: \$/);
  assert.match(source, /riskLevelLabel\(risk\)/);
  assert.match(source, /if\(riskLabel\) riskLabel\.textContent=''/);
  const pageSource = readFileSync(
    resolve(ROOT, 'next-site/src/app/risk-metric/page.tsx'),
    'utf8',
  );
  assert.match(pageSource, /className="tt-risk-label"/);
  assert.doesNotMatch(source, /fillText\('RISK '/);
  assert.doesNotMatch(source, /fillText\([^\n]*FAIR VALUE/);
  assert.doesNotMatch(source, /if\(risk===0\.50\) return/);
  assert.match(source, /const currentHalfRiskPrice = priceAtRiskForDate/);
  assert.match(source, /let dampedFairValuePath = buildDampedFairValuePath\(\s*lastDateMs,\s*last\.trendPrice,\s*slope/);
  assert.match(source, /let dampedRiskCenterPath = buildDampedFairValuePath\(\s*lastDateMs,\s*currentHalfRiskPrice,\s*slope/);
  assert.match(source, /hoverMs,dampedRiskCenterPath,slope,intercept/);
  assert.doesNotMatch(source, /HISTORICAL_RISK_BAND_DAYS/);
  assert.doesNotMatch(source, /historicalBandStartIndex/);
  assert.doesNotMatch(source, /yOf\(priceAtRiskForPoint\(pts\[i\],risk\)\)/);
  assert.doesNotMatch(source, /smoothHistoricalRiskBandPriceAtDate/);
  assert.match(source, /bandRows\(risk => priceAtRiskForPoint\(p, risk\)\)/);
  assert.doesNotMatch(source, /ctx\.strokeStyle=tc\.regressionLine/);
  assert.match(source, /const ZONE_BOUNDARIES = RISK_ZONES\.slice/);
  assert.match(source, /const DISPLAY_RISK_BOUNDARIES = \[\.\.\.PROJECTED_RISK_BOUNDARIES\]\.reverse/);

  assert.match(source, /Actual risk/);
  assert.match(source, /name: 'Generational', min: 0\.00, max: 0\.10/);
  assert.match(source, /name: 'Euphoria', min: 0\.90, max: 1\.00/);
  assert.doesNotMatch(source, /Auto-refresh BTC price every 60 seconds/);
  assert.match(source, /refreshRiskSnapshot/);
});

test('risk-price inversion reproduces the production combined score', () => {
  const {
    buildDataset,
    combinedRiskForResidual,
    priceAtRiskForPoint,
  } = loadProductionModel();
  const { pts } = buildDataset(fixtureData());
  const point = pts.at(-1);

  for (const risk of [0.005, 0.01, 0.05, 0.20, 0.50, 0.80, 0.99]) {
    const price = priceAtRiskForPoint(point, risk);
    const residual = Math.log10(price) - point.regLogPrice;
    approximately(
      combinedRiskForResidual(residual, point.logDays, point.rollMean, point.rollStd),
      risk,
      1e-9,
    );
  }
});


test('price-chart fills cover every risk zone with matching boundaries and colors', () => {
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const zones = source.match(/const RISK_ZONES = \[[^]*?const DISPLAY_RISK_BOUNDARIES = [^;]+;/)[0];
  const fills = source.match(/const projectedZones=RISK_ZONES\.map[^]*?\}\)\);/)[0];
  const actual = new Function(`${zones}
const riskColor = risk => risk;
${fills}
return projectedZones.map(({lower, upper, color}) => [
  PROJECTED_RISK_BOUNDARIES[lower], PROJECTED_RISK_BOUNDARIES[upper], color
]);`)();
  assert.deepEqual(actual, [
    [undefined, 0.10, 0.05],
    [0.10, 0.25, 0.20],
    [0.25, 0.50, 0.40],
    [0.50, 0.75, 0.60],
    [0.75, 0.90, 0.80],
    [0.90, undefined, 0.95],
  ]);
});


test('risk names and colors change together at every shared boundary', () => {
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const zones = source.match(/const RISK_ZONES = \[[^]*?\n\];/)[0];
  const { classify, color } = new Function(`${zones}
${extractFunction(source, 'riskZoneForScore')}
${extractFunction(source, 'riskColor')}
return { classify: riskZoneForScore, color: riskColor };`)();
  const cases = [[0, 'Generational'], [0.1, 'Accumulate'], [0.25, 'Neutral'], [0.5, 'Elevated'], [0.75, 'Caution'], [0.9, 'Euphoria']];
  cases.forEach(([risk, name], index) => {
    assert.equal(classify(risk).name, name);
    assert.equal(classify(risk + 0.001).name, name);
    assert.equal(color(risk), color(risk + 0.001));
    if (index) {
      assert.equal(classify(risk - 0.001).name, cases[index - 1][1]);
      assert.notEqual(color(risk), color(risk - 0.001));
    }
  });
  assert.equal(classify(0.2499).name, 'Accumulate');
  assert.equal(classify(1).name, 'Euphoria');
});

test('latest historical low uses the daily close and its model risk', () => {
  const model = loadProductionModel();
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const findLow = new Function('data', 'dateMs', `
    ${extractFunction(source, 'findLatest52WeekClosingLow')}
    return findLatest52WeekClosingLow(data);
  `);
  const daily = readFileSync(DATA_PATH, 'utf8').trim().split('\n').slice(1)
    .map(row => { const [date, price] = row.split(','); return [date, Number(price)]; });
  const pts = model.buildDataset(daily).pts;
  const lastMs = model.dateMs(pts.at(-1).date);
  const expected = pts.filter(p => model.dateMs(p.date) >= lastMs - 364 * 864e5)
    .reduce((low, p) => p.price <= low.price ? p : low);
  const low = findLow(pts, model.dateMs);
  assert.equal(low.date, expected.date);
  assert.equal(low.price, expected.price);
  assert.equal(low.riskCombo, expected.riskCombo);
  assert.ok(source.indexOf('const dailyClosePoints = buildDataset(rawData).pts;') <
    source.indexOf('const live = await fetchLivePrice(rawData);'));
  assert.match(source, /const pts = dailyClosePoints;/);
  assert.ok(!source.includes('observedIntradayLow'));
  assert.ok(!source.includes('Live quote · provisional'));
});

test('band prices use the historical calibration and respect the momentum warm-up', () => {
  const { buildDataset, priceAtRiskForPoint } = loadProductionModel();
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const ready = new Function('const MIN_REGRESSION_OBSERVATIONS = 30; ' +
    extractFunction(source, 'hasMomentumHistory') + '; return hasMomentumHistory;')();
  assert.equal(ready(150), false);
  assert.equal(ready(151), true);
  const raw = fixtureData();
  const date = '2022-11-21';
  const asOf = buildDataset(raw.filter(([d]) => d <= date)).pts.at(-1);
  const point = pointForDate(buildDataset(raw).pts, date);
  for (const risk of [0.005, 0.01, 0.05, 0.10, 0.90]) {
    approximately(priceAtRiskForPoint(point, risk), priceAtRiskForPoint(asOf, risk));
  }
  approximately(priceAtRiskForPoint(point, 0.10), 20958.90, 0.01);
  const label = new Function(extractFunction(source, 'riskLevelLabel') + ';return riskLevelLabel;')();
  assert.deepEqual([0.005, 0.01, 0.05, 0.1].map(label), ['0.005', '0.01', '0.05', '0.10']);
});

test('price and oscillator draw every observation through the end of a full or zoomed range', () => {
  const source = readFileSync(ENGINE_PATH, 'utf8');
  const pts = Array.from({ length: 5982 }, (_, i) => ({ price: i + 1, riskCombo: (i % 3) / 3 }));
  const draw = new Function('pts', 'riskZoneForScore', 'riskColor',
    extractFunction(source, 'drawHistory') + '; return drawHistory;')(pts, r => ({ color: String(r) }), String);
  for (const [start, end] of [[0, 5981], [5, 5301], [5951, 5981]]) {
    for (const key of ['price', 'riskCombo']) {
      const points = [];
      const ctx = { save() {}, restore() {}, stroke() {}, beginPath() {}, moveTo() {}, lineTo(x, y) { points.push([x, y]); } };
      draw(ctx, start, end, i => i, value => value, key, 1, 1);
      assert.equal(points.length, end - start);
      assert.deepEqual(points.at(-1), [end, pts[end][key]]);
    }
  }
});
