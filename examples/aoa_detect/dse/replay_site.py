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
from examples.aoa_detect.dse.costs import COST, XSIM_V3, calib_cost
from examples.aoa_detect.dse.costs import synth_cost as _C8_SYNTH
from examples.aoa_detect.dse.oracle import _load
from examples.aoa_detect.dse.scan import block_error
from examples.aoa_detect.dse.space import Design, designs, resources

ROOT = Path(__file__).resolve().parents[3]
SPACE_SITE = {"store": ("ring", "pool"), "n_banks": (2, 4), "A": (8, 16), "n_search": (1, 2, 4),
              "n_check": (1, 2, 4), "R": (1, 2, 4, 8), "n_cred": (4, 16), "catch_up": (False, True),
              "wpc": (2,)}
LEVELS_SITE = (0.5, 0.65, 0.8)
FULL, SHORT, SEED, VERSION = 2000, (500, 200), 1, "v7"
BLOCK_CYCLES = 2083


def _capture_impl() -> dict:
    """Seconds of synthesis + place and route of each capture variant at C = 12 (Vivado 2025.1)."""
    d = json.loads((ROOT / "examples" / "aoa_detect" / "capture_impl.json").read_text())
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and k.startswith("c12_") and "pr_seconds" in v and not k.endswith(("_ppo",)):
            out[k] = float(v["synth_seconds"]) + float(v["pr_seconds"])
    return out


CAPTURE_IMPL = _capture_impl()
#: The one whole-DUT xsim run at C = 12 timed alone: the pool, 2 x 512, 16 x 16, one search and one check
#: unit, 458,660 cycles in 394.7 s (``dut_rtl_pool.json``, xsim 2025.1).
XSIM_C12_MEASURED = {"design": Design(n_banks=2, A=16, n_search=1, n_check=1, R=2, n_cred=16, catch_up=False,
                                      wpc=2, store="pool"), "cycles_per_s": 1162.0}


def _v3_s_per_cycle(d: Design) -> float:
    x = XSIM_V3
    return x["s_per_cycle"] + d.n_search * x["unit_s_per_cycle"][d.A]


XSIM_C12_SCALE = (1.0 / XSIM_C12_MEASURED["cycles_per_s"]) / _v3_s_per_cycle(XSIM_C12_MEASURED["design"])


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
        f"check{d.n_banks}": ("check",),
        f"controller{(d.n_search, d.n_check)}": ("controller",),
        f"dispatch{d.n_search}": ("stream",),
        f"dispatch_c{d.n_check}": ("stream",),
        f"xbar{(d.bank_bits, d.n_search + d.n_check)}": ("xbar",),
    }


def _capture_cost(store, nb, R, cu) -> float:
    k = f"c12_{nb}b_" + ("cu_" if cu and store == "pool" else "") + ("pool_" if store == "pool" else "") + f"r{R}"
    if k not in CAPTURE_IMPL:                  # a variant not implemented: the mean of its store's
        same = [v for kk, v in CAPTURE_IMPL.items() if ("pool" in kk) == (store == "pool")]
        return float(np.mean(same))
    return CAPTURE_IMPL[k]


def synth_cost(kind: tuple) -> float:
    if kind[0] == "capture":
        _c, store, nb, R, _cred, cu = kind
        return COST["capture_csynth"] + _capture_cost(store, nb, R, cu)
    return _C8_SYNTH(kind)                     # the other blocks: C = 8's times (not yet timed at C = 12)


def rtl_cost(d: Design, blocks: int) -> float:
    x = XSIM_V3
    sim = blocks * BLOCK_CYCLES * _v3_s_per_cycle(d) * XSIM_C12_SCALE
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
        for (key, seed, _b), r in _load("pysim", "siteg", blocks, version=VERSION).items():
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
            if d.store == "pool":              # the pool's n_cred = 4 twin
                rows[Design(**{**d.__dict__, "n_cred": 4}).key] = r
        _TABLES[blocks] = rows
    return _TABLES[blocks]


def _site_init() -> None:
    """Point ``replay``'s globals at the site's problem (run in each worker)."""
    replay.SPACE = SPACE_SITE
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


OUT = Path(__file__).resolve().parent / "cache" / "replay" / f"site_{VERSION}"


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
    replay.plot(rows, replay.IMAGES / f"replay_site_{VERSION}.png")
    s = replay.summarize(rows)
    (OUT / "summary.json").write_text(json.dumps(s, indent=1, default=float))
    print(json.dumps(s, indent=1, default=float))
    print("REPLAY SITE DONE", flush=True)


if __name__ == "__main__":
    main()
