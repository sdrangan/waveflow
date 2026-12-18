// snapshot.js -- the gallery's static pictures of block diagrams (docs/examples/index.md).
//
// A card on the Examples page needs a still picture.  Where a design has no figure of its own yet, the
// card shows its block diagram: this script opens the design's interactive diagram
// (docs/examples/<name>/diagram.html, drawn by waveflow.viz.gallery) in Chromium, presses the page's own
// "SVG" button and saves what it exports -- the same file a reader gets from that button.
// Rerun after the diagrams are redrawn:
//
//     node docs/examples/cards/snapshot.js os_filterbank rt_sounder vecunit_cg vecunit_mf
//
// Needs Playwright with Chromium (require('playwright')).
const path = require('path');
const fs = require('fs');
const { chromium } = require('playwright');

(async () => {
  const here = __dirname;
  const names = process.argv.slice(2);
  if (!names.length) { console.error('usage: node snapshot.js <example> ...'); process.exit(2); }
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 }, acceptDownloads: true });
  for (const name of names) {
    const src = path.resolve(here, '..', name, 'diagram.html');
    await page.goto('file://' + src);
    await page.waitForSelector('#wf-viewport');
    await page.waitForTimeout(1500);   // the layout engine runs after load
    const [dl] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', { name: 'SVG', exact: true }).click(),
    ]);
    const out = path.join(here, name + '.svg');
    await dl.saveAs(out);
    console.log(out, fs.statSync(out).size, 'bytes');
  }
  await browser.close();
})();
