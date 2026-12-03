const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
for (const script of ['js/app.js', 'ema-scanner-engine.js']) {
 test(`${script}: recovered history preserves zeros and missing observations`, () => {
  const source = fs.readFileSync(script, 'utf8');
  const context = {document:{addEventListener(){}},window:{addEventListener(){}},console,setInterval(){}};
  vm.createContext(context);
  vm.runInContext(source.slice(0, source.indexOf('    // === START ===')) + '\n globalThis.parse = parseBreadthHistory; })();', context);
  const archive = context.parse(fs.readFileSync('data/breadth_history.csv','utf8'));
  assert.equal(archive.length,4972);
  assert.equal(archive[0].date,'2006-12-29');
  assert.equal(archive.at(-1).date,'2026-09-08');
  assert.equal(archive[0].values[0],0);
  const current = context.parse(fs.readFileSync('data/breadth_top300_history.csv','utf8'));
  assert.equal(current[0].values[0],null);
  assert.ok(current.filter(r => r.values.every(Number.isFinite)).length >= 164);
 });
}
