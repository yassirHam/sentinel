// Run after `npm install --prefix .tools/browser playwright@1.58.2`.
// Uses the installed Chrome/Edge; screenshots always show the live services.
const { chromium } = require('../.tools/browser/node_modules/playwright');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
  const [phase = 'recovered', grafana = 'http://127.0.0.1:3000',
    prometheus = 'http://127.0.0.1:9090', alertmanager = 'http://127.0.0.1:9093'] = process.argv.slice(2);
  const output = path.resolve(__dirname, '../docs/evidence/screenshots');
  const from = process.env.CAPTURE_FROM || 'now-15m';
  const to = process.env.CAPTURE_TO || 'now';
  const grafanaOnly = process.env.CAPTURE_GRAFANA_ONLY === 'true';
  fs.mkdirSync(output, { recursive: true });
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1600, height: 1100 }, deviceScaleFactor: 1 });
    page.setDefaultNavigationTimeout(60000);
    async function capture(name, url, ready) {
      await page.goto(url, { waitUntil: 'commit' });
      if (ready) await page.waitForFunction(text => document.body && document.body.innerText.includes(text), ready, {timeout:60000});
      // Allow datasource queries and graph painting to finish.
      await page.waitForTimeout(7000);
      await page.screenshot({ path: path.join(output, `${phase}-${name}.png`), fullPage: true });
      console.log(`Screenshot ${phase}-${name}.png`);
    }
    await capture('grafana', `${grafana}/d/sentinel-observability/sentinel-7c-observability?orgId=1&from=${from}&to=${to}&kiosk`, 'Work traffic by route');
    if (phase === 'baseline' && !grafanaOnly) await capture('prometheus-targets', `${prometheus}/targets`, 'sentinel-service');
    if (phase === 'fault') {
      if (!grafanaOnly) {
        await capture('prometheus-alerts', `${prometheus}/alerts`, 'SentinelNotReady');
        await capture('alertmanager', alertmanager, 'SentinelHighErrorRate');
      }
      // Grafana log panels are at the bottom; use an explicit viewport capture.
      await page.goto(`${grafana}/d/sentinel-observability/sentinel-7c-observability?orgId=1&viewPanel=12&from=${from}&to=${to}&kiosk`, {waitUntil:'commit'});
      await page.getByText('Live service logs', {exact:false}).first().waitFor({timeout:30000});
      await page.waitForTimeout(7000);
      await page.screenshot({ path: path.join(output, 'fault-loki-logs.png'), fullPage: true });
    }
    if (phase === 'recovered' && !grafanaOnly) await capture('alertmanager', alertmanager);
    fs.writeFileSync(path.join(output, `${phase}-capture.json`), JSON.stringify({
      phase, captured_at: new Date().toISOString(), grafana_from:from, grafana_to:to,
      grafana_only:grafanaOnly, source:'Browser screenshot of local running services',
    },null,2));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
