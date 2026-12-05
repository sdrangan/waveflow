"""oracle.py -- evaluating a design: the designer's pysim, and the stand-in for RTL ("truth").

``evaluate(design, model)`` runs the whole DUT (``examples/aoa_detect/system.py``, behind the one adaptor
front the generator builds) on a workload and returns the three objectives, all minimized:

* ``loss``: the fraction of the emitters the fixed-point golden detects that the system misses;
* ``p99``: the 99th percentile of a search's decision time, cycles (from its block's arrival);
* ``util``: the tightest resource's utilization (:func:`~examples.aoa_detect.dse.space.resources`);
  above 1 the design does not fit.

**The two models.**

* ``"pysim0"``: the same, as it stood before RTL found the one adaptor front: each of the ring's
  windows on its own crossbar port.  The designer's model for the fair blind control.
* ``"pysim"``: what a designer runs -- every block as modelled (the windows, the crossbar and the stream
  blocks calibrated; the units' compute, the controller and the capture's end-of-block analytic).
* ``"truth"``: the stand-in for RTL until RTL runs of every point are affordable.  It is pysim with the
  errors pysim is expected to make, so pysim is not right by construction (:data:`TRUTH`):

  - **biases per block type** on the analytic numbers -- the systolic compute 15% slower, the vector
    unit's tail 40% longer, the controller 6 cycles a message instead of 4 (the capture's end of block
    is measured at RTL now, ``plans/aoa_capture_rtl.md``, so truth and pysim share it);
  - **a hidden effect**: ``SystolicEngine`` is characterized up to 8 lanes, so truth runs a 16 x 16 array
    at 8 lanes (its scan's tiles drain at 32 cycles, not 16), which the designer's pysim does not know;
  - **the crossbar at 512 bits**, measured only at 128: 2 cycles more a request, 1 more a beat back.

  These are hypotheses, sized to the errors seen so far (the reads within 0.3%, the units' compute
  unmeasured); ``plans/aoa_devices_rtl.md`` measures each, and the values here are then replaced.

**What an evaluation costs** (:func:`cost_seconds`): pysim's is its wall time. Truth's is what an RTL
simulation of the same trace would take, ``cycles / XSIM_CYCLES_PER_S``, an assumption until Part E of
``plans/aoa_devices_rtl.md`` times one.

Evaluations are cached (``cache/<model>.jsonl``, keyed by the design, the model and the workload).
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from examples.aoa_detect.dse.space import Design, resources
from examples.aoa_detect.units import ENGINE_FED_CYCLES
from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.schemas import Kind
from examples.aoa_detect.score import (block_answers, block_truth, score, score_blocks, score_sectors,
                                      stream_commit_cycles, stream_loss)
from examples.aoa_detect.study import system_decisions
from examples.aoa_detect.system import BLOCK_CYCLES, AoaSystem
from examples.aoa_detect.workload import Workload, timing_workload

#: The model version the sweeps run on (``cache/README.md``): its cache directory.
MODEL_VERSION = "v3"
#: The site's (``C = 12``) cache directory: ``"v4"``, the ring's records the v4 rule chose its load on
#: (event metric only); ``"v5"``, the ring and the buffer pool, each record with the per-block metric
#: besides (``plans/aoa_buffer_pool.md``); ``"v6"``, the same with the model frozen for the paper: a late
#: search charged the RTL's measured time (``units.SearchUnit.LATE_CYCLES``) and the pool's end of block
#: measured (``capture.END_CYCLES_POOL_C12``).  ``SITE_VERSION >= "v5"`` adds the per-block metric.
#: ``"v7"``: v6 with the pool's catch-up fix (a channel caught up at a block's end may hold that block) and
#: the pool's units charged their measured tails (``units.POOL_CHECK_SAVED_CYCLES``; both
#: ``plans/aoa_buffer_pool.md``, the user's decisions, 2026-12-01): the ring's records are v6's, copied
#: (neither change touches the ring; checked byte for byte but the wall time), every pool record re-run.
#: ``"v8"``: v7 with the ring's catch-up end of block by R (``capture.RING_CU_SCAN_C12``; the user's
#: decision, 2026-12-01): the ring's catch-up records at R = 2 and 4 re-run, the rest v7's, copied.
#: ``"v9"``: v8 on the systolic core v2 (``plans/systolic_core_v2.md``, Phase 2a, merged 2026-12-03): the
#: search unit's measured cycles (``units.ENGINE_FED_CYCLES``, ``SearchUnit.LATE_CYCLES``), its sequencer fit and
#: resources (``space.SEARCH_UNIT_V4``) moved, so every record is re-run.
#: ``"v10"``: v9 with the capture's word energy in a registered tree (``plans/aoa_buffer_pool.md``, *The capture's
#: word energy at 4 ns*; the user's decision, 2026-12-04): every C = 12 end of block one cycle later
#: (``capture.END_CYCLES_C12`` 68 / 54, ``END_CYCLES_POOL_C12`` 45), so every record is re-run.
SITE_VERSION = "v10"
CACHE = Path(__file__).resolve().parent / "cache" / MODEL_VERSION
#: The truth oracle's deviations from the designer's pysim (see the module docstring).
TRUTH = {"search_scale": 1.15, "check_scale": 1.4, "msg_cycles": 6,
         "lanes_max": 8, "xbar_512": {"xbar_latency": 4.0, "xbar_travel": 4.0, "xbar_return": 2.0}}
#: The stand-in for RTL with only the deviations no RTL run has measured yet: the systolic unit's compute
#: (its engine is a stand-in at Part E).  The vector unit's tail and the controller are measured (v2
#: carries them in pysim), and the crossbar at 512 bits is inside Part E's whole-DUT run, which pysim
#: matched to 0.2% of p99.  The model ``"truth_meas"``.
TRUTH_MEAS = {"search_scale": 1.15, "lanes_max": 8}
#: The stand-in once the fed engine is measured (lab/engine-fed, 80afe92d: the emitter's search on the fed
#: 16 x 16 engine at RTL in 612 cycles back to back, against the analytic 598; at 16 lanes).  Every other
#: block as pysim models it, which Part E matched to 0.2% of p99.  The model ``"truth_fed"``.
TRUTH_FED = {"search_scale": 612 / 598}
#: Assumed xsim speed on the whole design, cycles a second (to be measured, Part E).
XSIM_CYCLES_PER_S = 5_000.0
#: The workload of the benchmark: the timing workload, 500 blocks (4.2 ms), seed 1.
WORKLOAD = {"seed": 1, "blocks": 500}
#: The workloads a benchmark can run on: ``timing_workload()`` with these overrides.
WORKLOADS = {"timing": {}, "no_pulse": {"p_pulse_enter": 0.0}}
#: The load scan (``plans/aoa_agentic.md``, *The workload*): the timing workload with its emitters'
#: arrivals scaled by ``s`` -- activations (``p_on``), bursts (``p_burst``) and pulsing episodes
#: (``p_pulse_enter``) -- and their durations kept.  ``load1`` is the timing workload itself.
LOAD_SCAN = (0.75, 0.5, 0.35, 0.25)
for _s in LOAD_SCAN:
    WORKLOADS[f"load{_s:g}"] = {"p_on": 3 / 16 * _s, "p_burst": _s / 50, "p_pulse_enter": _s / 200}

#: **v4: the three-sector site** (``plans/aoa_sionna_workload.md``): the ray-traced Denver workload at
#: ``C = 12`` (three sectors of four frequency channels), scored per emitter when correct in any sector
#: (``score.score_sectors``), its designs v4's (``space.designs("v4")``, two words a cycle).  ``site`` is
#: the timing workload's process on it; ``site_load<s>`` its arrivals scaled by ``s``, as the load scan.
#: A burst and a pulsing episode take **half** the frequency channels, as at ``C = 8`` (``workload.md``:
#: 4 of 8): 2 of the site's 4 (the user's decision, 2026-11-30, after the first scan with 4 of 4 -- every
#: stream on the site at once -- passed at no load: ``cache/v4/scan1_fed_kpulse4/``).
SITE = {"mode": "rt", "C": 12, "n_sect": 3, "k_burst": 2, "k_pulse": 2}
WORKLOADS["site"] = dict(SITE)
for _s in LOAD_SCAN:
    WORKLOADS[f"site_load{_s:g}"] = {**SITE, **WORKLOADS[f"load{_s:g}"]}


#: **Sector gating** (``golden.sector_gate``): ``siteg`` and ``siteg_load<s>`` are the site's workloads
#: with the golden's and the capture's arrivals gated to the sectors within 3 dB of a frequency's
#: strongest (``gate_shift`` 1): half the searches, the same detections (1,000 blocks of ``site``).
SITE_GATE = {"n_sect": 3, "gate_shift": 1}
WORKLOADS["siteg"] = dict(SITE)
for _s in LOAD_SCAN:
    WORKLOADS[f"siteg_load{_s:g}"] = dict(WORKLOADS[f"site_load{_s:g}"])


def is_site(wl: str) -> bool:
    """A v4 workload: the three-sector site."""
    return wl.startswith("site")


def golden_kw(wl: str) -> dict:
    """The golden's configuration beyond ``C`` for workload *wl*: the gated site's sector gating."""
    return dict(SITE_GATE) if wl.startswith("siteg") else {}


_wl_cache: dict = {}


class Blocks:
    """A trace's blocks ``(n, re, im)`` stored as int16 (the samples are 16-bit; int64 as the workload
    yields them is 0.5 MB a block, 2.6 GB at 5,000), handed out as int64 one block at a time."""

    def __init__(self, it):
        self._n, self._re, self._im = [], [], []
        for n, re, im in it:
            assert max(abs(re).max(), abs(im).max()) < 2**15
            self._n.append(n)
            self._re.append(re.astype(np.int16))
            self._im.append(im.astype(np.int16))

    def __len__(self) -> int:
        return len(self._n)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[j] for j in range(*i.indices(len(self)))]
        return self._n[i], self._re[i].astype(np.int64), self._im[i].astype(np.int64)

    def __iter__(self):
        return (self[i] for i in range(len(self)))


def workload(seed: int = WORKLOAD["seed"], n_blocks: int = WORKLOAD["blocks"], wl: str = "timing"):
    k = (seed, n_blocks, wl)
    if k not in _wl_cache:
        wcfg = timing_workload(seed=seed, **WORKLOADS[wl])
        w = Workload(wcfg)
        blocks = Blocks(w.blocks(n_blocks))
        truth = w.finish()
        gx = AoaGolden(GoldenConfig(C=wcfg.C, **golden_kw(wl)))
        gx.run(blocks)
        if is_site(wl):
            ref = score_sectors(gx.decisions, truth, n_blocks, wcfg, gx.cfg)
            _ref_scores[k] = ref
            _ref_blocks[k] = (block_truth(truth, n_blocks, wcfg),
                              block_answers(gx.decisions, n_blocks, wcfg).present)
        else:
            ref = score(gx.decisions, truth, n_blocks, 16)
        _wl_cache[k] = (blocks, truth, np.asarray(ref.emitter_detected, dtype=bool))
    return _wl_cache[k]


#: The site workloads' golden scores (for the stream-level loss), by ``(seed, blocks, workload)``.
_ref_scores: dict = {}
#: ... and their per-block references (``score.block_truth``, the golden's ``block_answers`` presence).
_ref_blocks: dict = {}


#: v3's search unit: as built on the fed engine, both sides measured at RTL (``units.ENGINE_FED_CYCLES``:
#: 16 x 16 1,715 cycles from the block's last word in the engine, 8 x 8 3,980 plus its 256-bit intake;
#: lab/engine-fed-dut a202f117 and lab/engine-fed-8 222e86b9, xsim 2025.1).


def search_engine_kw(A: int, v4: bool = False) -> dict:
    """How the search unit is timed at side *A*: as measured (``fed``: ``units.ENGINE_FED_CYCLES``).  Since
    ``plans/systolic_core_v2.md`` the fed engine's array is RTL and one unit serves v3 and v4 (v4's
    ``fed:no_store`` and the option are retired; v3's HLS-core unit is no longer built)."""
    if A not in ENGINE_FED_CYCLES:
        raise ValueError(f"the fed search unit is measured at A in {sorted(ENGINE_FED_CYCLES)}, not {A}")
    return {"engine": "fed"}


def system_kw(d: Design, model: str) -> dict:
    kw = {"n_search": d.n_search, "n_check": d.n_check, "A": d.A, "n_banks": d.n_banks, "R": d.R,
          "n_cred": d.n_cred, "catch_up": d.catch_up, "front": "shared", "wpc": d.wpc, "store": d.store}
    if MODEL_VERSION >= "v3":
        if model != "pysim":
            raise ValueError("v3 has one model, pysim: the RTL of the whole DUT on the real search unit "
                             "matched it to 0.04% of p99 (examples/aoa_detect/dut_real.json)")
        kw.update(search_engine_kw(d.A, v4=d.wpc == 2))
        return kw
    if model == "pysim0":                        # the designer's pysim before the RTL found the shared front
        kw["front"] = "per_bank"
    elif model == "truth":
        p = {k: TRUTH[k] for k in ("search_scale", "check_scale", "msg_cycles")}
        if d.bank_bits == 512:
            p["xbar"] = TRUTH["xbar_512"]
        kw["perturb"] = p
        if d.A > TRUTH["lanes_max"]:
            kw["lanes"] = TRUTH["lanes_max"]
    elif model == "truth_meas":
        kw["perturb"] = {"search_scale": TRUTH_MEAS["search_scale"]}
        if d.A > TRUTH_MEAS["lanes_max"]:
            kw["lanes"] = TRUTH_MEAS["lanes_max"]
    elif model == "truth_fed":
        kw["perturb"] = {"search_scale": TRUTH_FED["search_scale"]}
    elif model != "pysim":
        raise ValueError(f"model must be 'pysim', 'pysim0' or 'truth', got {model!r}")
    return kw


def _run(d: Design, model: str, seed: int, n_blocks: int, wl: str = "timing", pool_holds: int = 1,
         golden_over: dict | None = None) -> dict:
    res = resources(d)
    out = {"design": asdict(d), "model": model, "seed": seed, "blocks": n_blocks, "workload": wl, **res}
    if pool_holds != 1:                             # a pysim study of the pool's catch-up (not a design)
        out["pool_holds"] = pool_holds
    if golden_over:                                 # the threshold study: the golden's (and so the capture's
        out["golden_over"] = dict(golden_over)      # and the controller's) thresholds, scored on the truth
    if res["util"] > 1.0:                           # does not fit: not simulated
        out.update(loss=None, p99=None, wall_s=0.0, fits=False)
        return out
    site = is_site(wl)
    if site != (d.wpc == 2):
        raise ValueError(f"workload {wl!r} needs {'v4' if site else 'v1 to v3'} designs, got wpc = {d.wpc}")
    blocks, truth, ref = workload(seed, n_blocks, wl)
    wcfg = timing_workload(seed=seed, **WORKLOADS[wl])
    t0 = time.time()
    s = AoaSystem(golden=AoaGolden(GoldenConfig(C=wcfg.C, **golden_kw(wl), **(golden_over or {}))),
                  pool_holds=pool_holds, **system_kw(d, model)).run(blocks, tail_blocks=20)
    wall = time.time() - t0
    if site:
        decs = system_decisions(s)
        sc = score_sectors(decs, truth, n_blocks, wcfg, s.golden.cfg)
        out["stream_loss"] = stream_loss(_ref_scores[(seed, n_blocks, wl)], sc)
        if int(SITE_VERSION[1:]) >= 5:              # the per-block metric (plans/aoa_buffer_pool.md); by number: "v10" < "v5" as text
            (tp, th, ta), gp = _ref_blocks[(seed, n_blocks, wl)]
            ans = block_answers(decs, n_blocks, wcfg)
            cm = stream_commit_cycles(s.ctl.job_log, s.block_in, s.cap.decide.end_cycles, wcfg.C, n_blocks)
            out["end_cycles"] = float(s.cap.decide.end_cycles)      # the capture's end-of-block model
            out["blk"] = {"truth": score_blocks(ans, tp, th, ta, commit=cm).summary(),
                          # against the golden at the default thresholds: not this run's reference
                          "golden": None if golden_over else score_blocks(ans, gp, commit=cm).summary()}
    else:
        sc = score(system_decisions(s), truth, n_blocks, 16)
    det = np.asarray(sc.emitter_detected, dtype=bool)
    jobs = [r for r in s.ctl.job_log if r[0] == Kind.ARRIVAL and r[4] is not None]
    t = np.array([r[4] - s.block_in[r[2]] for r in jobs]) if jobs else np.array([np.inf])
    top = np.sort(t)[::-1][: max(1, int(np.ceil(0.03 * len(t))))]       # enough for a bootstrap of p99
    out.update(p90=float(np.percentile(t, 90)), mean=float(np.mean(t)), n_jobs=int(len(t)),
               t_top=[round(float(v), 1) for v in top], n_ref=int(ref.sum()), n_missed=int((ref & ~det).sum()))
    out.update(fits=True, loss=float((ref & ~det).sum() / max(1, ref.sum())), p99=float(np.percentile(t, 99)),
               late=int(s.ctl.counts["late"]), dropped=int(s.cap.counts["dropped"]), wall_s=wall)
    return out


def _cache_file(model: str, wl: str = "timing", n_blocks: int = WORKLOAD["blocks"],
                version: str | None = None) -> Path:
    """``cache/<version>/<model>[.<workload>][.b<blocks>].jsonl``; the site's workloads in
    ``cache/<SITE_VERSION>`` (or *version*: ``"v4"``, the records the v4 rule chose its load on)."""
    tag = ("" if wl == "timing" else f".{wl}") + ("" if n_blocks == WORKLOAD["blocks"] else f".b{n_blocks}")
    return (CACHE.parent / (version or SITE_VERSION) if is_site(wl) else CACHE) / f"{model}{tag}.jsonl"


def _load(model: str, wl: str = "timing", n_blocks: int = WORKLOAD["blocks"], version: str | None = None) -> dict:
    f = _cache_file(model, wl, n_blocks, version)
    if not f.is_file():
        return {}
    out = {}
    for line in f.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out[(Design(**r["design"]).key, r["seed"], r["blocks"])] = r
    return out


def evaluate(d: Design, model: str = "pysim", seed: int = WORKLOAD["seed"],
             n_blocks: int = WORKLOAD["blocks"], cache: bool = True, wl: str = "timing") -> dict:
    """The design's objectives under *model* (cached)."""
    if cache:
        got = _load(model, wl, n_blocks).get((d.key, seed, n_blocks))
        if got is not None:
            return got
    r = _run(d, model, seed, n_blocks, wl)
    if cache:
        f = _cache_file(model, wl, n_blocks)
        f.parent.mkdir(exist_ok=True)
        with f.open("a", encoding="utf-8") as f:
            f.write(json.dumps(r) + "\n")
    return r


def cost_seconds(r: dict) -> float:
    """What the evaluation costs: pysim's wall time, or the RTL simulation truth stands in for."""
    if not r.get("fits", True):
        return 0.0
    if r["model"].startswith("truth"):
        return r["blocks"] * BLOCK_CYCLES / XSIM_CYCLES_PER_S
    return float(r["wall_s"])


__all__ = ["TRUTH", "WORKLOAD", "XSIM_CYCLES_PER_S", "TRUTH_FED", "TRUTH_MEAS", "cost_seconds", "evaluate", "system_kw", "workload"]
