"""curves.py -- the curves the estimator is chosen on (step C3): channel NMSE against SNR.

For each ray-traced environment and SNR: linear interpolation (the baseline), Gaussian kernel regression
at each kernel width of the menu (float), the best of the menu in the fixed-point golden (what the
hardware computes, the host picking the width), and the genie LMMSE (the bound no receiver reaches).
Writes ``figures/nmse.csv`` and ``figures/nmse.png``::

    python -m examples.chest_kr.curves
"""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from examples.chest_kr import golden as g
from examples.chest_kr import workload as wl
from examples.chest_kr.rt_channels import ENVIRONMENTS

FIGURES = Path(__file__).resolve().parent / "figures"
N_SLOTS = 8
LABELS = {"street_canyon": "Street canyon (Sionna RT)", "munich": "Munich (Sionna RT)"}


def compute(n_slots: int = N_SLOTS) -> list[dict]:
    rows = []
    for env in ENVIRONMENTS:
        for snr in wl.SNRS_DB:
            s = wl.make_scenario(env=env, snr_db=snr, n_slots=n_slots)
            row = {"env": env, "snr_db": snr, "linear": g.nmse_db(g.estimate_linear(s), s.h)}
            for sig in g.SIGMAS:
                row[f"kr_sigma{sig:g}"] = g.nmse_db(g.estimate_float(s, sig), s.h)
            best = min(g.SIGMAS, key=lambda sig: row[f"kr_sigma{sig:g}"])
            row["best_sigma"] = best
            row["kr_best_fixed"] = g.nmse_db(g.estimate_fixed_scenario(s, best), s.h)
            row["lmmse_genie"] = g.nmse_db(g.estimate_lmmse(s), s.h)
            rows.append(row)
            print(env, snr, {k: (round(v, 2) if isinstance(v, float) else v) for k, v in row.items()
                             if k not in ("env", "snr_db")}, flush=True)
    return rows


def write_csv(rows: list[dict], path: Path) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items()})


def plot(rows: list[dict], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    # The dataviz reference palette's first three categorical slots (validated as a set), light mode.
    series = [("linear", "Linear interpolation", "#257de0"),
              ("kr_best_fixed", "Kernel regression, the best of the menu (fixed point)", "#f47230"),
              ("lmmse_genie", "Genie LMMSE (bound)", "#00b894")]
    envs = list(dict.fromkeys(r["env"] for r in rows))
    fig, axes = plt.subplots(1, len(envs), figsize=(10, 4.2), sharey=True, dpi=150)
    for ax, env in zip(np.atleast_1d(axes), envs):
        rs = [r for r in rows if r["env"] == env]
        x = [r["snr_db"] for r in rs]
        for key, label, color in series:
            y = [r[key] for r in rs]
            ax.plot(x, y, color=color, linewidth=2, marker="o", markersize=4, label=label)
        for r in rs:                                   # the width the host picked, under the curve
            ax.annotate(f"σ={r['best_sigma']:g}", (r["snr_db"], r["kr_best_fixed"]), xytext=(0, -11),
                        textcoords="offset points", ha="center", fontsize=6.5, color="#666666")
        ax.set_title(LABELS.get(env, env), fontsize=10, color="#191919")
        ax.set_xlabel("SNR per resource element (dB)", fontsize=9, color="#666666")
        ax.grid(True, color="#e6e6e6", linewidth=0.8)
        ax.set_xlim(min(x) - 3, max(x) + 3)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.tick_params(colors="#666666", labelsize=8)
    np.atleast_1d(axes)[0].set_ylabel("Channel NMSE (dB)", fontsize=9, color="#666666")
    handles, labels = np.atleast_1d(axes)[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=len(series), frameon=False, fontsize=8.5,
               labelcolor="#191919")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(path)
    plt.close(fig)


def read_csv(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for r in csv.DictReader(f):
            rows.append({k: (v if k == "env" else float(v)) for k, v in r.items()})
    return rows


if __name__ == "__main__":
    import sys

    FIGURES.mkdir(exist_ok=True)
    if "--plot-only" in sys.argv:
        plot(read_csv(FIGURES / "nmse.csv"), FIGURES / "nmse.png")
        raise SystemExit(0)
    rows = compute()
    write_csv(rows, FIGURES / "nmse.csv")
    plot(rows, FIGURES / "nmse.png")
    print("wrote", FIGURES / "nmse.csv", FIGURES / "nmse.png")
