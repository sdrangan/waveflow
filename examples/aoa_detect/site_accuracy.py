"""site_accuracy.py -- the untimed phase on the three-sector site: the golden's formats and thresholds
against float (``docs/examples/aoa_detect/param.md``, *The golden at these values*; the handoff's step 3).

    python -m examples.aoa_detect.site_accuracy [--blocks 3000] [--seed 31]

The same procedure as ``param.md``'s table, on the ray-traced site's accuracy workload
(``accuracy_workload(mode="rt", C=12, n_sect=3)``: positions and multipath from the Denver pool, the best
sector's per-element SNR uniform in [-20, 30] dB), with the arrivals gated by sector as the design does
(``GoldenConfig(n_sect=3, gate_shift=1)``) and scored by ``score.score_sectors`` (correct in any sector,
one grid cell).  Each variant runs the golden on the same blocks (an 8-bit input re-quantizes them).

Variants: float; the proposed formats; a 12-bit Q-hat; an 8-bit input; a 16 x 4 grid; the gate ten times
more sensitive; the gate off (no sector gating); and, for the open question of the elevation grid, the
grid widened to -25 degrees.  Writes ``site_accuracy.json`` beside this file.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.score import score_sectors, snr_at_pd
from examples.aoa_detect.workload import Workload, accuracy_workload

SITE = {"mode": "rt", "C": 12, "n_sect": 3}
GATE = {"n_sect": 3, "gate_shift": 1}
OUT = Path(__file__).resolve().parent / "site_accuracy.json"

#: name -> (golden overrides, workload overrides)
VARIANTS = {
    "float": ({"fixed": False}, {}),
    "proposed formats": ({}, {}),
    "Q-hat in 12 bits": ({"q_bits": 12}, {}),
    "8-bit input": ({"in_bits": 8}, {"in_bits": 8}),
    "grid 16 x 4": ({"L_phi": 16, "L_eps": 4}, {}),
    "gate at 1e-2": ({"pfa_gate": 1e-2}, {}),
    "no sector gating": ({"gate_shift": None}, {}),
    "elevation grid to -25 deg": ({"eps_range_deg": (-25.0, 0.0)}, {}),
}


def run(blocks: int = 3000, seed: int = 31) -> dict:
    wcfg = accuracy_workload(seed=seed, **SITE)
    cache: dict = {}
    out = {"blocks": blocks, "seed": seed, "workload": "accuracy_workload(mode='rt', C=12, n_sect=3)",
           "gating": GATE, "variants": {}}
    ref = None
    for name, (gkw, wkw) in VARIANTS.items():
        wk = tuple(sorted(wkw.items()))
        if wk not in cache:
            w = Workload(replace(wcfg, **wkw))
            cache[wk] = (list(w.blocks(blocks)), w.finish(), int(w.clipped.sum()))
        bl, truth, clipped = cache[wk]
        g = AoaGolden(GoldenConfig(C=12, **{**GATE, **gkw}))
        g.run(bl)
        s = score_sectors(g.decisions, truth, blocks, wcfg, g.cfg)
        det = np.asarray(s.emitter_detected, dtype=bool)
        if name == "float":
            ref = det
        out["variants"][name] = {
            "snr50_db": round(snr_at_pd(s, 0.5), 2), "snr90_db": round(snr_at_pd(s, 0.9), 2),
            "emitters": s.emitters, "missed": s.missed,
            "format_loss": int((ref & ~det).sum()), "recovered": int((~ref & det).sum()),
            "false_alarms": s.false_alarms, "early_stops": s.early_stops,
            "angle_median_deg": round(float(np.median(s.angle_err_deg)), 2),
            "angle_p90_deg": round(float(np.percentile(s.angle_err_deg, 90)), 2),
            "searches": g.counts["searches"], "clipped_parts": clipped,
            "stream_detected_fraction": round(float(np.mean(s.stream_detected)), 3),
        }
        print(name, out["variants"][name], flush=True)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--blocks", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=31)
    a = ap.parse_args(argv)
    res = run(a.blocks, a.seed)
    OUT.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()
