// Browser smoke test of a waveflow.viz page (tests/viz/test_render.py drives it).
// Usage: node browser_smoke.js <page.html> <composite node id> <testbench node id>
// Prints one JSON line: what was observed.  Fails nothing itself: the Python test asserts.
const { chromium } = require('playwright');
(async () => {
  const [,, file, composite, tbNode] = process.argv;
  const out = { errors: [], network: [] };
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 760 } });
    page.on('pageerror', e => out.errors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') out.errors.push(m.text()); });
    page.on('request', r => {
      const u = r.url();
      if (!/^(file|data|blob|about):/.test(u)) out.network.push(u);
    });
    await page.goto('file://' + file);
    await page.waitForFunction(() => Number(document.body.dataset.renders) >= 1 || document.body.dataset.error,
                               null, { timeout: 30000 });
    out.pageError = await page.evaluate(() => document.body.dataset.error || null);
    out.firstLevel = await page.evaluate(() => document.body.dataset.level);
    out.topNodes = await page.$$eval('[data-node]', els => els.map(e => e.dataset.node));
    out.topEdges = await page.locator('.wf-edge').count();

    // hover a block: its card appears
    const body = page.locator(`[data-node="${composite}"] rect.body`);
    const box = await body.boundingBox();
    await page.mouse.move(box.x + 30, box.y + 15);
    await page.waitForSelector('#wf-card:not([hidden])', { timeout: 5000 });
    out.card = await page.textContent('#wf-card');

    // double-click opens the composite; the breadcrumb follows
    await page.mouse.dblclick(box.x + 30, box.y + 15);
    await page.waitForFunction(id => document.body.dataset.level === id, composite, { timeout: 15000 });
    out.innerNodes = await page.$$eval('[data-node]', els => els.map(e => e.dataset.node));
    out.innerEdges = await page.locator('.wf-edge').count();
    out.innerTerms = await page.$$eval('[data-term]', els => els.map(e => e.dataset.term));
    out.crumbs = await page.$$eval('#wf-crumbs > *', els => els.map(e => e.textContent));

    // Escape goes back up; hiding the testbench role removes its blocks
    await page.mouse.move(2, 400);
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.body.dataset.level !== undefined &&
                               document.querySelectorAll('#wf-crumbs > *').length === 1);
    const n = await page.evaluate(() => Number(document.body.dataset.renders));
    await page.click('input[data-role="testbench"]');
    await page.waitForFunction(n => Number(document.body.dataset.renders) > n, n);
    out.tbShownAfterHide = await page.locator(`[data-node="${tbNode}"]`).count();

    out.svg = await page.evaluate(() => window.wfDiagram.svgText());
  } catch (e) {
    out.errors.push('driver: ' + e);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify(out) + '\n');
})();
