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
    #: Sample words the capture writes a cycle (``ring.RingLayout.wpc``): 1 in v1 to v3 (``C = 8``), 2 in
    #: v4 (``C = 12``).  Left out of the key at 1, so the earlier caches' keys stand.
    wpc: int = 1
    #: ``"ring"`` or ``"pool"`` (``capture._CaptureStage.store``, ``plans/aoa_buffer_pool.md``): the pool
    #: uses the ring's memories (``R`` sets their size) as single-channel buffers held until answered.
    #: Left out of the key for the ring, so the earlier caches' keys stand.
    store: str = "ring"

    @property
    def key(self) -> str:
        return ",".join(f"{k}={int(v) if isinstance(v, bool) else v}" for k, v in asdict(self).items()
                        if not (k == "wpc" and v == 1) and not (k == "store" and v == "ring"))

    @property
    def bank_bits(self) -> int:
        return 512 * self.wpc // self.n_banks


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


#: **v4: the three-sector site** (``plans/aoa_sionna_workload.md``): ``C = 12`` streams, three sectors
#: of four frequency channels, at 1.5 sample words a cycle, so the capture writes two words a cycle
#: (``wpc = 2``) into banks summing to 1,024 bits: 2 x 512 or 4 x 256 (12 channels do not split into
#: eight).  The ring is 1.5 times v3's at the same ``R``, so ``R`` is 2, 4 or 8 (16 does not fit the
#: part's 80 URAM); the user's decision, 2026-11-29.
V4 = {"C": 12, "wpc": 2, "n_sect": 3}
SPACE_V4 = {**SPACE, "n_banks": (2, 4), "R": (2, 4, 8)}


#: **The buffer pool** at ``C = 12`` (``plans/aoa_buffer_pool.md``): v4's space with the pool in place of
#: the ring, in the memories of a ring of ``R`` slots (``R`` 1 / 2 / 4: 4 / 20 / 52 buffers to hold; a pool
#: holds at most 12, 24 with catch-up, so ``R = 8`` would buy nothing and ``R = 1`` is where it runs out --
#: the user's decision, 2026-11-30, on the lab's finding), with or without its catch-up (a pending
#: channel's first crossing block held, ``capture._CaptureStage.store``), and no credits beyond its free
#: buffers (``n_cred`` unused, fixed at 16): 2 x 2 x 3 x 3 x 3 x 2 = 216 designs.
SPACE_V4_POOL = {**SPACE_V4, "R": (1, 2, 4), "n_cred": (16,)}


def designs(version: str = "v3") -> list[Design]:
    """The space's designs: v1 to v3's (``C = 8``), ``"v4"``'s (``C = 12``, two words a cycle, the ring)
    or ``"v4_pool"``'s (the same with the buffer pool)."""
    if version == "v4_pool":
        keys = list(SPACE_V4_POOL)
        return [Design(**dict(zip(keys, v)), wpc=V4["wpc"], store="pool")
                for v in itertools.product(*(SPACE_V4_POOL[k] for k in keys))]
    space, extra = (SPACE_V4, {"wpc": V4["wpc"]}) if version == "v4" else (SPACE, {})
    keys = list(space)
    return [Design(**dict(zip(keys, v)), **extra) for v in itertools.product(*(space[k] for k in keys))]


#: **v3: the systolic unit as built on the fed engine** (``examples/aoa_detect/search_unit.py``,
#: ``SearchDevice``: sequencer, engine and reader), **implemented** out of context at 4 ns (Vivado 2025.1,
#: lab/engine-fed-8 3075fae3, ``search_impl.json``): 16 x 16 106,780 LUT, 190,938 FF, 1,066 DSP, 366
#: BRAM_18K; 8 x 8 37,289 / 52,960 / 291 / 363.  BRAM in BRAM36 (half the BRAM_18K count).
#: The 16 x 16 unit **misses 4 ns** (WNS -1.108 ns, about 196 MHz; the engine core's step-loop control
#: to the partial-sum store, unused at Pmax 1): kept in the space, on the lab's note that it is removable.
SEARCH_UNIT = {
    16: {"dsp": 1066, "lut": 106_780, "ff": 190_938, "bram": 183, "measured": True},
    8: {"dsp": 291, "lut": 37_289, "ff": 52_960, "bram": 182, "measured": True},
}
#: **v4's systolic unit: the same, with the engine's partial-sum store compiled out** (``no_store``,
#: lab/engine-scale c07d8fb1, ``examples/systolic/engine_scale.json``; Vivado 2025.1, out of context at
#: 4 ns): 16 x 16 **closes** (WNS +0.089 ns), 88,150 LUT, 128,415 FF, 1,066 DSP, 366 BRAM_18K; 8 x 8 +0.256
#: ns, 27,888 / 43,326 / 291 / 345.  One cycle a command more (``units.ENGINE_FED_OPT_CYCLES``).  The
#: user's decision (2026-11-30): the study's v4 uses it; whether it becomes SystolicEngine's default
#: everywhere is a separate task.
#: **Since ``plans/systolic_core_v2.md`` (Phase 2a, 2026-12-03) v4's unit is the engine's array as RTL**, the
#: option retired: implemented the same way (Vivado 2025.1, out of context at 4 ns, Default placement;
#: ``examples/systolic/engine_scale.py impl3``, the wrapper with the array): 16 x 16 **+0.406 ns**, 28,239 LUT,
#: 90,179 FF, 1,065 DSP, 173.5 BRAM tiles; 8 x 8 **+0.480 ns**, 14,042 / 33,362 / 289 / 166.  Before: the
#: ``no_store`` unit's above.
SEARCH_UNIT_V4 = {
    16: {"dsp": 1065, "lut": 28_239, "ff": 90_179, "bram": 173.5, "measured": True},
    8: {"dsp": 289, "lut": 14_042, "ff": 33_362, "bram": 166, "measured": True},
}
#: The rest of a C = 12 design (2026-12-04, the user's decision on the lab's ``lab/c12-v2``): what the model above
#: does not count -- the capture (its 64 word-energy DSPs), the memory reader and writer, the controller --
#: measured nearly constant in the paper's three DUTs implemented out of context (Vivado 2025.1, 4 ns,
#: ``examples/aoa_detect/dut_impl.json``): 17,248 / 17,773 / 17,645 LUT, 22,587 / 24,117 / 23,156 FF, 64 DSP. Their
#: means are added to every C = 12 design; the capture's block RAM is counted already (``ring_ramb36``). With it
#: the model is within 5% of Vivado in LUT (2 to 5% high), FF (-1.5 to +0.4%) and DSP (0.3% high) on all three
#: (before: LUT 24 to 49% low, FF 12 to 26% low). Block RAM stays 5.5 to 8.5% low (not changed here).
REST_C12 = {"lut": 17_555, "ff": 23_287, "dsp": 64}
#: The resource model in use: ``"v3"`` (the search unit as built, above) or ``"v2"`` (the analytic
#: unit: the array's DSPs and an estimate of its control).
RESOURCE_MODEL = {"version": "v3"}


#: RAMB36 a ring bank takes beyond its bits' share (``ceil(words * bits / 36,864)``), by bank width:
#: fitted to the lab's implementation of the C = 12 capture (lab/aoa-site-c12, Part A, Vivado 2025.1,
#: ``capture_impl.json``: 2 x 512 at R = 2 / 4 / 8 128.5 / 242.5 / 470.5 RAMB36, 4 x 256 121.5 / 235.5 /
#: 463.5, the header memory one RAMB18), within 2%.  128 bits (v3's four banks) is an extrapolation.
RING_BANK_EXTRA = {512: 7, 256: 2, 128: 1}


def ring_ramb36(d: Design, C: int, B: int = 256, n_rx: int = 16) -> float:
    """The ring's block RAM, RAMB36 (a RAMB18 a half): ``bram_t2p`` is block RAM (``ram_style =
    "block"``, read-first, which UltraRAM cannot be), each bank a power of two deep (``ring.mem_words``),
    plus the header memory (one RAMB18).  The model counted URAM until 2026-11-30; the lab found 0 URAM."""
    words = d.R * (C // d.n_banks) * B * n_rx * 32 // d.bank_bits
    words = 1 << (words - 1).bit_length()
    per_bank = math.ceil(words * d.bank_bits / 36_864) + RING_BANK_EXTRA[d.bank_bits]
    return d.n_banks * per_bank + 0.5


def resources(d: Design, C: int | None = None, B: int = 256, n_rx: int = 16,
              version: str | None = None) -> dict:
    """The design's DSPs, URAM, LUTs, FFs and BRAM, and ``util``: the largest fraction of the part's.
    ``C`` defaults to the design's: 8 at a word a cycle, 12 (v4) at two."""
    if C is None:
        C = V4["C"] if d.wpc == V4["wpc"] else 8
    if (version or RESOURCE_MODEL["version"]) == "v2":
        return _resources_v2(d, C, B, n_rx)
    cmac = form4_dsps_per_element(16, 16)
    u = (SEARCH_UNIT_V4 if d.wpc == V4["wpc"] else SEARCH_UNIT)[d.A]
    masters = d.n_search + d.n_check
    w = (d.bank_bits - 128) / (512 - 128)
    reader = 600 + w * (1800 - 600)
    check_lut = d.n_check * (1500 + reader)
    used = {
        "dsp": d.n_search * u["dsp"] + d.n_check * (n_rx * cmac + 2),
        "uram": 0,
        "lut": round((1368 + w * (4524 - 1368)) * masters / 4 + d.n_search * u["lut"] + check_lut),
        "ff": round((935 + w * (2895 - 935)) * masters / 4 + d.n_search * u["ff"] + check_lut),
        "bram": d.n_search * u["bram"] + ring_ramb36(d, C, B, n_rx),
    }
    if d.wpc == V4["wpc"]:
        for k, v in REST_C12.items():
            used[k] += v
    util = max(used[k] / PART[k] for k in PART)
    return {**used, "util": util}


def _resources_v2(d: Design, C: int = 8, B: int = 256, n_rx: int = 16) -> dict:
    """v2: the analytic unit (the array's DSPs; its control an estimate)."""
    cmac = form4_dsps_per_element(16, 16)
    dsp = d.n_search * d.A * d.A * cmac + d.n_check * (n_rx * cmac + 2)
    words = d.R * (C // d.n_banks) * B * n_rx * 32 // d.bank_bits
    uram = d.n_banks * math.ceil(d.bank_bits / 72) * math.ceil(words / 4096)   # v2 as run (URAM)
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


__all__ = ["PART", "RESOURCE_MODEL", "REST_C12", "RING_BANK_EXTRA", "SEARCH_UNIT", "SEARCH_UNIT_V4", "SPACE", "ring_ramb36", "SPACE_V4", "SPACE_V4_POOL", "V4", "Design", "designs",
           "resources"]
