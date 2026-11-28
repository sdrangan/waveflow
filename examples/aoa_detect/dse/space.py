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


def resources(d: Design, C: int = 8, B: int = 256, n_rx: int = 16) -> dict:
    """The design's DSPs, URAM and LUTs, and ``util``: the largest fraction of the part's."""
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


__all__ = ["PART", "SPACE", "Design", "designs", "resources"]
