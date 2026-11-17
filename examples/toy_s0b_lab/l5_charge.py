"""l5_charge.py -- S0b L5: tool times per part and option, and the calibration charge (``plans/
toy_shared_memory.md``).  Reads L1-L4's JSON; writes ``L5.json``.

**Tool times** (what the harness of section 3 charges): csynth, synthesis and XSI build seconds per
part and option, and the XSI rates, each with the condition it was measured at.

**The calibration charge**: the tool-seconds of the runs a real PySim of the toy would need, listed
run by run as ``examples/dse_cg/calibration.py`` does -- the crossbar's arbitration probes (L2), the
memory's harness and its traced burst runs (L3), and the syntheses a resource model is fitted on (L4)
-- each with the JSON row it comes from.  The traffic generator and the data-dependent stage do not
exist as hardware, so nothing is charged for them; they are listed as not charged.

    python -m examples.toy_s0b_lab.l5_charge
"""
from __future__ import annotations

import json

import numpy as np

from examples.toy_s0b_lab.common import LAB, Results, make_logger

log = make_logger("l5")


def load(task: str) -> dict:
    p = LAB / f"{task}.json"
    return json.loads(p.read_text()) if p.exists() else {"rows": {}}


def tool_times(L1, L2, L3, L4) -> dict:
    out: dict = {"xsi": {}, "csynth": {}, "synth": {}}
    # XSI: build phases and run rates per design (L1), per condition.
    for k, f in (L1.get("fit") or {}).items():
        out["xsi"][f"L1/{k}"] = {"build_s": f["build_s"], "build_phases": f["build_phases"],
                                  "run_startup_s": f["startup_s"], "cycles_per_s": f["cycles_per_s_fit"]}
    for k, r in L2["rows"].items():
        out["xsi"][f"L2/{k}"] = {"build_s": r["build"]["wall_s"], "build_phases": r["build"]["phases"],
                                  "run_s": r["run"]["wall_s"], "condition": "traced; beside <= 1 other job"}
    l3pts = [r for k, r in L3["rows"].items() if k.startswith("point/")]
    if l3pts:
        def ph(r, name):
            return r["flow"]["tool_s"].get(f"phase:{name}")
        for name in ("compile_rtl", "elaborate", "compile_tb", "simulate"):
            xs = [ph(r, name) for r in l3pts if ph(r, name) is not None]
            if xs:
                out["xsi"][f"L3/points/{name}"] = {"median_s": float(np.median(xs)), "min_s": min(xs),
                                                   "max_s": max(xs), "n": len(xs)}
    # csynth (vitis-run) per part.
    for k, r in L3["rows"].items():
        if k.startswith("hls/"):
            out["csynth"][f"mem_copy/{k}"] = r["vitis_run_s"]
    for k, r in L4["rows"].items():
        if k.startswith("rf/"):
            out["csynth"][f"rf_samp_buf_rx/{k}"] = r["tool_s"].get("vitis-run") or RF_D256_CSYNTH_S
            out["synth"][f"rf_samp_buf_rx/{k}"] = {"synth_s": r["synth_s"], "wall_s": r["vivado_wall_s"]}
        elif k.startswith("xbar/"):
            out["synth"][k] = {"ip_gen_s": r["ip_gen_s"], "synth_s": r["synth_s"], "impl_s": r["impl_s"],
                               "wall_s": r["wall_s"]}
        elif k.startswith("mc/"):
            out["synth"][f"mem_copy/{k}"] = {"synth_s": r["synth_s"], "wall_s": r["wall_s"]}
    return out


#: The subset of L4 a resource model of the toy's parts is fitted on (the headline charge): the
#: sample buffer at three depths, the crossbar at its three shapes (64-bit SAMD, the toy's), the
#: reader / writer at two burst lengths.  The rest of L4 is charged only in the conservative variant.
L4_SUBSET = {"rf/d256", "rf/d1024", "rf/d8192", "xbar/2x1/SAMD/d64", "xbar/2x2/SAMD/d64",
             "xbar/3x1/SAMD/d64", "mc/b4", "mc/b32"}


#: The depth-256 csynth, run by the first rf attempt (``vitis-run`` span in logs/l4_events.jsonl)
#: before its ``system_synth`` failed; the recorded row reused it.
RF_D256_CSYNTH_S = 15.34


def ip_gen_seconds() -> list[tuple]:
    """The crossbar IPs generated outside a recorded row: ``(what, seconds, source)`` from the event
    logs (``vivado gen_xbar.tcl`` spans)."""
    from examples.toy_s0b_lab.common import LOGS

    out = []
    for log_name, what in (("l1_events.jsonl", "2x1 SAMD 64-bit (L1; the L2 SAMD probes reuse it)"),
                           ("l2_events.jsonl", "2x1 SASD 64-bit (L2)"),
                           ("l3test_events.jsonl", "2x1 SAMD 64-bit, the L3 system's (L3)")):
        p = LOGS / log_name
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            e = json.loads(line)
            if e.get("kind") == "tool" and e.get("name") == "vivado" and \
                    (e.get("attrs") or {}).get("script") == "gen_xbar.tcl":
                out.append((what, round(float(e["elapsed"]), 1), f"logs/{log_name}: vivado gen_xbar.tcl span"))
    return out


def charge(L1, L2, L3, L4) -> tuple[list, list, list]:
    """``CHARGED`` (the headline), ``EXTRA`` (the rest of L4: the conservative variant) and
    ``NOT_CHARGED`` rows: ``(unit, what, seconds, source)``."""
    ch, extra, nc = [], [], []
    for what, sec, src in ip_gen_seconds():
        ch.append(("crossbar", f"IP generation (create_ip), {what}", sec, src))
    for k, r in L2["rows"].items():
        s = r["build"]["wall_s"] + r["run"]["wall_s"]
        ch.append(("crossbar", f"arbitration probes, {k} (13 probes, traced): XSI build + run", round(s, 1),
                   f"L2.json rows/{k}: build.wall_s + run.wall_s"))
    for k, r in L3["rows"].items():
        if k.startswith("memcal/"):
            ch.append(("memory", f"its own harness at rate {r['rate']} (dse_cg's calib script): RTL + pysim + fit",
                       r["wall_s"], f"L3.json rows/{k}: wall_s"))
    for k, r in L3["rows"].items():
        if k.startswith("hls/"):
            ch.append(("memory", f"mem_copy csynth at max burst {r['burst']} (the traced masters)",
                       r["vitis_run_s"], f"L3.json rows/{k}: vitis_run_s"))
    pts = {k: r for k, r in L3["rows"].items() if k.startswith("point/")}
    if pts:
        s = sum(r["flow"]["wall_s"] for r in pts.values())
        ch.append(("memory", f"burst timing traced at {len(pts)} points (banks x rate x burst x mapping): "
                   "system flow through system_xsi (2x2 and 2x4 crossbar IPs included)", round(s, 1),
                   "L3.json rows/point/*: flow.wall_s"))
    for k, r in L4["rows"].items():
        if k.startswith("xbar/"):
            row = ("crossbar", f"resources {r['shape']} {r['mode']} {r['dw']}-bit: IP + synth + impl",
                   r["wall_s"], f"L4.json rows/{k}: wall_s")
        elif k.startswith("rf/"):
            sec, src = r["wall_s"], f"L4.json rows/{k}: wall_s"
            if r["tool_s"].get("vitis-run") is None:
                # Its csynth ran in the first rf attempt (system_synth failed after it), not in this row.
                sec = round(sec + RF_D256_CSYNTH_S, 1)
                src += f" + {RF_D256_CSYNTH_S} s csynth in the first attempt (logs/l4_events.jsonl)"
            row = ("sample buffer", f"resources at depth {r['depth']}: codegen + csynth + system_rtl + "
                   "OOC synthesis", sec, src)
        elif k.startswith("mc/"):
            row = ("MemRStream/MemWStream", f"resources at burst {r['burst']}: OOC synthesis",
                   r["wall_s"], f"L4.json rows/{k}: wall_s (its csynth is charged under memory)")
        else:
            continue
        (ch if k in L4_SUBSET else extra).append(row)
    nc.append(("traffic generator", "not hardware: made up in S1, nothing to measure", None, ""))
    nc.append(("data-dependent stage", "not hardware: made up in S1 (a sweep of the DUT stage would go here)",
               None, ""))
    rate_rows = [k for k in L1["rows"] if "/run/" in k or k.endswith("/build")]
    if rate_rows:
        s = sum(L1["rows"][k]["wall_s"] for k in rate_rows)
        nc.append(("tool rates", "L1's speed runs: they set the harness's charges, not a model's input",
                   round(s, 1), "L1.json rows/*/run/*, */build: wall_s"))
    nc.append(("development", "the first memcal (failed: span too small), the L3 test point, the probes of "
               "the system flows before VIV was set", None, "logs/l3.out, l3test.out, probe_*.log"))
    return ch, extra, nc


def harness(tt: dict, L1: dict) -> dict:
    """What section 3's tool table should charge at the toy's size: medians per tool."""
    def med(xs):
        xs = [float(x) for x in xs if x is not None]
        return {"median": round(float(np.median(xs)), 1), "min": round(min(xs), 1), "max": round(max(xs), 1),
                "n": len(xs)} if xs else None
    syn = tt["synth"]
    xsi = tt["xsi"]
    out = {
        "hls_estimate_csynth_s": med(tt["csynth"].values()),
        "synth_ooc_s (Vivado synth_design, kernels)": med(v["synth_s"] for k, v in syn.items() if not k.startswith("xbar")),
        "synth_ooc_s (axi_crossbar)": med(v["synth_s"] for k, v in syn.items() if k.startswith("xbar")),
        "impl_s (axi_crossbar place + route)": med(v["impl_s"] for k, v in syn.items() if k.startswith("xbar")),
        "xsi_build_s (untraced, L1)": med(v["build_s"] for k, v in xsi.items() if k.startswith("L1/")),
        "xsi_build_s (traced, L2)": med(v["build_s"] for k, v in xsi.items() if k.startswith("L2/")),
        "xsi_run_startup_s (L1)": med(v["run_startup_s"] for k, v in xsi.items() if k.startswith("L1/")),
        "rtl_cycles_per_s (L1, alone)": {k.split("/")[1]: v["cycles_per_s"] for k, v in xsi.items()
                                         if k.startswith("L1/") and k.endswith("/alone")},
        "pysim_cycles_per_s (L1, 10^6 cycles)": {r["design"]: r["cycles_per_s"] for k, r in L1["rows"].items()
                                                  if "/pysim/" in k},
    }
    return out


def main() -> None:
    L1, L2, L3, L4 = (load(t) for t in ("L1", "L2", "L3", "L4"))
    res = Results("L5")
    tt = tool_times(L1, L2, L3, L4)
    ch, extra, nc = charge(L1, L2, L3, L4)
    total = round(sum(s for _, _, s, _ in ch if s), 1)
    cons = round(total + sum(s for _, _, s, _ in extra if s), 1)
    res.data["tool_times"] = tt
    res.data["harness"] = harness(tt, L1)
    keys = ("unit", "what", "seconds", "source")
    res.data["charged"] = [dict(zip(keys, r)) for r in ch]
    res.data["charged_conservative_extra"] = [dict(zip(keys, r)) for r in extra]
    res.data["not_charged"] = [dict(zip(keys, r)) for r in nc]
    res.data["calibration_s"] = total
    res.data["calibration_s_conservative"] = cons
    res.data["l4_subset"] = sorted(L4_SUBSET)
    by_unit: dict = {}
    for u, _, s, _ in ch:
        by_unit[u] = round(by_unit.get(u, 0) + (s or 0), 1)
    res.data["calibration_s_by_unit"] = by_unit
    res.save()
    log(f"conservative (all of L4): {cons} s ({cons / 3600:.2f} h)")
    log(f"calibration charge: {total} s ({total / 3600:.2f} h); by unit {by_unit}")


if __name__ == "__main__":
    main()
