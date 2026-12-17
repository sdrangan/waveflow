// Browser check of a diff page (tests/viz/test_diff.py drives it).
// Usage: node browser_diff.js <page.html>
// Prints one JSON line: errors, and how many blocks and links carry each diff class at the top level.
const { chromium } = require('playwright');
(async () => {
  const [,, file] = process.argv;
  const out = { errors: [] };
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 760 } });
    page.on('pageerror', e => out.errors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') out.errors.push(m.text()); });
    await page.goto('file://' + file);
    await page.waitForFunction(() => Number(document.body.dataset.renders) >= 1 || document.body.dataset.error,
                               null, { timeout: 30000 });
    out.pageError = await page.evaluate(() => document.body.dataset.error || null);
    out.counts = await page.evaluate(() => {
      const c = {};
      for (const s of ['same', 'renamed', 'changed', 'added', 'removed']) {
        c['node-' + s] = document.querySelectorAll('g.wf-node.diff-' + s).length;
        c['edge-' + s] = document.querySelectorAll('g.wf-edge.diff-' + s).length;
      }
      return c;
    });
    out.legend = await page.evaluate(() => document.getElementById('wf-legend').innerText);
    out.renamedLabel = await page.evaluate(() => {
      const g = document.querySelector('g.wf-node.diff-renamed text.kind');
      return g ? g.textContent : null;
    });
  } catch (e) {
    out.errors.push(String(e));
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify(out));
})();
