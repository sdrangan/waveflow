"""build_static.py -- a static, self-contained rendering of this deck, for people without the Slides artifact.

Writes, next to this script:

* ``index.html``: every slide at 16:9, scaled to the window's width and stacked, each followed by its speaker
  notes (so the page reads on a phone, and an agent asked to summarize the talk gets the words);
* ``print.html``: the slides at 1920 x 1080, one a page, for ``make_pdf.js`` (``deck.pdf``).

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
section .rise,section .fragment{animation:none!important;opacity:1!important;transform:none!important}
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
</style></head><body>
<p class="top">{html.escape(deck["title"])} · {len(ss)} slides · the deck as a page; each slide's speaker notes
are under it. Also as a <a href="deck.pdf">PDF</a>.</p>
{''.join(body)}<div class="end"></div>
<script>
{{const fit=()=>{{for(const f of document.querySelectorAll('.frame')){{
  f.firstElementChild.style.transform='scale('+(f.clientWidth/1920)+')'}}}};
addEventListener('resize',fit);fit();}}
</script></body></html>
"""
    (HERE / "index.html").write_text(page)
    prn = head + f"""<style>{css}{BASE}
@page{{size:1920px 1080px;margin:0}}body{{margin:0}}section{{break-after:page}}
</style></head><body>{''.join(s for _, s, _, _ in ss)}</body></html>
"""
    (HERE / "print.html").write_text(prn)
    print(f"{len(ss)} slides -> index.html, print.html")


if __name__ == "__main__":
    main()
