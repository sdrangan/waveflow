"""costs.py -- what each tool step costs, in seconds: the one price list of the black-box replay
(``replay.py``) and the agents' service (``plans/aoa_agentic.md``), so both charge every step alike.

Vitis HLS / Vivado / xsim 2025.1 on the lab machine (8 cores); each number names its source.  A design is
made of **block configurations** (:func:`block_configs`), each synthesized and implemented once
(:func:`synth_cost`, both arms) and calibrated once (:func:`calib_cost`, the pysim arm); a design at RTL
costs its top, its elaboration and xsim of the trace (:func:`rtl_cost`).
"""
from __future__ import annotations

from examples.aoa_detect.dse.space import Design

#: Seconds of each tool step (Vitis HLS / Vivado / xsim 2025.1, the lab machine).
COST = {
    # per block configuration, both arms: csynth + implementation (the resource numbers)
    "capture_csynth": 22.0,        # cap1b_* variants, 21.6 to 22.8 s (calib_cost.json)
    "engine_csynth": {8: 68.0, 16: 511.0},
    "check_csynth": 36.0,
    "controller_csynth": 18.0,
    "stream_csynth": 20.0,         # a dispatcher or arbiter at a pool size: 15 to 27 s
    "impl": 150.0,                 # a block out of context: 2 min 23 s to 2 min 32 s
    "search_impl": {8: 2233.0, 16: 7654.0},   # v3: the search unit implemented (search_impl.json)
    "xbar_impl": 180.0,            # the crossbar with the ring's adaptor: about 3 min
    # per block configuration, the pysim arm only: its calibration systems' system top and xsim
    "capture_calib": 40.0,         # 26.4 s system_rtl + 13 to 15 s xsim, one system
    "engine_calib": {8: 109.0, 16: 363.0},
    "check_calib": 160.0,
    "controller_calib": 9.0,
    # per design, the RTL arms (and every confirmation)
    "dut_csynth": 37.0,            # the DUT top, Part E (184 s for 5)
    "system_top": 27.0,            # Part E's system_rtl, 133 s for 5
    "elaborate": 16.0,
    "xsim_200": (44.0, 70.0),      # 200 blocks, the smallest to the largest design (Part E)
}

def block_configs(d: Design) -> dict[str, tuple]:
    """The block configurations a design is made of: each built (and calibrated) once."""
    return {
        f"capture{(d.n_banks, d.R, d.n_cred, d.catch_up)}": ("capture",),
        f"engine{d.A}": ("engine", d.A),
        "check": ("check",),
        f"controller{(d.n_search, d.n_check)}": ("controller",),
        f"dispatch{d.n_search}": ("stream",),
        f"dispatch_c{d.n_check}": ("stream",),
        f"xbar{(d.bank_bits, d.n_search + d.n_check)}": ("xbar",),
    }


def synth_cost(kind: tuple) -> float:
    k = kind[0]
    if k == "capture":
        return COST["capture_csynth"] + COST["impl"]
    if k == "engine":
        from examples.aoa_detect.dse.space import RESOURCE_MODEL

        impl = COST["search_impl"][kind[1]] if RESOURCE_MODEL["version"] >= "v3" else COST["impl"]
        return COST["engine_csynth"][kind[1]] + impl
    if k == "check":
        return COST["check_csynth"] + COST["impl"]
    if k == "controller":
        return COST["controller_csynth"] + COST["impl"]
    if k == "stream":
        return COST["stream_csynth"]          # the platform's records: csynth's estimate
    return COST["xbar_impl"]


def calib_cost(kind: tuple) -> float:
    k = kind[0]
    if k == "capture":
        return COST["capture_calib"]
    if k == "engine":
        return COST["engine_calib"][kind[1]]
    if k == "check":
        return COST["check_calib"]
    if k == "controller":
        return COST["controller_calib"]
    return 0.0                                # stream blocks and the crossbar: calibrated in the platform


#: v3: xsim with the real search units (lab/engine-fed-8 014a95a7, ``examples/aoa_detect/xsim_cost.json``,
#: xsim 2025.1 on the idle lab machine): design 6 (two 16 x 16 units on the fed engine, one vector unit)
#: 537 cycles/s, elaboration 72.8 s, system top 30.2 s; design 1 with stand-in units 10,445 cycles/s and
#: 14.4 s.  A unit's share is the difference over two units; an 8 x 8 unit's a quarter of it (its PEs: an
#: estimate until timed).
XSIM_V3 = {
    "s_per_cycle": 1 / 10_445,
    "unit_s_per_cycle": {16: (1 / 537 - 1 / 10_445) / 2, 8: (1 / 537 - 1 / 10_445) / 8},
    "elaborate": 14.4,
    "unit_elaborate": {16: (72.8 - 14.4) / 2, 8: (72.8 - 14.4) / 8},
    "system_top": 30.2,
}


def rtl_cost(d: Design, blocks: int) -> float:
    from examples.aoa_detect.dse.space import RESOURCE_MODEL

    if RESOURCE_MODEL["version"] >= "v3":
        x = XSIM_V3
        cycles = blocks * 2083
        sim = cycles * (x["s_per_cycle"] + d.n_search * x["unit_s_per_cycle"][d.A])
        return COST["dut_csynth"] + x["system_top"] + x["elaborate"] + d.n_search * x["unit_elaborate"][d.A] + sim
    lo, hi = COST["xsim_200"]
    m = d.n_search + d.n_check                # 2 to 8 units
    xsim = (lo + (hi - lo) * (m - 2) / 6) * blocks / 200
    return COST["dut_csynth"] + COST["system_top"] + COST["elaborate"] + xsim


__all__ = ["COST", "XSIM_V3", "block_configs", "calib_cost", "rtl_cost", "synth_cost"]
