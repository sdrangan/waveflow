"""wide.py -- the design-space benchmark at 32 antennas: a sample word of 1,024 bits, so the bus width,
the bank count and the port topology become choices that cost.

At ``n_rx = 32`` (an 8 x 4 array) a sample word is 1,024 bits, the widest an AXI bus may be, so the ring
is ``1024 / w`` banks of ``w`` bits on a ``w``-bit bus.  (At 64 antennas, a 2,048-bit word, the search's
compute grows sixteenfold and no design that fits the xczu48dr keeps up: every one loses 36% or more of
the emitters, so the memory never matters.  32 antennas is where both do.)  The space (:data:`SPACE`):

* ``bus_bits`` -- 128, 256, 512 or 1,024 (8, 4, 2 or 1 banks);
* ``front`` -- ``"shared"``, every bank a view of one adaptor (the device the generator builds; readers
  take turns), or ``"per_bank"``, a crossbar port per bank (the mixed device, not built; more crossbar);
* ``mem`` -- the ring in URAM or in BRAM (1 MB at ``R = 4``, 2 MB at 8);
* ``A`` -- 16 or 32 (a 32 x 32 array is 4,096 DSPs, nearly the part);
* ``n_search`` 1, 2, 4; ``n_check`` 1, 2; ``R`` 4, 8; ``catch_up`` off, on.

**The cost** is Ali's metric: the largest fraction of any resource type.  Sources:

* DSPs: counted as for 16 antennas (4 a complex MAC); a vector unit keeps 16 lanes (66 DSPs), so at 64
  antennas it takes a sample every 2 cycles, 512 cycles a block, overlapped with its read.
* The ring: URAM (4,096 x 72 bits) or BRAM36 (512 x 72) blocks, per bank ``ceil(w / 72) *
  ceil(words / depth)``.  A systolic unit's block buffer, 32 KB: 8 BRAM36.
* The crossbar: **an estimate** from the measured 4-master, 1-slave points (1,368 LUTs at 128 bits,
  4,524 at 512; 935 / 2,895 FFs): LUTs ``1.64 * w`` and FFs ``1.02 * w`` per port (masters plus slaves),
  extrapolated to 1,024 bits and to more slave ports.  The readers' and units' LUTs as at 16 antennas,
  the readers scaled with ``w``.
* **Timing closure** (not a cost, a flag): at 4 ns the crossbar's slack was measured at +1.08 ns at 128
  bits and +0.52 at 512 (``plans/bram_fullrate_port.md``); linearly, about -0.2 ns at 1,024.  A 1,024-bit
  design is kept and marked ``risky``; the results are given with and without it.

**What is extrapolated in pysim**: the window at 1,024 bits is timed from the 512-bit record
(``ring.ProxyTimedWindow``; the 256-bit one is measured, ``plans/aoa_site_c12_rtl.md``, Part C, and its fit is
the 512-bit one), and the crossbar's settings are the 128-bit ones at every width (measured the same at 256
and 512).  The lab's plan for the rest is ``plans/aoa_wide_ring_calib.md``.

    python -m examples.aoa_detect.dse.wide sweep --model truth|pysim
    python -m examples.aoa_detect.dse.wide bench
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from examples.aoa_detect.dse.bench import (
    best_under_caps,
    hypervolume,
    objectives,
    pareto,
)
from examples.aoa_detect.dse.oracle import MODEL_VERSION, TRUTH
from examples.aoa_detect.dse.space import PART
from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.schemas import Kind
from examples.aoa_detect.score import score
from examples.aoa_detect.study import system_decisions
from examples.aoa_detect.system import AoaSystem
from examples.aoa_detect.workload import Workload, timing_workload

N_H, N_V = 8, 4
N_RX = N_H * N_V
WORD_BITS = 32 * N_RX
CACHE = Path(__file__).resolve().parent / "cache" / MODEL_VERSION
WORKLOAD = {"seed": 1, "blocks": 300}
#: The workloads: the timing workload, or it without its pulsing episodes (a lighter load).
WORKLOADS = {"timing": {}, "no_pulse": {"p_pulse_enter": 0.0}}
WL = {"name": "timing"}


@dataclass(frozen=True)
class WideDesign:
    bus_bits: int = 512
    front: str = "per_bank"
    mem: str = "uram"
    A: int = 16
    n_search: int = 2
    n_check: int = 1
    R: int = 4
    catch_up: bool = True

    @property
    def n_banks(self) -> int:
        return WORD_BITS // self.bus_bits

    @property
    def key(self) -> str:
        return ",".join(f"{k}={int(v) if isinstance(v, bool) else v}" for k, v in asdict(self).items())

    @property
    def risky(self) -> bool:
        """The bus width's timing closure at 250 MHz is extrapolated to fail (1,024 bits)."""
        return self.bus_bits >= 1024


SPACE = {
    "bus_bits": (128, 256, 512, 1024),
    "front": ("shared", "per_bank"),
    "mem": ("uram", "bram"),
    "A": (16, 32),
    "n_search": (1, 2, 4),
    "n_check": (1, 2),
    "R": (4, 8),
    "catch_up": (False, True),
}


def designs() -> list[WideDesign]:
    keys = list(SPACE)
    return [WideDesign(**dict(zip(keys, v))) for v in itertools.product(*(SPACE[k] for k in keys))]


def resources(d: WideDesign, C: int = 8, B: int = 256) -> dict:
    w, nb = d.bus_bits, d.n_banks
    dsp = d.n_search * d.A * d.A * 4 + d.n_check * (16 * 4 + 2)
    words = d.R * (C // nb) * B * N_RX * 32 // w                  # a bank's depth
    if d.mem == "uram":
        uram, bram_ring = nb * math.ceil(w / 72) * math.ceil(words / 4096), 0
    else:
        uram, bram_ring = 0, nb * math.ceil(w / 72) * math.ceil(words / 512)
    bram = bram_ring + 8 * d.n_search
    masters = d.n_search + d.n_check
    slaves = (nb + 1) if d.front == "per_bank" else 1
    ports = masters + slaves
    reader = 600 + (w - 128) / 384 * 1200
    units_lut = d.n_search * (3000 + reader) + d.n_check * (1500 + reader)
    lut = 1.64 * w * ports + units_lut
    ff = 1.02 * w * ports + units_lut
    used = {"dsp": dsp, "uram": uram, "lut": round(lut), "ff": round(ff), "bram": bram}
    return {**used, "util": max(used[k] / PART[k] for k in PART)}


_wl: dict = {}


def workload(seed: int = WORKLOAD["seed"], n_blocks: int = WORKLOAD["blocks"]):
    k = (seed, n_blocks, WL["name"])
    if k not in _wl:
        w = Workload(timing_workload(seed=seed, n_h=N_H, n_v=N_V, **WORKLOADS[WL["name"]]))
        blocks = list(w.blocks(n_blocks))
        truth = w.finish()
        g = AoaGolden(GoldenConfig(n_h=N_H, n_v=N_V))
        g.run(blocks)
        det = np.asarray(score(g.decisions, truth, n_blocks, N_RX).emitter_detected, dtype=bool)
        _wl[k] = (blocks, truth, det)
    return _wl[k]


def system_kw(d: WideDesign, model: str) -> dict:
    kw = {"n_search": d.n_search, "n_check": d.n_check, "A": d.A, "n_banks": d.n_banks, "R": d.R,
          "n_cred": 16, "catch_up": d.catch_up, "front": d.front}
    if model == "truth":
        kw["perturb"] = {k: TRUTH[k] for k in ("search_scale", "check_scale", "msg_cycles")}
        if d.bus_bits != 128:
            kw["perturb"]["xbar"] = TRUTH["xbar_512"]
        kw["lanes"] = TRUTH["lanes_max"]
    elif model != "pysim":
        raise ValueError(f"model must be 'pysim' or 'truth', got {model!r}")
    return kw


def run(d: WideDesign, model: str, seed: int = WORKLOAD["seed"], n_blocks: int = WORKLOAD["blocks"]) -> dict:
    res = resources(d)
    out = {"design": asdict(d), "model": model, "seed": seed, "blocks": n_blocks, "risky": d.risky, **res}
    if res["util"] > 1.0:
        out.update(fits=False, loss=None, p99=None, wall_s=0.0)
        return out
    blocks, truth, ref = workload(seed, n_blocks)
    t0 = time.time()
    s = AoaSystem(golden=AoaGolden(GoldenConfig(n_h=N_H, n_v=N_V)), **system_kw(d, model))
    s.run(blocks, tail_blocks=20)
    det = np.asarray(score(system_decisions(s), truth, n_blocks, N_RX).emitter_detected, dtype=bool)
    jobs = [r for r in s.ctl.job_log if r[0] == Kind.ARRIVAL and r[4] is not None]
    t = np.array([r[4] - s.block_in[r[2]] for r in jobs]) if jobs else np.array([np.inf])
    out.update(fits=True, loss=float((ref & ~det).sum() / max(1, ref.sum())),
               p99=float(np.percentile(t, 99)), late=int(s.ctl.counts["late"]),
               dropped=int(s.cap.counts["dropped"]), wall_s=time.time() - t0)
    return out


def _file(model: str) -> Path:
    tag = "" if WL["name"] == "timing" else f".{WL['name']}"
    return CACHE / f"wide_{model}{tag}.jsonl"


def load(model: str) -> dict:
    f = _file(model)
    if not f.is_file():
        return {}
    return {WideDesign(**r["design"]).key: r for r in map(json.loads, f.read_text().splitlines())}


def _one(args):
    d, model, wl = args
    WL["name"] = wl
    return run(WideDesign(**d), model)


def sweep(model: str, jobs: int = 4) -> None:
    have = load(model)
    todo = [d for d in designs() if d.key not in have]
    print(f"{model}: {len(todo)} designs", flush=True)
    CACHE.mkdir(exist_ok=True)
    with ProcessPoolExecutor(jobs) as ex, _file(model).open("a") as f:
        for i, r in enumerate(ex.map(_one, [(asdict(d), model, WL["name"]) for d in todo])):
            f.write(json.dumps(r) + "\n")
            f.flush()
            if i % 50 == 0:
                print(f"{model}: {i + 1}/{len(todo)}", flush=True)
    print(f"{model}: done", flush=True)


def front(model: str = "truth", risky: bool = True) -> list[dict]:
    rs = [r for r in load(model).values() if r["fits"] and (risky or not r["risky"])]
    return [rs[i] for i in pareto([objectives(r) for r in rs])]


def bench(caps=(0.25, 0.5, 0.75, 1.0)) -> dict:
    out = {}
    for risky in (True, False):
        truth = {k: r for k, r in load("truth").items() if risky or not r["risky"]}
        order_all = [WideDesign(**r["design"]) for r in truth.values()]
        out[f"best_under_caps(risky={risky})"] = best_under_caps(order_all, truth, len(order_all), caps)
        out[f"front(risky={risky})"] = sorted(
            ({**r["design"], "loss": round(r["loss"], 4), "p99": round(r["p99"]), "util": round(r["util"], 3)}
             for r in front("truth", risky)), key=lambda x: x["util"])
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sweep")
    s.add_argument("--model", choices=["pysim", "truth"], required=True)
    s.add_argument("--jobs", type=int, default=4)
    sub.add_parser("bench")
    ap.add_argument("--workload", default="timing", choices=sorted(WORKLOADS))
    a = ap.parse_args(argv)
    WL["name"] = a.workload
    if a.cmd == "sweep":
        sweep(a.model, a.jobs)
    else:
        print(json.dumps(bench(), indent=1, default=float))


if __name__ == "__main__":
    main()


__all__ = ["SPACE", "WideDesign", "bench", "designs", "front", "hypervolume", "resources", "run", "sweep"]
