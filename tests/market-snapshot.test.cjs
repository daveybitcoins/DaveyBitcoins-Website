const assert = require('node:assert/strict');
const path = require('node:path');
const express = require('express');
const { chromium } = require('@playwright/test');
(async () => {
 const app = express();
 app.use(express.static(path.resolve(__dirname, '../next-site/out')));
 const server = app.listen(0, '127.0.0.1');
 await new Promise(resolve => server.once('listening', resolve));
 const browser = await chromium.launch();
 try {
  const page = await browser.newPage();
  await page.clock.install();
  let fail = false, live = false;
  const retiredRequests = [];
  page.on('request', r => { if (r.url().includes('scanner_data.json')) retiredRequests.push(r.url()); });
  const urls = [];
  await page.route('**/data_spy.csv*', route => {
   urls.push(route.request().url());
   return fail ? route.abort() : route.continue();
  });
  await page.route(/^https:/, route => live && route.request().url().includes('coingecko') ? route.fulfill({json:{bitcoin:{usd:105000,last_updated_at:Math.floor(Date.now()/1000)}}}) : route.abort());
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  const ready = () => page.waitForFunction(() => document.querySelector('.snapshot-grid').getAttribute('aria-busy') === 'false');
  await ready();
  assert.equal(await page.locator('.snapshot-card__date time').count(), 2);
  assert.match(await page.locator('.snapshot-card').nth(0).innerText(), /Saved data/);
  assert.equal(await page.getByText(/market breadth/i).count(), 0);
  const savedSpy = await page.locator('.snapshot-card__reading strong').nth(1).innerText();
  await Promise.all([page.waitForRequest(r => r.url().includes('data_spy.csv')), page.clock.fastForward(60000)]);
  await ready();
  assert.notEqual(urls[0], urls[1], 'Refresh must bypass cached data URLs');
  fail = true;
  await page.getByRole('button', {name:'Refresh now'}).click();
  await page.waitForFunction(() => document.querySelector('.snapshot-status').textContent.includes('Update incomplete'));
  await ready();
  assert.match(await page.locator('.snapshot-status').innerText(), /Update incomplete/);
  assert.equal(await page.locator('.snapshot-card__reading strong').nth(1).innerText(), savedSpy);
  fail = false; live = true;
  await Promise.all([page.waitForRequest(r => r.url().includes('data_spy.csv')), page.evaluate(() => window.dispatchEvent(new Event('focus')))]);
  await ready();
  assert.match(await page.locator('.snapshot-card').nth(0).innerText(), /Latest quote/);
  assert.match(await page.locator('.snapshot-status').innerText(), /Last checked/);
  assert.equal(retiredRequests.length, 0);
  console.log('Snapshot checks passed: timed refresh, cache bypass, failed refresh preserves values, focus recovery, live BTC and saved fallback.');
 } finally { await browser.close(); server.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
