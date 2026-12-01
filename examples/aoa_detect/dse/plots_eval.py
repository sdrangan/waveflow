"""plots_eval.py -- the figures of ``docs/evaluation/agentic_dse/index.md``, from committed records.

    python -m examples.aoa_detect.dse.plots_eval

* ``fidelity_p99.png``: the whole design at RTL against pysim at full load -- each design whose counts and
  decisions matched exactly, its block delay p99 in both (``examples/aoa_detect/dut_rtl_paper.json``; Vitis
  HLS / Vivado / xsim 2025.1, ``xczu48dr`` at 4 ns; pysim model v7 at the RTL's pacing).
* ``cg_pilots.png``: the CG study's pilots, tool time to the measured optimum by arm
  (``docs/evaluation/agentic_dse/cg_pilots.json``, from ``plans/dse_cg.md``).
* ``site_pilots.png``: the site study's pilots, each arm's tool time by tool (``site_pilots.json``; ``--pilots
  <records root>`` re-summarizes it from the run records).

Colors: the reference categorical palette's first two slots (blue, orange), a validated pair.
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "docs" / "evaluation" / "agentic_dse" / "images"
BLUE, ORANGE = "#257de0", "#f47230"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"

#: The designs of dut_rtl_paper.json measured against pysim (counts exact), and their labels.
FIDELITY = {
    "poolcu_2b_a16_1s1c_r2_s1_b1000": "pool, R = 2",
    "ringcu_2b_a16_1s1c_r4_c16_s1_b1000": "ring, R = 4",
    "poolcu_2b_a16_2s1c_r2_s1_b1000": "pool, R = 2, 2 search units",
    "ringcu_2b_a16_1s1c_r8_c16_s1_b1000": "ring, R = 8",
    "pool_2b_a16_1s1c_r2_s1_b1000": "pool, R = 2, no catch-up",
}


def _style(ax) -> None:
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelcolor=INK, labelsize=9)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def fidelity() -> list[dict]:
    rec = json.loads((ROOT / "examples" / "aoa_detect" / "dut_rtl_paper.json").read_text())
    rows = []
    for key, label in FIDELITY.items():
        b = rec[key]["block"]
        r, p = b["rtl"]["golden"], b["pysim"]["golden"]
        rows.append({"label": label, "rtl": r["delay_p99"], "pysim": p["delay_p99"],
                     "err_rtl": r["miss_rate"] + r["fa_rate"], "err_pysim": p["miss_rate"] + p["fa_rate"]})
    fig, ax = plt.subplots(figsize=(7.2, 3.1), dpi=150)
    _style(ax)
    ax.grid(False, axis="y")
    ys = list(range(len(rows)))
    ax.axvline(0, color=INK2, linewidth=1, zorder=1)
    ax.axvspan(-1, 1, color=GRID, zorder=0)
    diffs = [r["rtl"] - r["pysim"] for r in rows]
    ax.scatter(diffs, ys, s=64, color=BLUE, zorder=3, edgecolors="white", linewidths=2)
    for y, row, d in zip(ys, rows, diffs):
        ax.annotate(f"{d:+.0f}", (d, y), xytext=(0, 8), textcoords="offset points", ha="center",
                    fontsize=8.5, color=INK)
        ax.annotate(f"p99: pysim {row['pysim']:,.0f}, RTL {row['rtl']:,.0f};  block error {100 * row['err_rtl']:.2f}% in both",
                    (1.02, y), xycoords=("axes fraction", "data"), va="center", fontsize=8.5, color=INK2)
    ax.set_yticks(ys, [r["label"] for r in rows])
    ax.set_ylim(len(rows) - 0.4, -0.7)
    ax.set_xlim(-20, 20)
    ax.set_xlabel("block delay p99, RTL minus pysim (cycles at 250 MHz); grey band: within a cycle", color=INK,
                  fontsize=9)
    ax.set_title("Whole design, full load, 1,000 blocks: RTL (xsim 2025.1) against pysim", color=INK,
                 fontsize=10, loc="left")
    fig.tight_layout()
    fig.savefig(OUT / "fidelity_p99.png", facecolor="white")
    plt.close(fig)
    return rows


def cg_pilots() -> dict:
    d = json.loads((ROOT / "docs" / "evaluation" / "agentic_dse" / "cg_pilots.json").read_text())
    objs = d["objectives"]
    t, w = d["time_to_target_h"]["traditional"], d["time_to_target_h"]["waveflow"]
    fig, ax = plt.subplots(figsize=(6.4, 2.9), dpi=150)
    _style(ax)
    ax.grid(True, axis="x", color=GRID, linewidth=0.8)
    ax.grid(False, axis="y")
    h = 0.36
    ys = list(range(len(objs)))
    ax.barh([y - h / 2 - 0.01 for y in ys], t, height=h, color=ORANGE, label="traditional (RTL and synthesis)")
    ax.barh([y + h / 2 + 0.01 for y in ys], w, height=h, color=BLUE, label="Waveflow (with pysim)")
    for y, a, b in zip(ys, t, w):
        ax.annotate(f"{a:.2f} h", (a, y - h / 2 - 0.01), xytext=(4, 0), textcoords="offset points",
                    va="center", fontsize=8.5, color=INK)
        ax.annotate(f"{b:.2f} h  ({a / b:.1f}x less)", (b, y + h / 2 + 0.01), xytext=(4, 0),
                    textcoords="offset points", va="center", fontsize=8.5, color=INK)
    ax.set_yticks(ys, objs)
    ax.invert_yaxis()
    ax.set_xlim(0, 3.3)
    ax.set_xlabel("tool time to the measured optimum (hours), one pilot per arm and objective", color=INK,
                  fontsize=9)
    ax.legend(frameon=False, fontsize=8.5, loc="upper right", labelcolor=INK)
    ax.set_title("CG study pilots: every agent found the optimum; Waveflow's sooner", color=INK, fontsize=10,
                 loc="left")
    fig.tight_layout()
    fig.savefig(OUT / "cg_pilots.png", facecolor="white")
    plt.close(fig)
    return d


SITE_PILOTS = ROOT / "docs" / "evaluation" / "agentic_dse" / "site_pilots.json"


def summarize_site_pilots(root: Path) -> dict:
    """The site study's pilots from their records (``<root>/pilot/<arm>/site_levels/seed00``: ``record.json``,
    ``ledger.jsonl``), scored by ``dse/agent/score.py`` -> ``site_pilots.json`` (committed; the records are not)."""
    from examples.aoa_detect.dse.agent.score import score_ledger

    out = {"_source": "examples/aoa_detect/dse/agent/run.py --pilot, scored by dse/agent/score.py; records under "
                      "the lab machine's ~/sundeep/dse_runs/aoa_site (not committed)", "arms": {}}
    for arm in ("traditional", "waveflow"):
        rec = Path(root) / "pilot" / arm / "site_levels" / "seed00"
        r = json.loads((rec / "record.json").read_text())
        s = score_ledger([json.loads(x) for x in (rec / "ledger.jsonl").read_text().splitlines()])
        out["arms"][arm] = {
            "model": r["settings"]["model"], "effort": r["settings"]["effort"], "void": r["void"],
            "turns": r["result"]["num_turns"], "wall_s": round(r["wall_s"], 1),
            "cost_usd": round(r["usage"]["total_cost_usd"], 3), "output_tokens": r["usage"]["output_tokens"],
            "tool_s": {k: round(v, 1) for k, v in r["budget"]["by_function"].items()},
            "spent_s": round(s["spent_s"], 1), "clock_s": round(s["clock_s"], 1), "confirm_s": round(s["confirm_s"], 1),
            "levels": {lv: {"design": v["submitted"], "p99": round(v["p99"]), "block_error": round(v["block_error"], 4),
                            "regret": v["regret"]} for lv, v in s["levels"].items()},
        }
    SITE_PILOTS.write_text(json.dumps(out, indent=1) + "\n")
    return out


def site_pilots() -> dict:
    """``site_pilots.png``: each arm's tool time by tool, the site's pilots (``site_pilots.json``)."""
    d = json.loads(SITE_PILOTS.read_text())
    tools = [("rtlsim", "RTL simulation", ORANGE), ("synth", "synthesis and implementation", "#f2a600"),
             ("pysim", "pysim", BLUE), ("calibrate", "pysim's calibration", "#00b894")]
    arms = [("traditional", "traditional"), ("waveflow", "Waveflow")]
    fig, ax = plt.subplots(figsize=(6.4, 2.9), dpi=150)
    _style(ax)
    ax.grid(True, axis="x", color=GRID, linewidth=0.8)
    ax.grid(False, axis="y")
    for y, (arm, _lab) in enumerate(arms):
        left = 0.0
        for key, name, color in tools:
            h = d["arms"][arm]["tool_s"].get(key, 0.0) / 3600.0
            if h <= 0:
                continue
            ax.barh(y, h, left=left, height=0.5, color=color, edgecolor="white", linewidth=2,
                    label=name if y == 1 or key in ("rtlsim", "synth") and y == 0 else None)
            if h >= 1.5:
                ax.annotate(f"{h:.1f}", (left + h / 2, y), ha="center", va="center", fontsize=8, color=INK)
            left += h
        a = d["arms"][arm]
        ax.annotate(f"{left:.1f} h  ({a['turns']} turns, ${a['cost_usd']:.2f})", (left, y), xytext=(5, 0),
                    textcoords="offset points", va="center", fontsize=8.5, color=INK)
    ax.set_yticks([0, 1], [lab for _a, lab in arms])
    ax.invert_yaxis()
    ax.set_xlim(0, 36)
    ax.set_xlabel("tool hours charged, by tool (one pilot per arm; both found the best design at every level)",
                  color=INK, fontsize=9)
    handles, labels = ax.get_legend_handles_labels()
    seen = dict(zip(labels, handles))
    ax.legend(seen.values(), seen.keys(), frameon=False, fontsize=8, loc="upper left", labelcolor=INK, ncol=4,
              bbox_to_anchor=(-0.02, -0.32))
    ax.set_title("Site study pilots: the same designs, half the tool time with pysim", color=INK, fontsize=10,
                 loc="left")
    fig.tight_layout()
    fig.savefig(OUT / "site_pilots.png", facecolor="white", bbox_inches="tight")
    plt.close(fig)
    return d


def main(argv: list[str] | None = None) -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pilots", type=Path, default=None,
                    help="the site pilots' records root: summarize them into site_pilots.json first")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    if a.pilots:
        summarize_site_pilots(a.pilots.expanduser())
    for row in fidelity():
        print(row)
    cg_pilots()
    site_pilots()
    print("wrote", sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
