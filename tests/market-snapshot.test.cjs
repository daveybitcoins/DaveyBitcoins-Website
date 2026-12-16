const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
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
  const latestSavedDate = ['data.csv', 'data_spy.csv'].map(file =>
   fs.readFileSync(path.resolve(__dirname, '../next-site/out', file), 'utf8').trim().split(/\r?\n/).at(-1).split(',')[0]
  ).sort().at(-1);
  const quoteTime = Date.parse(latestSavedDate + 'T00:30:00Z') + 3 * 86400000;
  await page.clock.install({time: quoteTime + 30000});
  let fail = false, live = false, spyQuote = null;
  const retiredRequests = [];
  page.on('request', r => { if (r.url().includes('scanner_data.json')) retiredRequests.push(r.url()); });
  const urls = [];
  await page.route('**/data_spy.csv*', route => {
   urls.push(route.request().url());
   return fail ? route.abort() : route.continue();
  });
  await page.route(/^https:/, route => {
   const url = route.request().url();
   if (live && url.includes('coingecko')) return route.fulfill({json:{bitcoin:{usd:105000,last_updated_at:quoteTime / 1000}}});
   if (spyQuote && url.includes('/api/quote?symbol=SPY')) return route.fulfill({json:spyQuote});
   return route.abort();
  });
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  const ready = () => page.waitForFunction(() => document.querySelector('.snapshot-grid').getAttribute('aria-busy') === 'false');
  await ready();
  assert.equal(await page.locator('.snapshot-card__date time').count(), 2);
  assert.match(await page.locator('.snapshot-card').nth(0).innerText(), /Saved data/);
  assert.equal(await page.getByText(/market breadth/i).count(), 0);
  const spyCard = page.locator('.snapshot-card').nth(1);
  assert.match(await spyCard.innerText(), /\$[\d,.]+/);
  assert.match(await spyCard.innerText(), /Saved data.*\nNo newer quote available/s);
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
  fail = false; live = true; spyQuote = {c:688.57,t:quoteTime / 1000};
  await Promise.all([page.waitForRequest(r => r.url().includes('data_spy.csv')), page.evaluate(() => window.dispatchEvent(new Event('focus')))]);
  await ready();
  assert.match(await page.locator('.snapshot-card').nth(0).innerText(), /Latest quote/);
  assert.match(await spyCard.innerText(), /\$688\.57/);
  assert.match(await spyCard.innerText(), /Latest quote.*[78]:30 PM ET/s);
  assert.equal(await spyCard.locator('time').getAttribute('datetime'), new Date(quoteTime).toISOString());
  assert.match(await page.locator('.snapshot-status').innerText(), /Last refresh attempt/);
  spyQuote = {c:999,t:quoteTime / 1000 + 3600};
  await Promise.all([page.waitForRequest(r => r.url().includes("api/quote?symbol=SPY")), page.getByRole("button", {name:"Refresh now"}).click()]);
  await spyCard.locator('.snapshot-card__date').filter({hasText:'No newer quote available'}).waitFor();
  await ready();
  assert.match(await spyCard.innerText(), /Saved data.*\nNo newer quote available/s);
  assert.doesNotMatch(await spyCard.innerText(), /\$999\.00/);
  assert.equal(retiredRequests.length, 0);
  console.log('Snapshot checks passed: timed refresh, cache bypass, failed refresh preserves values, focus recovery, live BTC and SPY quotes, ET timestamp, saved fallback, and future quote rejection.');
 } finally { await browser.close(); server.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
