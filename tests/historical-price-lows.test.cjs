const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const root = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'btc-risk-engine.js'), 'utf8');
function extract(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1);
  const body = source.indexOf('{', start);
  let depth = 0;
  for (let i = body; i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}') depth--;
    if (!depth) return source.slice(start, i + 1);
  }
  throw new Error(`Unclosed function: ${name}`);
}
const findLows = new Function(`${extract('findHistoricalClosingLows')}; return findHistoricalClosingLows;`)();

test('a period selects its lowest close and retains the risk reading from that date', () => {
  const points = Array.from({ length: 301 }, (_, i) => ({ date: String(i), price: 100, riskCombo: 0.5 }));
  points[30].riskCombo = 0.9;
  points[250].riskCombo = 0.8;
  points[100] = { date: 'price-low', price: 50, riskCombo: 0.4 };
  points[150] = { date: 'risk-low', price: 60, riskCombo: 0.1 };
  const lows = findLows(points);
  assert.equal(lows.length, 1);
  assert.deepEqual(lows[0], { ...points[100], _idx: 100 });
  points[101] = { date: 'tied-price-low', price: 50, riskCombo: 0.3 };
  assert.equal(findLows(points)[0]._idx, 100, 'ties use the first closing low');
  points[150].riskCombo = 0.5;
  points[101].riskCombo = 0.5;
  assert.deepEqual(findLows(points), [], 'periods still need an accumulation reading');
});

test('2018–2019 uses the December price low instead of the February risk low', () => {
  const constants = source.match(/const GENESIS =[^]*?const FAIR_VALUE_PROJECTION_END_MS = Date\.UTC\(2040, 11, 1\);/)[0];
  const buildDataset = new Function(`${constants}\n${['buildDataset', 'normCdf', 'structuralRiskForResidual'].map(extract).join('\n')}\nreturn buildDataset;`)();
  const rows = fs.readFileSync(path.join(root, 'data.csv'), 'utf8').trim().split('\n').slice(1)
    .map(row => { const [date, price] = row.split(','); return [date, Number(price)]; })
    .filter(([date]) => date <= '2025-12-31');
  const points = buildDataset(rows).pts;
  const low = findLows(points).find(point => point.date >= '2018-01-01' && point.date < '2019-07-01');
  assert.ok(low);
  assert.equal(low.date, '2018-12-15');
  assert.equal(low.price, 3181.68);
  assert.equal(low.riskCombo, points[low._idx].riskCombo);
  assert.ok(points.find(point => point.date === '2019-02-07').riskCombo < low.riskCombo);
});
