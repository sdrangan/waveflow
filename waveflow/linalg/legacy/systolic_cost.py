"""systolic_cost.py — the cost model of the retired systolic unit (``SystolicUnit``): resources and
cycles.

**Retired** with :mod:`waveflow.linalg.legacy.systolic`, kept for ``studies/mimo_cg``.  The platform, the
framework's resource-model class and the four-multiply DSP rule it uses are
:mod:`waveflow.linalg.cost`'s, shared with the systolic engine, and re-exported here.

Resources
---------
Each task of :class:`~waveflow.linalg.legacy.systolic.SystolicUnit` declares its structure
(``resource_structure()``, :mod:`waveflow.calib.vitis_model`): DSPs and block RAM are **counted**
from the multipliers and the arrays it holds, with the device rules; LUT and FF are **fitted** on
the terms it writes out (:class:`~waveflow.calib.vitis_model.LutFfBasis`).  The unit is the sum of
its tasks plus its channels (:func:`predict_channels`): the three stream-of-blocks buffers
(counted), the FIFOs and, in a design fed from memory, the ``m_axi`` adapters (a block-RAM constant
per word width, and LUT/FF fitted on the word width).

Some rules are the tool's binding, not device geometry, and are kept here with their tool
version (measured on the calibration builds on ``xczu48dr``): the four-multiply form's DSPs per
element (:func:`form4_dsps_per_element`: narrow multiplies are packed; Vitis HLS 2024.1, and exact on
every 2025.1 held-out build), and the shapes of the stream-of-blocks buffers (:func:`buffer_blocks`:
Vitis HLS 2024.1's binding -- at 2025.1 the unit's block RAM is exact on 1 of 12 held-out builds,
``plans/calib_2025_1.md`` Stage 4).

Cycles
------
A message's time in a stream of messages fed from memory is a sum of compute and transfer::

    interval = c0 + c . (sweep, out, b_load, tiles, w_in, w_out, ah)

the tiles' skewed sweeps ``tiles·(k + R + C − 2)``, their outputs ``tiles·R·C/L``, the load of ``B``
in lane groups, the tile count, the words in and out, and for ``Aᴴ`` the ``m·k`` values of the
transposing load (:func:`fit_message_model`: least squares).  A rejected request costs
``r0 + r1·w_in`` (its payload is drained), fitted on rejected requests sent back to back
(:func:`fit_reject_model`).

**This cycle model's form describes the unit before its 2026-10 fix** (Vitis 2024.1).  Its terms added
because a 2-deep reply FIFO serialized each job's load behind the previous job's store -- not, as
this docstring used to say, because of the ``m_axi`` pointer FIFOs.  With the FIFO two headers deep
the unit runs at its core's pace, fed from streams or from memory (390 cycles for ``8x8x32`` at the
centre, Vitis 2025.1), and pysim times the core by its calibrated timed phases
(:class:`~waveflow.linalg.legacy.systolic.SystolicCore`, ``docs/guide/dsp/systolic/timing.md``).  The model
is kept for the study that used it (``studies/mimo_cg``); the loader's transposing load still takes
its per-value cost ``c_ah`` from it.  Refitted at 2025.1 on the fixed unit (``plans/calib_2025_1.md``
Stage 4) it misses: 10.6 % mean on the held-out builds, against 1.8 % at 2024.1.

The fitted numbers live in the packaged platform :data:`PLATFORM`: the task fits under
``models/<task>/params.json`` (the framework's resource-model layout), the channel model under
``models/systolic_unit_channels/params.json`` and the message model under
``components/systolic_unit/params.json``.  Calibrated with Vitis HLS and Vivado xsim 2025.1, at
4 ns, with operands of one width (``A``, ``B``, ``C`` of ``W`` bits with 3, 4 and 5 integer bits);
for operands of different widths the terms use each operand's own width.
"""

from __future__ import annotations

import json
import math
from functools import cache
from typing import NamedTuple

import numpy as np

from waveflow.calib.confidence import Confidence, ConfidenceLevel
from waveflow.calib.device_rules import bram_estimate, lutram_luts
from waveflow.calib.resource_model import ResourceModel
from waveflow.calib.vitis_model import (
    DesignStructure,
    LutFfBasis,
    MultGroup,
)
from waveflow.linalg.cost import (  # noqa: F401 -- re-exported: studies/mimo_cg reads them here
    CLK_HZ,
    INDEX_BITS,
    PART,
    PLATFORM,
    TOOL,
    SystolicResourceModel,
    _log2,
    check_platform,
    form4_dsps_per_element,
    new_model,
    platform,
    platform_dir,
    resource_model,
    task_of,
)
from waveflow.linalg.lanes import n_groups
from waveflow.linalg.message import header_words


class Buffer(NamedTuple):
    """One array as it is partitioned: ``banks`` of ``depth`` elements of ``elem_bits`` each."""

    banks: int
    depth: int
    elem_bits: int
    name: str = ""


def counted_memory(arrays, part) -> dict:
    """``{"bram", "lutram_luts"}`` of *arrays*, by plain calls to the device rules: blocks where
    :func:`~waveflow.calib.device_rules.bram_estimate` binds an array to block RAM, LUTs where it binds
    it to distributed RAM."""
    bram = lutram = 0
    for b in arrays:
        est = bram_estimate(b.banks, b.depth, b.elem_bits, part)
        bram += est.blocks
        if est.binding == "lutram":
            lutram += lutram_luts(b.banks, b.depth, b.elem_bits, part)
    return {"bram": bram, "lutram_luts": lutram}

#: The message model's terms.
MESSAGE_TERMS = ("sweep", "out", "b_load", "tiles", "w_in", "w_out", "ah")
#: The core's own terms: what pysim's core takes per matrix ``B`` (:func:`core_interval`).
COMPUTE_TERMS = ("sweep", "out", "b_load", "tiles")


def _acc_bits(core) -> int:
    t = dict(core.traits.types)
    return int(t["acc_t"].W)


def core_structure(core) -> DesignStructure:
    """``SystolicCore``: the array's DSPs, the ``B`` store, and its fitted terms."""
    Wa, Wb = int(core.a.W), int(core.b.W)
    M, K, N = int(core.Mmax), int(core.Kmax), int(core.Nmax)
    R, C, L, form = int(core.R), int(core.C), int(core.L), int(core.form)
    p = R * C
    wba = Wb + 1  # B in the array, one bit wider for the edge negation
    if (
        form == 3
    ):  # k1 = br (ar + ai), k2 = ar (bi - br), k3 = ai (br + bi): pre-added, 3 DSPs
        per_element, packed = 3, 0
    else:
        per_element = form4_dsps_per_element(Wa, Wb)
        packed = 1 if per_element < 4 else 0
    # Counted as DSP slices after the tool's packing; every operand fits one slice (<= 18 bits).
    mults = [
        MultGroup(2, INDEX_BITS),
        MultGroup(per_element * p, max(Wa, wba) + (form == 3)),
    ]
    b_rows = K * N // C
    mems = [Buffer(C, b_rows, Wb, name="b_re"), Buffer(C, b_rows, Wb, name="b_im")]
    form3 = 1 if form == 3 else 0
    basis = LutFfBasis(
        bases=[
            p,
            p * _acc_bits(core),
            p * Wa,
            p * form3,
            p * form3 * (Wa + Wb),
            p * packed,
            p * packed * Wa,
            M * K * Wa,
            C * Wb,
            C * Wb * _log2(C // L),
            R * L * Wa,
            M * Wa * _log2(L),
            M * L * Wa,
        ],
        names=(
            "pe", "pe_acc", "pe_w", "pe3", "pe3_w", "packed", "packed_w", "a_store", "b_banks",
            "b_place", "lane_mux", "row_offset", "row_write",
        ),
    )  # fmt: skip
    return DesignStructure(multipliers=mults, **counted_memory(mems, PART), lut_ff_basis=basis)


def load_structure(load) -> DesignStructure:
    """``SystolicLoad``: its run-time trip counts; groups shifted in, and the transposing load."""
    L, w = int(load.L), max(int(load.a.W), int(load.b.W))
    basis = LutFfBasis(
        bases=[L * w, L * _log2(L) * w, w], names=("lane_w", "lane_log_w", "w")
    )
    return DesignStructure(multipliers=[MultGroup(2, INDEX_BITS)], lut_ff_basis=basis)


def rx_structure(rx) -> DesignStructure:
    """``SystolicRx``: the length checks' products; the header and the forwarding."""
    basis = LutFfBasis(bases=[int(rx.word_bits)], names=("word",))
    return DesignStructure(multipliers=[MultGroup(3, INDEX_BITS)], lut_ff_basis=basis)


def store_structure(store) -> DesignStructure:
    """``SystolicStore``: ``C``'s element count; groups shifted out."""
    L, w = int(store.L), int(store.c.W)
    basis = LutFfBasis(
        bases=[L * w, L * _log2(L) * w, w, int(store.word_bits)],
        names=("lane_w", "lane_log_w", "w", "word"),
    )
    return DesignStructure(multipliers=[MultGroup(1, INDEX_BITS)], lut_ff_basis=basis)


def channel_memories(unit) -> list:
    """The unit's stream-of-blocks buffers: ``sob_depth`` blocks each of ``A``, ``B`` and ``C``."""
    L, SD = int(unit.L), int(unit.sob_depth)
    M, K, N = int(unit.Mmax), int(unit.Kmax), int(unit.Nmax)
    return [
        Buffer(SD, n_groups(M * K, L), 2 * int(unit.a.W) * L, name="a_blk"),
        Buffer(SD, K * N // L, 2 * int(unit.b.W) * L, name="b_blk"),
        Buffer(SD, M * N // L, 2 * int(unit.c.W) * L, name="c_blk"),
    ]


#: A buffer under 32 bits wide and under this many bits in all is distributed RAM.
LUTRAM_MAX_BITS = 2048


def buffer_blocks(
    depth: int, bits: int, halves: int, word_bits: int, per_half: bool = False
) -> int:
    """Block RAMs (18K) of one stream-of-blocks buffer: ``halves`` blocks of ``depth`` words of
    ``bits`` bits.  Vitis HLS 2024.1 on xczu48dr, measured on the calibration builds (2025.1 binds
    differently: exact on 1 of 12 held-out units, ``plans/calib_2025_1.md`` Stage 4):
    from 32 bits wide, ``ceil(bits/36)`` columns of 512 x 36 shared by the halves; under 32 bits,
    distributed RAM below :data:`LUTRAM_MAX_BITS` in all, else ``ceil(bits/18)`` columns of
    1024 x 18 per half with 64-bit message words (two values written per cycle) and shared
    36-bit columns with 32-bit words.  ``per_half`` forces the per-half columns at any width.
    """
    if per_half or (
        bits < 32 and int(word_bits) == 64 and halves * depth * bits >= LUTRAM_MAX_BITS
    ):
        return halves * math.ceil(bits / 18) * math.ceil(depth / 1024)
    if bits < 32 and halves * depth * bits < LUTRAM_MAX_BITS:
        return 0
    return math.ceil(bits / 36) * math.ceil(halves * depth / 512)


def channel_counted(unit) -> dict:
    """Block RAM of the unit's three stream-of-blocks buffers (``sob_depth`` halves each).  The
    ``A`` buffer with 32-bit words and lane groups of two or more takes per-half columns (the
    transposing loader's read-modify-write of a group, one value per word)."""
    word = int(unit.word_bits)
    total = 0
    for m in channel_memories(unit):
        per_half = m.name == "a_blk" and word == 32 and int(unit.L) >= 2
        total += buffer_blocks(m.depth, m.elem_bits, m.banks, word, per_half)
    return {"bram": total, "lutram_luts": 0}


def fit_channels(rows: list, counted=None) -> dict:
    """The channel model from measured rows (``unit``, and the remainder ``lut``, ``ff``,
    ``bram`` of a memory-fed design: top minus every module).  Block RAM: the buffers' counted
    blocks (``counted(unit)``, default :func:`channel_counted`) plus one constant per word width
    for the ``m_axi`` adapters (the median of what is left).  LUT (after the buffers' LUT RAM) and
    FF: least squares on the word width."""
    counted = channel_counted if counted is None else counted
    out: dict = {"adapters_bram": {}}
    by_word: dict = {}
    for r in rows:
        c = counted(r["unit"])
        by_word.setdefault(int(r["unit"].word_bits), []).append(
            int(r["bram"]) - c["bram"]
        )
    for w, left in sorted(by_word.items()):
        out["adapters_bram"][str(w)] = int(np.median(left))
    for k in ("lut", "ff"):
        X = np.array([[1.0, float(r["unit"].word_bits)] for r in rows])
        y = np.array(
            [
                float(r[k]) - (counted(r["unit"])["lutram_luts"] if k == "lut" else 0.0)
                for r in rows
            ]
        )
        sol, *_ = np.linalg.lstsq(X, y, rcond=None)
        out[k] = {"intercept": float(sol[0]), "word": float(sol[1])}
    return out


def predict_channels(unit, coef: dict, counted=None) -> dict:
    """The channels' resources from the model ``coef`` (``counted`` as in :func:`fit_channels`)."""
    c = (channel_counted if counted is None else counted)(unit)
    w = int(unit.word_bits)
    return {
        "dsp": 0.0,
        "bram": float(c["bram"] + int(coef["adapters_bram"].get(str(w), 0))),
        "lut": c["lutram_luts"] + coef["lut"]["intercept"] + coef["lut"]["word"] * w,
        "ff": coef["ff"]["intercept"] + coef["ff"]["word"] * w,
    }


#: The model of each task, by task body.
TASKS = (
    "systolic_core_task",
    "systolic_rx_task",
    "systolic_load_task",
    "systolic_store_task",
)
#: The channel model's name.
CHANNELS = "systolic_unit_channels"


@cache
def channel_model() -> dict | None:
    path = platform_dir() / "models" / CHANNELS / "params.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


class UnitResourceModel(ResourceModel):
    """The unit's own share of a composed estimate (``compose``): its channels
    (:func:`predict_channels`).  Its four tasks carry their own models, so ``compose(unit)`` adds
    up to :func:`predict_unit`'s total.  As calibrated, the channels include the ``m_axi`` adapters
    of the in-band memory streams that fed the unit."""

    def declared_counters(self) -> tuple:
        return ("lut", "ff", "dsp", "bram")

    def predict(self, comp, **runtime) -> dict:
        coef = channel_model()
        if coef is None:
            return {k: 0 for k in self.declared_counters()}
        return {k: round(v) for k, v in predict_channels(comp, coef).items()}

    def confidence(self, comp, **runtime) -> Confidence:
        if channel_model() is None:
            return Confidence.uncalibrated(f"{CHANNELS} has not been fitted")
        return Confidence(
            level=ConfidenceLevel.UNCALIBRATED,
            facts={
                "model": CHANNELS,
                "summary": f"{CHANNELS}: block RAM counted; LUT and FF fitted on the word width, "
                "with no retained fit summary, so the support region is unknown",
            },
        )


def unit_model(for_platform=None) -> UnitResourceModel:
    """The model of the unit's own share, for ``SystolicUnit.get_rm``."""
    check_platform(for_platform)
    return UnitResourceModel(name=CHANNELS, platform=platform())


def predict_unit(unit) -> dict:
    """The unit's resources: each task's prediction, the channels', and their sum."""
    keys = ("lut", "ff", "dsp", "bram")
    out: dict = {}
    for comp in (unit.rx, unit.load, unit.core, unit.store):
        pred = resource_model(task_of(comp), type(comp)).predict(comp)
        out[task_of(comp)] = {k: float(pred.get(k, 0.0)) for k in keys}
    coef = channel_model()
    if coef is not None:
        out[CHANNELS] = predict_channels(unit, coef)
    out["total"] = {k: sum(row[k] for row in out.values()) for k in keys}
    return out


# --- cycles --------------------------------------------------------------------------------------


def compute_features(m: int, k: int, n: int, *, L: int, R: int, C: int) -> dict:
    """The compute terms of one ``m × k`` by ``k × n`` product on an ``R × C`` array of ``L``
    lanes."""
    tiles = (int(m) // int(R)) * (int(n) // int(C))
    return {
        "sweep": tiles * (int(k) + int(R) + int(C) - 2),
        "out": tiles * int(R) * int(C) // int(L),
        "b_load": int(k) * int(n) // int(L),
        "tiles": tiles,
    }


def core_interval(
    coef: dict, m: int, k: int, n: int, *, L: int, R: int, C: int
) -> float:
    """The core's share of one message's interval: the message model's intercept and compute
    terms.  This is the time the pysim core takes per matrix ``B``; the transfers in and out, and
    the transposing load of ``Aᴴ``, are the other tasks' share."""
    feats = compute_features(m, k, n, L=L, R=R, C=C)
    return float(coef["intercept"]) + sum(
        float(coef[t]) * feats[t] for t in COMPUTE_TERMS
    )


def message_features(unit, op: int, m: int, k: int, n: int) -> dict:
    """The terms of one served message's interval on ``unit``."""
    from waveflow.linalg.legacy.systolic import MatmulOp, reply_words, request_words

    R, C, L = int(unit.R), int(unit.C), int(unit.L)
    lb, wb = int(unit.lane_bits), int(unit.word_bits)
    hw = header_words(wb)
    return {
        **compute_features(m, k, n, L=L, R=R, C=C),
        "a_load": n_groups(m * k, L),
        "w_in": hw + request_words(m, k, n, lb, wb),
        "w_out": hw + reply_words(m, n, lb, wb),
        "ah": m * k if int(op) == MatmulOp.MUL_AH else 0,
    }


def message_interval(coef: dict, feats: dict) -> float:
    """One served message's interval, from fitted coefficients."""
    return float(coef["intercept"]) + sum(
        float(coef[t]) * float(feats[t]) for t in MESSAGE_TERMS
    )


def reject_interval(coef: dict, w_in: int) -> float:
    """A rejected request: its payload drained, nothing computed or written back.  From the fitted
    rejection model when the coefficients carry one, else the message model's input terms.
    """
    r = coef.get("reject")
    if r is not None:
        return float(r["intercept"]) + float(r["w_in"]) * float(w_in)
    return float(coef["intercept"]) + float(coef["w_in"]) * float(w_in)


def fit_reject_model(rows: list) -> dict:
    """Least squares of a rejected request's interval on its words in."""
    X = np.array([[1.0, float(r["w_in"])] for r in rows])
    y = np.array([float(r["interval"]) for r in rows])
    sol, *_ = np.linalg.lstsq(X, y, rcond=None)
    return {"intercept": float(sol[0]), "w_in": float(sol[1])}


def fit_message_model(rows: list) -> dict:
    """Least squares of :data:`MESSAGE_TERMS` on measured rows (features plus ``interval``)."""
    X = np.array([[1.0] + [float(r[t]) for t in MESSAGE_TERMS] for r in rows])
    y = np.array([float(r["interval"]) for r in rows])
    sol, *_ = np.linalg.lstsq(X, y, rcond=None)
    return {
        "intercept": float(sol[0]),
        **dict(zip(MESSAGE_TERMS, map(float, sol[1:]), strict=True)),
    }


@cache
def message_model() -> dict | None:
    """The packaged message model's coefficients, or ``None`` before calibration."""
    path = platform_dir() / "components" / "systolic_unit" / "params.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
