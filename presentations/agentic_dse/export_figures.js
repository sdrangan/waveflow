// export_figures.js -- crop slides of print.html (from build_static.py) into figures for the docs:
// the title and logo are cut off (the page's own heading replaces them) and the empty bottom trimmed.
// Run from anywhere:  node presentations/agentic_dse/export_figures.js
const path = require('path');
const { chromium } = require('playwright');
const fs = require('fs');
const OVERVIEW = path.join(__dirname, '..', '..', 'docs', 'overview', 'figures');
const AOA = path.join(__dirname, '..', '..', 'docs', 'examples', 'aoa_detect', 'images');
// slide id -> [the y (in slide pixels) below its title, the folder it goes to]
const SLIDES = { flow: [262, OVERVIEW], ai: [250, OVERVIEW], timing: [238, OVERVIEW], waveflow2: [250, OVERVIEW],
  costs: [268, OVERVIEW], aoa: [262, AOA] };
// figures used as they are: the site map (figures/make_site_map.py) for the emitter detector's workload page
fs.copyFileSync(path.join(__dirname, 'figures', 'site_map.png'), path.join(AOA, 'site_map.png'));
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1920, height: 1080 } });
  await p.goto('file://' + path.join(__dirname, 'print.html'), { waitUntil: 'networkidle' });
  await p.waitForTimeout(500);
  for (const [id, [top, OUT]] of Object.entries(SLIDES)) {
    const sec = p.locator('section#' + id);
    const y0 = await sec.evaluate((s) => s.getBoundingClientRect().top + window.scrollY);
    // the lowest drawn element in the slide, relative to its top (full-slide overlays left out)
    const bottom = await sec.evaluate((s) => {
      const t = s.getBoundingClientRect().top;
      let m = 0;
      for (const e of s.querySelectorAll('*')) {
        const r = e.getBoundingClientRect();
        if (r.width && r.height && r.height < 600 && getComputedStyle(e).visibility !== 'hidden') m = Math.max(m, r.bottom - t);
      }
      return Math.min(m, s.offsetHeight);
    });
    const h = Math.min(bottom + 48, 1080) - top;
    await p.screenshot({ path: path.join(OUT, 'talk_' + id + '.png'), fullPage: true,
      clip: { x: 0, y: y0 + top, width: 1920, height: h } });
    console.log(id, h);
  }
  await b.close();
})();
