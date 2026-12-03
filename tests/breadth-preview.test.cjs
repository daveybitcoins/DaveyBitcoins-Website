const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
for (const script of ['js/app.js', 'ema-scanner-engine.js']) {
 test(`${script} labels provisional breadth without claiming completed-session history`, () => {
  const source = fs.readFileSync(script, 'utf8');
  const context = {document: {addEventListener(){}}, window: {addEventListener(){}}, console, setInterval() {}};
  vm.createContext(context);
  vm.runInContext(source.slice(0,source.indexOf('    // === START ===')) + `
    DATA = {meta:{date:'2026-12-01'},breadth_context:{provisional:true,captured_at:'2026-12-03T14:24:20Z',total_stocks:300,above_5d:69.7,above_20d:67.3,above_50d:62,above_200d:65.4}};
    globalThis.rendered = renderBreadthCard();
  })();`, context);
  assert.match(context.rendered,/65.4%/);
  assert.match(context.rendered,/Provisional snapshot/);
  assert.match(context.rendered,/12\/3\/2026/);
  assert.doesNotMatch(context.rendered,/Completed equity session/);
 });
}
