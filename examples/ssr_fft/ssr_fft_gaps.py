"""ssr_fft_gaps.py -- ``SsrFft``'s interval after an input gap, at RTL, for each commutator form.

    python -m examples.ssr_fft.ssr_fft_gaps --lengths 1024 --commutator delay buffer

``plans/ssr_fft_gap_throughput.md``.  For each length and commutator (``SsrFft(commutator=...)``,
ping-pong reorder, the ``RadixWord`` boundary, a fixed direction): csynth in
``work/ssr_fft/gaps_L<L>_<commutator>`` (only if the RTL is missing or stale), then XSI runs of
frames a constant gap apart -- each gap of :func:`const_gaps` -- and of the random gaps the earlier
measurement used (``examples/os_filterbank/fidelity.py``'s ``fft_random``: a third 0, the rest
uniform in ``1 .. 2L/R``).  Per run: every frame's bits against the golden, each interval between
consecutive frames' last output beats against ``L/R + g``, and each frame's latency (first input
beat to last output beat) -- one value for every frame of every run when the latency does not depend
on arrival phase.  And the pysim on the same gaps, frame by frame: each frame's last output beat, counted
from the first input beat, against the RTL's (``pysim_minus_rtl``).  From csynth's own XML: per task, the estimated clock period, every loop's II and
depth, and the resources; and the top's.  Records everything in ``gaps.json`` beside this file, keyed
``L<L>_<commutator>``.  Vitis HLS / xsim 2025.1, ``xczu48dr`` at 250 MHz (the RFSoC 4x2 target).
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import date
from pathlib import Path

import numpy as np

from waveflow.build.composite_gen import RFSOC4X2_PART, RFSOC4X2_PERIOD_NS
from waveflow.build.trace_steps import rtl_staleness
from waveflow.dsp.ssr_fft import rtl
from waveflow.dsp.ssr_fft.hls import COMMUTATORS, config_namespace
from waveflow.dsp.ssr_fft.model import Geometry

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RECORD = HERE / "gaps.json"
REORDER = "pingpong"
N_CONST = 12           # frames a constant-gap run
N_RANDOM = 24          # frames in the random run
#: fft_corr's critical path at 250 MHz (csynth, Vitis 2025.1): the ceiling every task must stay under.
CEILING_NS = 2.901


def const_gaps(length: int) -> list[int]:
    """0, 1, and gaps across one and two frames: at L = 1024, 0 1 16 128 255 256 384 (the plan's list)."""
    nw = length // 4
    return sorted({0, 1, nw // 16, nw // 2, nw - 1, nw, nw + nw // 2})


def random_gaps(length: int, n_frames: int = N_RANDOM, seed: int = 0) -> list[int]:
    """``fft_random``'s gaps (``examples/os_filterbank/fidelity.py``): a third 0, the rest 1 .. 2L/R."""
    nw = length // 4
    rng = np.random.default_rng(1000 + length + seed)
    return [0 if rng.random() < 1 / 3 else int(rng.integers(1, 2 * nw + 1)) for _ in range(n_frames - 1)]


def work_root(length: int, commutator: str) -> Path:
    return REPO / "work" / "ssr_fft" / f"gaps_L{length}_{commutator}"


def _num(xml: str, tag: str) -> float | None:
    m = re.search(rf"<{tag}>([\d.]+)</{tag}>", xml)
    return float(m.group(1)) if m else None


def _resources(xml: str) -> dict:
    block = xml[xml.index("<AreaEstimates>"):]
    block = block[block.index("<Resources>"):block.index("</Resources>")]
    return {k.lower(): int(_num(block, k) or 0) for k in ("BRAM_18K", "URAM", "DSP", "FF", "LUT")}


def csynth_report(root: Path, length: int) -> dict:
    """The top's estimate and resources, and per task: estimate, loops (II, depth), resources."""
    rep = root / f"{rtl.TOP}_proj" / "solution1" / "syn" / "report"
    top = (rep / "csynth.xml").read_text(encoding="utf-8")
    ns = config_namespace(Geometry(length))
    tasks = {}
    for f in sorted(rep.glob(f"{ns}_*_csynth.xml")):
        xml = f.read_text(encoding="utf-8")
        loops = re.findall(r"<PipelineII>(\d+)</PipelineII>\s*<PipelineDepth>(\d+)</PipelineDepth>", xml)
        tasks[f.name[len(ns) + 1:-len("_csynth.xml")]] = {
            "est_clock_ns": _num(xml, "EstimatedClockPeriod"),
            "loops": [{"ii": int(a), "depth": int(b)} for a, b in loops],
            **_resources(xml)}
    return {"est_clock_ns": _num(top, "EstimatedClockPeriod"), **_resources(top), "tasks": tasks}


def build(length: int, commutator: str) -> tuple[Path, float | None]:
    """Generate and (if stale) csynth one build; return its root and the csynth seconds (None: reused)."""
    root = work_root(length, commutator)
    root.mkdir(parents=True, exist_ok=True)
    rtl.generate(root, length, n_frames=2, reorder=REORDER, commutator=commutator)
    if (root / f"{rtl.TOP}_proj").is_dir() and rtl_staleness(root, rtl.TOP) is None:
        return root, None
    t = time.time()
    rtl.synth(root)
    return root, round(time.time() - t)


def xsi_run(root: Path, length: int, commutator: str, gaps: list[int]) -> dict:
    """One XSI run, frames *gaps* apart: bits, intervals against ``L/R + g``, latencies."""
    n = len(gaps) + 1
    rtl.generate(root, length, n_frames=n, burst_gaps=gaps, reorder=REORDER, commutator=commutator)
    rtl.run_xsi(root)
    ok = rtl.check_bits(root, length, n)
    ft = rtl.frame_times(root, length)
    nw = length // 4
    interval = [int(x) for x in np.diff([f["done"] for f in ft])]
    ideal = [nw + g for g in gaps]
    r = {"gaps": gaps, "bits_exact": bool(len(ok) == n and all(ok)), "frames_out": len(ft),
         "interval": interval, "ideal": ideal,
         "excess": [a - b for a, b in zip(interval, ideal)],
         "latency": [int(f["done"] - f["in"]) for f in ft],
         "done": [int(f["done"] - ft[0]["in"]) for f in ft]}
    r.update(pysim_run(length, commutator, gaps, r["done"]))
    return r


def pysim_run(length: int, commutator: str, gaps: list[int], rtl_done: list[int]) -> dict:
    """The pysim on the same gaps: each frame's last output beat (cycles from the start, where the first
    input beat is), and its difference from the RTL's, frame by frame."""
    import tempfile

    from waveflow.dsp.ssr_fft.testbench import pysim_frame_cycles, run_pysim

    with tempfile.TemporaryDirectory() as tmp:
        tb = run_pysim(Path(tmp), length=length, n_frames=len(gaps) + 1, burst_gaps=list(gaps),
                       reorder=REORDER, commutator=commutator)
        done = [round(float(x)) for x in pysim_frame_cycles(tb)]
    return {"pysim_done": done, "pysim_minus_rtl": [a - b for a, b in zip(done, rtl_done)]}


def measure(length: int, commutator: str) -> dict:
    root, synth_s = build(length, commutator)
    report = csynth_report(root, length)
    t = time.time()
    const = {}
    for g in const_gaps(length):
        r = xsi_run(root, length, commutator, [g] * (N_CONST - 1))
        const[str(g)] = r
        print(f"L {length:4d} {commutator:6s} gap {g:4d}: interval {sorted(set(r['interval']))} "
              f"(L/R + g = {length // 4 + g}), latency {sorted(set(r['latency']))}, "
              f"bit-exact {r['bits_exact']}", flush=True)
    rnd = xsi_run(root, length, commutator, random_gaps(length))
    for g, r in const.items():
        print(f"L {length:4d} {commutator:6s} gap {g:>4s}: pysim - RTL per frame {sorted(set(r['pysim_minus_rtl']))}",
              flush=True)
    print(f"L {length:4d} {commutator:6s} random: pysim - RTL per frame {sorted(set(rnd['pysim_minus_rtl']))}",
          flush=True)
    print(f"L {length:4d} {commutator:6s} random: RTL {sum(rnd['interval'])} cycles against L/R + g "
          f"{sum(rnd['ideal'])}, excess per interval {sorted(set(rnd['excess']))}, latency "
          f"{sorted(set(rnd['latency']))}, bit-exact {rnd['bits_exact']}", flush=True)
    lat = sorted({x for r in [*const.values(), rnd] for x in r["latency"]})
    over = {k: v["est_clock_ns"] for k, v in report["tasks"].items()
            if (v["est_clock_ns"] or 0) > CEILING_NS}
    return {
        "L": length, "commutator": commutator, "reorder": REORDER, "boundary": "radixword",
        "tools": "Vitis HLS / xsim 2025.1", "part": RFSOC4X2_PART, "period_ns": RFSOC4X2_PERIOD_NS,
        "bits_exact": all(r["bits_exact"] for r in [*const.values(), rnd]),
        "interval_is_ideal": all(x == 0 for r in [*const.values(), rnd] for x in r["excess"]),
        "latency": lat, "tasks_over_ceiling": over,
        "const": const, "random": rnd, "csynth": report,
        "csynth_s": synth_s, "xsi_s": round(time.time() - t),
    }


def trace_task_hops(length: int, commutator: str, inverse: bool = False,
                    direction: str = "fixed") -> list[tuple[str, str, int]]:
    """Every task's latency at RTL, from a traced run (two frames back to back): each channel's first write
    less the one before it, in dataflow order -- ``[(inst, kind, cycles)]``, the task that writes the
    channel.  What :func:`~waveflow.dsp.ssr_fft.hw.latency_cycles` models, plus the cycle of pysim's own
    hop.  The forward fixed build is :func:`build`'s; an inverse or runtime one has its own root
    (``work/ssr_fft/hops_L<L>_<commutator>_<inv|rt>``), csynth'd only if stale."""
    kw = dict(reorder=REORDER, commutator=commutator, inverse=inverse, direction=direction)
    root = hops_root(length, commutator, inverse, direction)
    if not inverse and direction == "fixed":
        build(length, commutator)
    else:
        root.mkdir(parents=True, exist_ok=True)
        rtl.generate(root, length, n_frames=2, **kw)
        if not (root / f"{rtl.TOP}_proj").is_dir() or rtl_staleness(root, rtl.TOP) is not None:
            rtl.synth(root)
    rtl.generate(root, length, n_frames=2, burst_gaps=[0], **kw)
    rtl.run_xsi(root, trace=True)
    return read_task_hops(root, length)


def hops_root(length: int, commutator: str, inverse: bool = False, direction: str = "fixed") -> Path:
    if not inverse and direction == "fixed":
        return work_root(length, commutator)
    return REPO / "work" / "ssr_fft" / f"hops_L{length}_{commutator}_{'rt' if direction != 'fixed' else 'inv'}"


def read_task_hops(root: Path, length: int) -> list[tuple[str, str, int]]:
    """:func:`trace_task_hops`' reading of the traced run already in *root*."""
    from vcdvcd import VCDVCD  # type: ignore[import-untyped]

    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.utils.trace import load_trace

    scen = json.loads((root / rtl.SCENARIO_JSON).read_text(encoding="utf-8"))
    dut = rtl.SsrFftSystem(**scen).tb.dut
    kind = {t.task.inst: t.task.kind for t in dut.tasks}
    widths = {n: int(ep.bitwidth) for n, ep in dut.boundary}
    man = composite_top_spec(dut, width=next(iter(widths.values())), port_widths=widths).trace_manifest()
    (vcd,) = sorted((root / rtl.SYSTEM_DIR / rtl.SYSTEM_TOP).glob("*_trace.vcd"))
    net = man["channels"][0]["write"]["full_n"]
    names = [s for s in VCDVCD(str(vcd), only_sigs=True).signals if s.endswith("." + net)]
    bt = load_trace(man, vcd, scope=names[0].rsplit(".", 1)[0])
    first = {c["producer"]: int(bt.fifo_beats(c["id"], "write")[0]) for c in man["channels"]
             if c["kind"] != "sob"}
    from waveflow.utils.vcd import handshake_cycles

    order = list(first)
    pre = f"{config_namespace(dut.geo)}_"
    port = handshake_cycles(vcd, {"in": ("s_in_TVALID", "s_in_TREADY"), "out": ("m_out_TVALID", "m_out_TREADY")})
    # The boundary: s_in's first beat -> the first channel's write (its producer, the input task), and the
    # last channel's write -> m_out's first beat (the output task, which writes no channel).
    out = [(order[0].removeprefix(pre).removesuffix("_U0"), "in", first[order[0]] - int(port["in"][0]))]
    for prev, cur in zip(order, order[1:]):
        inst = cur.removeprefix(pre).removesuffix("_U0")
        out.append((inst, kind.get(inst, "?"), first[cur] - first[prev]))
    out.append(("out", "out", int(port["out"][0]) - first[order[-1]]))
    return out


def trace_hops(length: int, commutator: str) -> dict[str, tuple[int, int]]:
    """Each commutator's latency at RTL, from a traced run (two frames back to back): its output channel's
    first write less its input channel's, per commutator ``{inst: (D, cycles)}`` -- what ``latency_cycles``
    models (less the cycle of pysim's own hop).  The channels are read as ``fidelity.py --fft-tasks`` reads
    them.  Needs the build's csynth (:func:`build`)."""
    from vcdvcd import VCDVCD  # type: ignore[import-untyped]

    from waveflow.build.composite_gen import composite_top_spec
    from waveflow.utils.trace import load_trace

    root, _ = build(length, commutator)
    rtl.generate(root, length, n_frames=2, burst_gaps=[0], reorder=REORDER, commutator=commutator)
    rtl.run_xsi(root, trace=True)
    scen = json.loads((root / rtl.SCENARIO_JSON).read_text(encoding="utf-8"))
    dut = rtl.SsrFftSystem(**scen).tb.dut
    d = {t.task.inst: t.task.d for t in dut.tasks if t.task.kind.startswith("commutator")}
    widths = {n: int(ep.bitwidth) for n, ep in dut.boundary}
    man = composite_top_spec(dut, width=next(iter(widths.values())), port_widths=widths).trace_manifest()
    (vcd,) = sorted((root / rtl.SYSTEM_DIR / rtl.SYSTEM_TOP).glob("*_trace.vcd"))
    net = man["channels"][0]["write"]["full_n"]
    names = [s for s in VCDVCD(str(vcd), only_sigs=True).signals if s.endswith("." + net)]
    bt = load_trace(man, vcd, scope=names[0].rsplit(".", 1)[0])
    first = {c["producer"]: int(bt.fifo_beats(c["id"], "write")[0]) for c in man["channels"]
             if c["kind"] != "sob"}
    order = list(first)
    out = {}
    for prev, cur in zip(order, order[1:]):
        inst = cur.removeprefix(f"{config_namespace(Geometry(length))}_").removesuffix("_U0")
        if inst in d:
            out[inst] = (d[inst], first[cur] - first[prev])
    return out


def write_record(data: dict) -> None:
    """``gaps.json``, a list of numbers on one line (a per-frame list a line, not a number a line)."""
    text = json.dumps(data, indent=1)
    text = re.sub(r"\[\s*(-?\d+(?:\s*,\s*-?\d+)*)\s*\]",
                  lambda m: "[" + ", ".join(re.split(r"\s*,\s*", m.group(1).strip())) + "]", text)
    RECORD.write_text(text + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lengths", type=int, nargs="+", default=[1024])
    ap.add_argument("--commutator", nargs="+", default=["buffer"], choices=COMMUTATORS)
    ap.add_argument("--pysim-only", action="store_true",
                    help="recompute only the pysim columns, against the RTL already recorded")
    ap.add_argument("--trace-hops", action="store_true",
                    help="trace each commutator's latency at RTL (no record written)")
    a = ap.parse_args()
    data = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else {"runs": {}}
    if a.trace_hops:
        k = {"delay": 3, "buffer": 4}
        for n in a.lengths:
            for c in a.commutator:
                hops = trace_hops(n, c)
                print(f"L {n:4d} {c:6s}: " + "  ".join(f"{i} D={dd}: {cyc} = {k[c]}D+{cyc - k[c] * dd}"
                                                      for i, (dd, cyc) in hops.items()), flush=True)
        return
    if a.pysim_only:
        for n in a.lengths:
            for c in a.commutator:
                rec = data["runs"][f"L{n}_{c}"]
                for r in [*rec["const"].values(), rec["random"]]:
                    r.update(pysim_run(n, c, r["gaps"], r["done"]))
                off = sorted({x for r in [*rec["const"].values(), rec["random"]] for x in r["pysim_minus_rtl"]})
                print(f"L {n:4d} {c:6s}: pysim - RTL per frame, every run: {off}", flush=True)
        write_record(data)
        return
    for n in a.lengths:
        for c in a.commutator:
            r = measure(n, c)
            r["date"] = date.today().isoformat()
            data["runs"][f"L{n}_{c}"] = r
            data["runs"] = dict(sorted(data["runs"].items(), key=lambda kv: (kv[1]["L"], kv[1]["commutator"])))
            write_record(data)
            s = r["csynth"]
            print(f"L {n:4d} {c:6s}: bits {r['bits_exact']}, interval L/R + g {r['interval_is_ideal']}, "
                  f"latency {r['latency']}, est {s['est_clock_ns']} ns, BRAM {s['bram_18k']} URAM {s['uram']} "
                  f"DSP {s['dsp']} FF {s['ff']} LUT {s['lut']}, tasks over {CEILING_NS}: {r['tasks_over_ceiling']}",
                  flush=True)


if __name__ == "__main__":
    main()
