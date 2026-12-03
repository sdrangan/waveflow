"""build_static.py -- a static, self-contained rendering of this deck, for people without the Slides artifact.

Writes, next to this script:

* ``index.html``: every slide at 16:9, scaled to the window's width and stacked, each followed by its speaker
  notes (so the page reads on a phone, and an agent asked to summarize the talk gets the words);
* ``print.html``: the slides at 1920 x 1080, one a page, for ``make_pdf.js`` (``deck.pdf``).

``index.html`` also has a **Present** mode (a button, ``P``, or ``#present-N`` in the URL): one slide at a
time, full screen, with the deck's animations and click steps; back and forward buttons (shown while the
mouse moves or after a touch), arrow keys, space, a click or a swipe to move; ``N`` opens a speaker-notes
window that follows the slides; ``Esc`` leaves.  On a touch screen a tap on the left quarter goes back, a
tap elsewhere forward, and there is no notes window.

The slides are ``project/slides/<id>.html`` in ``project/deck.json``'s order with ``project/deck.css``; each
``/_blob/<id>`` image becomes its file in ``figures/`` (``figures/figures.json``). Animations and click steps
are shown in their final state. Run from anywhere::

    python presentations/agentic_dse/build_static.py
    node presentations/agentic_dse/make_pdf.js
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
FONTS = ("https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;600"
         "&family=Source+Serif+4:wght@400;600&display=swap")
# What the Slides viewer draws for its own elements, and the final state of every animation and click step.
BASE = """
section{position:relative;width:1920px;height:1080px;box-sizing:border-box;overflow:hidden}
section *{margin:0;box-sizing:border-box}
.static section .rise,.static section .fragment{animation:none!important;opacity:1!important;transform:none!important}
x-shape{display:block}
x-shape[kind=arrow-right]{clip-path:polygon(0 30%,58% 30%,58% 0,100% 50%,58% 100%,58% 70%,0 70%)}
x-shape[kind=arrow-down]{clip-path:polygon(30% 0,70% 0,70% 58%,100% 58%,50% 100%,0 58%,30% 58%)}
"""


def slides() -> list[tuple[str, str, str]]:
    deck = json.loads((HERE / "project" / "deck.json").read_text())
    blobs = json.loads((HERE / "figures" / "figures.json").read_text())
    out = []
    for sid in deck["order"]:
        s = (HERE / "project" / "slides" / f"{sid}.html").read_text()
        s = re.sub(r'src="/_blob/([0-9a-f]+)"', lambda m: f'src="figures/{blobs[m.group(1)]}"', s)
        notes = re.search(r"<aside>([\s\S]*?)</aside>", s)
        s = re.sub(r"<aside>[\s\S]*?</aside>", "", s)
        title = re.search(r"<h[12][^>]*>([\s\S]*?)</h[12]>", s)
        out.append((sid, s, notes.group(1).strip() if notes else "",
                    re.sub(r"<[^>]+>", "", title.group(1)) if title else sid))
    return out


PRESENT_JS = r"""
(() => {
  const frames = [...document.querySelectorAll('.frame')];
  const fit = () => { for (const f of frames) f.firstElementChild.style.transform = 'scale(' + (f.clientWidth / 1920) + ')'; };
  addEventListener('resize', fit); fit();

  const N = frames.length, stage = document.getElementById('stage'), box = stage.querySelector('.scaler'),
        count = document.getElementById('count'), btn = document.getElementById('present');
  let cur = 0, on = false, notesWin = null, t0 = 0, hideCursor = 0;
  // a touch screen: tap the left quarter to go back, elsewhere to go forward; no notes window (no second screen)
  const touch = matchMedia('(pointer: coarse)').matches;
  btn.hidden = false;
  if (touch) stage.classList.add('touch');

  const place = () => {
    const k = Math.min(innerWidth / 1920, innerHeight / 1080);
    box.style.transform = `translate(${(innerWidth - 1920 * k) / 2}px,${(innerHeight - 1080 * k) / 2}px) scale(${k})`;
  };
  const frags = () => [...box.querySelectorAll('.fragment')];
  const show = (i, allSteps) => {
    cur = Math.max(0, Math.min(N - 1, i));
    box.innerHTML = frames[cur].firstElementChild.innerHTML;   // a fresh copy replays the slide's animations
    if (allSteps) frags().forEach(f => f.classList.add('visible'));
    count.textContent = (cur + 1) + ' / ' + N;
    history.replaceState(null, '', '#present-' + (cur + 1));
    notes();
  };
  const next = () => { const h = frags().find(f => !f.classList.contains('visible'));
    if (h) h.classList.add('visible'); else if (cur < N - 1) show(cur + 1); };
  const prev = () => { const v = frags().filter(f => f.classList.contains('visible'));
    if (v.length) v[v.length - 1].classList.remove('visible'); else if (cur > 0) show(cur - 1, true); };

  const start = (i) => {
    on = true; document.body.classList.add('presenting'); stage.hidden = false; place(); show(i); ui();
    t0 = Date.now();
    if (stage.requestFullscreen && !document.fullscreenElement) stage.requestFullscreen().catch(() => {});
  };
  const stop = () => {
    if (!on) return; on = false; stage.hidden = true; document.body.classList.remove('presenting');
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    history.replaceState(null, '', location.pathname + location.search);
    frames[cur].scrollIntoView({ block: 'center' });
  };
  // the slide nearest the middle of the window, to start from where the reader is
  const visible = () => { let best = 0, d = 1e9; frames.forEach((f, i) => {
    const r = f.getBoundingClientRect(), x = Math.abs(r.top + r.height / 2 - innerHeight / 2); if (x < d) { d = x; best = i; } });
    return best; };

  btn.addEventListener('click', () => start(visible()));
  addEventListener('resize', () => on && place());
  document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement && on) stop(); });
  addEventListener('keydown', e => {
    if (!on) { if ((e.key === 'p' || e.key === 'P') && !e.ctrlKey && !e.metaKey) start(visible()); return; }
    const k = e.key;
    if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter'].includes(k)) next();
    else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace'].includes(k)) prev();
    else if (k === 'Home') show(0); else if (k === 'End') show(N - 1);
    else if (k === 'Escape') stop();
    else if (k === 'n' || k === 'N') openNotes();
    else if (k === 'f' || k === 'F') { if (!document.fullscreenElement) stage.requestFullscreen().catch(() => {}); }
    else return;
    e.preventDefault();
  });
  stage.addEventListener('click', e => { if (e.target.closest('a, #ctl')) return;
    if (touch && e.clientX < innerWidth / 4) prev(); else next(); });
  stage.querySelector('#ctl').addEventListener('click', e => { const a = e.target.closest('button')?.dataset.a;
    if (a === 'prev') prev(); else if (a === 'next') next(); else if (a === 'notes') openNotes(); else if (a === 'exit') stop(); });
  stage.addEventListener('contextmenu', e => { e.preventDefault(); prev(); });
  let x0 = null;
  stage.addEventListener('touchstart', e => { x0 = e.touches[0].clientX; }, { passive: true });
  stage.addEventListener('touchend', e => { if (x0 === null) return; const dx = e.changedTouches[0].clientX - x0;
    if (dx < -40) next(); else if (dx > 40) prev(); x0 = null; });
  // the controls and the cursor show while the mouse moves, and on a touch screen after a touch
  function ui() { stage.style.cursor = 'default'; stage.classList.add('ui'); clearTimeout(hideCursor);
    hideCursor = setTimeout(() => { stage.style.cursor = 'none'; stage.classList.remove('ui'); }, 2500); }
  stage.addEventListener('mousemove', ui); stage.addEventListener('touchstart', ui, { passive: true });

  // speaker notes, in a second window the presenter keeps on their own screen
  function openNotes() {
    if (!notesWin || notesWin.closed) {
      notesWin = open('', 'waveflow-notes', 'width=720,height=560');
      if (!notesWin) return;
      notesWin.document.write('<!DOCTYPE html><title>Speaker notes</title><body style="margin:0;padding:24px 28px;'
        + 'font:20px/1.5 IBM Plex Sans,Arial,sans-serif;background:#1E0B33;color:#F7F5FA">'
        + '<div id="h" style="color:#C9A8E6;font-weight:600"></div><div id="t" style="float:right;color:#C9A8E6"></div>'
        + '<p id="n" style="font-size:24px"></p><div id="x" style="color:#9A8DA8;font-size:17px"></div>'
        + '<p style="color:#6E6478;font-size:14px">Keys work in this window too: arrows, space, Esc.</p></body>');
      notesWin.document.close();
      notesWin.addEventListener('keydown', e => { dispatchEvent(new KeyboardEvent('keydown', { key: e.key })); });
      setInterval(() => { if (notesWin && !notesWin.closed && on) { const s = Math.floor((Date.now() - t0) / 1000);
        notesWin.document.getElementById('t').textContent = Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); } }, 1000);
    }
    notes();
  }
  function notes() {
    if (!notesWin || notesWin.closed) return;
    const d = notesWin.document;
    d.getElementById('h').textContent = 'Slide ' + (cur + 1) + ' of ' + N + ': ' + TITLES[cur];
    d.getElementById('n').innerHTML = NOTES[cur] || '<i>No notes.</i>';
    d.getElementById('x').textContent = cur < N - 1 ? 'Next: ' + TITLES[cur + 1] : 'Last slide';
  }

  const m = location.hash.match(/^#present(?:-(\d+))?$/);
  if (m) { const i = (+m[1] || 1) - 1;
    // a browser allows full screen only after a click: start in the window, and full screen on the first click
    start(i); stage.addEventListener('click', e => { if (!document.fullscreenElement) { e.stopPropagation(); stage.requestFullscreen().catch(() => {}); } },
      { once: true, capture: true }); }
})();
"""


def main() -> None:
    deck = json.loads((HERE / "project" / "deck.json").read_text())
    css = (HERE / "project" / "deck.css").read_text()
    ss = slides()
    head = (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(deck["title"])}</title><link href="{FONTS}" rel="stylesheet">')
    body = []
    for n, (sid, s, notes, title) in enumerate(ss, 1):
        body.append(f'<div class="frame" id="slide-{n}" aria-label="Slide {n}: {html.escape(title)}">'
                    f'<div class="scaler">{s}</div></div>'
                    + (f'<details class="notes"><summary>Slide {n} notes</summary><p>{notes}</p></details>'
                       if notes else ""))
    page = head + f"""<style>{css}{BASE}
body{{margin:0;background:#E9E4EF;font-family:'IBM Plex Sans',Arial,sans-serif;color:#2A0D45}}
.top{{max-width:1100px;margin:0 auto;padding:20px 16px 4px;font-size:15px;color:#5E5468}}
.frame{{max-width:1100px;margin:14px auto 0;aspect-ratio:16/9;overflow:hidden;position:relative;
  box-shadow:0 2px 10px rgba(42,13,69,.18);background:#F7F5FA}}
.scaler{{width:1920px;height:1080px;transform-origin:0 0;position:absolute;left:0;top:0}}
.notes{{max-width:1100px;margin:6px auto 0;padding:0 16px;font-size:15px;line-height:1.5;color:#423A4F}}
.notes summary{{cursor:pointer;color:#57068C;font-weight:600;padding:6px 0}}
.end{{height:40px}}
#present{{float:right;font:600 15px 'IBM Plex Sans',Arial,sans-serif;color:#F7F5FA;background:#57068C;border:0;
  border-radius:8px;padding:6px 14px;cursor:pointer;margin-top:-4px}}
#stage{{position:fixed;inset:0;background:#000;z-index:10;overflow:hidden;cursor:none;touch-action:manipulation}}
#stage.touch #ctl button[data-a=notes]{{display:none}}
#rotate{{display:none;position:absolute;top:14px;left:0;right:0;text-align:center;color:#B8A9CC;
  font:500 15px 'IBM Plex Sans',Arial,sans-serif}}
@media (orientation:portrait){{#stage.touch #rotate{{display:block}}}}
#stage .scaler{{transform-origin:0 0}}
#count{{position:absolute;right:16px;bottom:10px;font:14px 'IBM Plex Sans',Arial,sans-serif;color:#9A8DA8;opacity:.6}}
body.presenting{{overflow:hidden}}
#ctl{{position:absolute;left:50%;bottom:18px;transform:translateX(-50%);display:flex;gap:10px;opacity:0;transition:opacity .3s}}
#stage.ui #ctl{{opacity:1}}
#ctl button{{font:600 18px 'IBM Plex Sans',Arial,sans-serif;color:#F7F5FA;background:rgba(51,6,98,.85);border:0;
  border-radius:10px;padding:10px 18px;cursor:pointer;min-width:56px}}
#ctl button:hover{{background:#57068C}}
</style></head><body>
<p class="top">{html.escape(deck["title"])} · {len(ss)} slides · the deck as a page; each slide's speaker notes
are under it. Also as a <a href="deck.pdf">PDF</a>.<button id="present" hidden>&#9654; Present</button></p>
<div class="static">{''.join(body)}</div><div class="end"></div>
<div id="stage" hidden><div class="scaler"></div><div id="rotate">Turn the phone sideways for larger slides</div><div id="count"></div>
<div id="ctl"><button data-a="prev" aria-label="Previous slide">&#9664;</button><button data-a="next" aria-label="Next slide">&#9654;</button>
<button data-a="notes" aria-label="Speaker notes">Notes</button><button data-a="exit" aria-label="Leave presentation">&#10005;</button></div></div>
<script>const NOTES={json.dumps([n for _, _, n, _ in ss])};const TITLES={json.dumps([t for _, _, _, t in ss])};</script>
<script>{PRESENT_JS}</script></body></html>
"""
    (HERE / "index.html").write_text(page)
    prn = head + f"""<style>{css}{BASE}
@page{{size:1920px 1080px;margin:0}}body{{margin:0}}section{{break-after:page}}
</style></head><body class="static">{''.join(s for _, s, _, _ in ss)}</body></html>
"""
    (HERE / "print.html").write_text(prn)
    print(f"{len(ss)} slides -> index.html, print.html")


if __name__ == "__main__":
    main()
