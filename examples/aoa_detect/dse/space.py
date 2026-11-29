"""space.py -- the design space of the emitter detector, and what each design costs on the xczu48dr.

A :class:`Design` is one choice of every architectural parameter (``docs/examples/aoa_detect/param.md``).
Its **cost** is the utilization of its tightest resource on the part, the largest of the fractions of
the DSPs, the URAM and the LUTs it uses (:func:`resources`).  Every number says where it comes from:

* **DSPs**, counted as ``SystolicEngine``'s resource model counts them: 4 a complex multiply-accumulate at
  16 bits or more (``waveflow.linalg.cost.form4_dsps_per_element``; Vitis HLS 2025.1, exact on its
  held-out builds).  A systolic unit is an ``A x A`` array of them; a vector unit 16 lanes of them, plus 2
  for ``|y|^2``.
* **URAM**: the ring, ``n_banks`` memories of ``bank_bits`` x ``R * slot_words``, in 4,096 x 72-bit URAM
  blocks, and the header memory (a few words: LUTRAM, not counted).
* **LUTs**: the crossbar with the ring's adaptor, **measured** at 4 masters by
  ``plans/bram_fullrate_port.md`` (Vivado 2025.1, out of context at 4 ns, the full-rate leaf): 1,368 LUTs
  at 128 bits, 4,524 at 512; scaled linearly in the number of masters and interpolated in width (an
  estimate off those two points).  The units' kernels and readers: **estimates**, 3,000 LUTs a systolic
  unit's control and 1,500 a vector unit's, plus a reader's 600 at 128 bits and 1,800 at 512 (to replace
  with the csynth reports of ``plans/aoa_devices_rtl.md``).
* **FFs**: the crossbar's, measured beside its LUTs (935 at 128 bits, 2,895 at 512, 4 masters), scaled
  the same way; the units' an estimate (as many as their LUTs).
* **BRAM**: a systolic unit buffers its block, 16 KB, 4 BRAM36 (an estimate); nothing else (the ring is
  URAM, the header memory LUTRAM).

The part (``xczu48dr-ffvg1517-2-e``): 4,272 DSPs, 80 URAM blocks, 425,280 LUTs, 850,560 FFs and 1,080
BRAM36.  The cost is the largest fraction over all five (the metric of the ``waveflow-eval`` studies).
"""
from __future__ import annotations

import itertools
import math
from dataclasses import asdict, dataclass

from waveflow.linalg.cost import form4_dsps_per_element

PART = {"dsp": 4272, "uram": 80, "lut": 425_280, "ff": 850_560, "bram": 1080}


@dataclass(frozen=True)
class Design:
    n_banks: int = 1          # 1 x 512 bits, or 4 x 128
    A: int = 16               # the systolic array's side
    n_search: int = 2
    n_check: int = 2
    R: int = 8                # ring slots
    n_cred: int = 16
    catch_up: bool = True

    @property
    def key(self) -> str:
        return ",".join(f"{k}={int(v) if isinstance(v, bool) else v}" for k, v in asdict(self).items())

    @property
    def bank_bits(self) -> int:
        return 512 // self.n_banks


#: The space a method searches: 2 x 2 x 3 x 3 x 3 x 2 x 2 = 432 designs.
SPACE = {
    "n_banks": (1, 4),
    "A": (8, 16),
    "n_search": (1, 2, 4),
    "n_check": (1, 2, 4),
    "R": (4, 8, 16),
    "n_cred": (4, 16),
    "catch_up": (False, True),
}


def designs() -> list[Design]:
    keys = list(SPACE)
    return [Design(**dict(zip(keys, v))) for v in itertools.product(*(SPACE[k] for k in keys))]


#: **v3: the systolic unit as built on the fed engine** (``examples/aoa_detect/search_unit.py``,
#: ``SearchDevice``), after implementation (Vivado 2025.1, out of context at 4 ns).  An **estimate** until
#: the units themselves are implemented: each unit's csynth (Vitis HLS 2025.1: 16 x 16 192,669 LUT,
#: 274,280 FF, 1,067 DSP, 534 BRAM_18K; 8 x 8 75,790 / 89,701 / 291 / 450) scaled per resource by the fed
#: 16 x 16 engine's implementation / csynth ratio (lab/engine-fed-8 337fd7ff, ``fed_impl.json``: LUT
#: 85,894 / 174,264, FF 149,117 / 218,410, BRAM_18K 266 / 329; DSPs as csynth).  BRAM in BRAM36.
#: The 16 x 16 engine **misses 4 ns** (WNS -0.847 ns): kept in the space, on the lab's note that the
#: worst path (the partial-sum store's control, unused at Pmax 1) is removable.
_LUT, _FF, _BRAM = 85_894 / 174_264, 149_117 / 218_410, 266 / 329
SEARCH_UNIT = {
    16: {"dsp": 1067, "lut": round(192_669 * _LUT), "ff": round(274_280 * _FF), "bram": round(534 * _BRAM / 2),
         "measured": False},
    8: {"dsp": 291, "lut": round(75_790 * _LUT), "ff": round(89_701 * _FF), "bram": round(450 * _BRAM / 2),
        "measured": False},
}
#: The resource model in use: ``"v3"`` (the search unit as built, above) or ``"v2"`` (the analytic
#: unit: the array's DSPs and an estimate of its control).
RESOURCE_MODEL = {"version": "v3"}


def resources(d: Design, C: int = 8, B: int = 256, n_rx: int = 16, version: str | None = None) -> dict:
    """The design's DSPs, URAM, LUTs, FFs and BRAM, and ``util``: the largest fraction of the part's."""
    if (version or RESOURCE_MODEL["version"]) == "v2":
        return _resources_v2(d, C, B, n_rx)
    cmac = form4_dsps_per_element(16, 16)
    u = SEARCH_UNIT[d.A]
    words = d.R * (C // d.n_banks) * B * n_rx * 32 // d.bank_bits
    uram = d.n_banks * math.ceil(d.bank_bits / 72) * math.ceil(words / 4096)
    masters = d.n_search + d.n_check
    w = (d.bank_bits - 128) / (512 - 128)
    reader = 600 + w * (1800 - 600)
    check_lut = d.n_check * (1500 + reader)
    used = {
        "dsp": d.n_search * u["dsp"] + d.n_check * (n_rx * cmac + 2),
        "uram": uram,
        "lut": round((1368 + w * (4524 - 1368)) * masters / 4 + d.n_search * u["lut"] + check_lut),
        "ff": round((935 + w * (2895 - 935)) * masters / 4 + d.n_search * u["ff"] + check_lut),
        "bram": d.n_search * u["bram"],
    }
    util = max(used[k] / PART[k] for k in PART)
    return {**used, "util": util}


def _resources_v2(d: Design, C: int = 8, B: int = 256, n_rx: int = 16) -> dict:
    """v2: the analytic unit (the array's DSPs; its control an estimate)."""
    cmac = form4_dsps_per_element(16, 16)
    dsp = d.n_search * d.A * d.A * cmac + d.n_check * (n_rx * cmac + 2)
    words = d.R * (C // d.n_banks) * B * n_rx * 32 // d.bank_bits
    uram = d.n_banks * math.ceil(d.bank_bits / 72) * math.ceil(words / 4096)
    masters = d.n_search + d.n_check
    w = (d.bank_bits - 128) / (512 - 128)
    xbar = (1368 + w * (4524 - 1368)) * masters / 4
    reader = 600 + w * (1800 - 600)
    units_lut = d.n_search * (3000 + reader) + d.n_check * (1500 + reader)
    lut = xbar + units_lut
    ff = (935 + w * (2895 - 935)) * masters / 4 + units_lut
    bram = 4 * d.n_search
    used = {"dsp": dsp, "uram": uram, "lut": round(lut), "ff": round(ff), "bram": bram}
    util = max(used[k] / PART[k] for k in PART)
    return {**used, "util": util}


__all__ = ["PART", "RESOURCE_MODEL", "SEARCH_UNIT", "SPACE", "Design", "designs", "resources"]
