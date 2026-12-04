"""plots_site.py -- the three-sector site's designs, ring and pool, on the per-block metric (cache v6).

    python -m examples.aoa_detect.dse.plots_site

Writes ``docs/examples/aoa_detect/images/site_front.png``: every design that fits, at each load the scan
chosen (full load), its resource level against its block delay p99 (seeds 1 to 3, 2,000 blocks,
pysim). A design whose block error (miss rate plus false-alarm rate, against the golden's per-block answers)
is within ``RULE_V5``'s 5% is coloured by its group (store x catch-up); the rest are grey. The step line is
the front of the qualifying designs. And ``site_error.png``: at full load, every design's block error
against its resource level, the 5% bar dashed.

Colour is the group, the palette's first four slots (validated: all adjacent pairs pass the colour-vision
checks; three are below 3:1 on white, so the shape carries the store too and the page tabulates the
numbers): ring a circle, pool a triangle.
"""
from __future__ import annotations

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, NullFormatter

from examples.aoa_detect.dse.oracle import _load
from examples.aoa_detect.dse.plots import GRID, OUT, ROOT, SURFACE, TEXT, TEXT2, _front, _style
from examples.aoa_detect.dse.scan import RULE_V5, block_error
from examples.aoa_detect.dse.space import Design, resources

GROUPS = [  # (store, catch_up, label, colour)
    ("ring", True, "ring, catch-up", "#257de0"),
    ("pool", True, "pool, catch-up", "#f47230"),
    ("ring", False, "ring, no catch-up", "#00b894"),
    ("pool", False, "pool, no catch-up", "#f2a600"),
]
MARK = {"ring": "o", "pool": "^"}
FAIL = "#c8c8c8"
from examples.aoa_detect.dse.scan import STUDY_LOAD, STUDY_WL

LOADS = ((STUDY_WL, "Full load" if STUDY_LOAD == 1.0 else f"Load {STUDY_LOAD:g}"),)
JITTER = 0.5


def rows(wl: str, rule: dict = RULE_V5) -> list[dict]:
    """Every design that fits with all of the rule's seeds: util, mean block error, mean block p99."""
    by: dict = {}
    for (key, seed, _b), r in _load("pysim", wl, rule["blocks"], version=rule["version"]).items():
        if seed in rule["seeds"]:
            by.setdefault(key, {})[seed] = r
    out = []
    for per in by.values():
        if len(per) < len(rule["seeds"]) or any("blk" not in r for r in per.values()):
            continue
        r0 = next(iter(per.values()))
        d = Design(**r0["design"])
        u = resources(d)["util"]
        dl = [r["blk"]["golden"]["delay_p99"] for r in per.values()]
        if u > 1 or None in dl:
            continue
        g = [r["blk"]["golden"] for r in per.values()]
        out.append({"design": d, "store": d.store, "cu": bool(d.catch_up), "util": u,
                    "error": float(np.mean([block_error(r) for r in per.values()])),
                    "miss": float(np.mean([x["miss_rate"] for x in g])),
                    "fa": float(np.mean([x["fa_rate"] for x in g])), "p99": float(np.mean(dl))})
    return out


def _jit(n: int) -> np.ndarray:
    return np.random.default_rng(0).uniform(-JITTER, JITTER, n)


def front_plot(path=OUT / "site_front.png") -> None:
    fig, axes = plt.subplots(1, len(LOADS), figsize=(4.2 * len(LOADS) + 3.0, 5.2), dpi=160, sharey=True,
                             squeeze=False)
    axes = list(axes[0])
    fig.patch.set_facecolor(SURFACE)
    used: set = set()
    for ax, (wl, title) in zip(axes, LOADS):
        rs = rows(wl)
        x = np.array([100 * r["util"] for r in rs]) + _jit(len(rs))
        y = np.array([r["p99"] for r in rs])
        ok = np.array([r["error"] <= RULE_V5["max_error"] for r in rs])
        for st in ("ring", "pool"):
            sel = [i for i, r in enumerate(rs) if not ok[i] and r["store"] == st]
            ax.scatter(x[sel], y[sel], s=14, c=FAIL, marker=MARK[st], linewidths=0, zorder=1)
        for st, cu, lab_, col in GROUPS:
            sel = [i for i, r in enumerate(rs) if ok[i] and r["store"] == st and r["cu"] == cu]
            if sel:
                used.add(lab_)
            ax.scatter(x[sel], y[sel], s=30, c=col, marker=MARK[st], edgecolors=SURFACE, linewidths=0.8,
                       alpha=0.9, zorder=2)
        q = np.flatnonzero(ok)
        x0 = np.array([100 * r["util"] for r in rs])
        f = q[_front(x0[q], y[q])]
        ax.step(x[f], y[f], where="post", color=TEXT, linewidth=1.2, zorder=3)
        ax.scatter(x[f], y[f], s=52, facecolors="none", edgecolors=TEXT, linewidths=1.4, zorder=4)
        n8 = int(sum(1 for i in q if rs[i]["util"] <= 0.8))
        ax.set_title(f"{title}: {n8} of {len(rs)} qualify, front {len(f)}", color=TEXT, fontsize=10.5,
                     loc="left")
        ax.set_yscale("log")
        ax.set_yticks([1000, 2000, 5000, 10000, 20000, 50000])
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.set_xlim(20, 100)
        _style(ax, "resource level (%)", "block delay p99 (cycles at 250 MHz, log)" if ax is axes[0] else "")
    shown = [g for g in GROUPS if g[2] in used]            # the groups with a qualifying design
    h = [Line2D([], [], marker=MARK[st], linestyle="", color=col, markersize=7) for st, _c, _l, col in shown]
    lab = [f"{l} (error within 5%)" for _s, _c, l, _col in shown]
    h += [Line2D([], [], marker="o", linestyle="", color=FAIL, markersize=6),
          Line2D([], [], color=TEXT, linewidth=1.2, marker="o", markerfacecolor="none")]
    lab += ["block error above 5%", "front of the qualifying designs"]
    fig.legend(h, lab, loc="lower center", ncol=2, frameon=False, fontsize=9, labelcolor=TEXT)
    fig.tight_layout(rect=(0, 0.17, 1, 1))
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
    print(f"wrote {path.relative_to(ROOT)}")


def error_plot(path=OUT / "site_error.png") -> None:
    rs = rows(STUDY_WL)
    x = np.array([100 * r["util"] for r in rs]) + _jit(len(rs))
    y = np.array([100 * max(r["error"], 1e-4) for r in rs])
    fig, ax = plt.subplots(figsize=(7.2, 4.8), dpi=160)
    fig.patch.set_facecolor(SURFACE)
    for st, cu, lab, col in GROUPS:
        sel = [i for i, r in enumerate(rs) if r["store"] == st and r["cu"] == cu]
        ax.scatter(x[sel], y[sel], s=24, c=col, marker=MARK[st], edgecolors=SURFACE, linewidths=0.7,
                   alpha=0.85, label=lab, zorder=2)
    ax.axhline(100 * RULE_V5["max_error"], color=TEXT2, linestyle="--", linewidth=1, zorder=1)
    ax.text(61, 100 * RULE_V5["max_error"] * 1.08, "the rule's bar: 5%", color=TEXT2, fontsize=8.5)
    ax.set_yscale("log")
    ax.set_yticks([0.3, 1, 3, 10, 30, 100], ["0.3", "1", "3", "10", "30", "100"])
    ax.yaxis.set_minor_formatter(NullFormatter())
    ax.set_xlim(20, 100)
    _style(ax, "resource level (%)", "block error: miss rate + false-alarm rate (%, log)")
    ax.set_title(f"Full load: {len(rs)} designs, block error against the golden", color=TEXT, fontsize=10.5,
                 loc="left")
    ax.legend(fontsize=8.5, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=4,
              labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
    print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    front_plot()
    error_plot()
