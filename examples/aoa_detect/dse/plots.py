"""plots.py -- every design of a space as one point: its resource level against a metric, from pysim.

    python -m examples.aoa_detect.dse.plots [--version v2] [--wide-version v2]

Writes ``docs/examples/aoa_detect/images/dse16_{p99,loss}.png`` (the 16-antenna space, 408 designs that
fit) and ``dse32_{p99,loss}.png`` (the 32-antenna space, 512 that fit). The x axis is the resource level
(the largest fraction of any resource type, in percent); the y axis the 99th-percentile decision time or
the fraction of the golden's detections missed. Each point is one design simulated in pysim on the timing
workload; the designs on the 2-D Pareto front of (resource level, metric) are outlined and joined by a
step line. Colour is the ring's shape (three categories, the palette's first three slots: all pairs pass
the colour-vision checks); the 32-antenna markers' shape is the port topology.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
CACHE = Path(__file__).resolve().parent / "cache"
OUT = ROOT / "docs" / "examples" / "aoa_detect" / "images"
SERIES = ("#257de0", "#f47230", "#00b894")       # blue, orange, aqua (validated, all pairs)
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
LOSS_FLOOR = 0.05                                 # where a loss of 0 sits on the log axis (percent)
JITTER = 0.6                                      # +- percentage points on x, to separate designs of one cost


def _load(path: Path) -> list[dict]:
    return [r for r in map(json.loads, path.read_text().splitlines()) if r.get("fits")]


def _front(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Indices of the 2-D Pareto front (both minimized), sorted by x."""
    order = np.lexsort((y, x))
    keep, best = [], np.inf
    for i in order:
        if y[i] < best:
            keep.append(i)
            best = y[i]
    return np.array(keep, dtype=int)


def _style(ax, xlabel: str, ylabel: str) -> None:
    ax.set_facecolor(SURFACE)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2, labelsize=9)
    ax.grid(True, which="major", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_xlabel(xlabel, color=TEXT2, fontsize=10)
    ax.set_ylabel(ylabel, color=TEXT2, fontsize=10)


def scatter(rows, groups, metric: str, title: str, path: Path, marker_of=None, marker_legend=None) -> None:
    """*groups*: [(label, predicate)], at most three; *marker_of*: row -> matplotlib marker."""
    x0 = np.array([100 * r["util"] for r in rows])
    x = x0 + np.random.default_rng(0).uniform(-JITTER, JITTER, len(rows))   # display only
    if metric == "p99":
        y = np.array([r["p99"] for r in rows])
        ylabel = "99th-percentile decision time (cycles at 250 MHz, log)"
    else:
        y = np.array([max(100 * r["loss"], LOSS_FLOOR) for r in rows])
        ylabel = "detections missed, % of the golden's (log; 0 at the bottom)"
    fig, ax = plt.subplots(figsize=(7.2, 5.2), dpi=160)
    fig.patch.set_facecolor(SURFACE)
    for (label, pred), color in zip(groups, SERIES):
        idx = [i for i, r in enumerate(rows) if pred(r)]
        for mk in sorted({(marker_of(rows[i]) if marker_of else "o") for i in idx}):
            sel = [i for i in idx if (marker_of(rows[i]) if marker_of else "o") == mk]
            ax.scatter(x[sel], y[sel], s=26, c=color, marker=mk, edgecolors=SURFACE, linewidths=0.8,
                       alpha=0.85, label=label if mk == "o" or not marker_of else None, zorder=2)
    f = _front(x0, y)                                 # the front on the true costs
    f = f[np.argsort(x[f])]
    ax.step(x[f], y[f], where="post", color=TEXT, linewidth=1.2, zorder=3, label="Pareto front")
    ax.scatter(x[f], y[f], s=46, facecolors="none", edgecolors=TEXT, linewidths=1.4, zorder=4)
    ax.set_yscale("log")
    if metric == "p99":
        from matplotlib.ticker import FuncFormatter, NullFormatter
        lo, hi = y.min(), y.max()
        ticks = [t for t in (1000, 2000, 5000, 10000, 20000, 50000, 100000) if lo * 0.8 <= t <= hi * 1.25]
        ax.set_yticks(ticks)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.yaxis.set_minor_formatter(NullFormatter())
    if metric == "loss":
        ticks = [LOSS_FLOOR, 0.1, 1, 10, 100]
        ax.set_yticks(ticks, ["0", "0.1", "1", "10", "100"])
        ax.set_ylim(LOSS_FLOOR * 0.7, 130)
    ax.set_xlim(0, 105)
    _style(ax, "resource level: the largest fraction of any resource type (%)", ylabel)
    ax.set_title(title, color=TEXT, fontsize=11, loc="left")
    handles, labels = ax.get_legend_handles_labels()
    if marker_legend:
        from matplotlib.lines import Line2D
        for mk, lab in marker_legend:
            handles.append(Line2D([], [], marker=mk, linestyle="", color=TEXT2, markersize=6))
            labels.append(lab)
    leg = ax.legend(handles, labels, fontsize=8.5, frameon=False, loc="upper center", labelcolor=TEXT,
                    bbox_to_anchor=(0.5, -0.17), ncol=3)
    for h in leg.legend_handles:
        if hasattr(h, "set_alpha"):
            h.set_alpha(1)
    fig.tight_layout()
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
    print(f"wrote {path.relative_to(ROOT)}: {len(rows)} designs, {len(f)} on the front")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--version", default="v2")
    ap.add_argument("--wide-version", default="v2")
    a = ap.parse_args(argv)
    r16 = _load(CACHE / a.version / "pysim.jsonl")
    g16 = [("one 512-bit bank, catch-up on", lambda r: r["design"]["n_banks"] == 1 and r["design"]["catch_up"]),
           ("one 512-bit bank, catch-up off", lambda r: r["design"]["n_banks"] == 1 and not r["design"]["catch_up"]),
           ("four 128-bit banks, one front", lambda r: r["design"]["n_banks"] == 4)]
    for m in ("p99", "loss"):
        scatter(r16, g16, m, f"16 antennas: {len(r16)} designs in pysim ({a.version})", OUT / f"dse16_{m}.png")
    wide = CACHE / a.wide_version / "wide_pysim.jsonl"
    if not wide.is_file():
        wide = CACHE / "v1" / "wide_pysim.jsonl"
    r32 = _load(wide)
    g32 = [("one 1,024-bit bank", lambda r: r["design"]["bus_bits"] == 1024),
           ("two 512-bit banks", lambda r: r["design"]["bus_bits"] == 512),
           ("four or eight banks (256, 128 bits)", lambda r: r["design"]["bus_bits"] <= 256)]
    mk = lambda r: "o" if r["design"]["front"] == "per_bank" else "^"  # noqa: E731
    for m in ("p99", "loss"):
        scatter(r32, g32, m, f"32 antennas: {len(r32)} designs in pysim ({wide.parent.name})",
                OUT / f"dse32_{m}.png", marker_of=mk,
                marker_legend=[("o", "a port per bank"), ("^", "one shared front")])


if __name__ == "__main__":
    main()
