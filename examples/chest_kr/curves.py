"""curves.py -- the curves the estimator is chosen on (step C3): the SNDR loss against SNR.

For each ray-traced environment and SNR, how much effective SNR an MMSE equalizer loses by trusting the
estimate instead of the true channel (``golden.sndr_loss_db``): linear interpolation, the first answer's
Gaussian kernel regression (the best width of its menu, float), the profile-aware Wiener filter in the
fixed-point golden (what the hardware computes, for each Wiener length tried), and the genie LMMSE over
all pilots with the true profile (the bound no receiver reaches).  Writes ``figures/sndr_loss.csv`` and
``figures/sndr_loss.png``::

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


TARGET_DB = 0.25           #: what commercial estimators keep the loss under
TICKS_DB = (0.05, 0.1, 0.25, 0.5, 1, 2, 5)
WIENER_LENGTHS = (17, 33, g.T_WIENER)


def compute(n_slots: int = N_SLOTS) -> list[dict]:
    rows = []
    for env in ENVIRONMENTS:
        for snr in wl.SNRS_DB:
            s = wl.make_scenario(env=env, snr_db=snr, n_slots=n_slots)
            hist = g.history(env, snr, n_slots)
            row = {"env": env, "snr_db": snr, "sndr_true_db": g.sndr_db(s, s.h),
                   "linear": g.sndr_loss_db(s, g.estimate_linear(s))}
            kr = {sig: g.sndr_loss_db(s, g.estimate_float(s, sig)) for sig in g.SIGMAS}
            row["best_sigma"] = min(kr, key=kr.get)
            row["kr_best"] = kr[row["best_sigma"]]
            for t in WIENER_LENGTHS:
                row[f"wiener_t{t}_fixed"] = g.sndr_loss_db(s, g.estimate_wiener_fixed(s, hist, t))
            row["lmmse_genie"] = g.sndr_loss_db(s, g.estimate_lmmse(s))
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
    import matplotlib.ticker

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    # The dataviz reference palette's first four categorical slots (validated as a set), light mode.
    series = [("linear", "Linear interpolation", "#257de0"),
              ("kr_best", "Gaussian kernel, best width (first answer)", "#f47230"),
              (f"wiener_t{g.T_WIENER}_fixed", f"Profile-aware Wiener, T = {g.T_WIENER} (fixed point)", "#00b894"),
              ("lmmse_genie", "Genie LMMSE (bound)", "#f2a600")]
    envs = list(dict.fromkeys(r["env"] for r in rows))
    fig, axes = plt.subplots(1, len(envs), figsize=(10, 4.2), sharey=True, dpi=150)
    for ax, env in zip(np.atleast_1d(axes), envs):
        rs = [r for r in rows if r["env"] == env]
        x = [r["snr_db"] for r in rs]
        for key, label, color in series:
            y = [r[key] for r in rs]
            ax.plot(x, y, color=color, linewidth=2, marker="o", markersize=4, label=label)
        ax.axhline(TARGET_DB, color="#999999", linewidth=1, linestyle="--")
        ax.annotate(f"{TARGET_DB} dB target", (max(x) + 2.5, TARGET_DB), xytext=(0, 3),
                    textcoords="offset points", ha="right", va="bottom", fontsize=7, color="#666666")
        ax.set_yscale("log")
        ax.set_yticks(TICKS_DB, [f"{v:g}" for v in TICKS_DB])
        ax.yaxis.set_minor_locator(matplotlib.ticker.NullLocator())
        ax.set_title(LABELS.get(env, env), fontsize=10, color="#191919")
        ax.set_xlabel("SNR per resource element (dB)", fontsize=9, color="#666666")
        ax.grid(True, color="#e6e6e6", linewidth=0.8)
        ax.set_xlim(min(x) - 3, max(x) + 3)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.tick_params(colors="#666666", labelsize=8)
    np.atleast_1d(axes)[0].set_ylabel("SNDR loss vs. the true channel (dB)", fontsize=9, color="#666666")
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
        plot(read_csv(FIGURES / "sndr_loss.csv"), FIGURES / "sndr_loss.png")
        raise SystemExit(0)
    rows = compute()
    write_csv(rows, FIGURES / "sndr_loss.csv")
    plot(rows, FIGURES / "sndr_loss.png")
    print("wrote", FIGURES / "sndr_loss.csv", FIGURES / "sndr_loss.png")
