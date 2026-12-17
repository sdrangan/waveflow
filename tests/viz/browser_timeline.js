// Browser test of a waveflow.viz timeline page (tests/viz/test_timeline.py drives it).
// Usage: node browser_timeline.js <page.html> <lane path> <cycle a> <cycle b> <hover cycle>
// Prints one JSON line: what was observed.  Fails nothing itself: the Python test asserts.
const { chromium } = require('playwright');
(async () => {
  const [,, file, path, a, b, at] = process.argv;
  const out = { errors: [], network: [] };
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 640 } });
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
    out.lanes = Number(await page.evaluate(() => document.body.dataset.lanes));
    out.fitMode = await page.evaluate(() => document.body.dataset.mode);

    // zoom into a few dozen cycles: messages become labelled boxes
    await page.evaluate(([x, y]) => window.wfTimeline.zoomTo(x, y), [Number(a), Number(b)]);
    await page.waitForFunction(r => Number(document.body.dataset.renders) > r, 1);
    out.zoomMode = await page.evaluate(() => document.body.dataset.mode);

    // hover the RTL lane's span: its card names the pysim twin
    const canvas = await page.locator('#tl-canvas').boundingBox();
    const pt = await page.evaluate(([p, c]) => {
      const r = window.wfTimeline.rowOf(p, 'rtl');
      return { x: window.wfTimeline.xOf(c), y: r.y + 11 };
    }, [path, Number(at)]);
    await page.mouse.move(canvas.x + pt.x, canvas.y + pt.y);
    await page.waitForSelector('#tl-card:not([hidden])', { timeout: 5000 });
    out.card = await page.textContent('#tl-card');

    // shift-drag measures
    await page.keyboard.down('Shift');
    await page.mouse.move(canvas.x + pt.x, canvas.y + 30);
    await page.mouse.down();
    await page.mouse.move(canvas.x + pt.x + 200, canvas.y + 30, { steps: 4 });
    await page.mouse.up();
    await page.keyboard.up('Shift');
    out.measure = await page.evaluate(() => document.body.dataset.measure || null);

    // filtering: by name, then by source
    await page.fill('#tl-filter', path);
    out.filtered = Number(await page.evaluate(() => document.body.dataset.lanes));
    await page.fill('#tl-filter', '');
    await page.uncheck('#tl-sources input[data-source="rtl"]');
    out.pysimOnly = Number(await page.evaluate(() => document.body.dataset.lanes));
  } catch (e) {
    out.errors.push(String(e));
  } finally {
    await browser.close();
  }
  console.log(JSON.stringify(out));
})();
