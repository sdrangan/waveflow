"""replay_site.py -- the black-box replay (``replay.py``) on the three-sector site: ring and pool, cache v7.

    python -m examples.aoa_detect.dse.replay_site [--seeds 30] [--trials 150] [--jobs 4]

The same optimizer (Optuna's TPE), the same arms, clock and scoring as ``replay.py``, with the site's
problem in place of the C = 8 one (``plans/aoa_site_replay.md``):

- **The space**: the ring's 432 designs and the pool's 216 (``space.designs("v4")``, ``designs("v4_pool")``),
  searched as one: ``store`` a parameter, ``R`` in {1, 2, 4, 8}; a combination neither store has (a ring at
  R = 1, a pool at R = 8) is infeasible and costs nothing, and a pool ignores ``n_cred``.
- **The objective** (the selection rule's, ``scan.RULE_V5``): minimize the **block delay p99** subject to the
  **block error** (miss + false-alarm rate against the golden) **at most 5%** and the resource level at most
  L, at the rule's levels 50%, 65% and 80%.
- **The tables**: cache v7, seed 1, the full trace 2,000 blocks and the short prefixes 500 and 200
  (``sweep.py``). **pysim stands in for RTL**: on the site the whole DUT at RTL matched it in every count
  and per-block rate on five of seven designs, the p99 within 13 cycles (``site_study.md``, *How far pysim
  can be trusted here*), so the RTL arms read the same table at RTL's cost.
- **The costs at C = 12** (``SITE_COST``; Vitis HLS / Vivado / xsim 2025.1): each capture variant's
  synthesis and implementation as measured (``capture_impl.json``, every ring and pool variant at C = 12);
  the other blocks' as at C = 8 (``costs.COST``, not yet timed at C = 12 -- a stand-in, named); xsim of the
  whole DUT from v3's model (``costs.XSIM_V3``) scaled to the one whole-DUT run timed alone at C = 12 (the
  pool, one search and one check unit: 1,162 cycles a second, ``dut_rtl_pool.json``).
"""
from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from examples.aoa_detect.dse import replay
from examples.aoa_detect.dse.costs import COST, XSIM_V3
from examples.aoa_detect.dse.costs import synth_cost as _C8_SYNTH
from examples.aoa_detect.dse.oracle import _load
from examples.aoa_detect.dse.scan import STUDY_WL, block_error
from examples.aoa_detect.dse.space import Design, designs, resources

ROOT = Path(__file__).resolve().parents[3]
SPACE_SITE = {"store": ("ring", "pool"), "n_banks": (2, 4), "A": (8, 16), "n_search": (1, 2, 4),
              "n_check": (1, 2, 4), "R": (1, 2, 4, 8), "n_cred": (4, 16), "catch_up": (False, True),
              "wpc": (2,)}
LEVELS_SITE = (0.5, 0.65, 0.8)
FULL, SHORT, SEED, VERSION = 2000, (500, 200), 1, "v10"
BLOCK_CYCLES = 2083


def _capture_impl() -> dict:
    """Seconds of synthesis + place and route of each capture variant at C = 12 (Vivado 2025.1).  The word-energy
    study's before / after runs (``_before_energy``, ``_energy_tree``: ``plans/aoa_buffer_pool.md``, *The capture's
    word energy at 4 ns*) are not the design space's variants and stay out, as the post-route ``_ppo`` runs do."""
    d = json.loads((ROOT / "examples" / "aoa_detect" / "capture_impl.json").read_text())
    out = {}
    for k, v in d.items():
        if (isinstance(v, dict) and k.startswith("c12_") and "pr_seconds" in v
                and not k.endswith(("_ppo", "_before_energy", "_energy_tree"))):
            out[k] = float(v["synth_seconds"]) + float(v["pr_seconds"])
    return out


CAPTURE_IMPL = _capture_impl()
#: xsim at C = 12 **at full load, on the systolic core v2** (2026-12-04, the user's decision on the lab's
#: ``lab/c12-v2``): the paper's three DUTs at RTL, 1,000 blocks of ``siteg`` (2,125,060 cycles), xsim 2025.1 on the
#: lab machine, three runs side by side on its 8 cores (``examples/aoa_detect/dut_rtl_core_v2.json``, each run's
#: ``system_xsi`` step): one 16 x 16 search unit 1,229.5 s (pool) and 1,239.5 s (ring), two 1,636.2 s. Each step's
#: elaboration (``XSIM_V3``, charged apart in the build) is taken out, and the seconds a cycle fitted as a base
#: plus a share per search unit; an 8 x 8 unit's share is a quarter of a 16 x 16 one's (``XSIM_V3``'s estimate).
#: Before, the replay took 1,706 cycles a second for every design -- the pool without catch-up at load 0.25 on
#: the HLS core (``c12_costs.json``'s ``cal_dut``; 4,377 on the core v2) -- although its traces are at full
#: load, where xsim is slower: on the HLS core 6.3 to 6.5 times slower than on the core v2.
XSIM_C12_RECORD = Path(__file__).resolve().parents[1] / "dut_rtl_core_v2.json"


def _xsim_c12_full() -> dict:
    x = XSIM_V3
    pts = []
    for v in json.loads(XSIM_C12_RECORD.read_text()).values():
        d = v["run"]["design"]
        elab = x["elaborate"] + d["n_search"] * x["unit_elaborate"][d["A"]]
        pts.append((d["n_search"], (v["xsim"]["seconds"] - elab) / v["xsim"]["cycles"]))
    n = np.array([p[0] for p in pts], float)
    y = np.array([p[1] for p in pts])
    unit, base = np.polyfit(n, y, 1)
    return {"s_per_cycle": float(base), "unit_s_per_cycle": {16: float(unit), 8: float(unit) / 4},
            "points": pts}


XSIM_C12_FULL = _xsim_c12_full()


def _xsim_s_per_cycle(d: Design) -> float:
    x = XSIM_C12_FULL
    return x["s_per_cycle"] + d.n_search * x["unit_s_per_cycle"][d.A]


def valid(d: Design) -> bool:
    return (d.R in (2, 4, 8)) if d.store == "ring" else (d.R in (1, 2, 4))


def canon(d: Design) -> Design:
    """A pool ignores n_cred (16 in its space)."""
    return Design(**{**d.__dict__, "n_cred": 16}) if d.store == "pool" else d


def block_configs(d: Design) -> dict:
    if not valid(d):
        return {}
    cap = (d.store, d.n_banks, d.R, d.n_cred if d.store == "ring" else 16, bool(d.catch_up))
    return {
        f"capture{cap}": ("capture",) + cap,
        f"engine{d.A}": ("engine", d.A),
        f"check{d.n_banks}": ("check", d.n_banks),
        f"controller{(d.n_search, d.n_check)}": ("controller", d.n_search, d.n_check),
        f"dispatch{d.n_search}": ("stream",),
        f"dispatch_c{d.n_check}": ("stream",),
        f"xbar{(d.bank_bits, d.n_search + d.n_check)}": ("xbar", d.bank_bits),
    }


def _capture_cost(store, nb, R, cu) -> float:
    k = f"c12_{nb}b_" + ("cu_" if cu and store == "pool" else "") + ("pool_" if store == "pool" else "") + f"r{R}"
    if k not in CAPTURE_IMPL:                  # a variant not implemented: the mean of its store's
        same = [v for kk, v in CAPTURE_IMPL.items() if ("pool" in kk) == (store == "pool")]
        return float(np.mean(same))
    return CAPTURE_IMPL[k]


#: **The costs at C = 12, measured** (``examples/aoa_detect/c12_costs.json``: each block's csynth and
#: out-of-context implementation, each device's calibration harnesses, from empty build roots on the idle lab
#: machine; Vitis HLS / Vivado / xsim 2025.1; ``plans/aoa_buffer_pool.md``, *Model v8 at RTL, the C = 12 costs
#: and the resource model*). Priced from them since 2026-12-02 (the user's decision); before, every block but
#: the capture took C = 8's times.
C12_COSTS = json.loads((ROOT / "examples" / "aoa_detect" / "c12_costs.json").read_text())


def _c12_block(name: str) -> float:
    return float(C12_COSTS["blocks"][name]["total_s"])


def _c12_cal(name: str, point: str | None = None) -> float:
    c = C12_COSTS["calibration"][name]
    return float(c["seconds_per_point"][point]) if point else float(c["seconds"])


def synth_cost(kind: tuple) -> float:
    k = kind[0]
    if k == "capture":
        _c, store, nb, R, _cred, cu = kind
        return COST["capture_csynth"] + _capture_cost(store, nb, R, cu)
    if k == "engine":
        return _c12_block("search16" if kind[1] == 16 else "search8")
    if k == "check":
        return _c12_block("check")
    if k == "controller":                      # measured at (1, 1) and (2, 1); larger pools take (2, 1)'s
        return _c12_block("controller11" if kind[1:] == (1, 1) else "controller21")
    if k == "stream":
        return _c12_block("dispatcher")
    if k == "xbar":
        return _c12_block("xbar512" if kind[1] == 512 else "xbar256")
    return _C8_SYNTH(kind)


def calib_cost(kind: tuple) -> float:
    """A block configuration's calibration in the pysim arm: its device's calibration harness at the
    matching point (``c12_costs.json``); the dispatchers and the 512-bit crossbar are the platform's
    records (nothing to run), the 256-bit window its own harness."""
    k = kind[0]
    if k == "capture":
        _c, store, nb, _R, _cred, _cu = kind
        return _c12_cal("cal_capture_pool" if store == "pool" else "cal_capture", f"{nb} banks")
    if k == "engine":
        a = kind[1]
        return float(np.mean([_c12_cal("cal_search", f"{nb} banks, {a} x {a}") for nb in (2, 4)]))
    if k == "check":
        return _c12_cal("cal_check", f"{kind[1]} banks")
    if k == "controller":
        return _c12_cal("cal_controller")
    if k == "xbar":
        return _c12_cal("cal_window") if kind[1] == 256 else 0.0
    return 0.0


def rtl_cost(d: Design, blocks: int) -> float:
    x = XSIM_V3
    sim = blocks * BLOCK_CYCLES * _xsim_s_per_cycle(d)
    return COST["dut_csynth"] + x["system_top"] + x["elaborate"] + d.n_search * x["unit_elaborate"][d.A] + sim


def _resources(d: Design) -> dict:
    if not valid(d):
        return {"util": 9.0}
    return resources(canon(d))


_TABLES: dict = {}


def table(model: str, blocks: int | None = None) -> dict:
    """The site's results at *blocks* (seed 1, cache v7), each row's ``loss`` the block error and its ``p99``
    the block delay p99; pysim and the RTL stand-in read the same table."""
    blocks = FULL if blocks is None else blocks
    if blocks not in _TABLES:
        rows = {}
        for (key, seed, _b), r in _load("pysim", STUDY_WL, blocks, version=VERSION).items():
            if seed != SEED:
                continue
            d = Design(**r["design"])
            r = dict(r)
            r.update(resources(d))
            if r.get("fits") and r["util"] <= 1 and r.get("blk") and r["blk"]["golden"]["delay_p99"] is not None:
                r["loss"] = block_error(r)
                r["p99"] = float(r["blk"]["golden"]["delay_p99"])
            else:
                r.update(fits=False, loss=math.inf, p99=math.inf)
            rows[key] = r
        _TABLES[blocks] = rows
    return _TABLES[blocks]


def _site_init() -> None:
    """Point ``replay``'s globals at the site's problem (run in each worker)."""
    replay.SPACE = SPACE_SITE
    replay.Design = lambda **kw: canon(Design(**kw))   # a pool's n_cred is not a design choice: one design
    replay.table = table
    replay.block_configs = block_configs
    replay.synth_cost = synth_cost
    replay.calib_cost = calib_cost
    replay.rtl_cost = rtl_cost
    replay.resources = _resources
    replay.designs = lambda *_a: designs("v4") + designs("v4_pool")
    replay.p99_band = lambda *_a, **_k: None          # its interval is on the event metric's samples
    replay.MAX_LOSS = 0.05
    replay.OBJ.update(mode="hard", confirms=replay.MAX_CONFIRMS, metric="p99")
    replay.LEVELS = LEVELS_SITE
    replay.set_trace(FULL, SHORT)


def _job(args):
    return replay.run_study(*args)


#: the study's load in the name when it is not full load (``site_v9`` is full load's, before the move to 0.75)
OUT = Path(__file__).resolve().parent / "cache" / "replay" / (f"site_{VERSION}" if STUDY_WL == "siteg"
                                                              else f"site_{VERSION}_{STUDY_WL}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seeds", type=int, default=30)
    ap.add_argument("--trials", type=int, default=150)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--arms", nargs="*", default=None)
    a = ap.parse_args(argv)
    _site_init()
    a.arms = a.arms or list(replay.ARMS)
    jobs = [(arm, lv, s, a.trials) for arm in a.arms for lv in LEVELS_SITE if replay.optimum(lv)
            for s in range(1 if replay.ARMS[arm]["sampler"] == "all" else a.seeds)]
    print(f"{len(jobs)} studies", flush=True)
    with ProcessPoolExecutor(a.jobs, initializer=_site_init) as ex:
        rows = list(ex.map(_job, jobs))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "runs.jsonl").write_text("".join(json.dumps(r, default=float) + "\n" for r in rows))
    replay.plot(rows, replay.IMAGES / (f"replay_site_{VERSION}.png" if STUDY_WL == "siteg"
                                       else f"replay_site_{VERSION}_{STUDY_WL}.png"))
    s = replay.summarize(rows)
    (OUT / "summary.json").write_text(json.dumps(s, indent=1, default=float))
    print(json.dumps(s, indent=1, default=float))
    print("REPLAY SITE DONE", flush=True)


if __name__ == "__main__":
    main()
