"""The systolic engine: ``C = q(A·B)`` / ``q(Aᴴ·B)`` / ``q(Aᴴ·A)`` on a streaming systolic array, fed in order.

The redesign of :class:`~waveflow.linalg.legacy.systolic.SystolicUnit` (retired) (``plans/systolic_characterization.md``,
Part B).  What changes:

* **No copy.** The loaders write ``A`` and ``B`` straight into banked stream-of-blocks buffers in the
  layout the array reads -- ``X`` a bank per row (and per word lane), ``B`` a bank per array column
  -- so the core sweeps them in place, and the ping-pong double-buffers the next operands.
* **A streaming array.** Each processing element carries a ``first`` flag with its ``X`` input and
  latches its sum into a shadow register when it arrives, starting the next tile at once: tiles follow
  every ``P = max(kp, R·C/L, L)`` cycles, and the shadows drain while the next tile runs.
* **Panels.** One command multiplies ``A`` (``m × npanels·kp``) by ``B`` (``npanels·kp × n``) as
  ``npanels`` panels of ``kp``, accumulating exactly on chip and rounding once -- the outer loop for a
  ``K`` larger than the buffers.
* **Reuse in order.** ``keep_a``: one ``A`` on ``s_in`` for ``nb`` products (the CG case); the
  ``A`` loader repeats it from a local copy, beside the sweep.
* **The default command-response shape** (``docs/guide/systems/command_response.md``): a command with
  a ``tx_id``; per output, a ``Resp`` then ``C``; a ``Status`` per command on its own stream; an error
  is fatal (the receiver stops taking input).
* **Fed at a memory's rate** (``plans/systolic_engine_fed.md``), three options that leave the engine as
  it was when unused: words of 256 and 512 bits (the ``A`` loader then lands a transposed block a word a
  cycle, :meth:`_EnginePart.a_load_cycles`); ``GRAM``, ``Aᴴ·A`` with its one operand read once and
  forwarded to both loaders (``A`` and ``B`` in one format); and ``Kmax`` up to 256, a long inner
  dimension in one panel.
* **The array as RTL** (``Pmax`` 1, every engine without a partial-sum store; ``plans/systolic_core_v2.md``):
  the processing elements are hand-written Verilog beside the HLS (``waveflow/build/rtl/systolic_array.v``,
  :class:`SystolicArray`) -- no stall, clear or mux reaches the whole array, so the timing does not grow
  with ``R × C`` -- fed by :class:`EngineFeed` and collected by :class:`EngineCollectAcc`; its protocol in
  :mod:`waveflow.linalg.array_protocol`.  ``Pmax`` > 1 keeps the array in HLS (:class:`EngineCore`), with
  its partial-sum store.

On ``s_in``, a command is an :class:`EngineCmd` burst, then its operands, one burst each, in the order
the core takes them: with ``keep_a``, ``A`` then the ``nb`` matrices ``B``; for ``GRAM``, per output and
per panel the one ``A``; otherwise per output and per panel, ``A`` then ``B``.  ``A`` is ``m × kp``
(``kp × m`` for ``MUL_AH`` and ``GRAM``) and ``B`` is ``kp × n``, row-major, as memory elements
(``waveflow.linalg.lanes.to_words``).

The array is **continuous**: its state persists across panels, outputs and commands, so each tile
starts the step after the one before it ends and drains while the next runs; ``C`` leaves the core
in that drain order, and :class:`EngineCollect` places it in a block for the store.

Tasks: :class:`EngineRx`, :class:`EngineLoadA`, :class:`EngineLoadB`, :class:`EngineCore`,
:class:`EngineCollect`, :class:`EngineStore`; the composite :class:`SystolicEngine`.  The bit-exact model is
:func:`waveflow.linalg.matmul.matmul` on the whole ``K``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import DataList
from waveflow.hw.hw_freerun import FreeRunMod
from waveflow.hw.hw_module import HwModule, HwParam
from waveflow.hw.interface import (
    FramedStreamIFMaster,
    FramedStreamIFSlave,
    SobIFMaster,
    SobIFSlave,
    StreamIF,
    StreamIFMaster,
    StreamIFSlave,
    StreamOfBlocksIF,
)
from waveflow.hw.mem_stream import KernelTask
from waveflow.hw.timed_phase import TimedPhase
from waveflow.linalg import matmul as mm
from waveflow.linalg.build import LinalgParts
from waveflow.linalg.formats import (
    DEFAULT_LANE_BITS,
    check_signed,
    mem_format,
    systolic_gram_traits,
    systolic_io_traits,
    systolic_traits,
)
from waveflow.linalg.lanes import (
    DEFAULT_WORD_BITS,
    block_type,
    elems_per_word,
    from_words,
    nwords,
    pack_groups,
    to_words,
    unpack_groups,
)
from waveflow.linalg.matmul import MatmulOp, is_adjoint, stored_shape
from waveflow.linalg.message import U8, U16, Status
from waveflow.simulation.simobj import ProcessGen
from waveflow.utils.fixputils import Format

#: The task bodies, in ``waveflow/build/``.
ENGINE_HEADERS = ("systolic_engine_rx_task.h", "systolic_engine_load_task.h",
                  "systolic_engine_core_task.h", "systolic_engine_store_task.h")
#: The helper headers they include.
ENGINE_HELPERS = ("complex_utils.hpp", "wf_cint.h", "wf_apint.h")
#: Where the core's calibrated phases are filed (a ModuleStore, by identity).
CALIB_DIR = __import__("pathlib").Path(__file__).resolve().parent / "calib"
#: Width of the internal job and reply streams (each message is two words).
CTRL_BITS = 64
#: The core's options (:func:`with_core_options`), none by default.  An engine of ``Pmax`` 1 has the RTL
#: array (:class:`SystolicArray`), one of ``Pmax`` > 1 the HLS core (:class:`EngineCore`).
#:
#: * ``"hls_array"``: ``Pmax`` 1 only.  The RTL array replaced by its C++ model as HLS tasks
#:   (:class:`EngineArrayHls`, :class:`EngineMergeHls`; ``systolic_engine_array_task``) -- bit for bit and
#:   at the same protocol: what C simulation runs in the RTL's place (``examples/systolic/engine_csim.py``).
#:   It synthesizes too (+0.105 ns at 16 x 16 against the RTL's +0.364, ``plans/systolic_core_v2.md``).
#:
#: (The scaling options of ``plans/aoa_devices_rtl.md`` -- ``no_store``, ``systolic_drain``, ``free_run``
#: -- and the row-task probe ``hls_rows`` are retired: the RTL array replaced them.)
CORE_OPTIONS = {"hls_array": 16}
#: The register slice on the HLS top's ``feed`` port, joined to the RTL array (``Pmax`` 1): ``None``, Vitis's
#: default two-way slice (``plans/systolic_core_v2.md``, Phase 2a's fixes; Vitis HLS / Vivado 2025.1, 4 ns).
#: Measured at 8 x 8: two-way +0.145 ns (Default), its state register driving the edge word's 400 data
#: enables; none (``"off"``) +0.066 ns, each command 2 cycles faster, but the B bank's BRAM read then reaches
#: the array's input register through 10 levels with nothing registering it on the HLS side.  Forward-only is
#: not on offer: Vitis 2025.1 deprecates it and builds the two-way slice (HLS 207-5563).
FEED_REGISTER_MODE: str | None = None


# --- the messages ----------------------------------------------------------------------------------


class EngineCmd(DataList):
    """A command on ``s_in``: one ``MatMult`` job."""

    include_filename: ClassVar[str | None] = "wf_engine_cmd.h"
    elements: ClassVar[dict] = {
        "tx_id": {"schema": U16, "description": "the job's id, echoed in every Resp and the Status"},
        "op": {"schema": U8, "description": "a MatmulOp: MUL, MUL_AH or GRAM"},
        "keep_a": {"schema": U8, "description": "1: one A for all nb outputs (npanels must be 1)"},
        "m": {"schema": U16, "description": "rows of C"},
        "kp": {"schema": U16, "description": "the inner dimension of one panel"},
        "n": {"schema": U16, "description": "columns of C"},
        "npanels": {"schema": U16, "description": "panels accumulated into each C (K = npanels·kp)"},
        "nb": {"schema": U16, "description": "outputs C (each its own B, or its own A and B)"},
    }


class EngineJob(DataList):
    """The job as the loaders and the core take it (the command less its ``tx_id``)."""

    include_filename: ClassVar[str | None] = "wf_engine_job.h"
    elements: ClassVar[dict] = {
        "op": {"schema": U8, "description": "a MatmulOp"},
        "keep_a": {"schema": U8, "description": "one A for the job"},
        "m": {"schema": U16, "description": "rows of C"},
        "kp": {"schema": U16, "description": "the inner dimension of a panel"},
        "n": {"schema": U16, "description": "columns of C"},
        "npanels": {"schema": U16, "description": "panels per output"},
        "nb": {"schema": U16, "description": "outputs"},
    }


class EngineReply(DataList):
    """What the store answers a command with: its outputs, or its error."""

    include_filename: ClassVar[str | None] = "wf_engine_reply.h"
    elements: ClassVar[dict] = {
        "tx_id": {"schema": U16, "description": "the command's"},
        "status": {"schema": U8, "description": "a Status"},
        "m": {"schema": U16, "description": "rows of C"},
        "n": {"schema": U16, "description": "columns of C"},
        "nb": {"schema": U16, "description": "outputs to write (0 if refused)"},
    }


class EngineResp(DataList):
    """Heads each output ``C`` on ``s_out``."""

    include_filename: ClassVar[str | None] = "wf_engine_resp.h"
    elements: ClassVar[dict] = {
        "tx_id": {"schema": U16, "description": "the command's"},
        "index": {"schema": U16, "description": "which of its nb outputs, from 0"},
        "m": {"schema": U16, "description": "rows of the C that follows"},
        "n": {"schema": U16, "description": "columns of the C that follows"},
    }


class EngineStatus(DataList):
    """One per command on ``m_status``, after its outputs."""

    include_filename: ClassVar[str | None] = "wf_engine_status.h"
    elements: ClassVar[dict] = {
        "tx_id": {"schema": U16, "description": "the command it reports on"},
        "status": {"schema": U8, "description": "OK, or BAD_OP / BAD_DIMS (fatal)"},
    }


SCHEMAS = (EngineCmd, EngineJob, EngineReply, EngineResp, EngineStatus)


def command(tx_id: int, op: int, m: int, kp: int, n: int, *, npanels: int = 1, nb: int = 1,
            keep_a: bool = False) -> EngineCmd:
    c = EngineCmd()
    c.tx_id, c.op, c.keep_a, c.m, c.kp, c.n = int(tx_id), int(op), int(bool(keep_a)), m, kp, n
    c.npanels, c.nb = int(npanels), int(nb)
    return c


def command_status(c, *, Mmax: int, Kmax: int, Nmax: int, Pmax: int, R: int, C: int,
                   same_ab: bool = False) -> Status:
    """Whether an engine with these maxima can run command *c* (``systolic_engine_rx_task.h``).
    ``GRAM`` needs ``A`` and ``B`` in one format (*same_ab*: the one operand is read as both), ``n = m``
    and no ``keep_a``."""
    if int(c.op) not in (MatmulOp.MUL, MatmulOp.MUL_AH, MatmulOp.GRAM):
        return Status.BAD_OP
    if int(c.op) == MatmulOp.GRAM:
        if not same_ab:
            return Status.BAD_OP
        if int(c.n) != int(c.m) or int(c.keep_a):
            return Status.BAD_DIMS
    m, kp, n, p, nb = int(c.m), int(c.kp), int(c.n), int(c.npanels), int(c.nb)
    if not (1 <= m <= Mmax and 1 <= kp <= Kmax and 1 <= n <= Nmax and 1 <= p <= Pmax and nb >= 1):
        return Status.BAD_DIMS
    if m % R or n % C or (int(c.keep_a) and p != 1):
        return Status.BAD_DIMS
    return Status.OK


def operand_order(c) -> list[tuple[str, int, int]]:
    """The operand bursts a command's payload carries, in order: ``(name, output, panel)``."""
    nb, p = int(c.nb), int(c.npanels)
    if int(c.op) == MatmulOp.GRAM:                 # the one operand, read as A and as B
        return [("A", ob, pp) for ob in range(nb) for pp in range(p)]
    if int(c.keep_a):
        return [("A", 0, 0)] + [("B", ob, 0) for ob in range(nb)]
    return [x for ob in range(nb) for pp in range(p) for x in (("A", ob, pp), ("B", ob, pp))]


def period(kp: int, *, L: int, R: int, C: int, rtl: bool = False) -> int:
    """The array's tile period: at least ``kp`` steps, the ``R·C/L`` output groups, and ``L``; with
    the RTL array (``rtl``, ``Pmax`` 1) also more than ``C - L`` (a row's last group of a tile and its
    first of the next must not load its drain register at once: ``R < L`` only, as ``R = L`` gives
    ``R·C/L = C``)."""
    return max(int(kp), R * C // L, L, (C - L + 1) if rtl else 0)


def rtl_widths(a: Format, b: Format, Kmax: int, *, R: int, C: int, L: int) -> dict:
    """The RTL array's parameters (``systolic_array.v``'s): ``AW`` (``a_t``), ``BW`` (``ba_t``,
    ``conj(B)``), ``ACCW`` (``acc_t``, ``Kmax`` products); ``EW`` the edge word and ``OW`` the group
    word, each to a whole byte (``wf_engine::edge_word`` / ``group_word``); ``NT`` the credits
    (:func:`~waveflow.linalg.array_protocol.credits`)."""
    from waveflow.utils import complexutils as cx

    ba = cx.conj_format(b)
    aw, bw, accw = int(a.W), int(ba.W), int(mm.acc_format(a, ba, int(Kmax)).W)
    from waveflow.linalg.array_protocol import credits

    return {"AW": aw, "BW": bw, "ACCW": accw,
            "EW": 8 * ((2 * aw * R + 2 * bw * C + 2 + 7) // 8),
            "OW": 8 * ((2 * accw * L + 7) // 8), "NT": credits(R, C, L)}


def panel_gap(m: int, kp: int, n: int, *, L: int, R: int, C: int) -> int:
    """Steps a panel that is not an output's last runs past its tiles, so the next panel reads no
    partial sum the drain has not yet stored (``systolic_engine_core_task.h``): none for one tile,
    which keeps accumulating."""
    T = (m // R) * (n // C)
    return 0 if T == 1 else max(0, L + 9 - (T - 1) * period(kp, L=L, R=R, C=C))


def drain_order(m: int, n: int, *, L: int, R: int, C: int) -> list[tuple[int, int]]:
    """``(row, first column)`` of each ``L``-wide group of an ``m × n`` ``C``, in the order the core
    drains them: row tiles, column tiles, then the diagonals ``n = i + cg·L`` of an ``R × C`` tile."""
    G = R * C // L
    return [(rt * R + dn % R, ct * C + (dn // R) * L)
            for rt in range(m // R) for ct in range(n // C) for dn in range(G)]


def _drain_index(m: int, n: int, *, L: int, R: int, C: int) -> tuple[np.ndarray, np.ndarray]:
    """:func:`drain_order` as fancy indices: ``(rows, cols)``, each ``(groups, L)``, so ``C[rows,
    cols]`` is ``C``'s lane groups in drain order."""
    order = np.asarray(drain_order(m, n, L=L, R=R, C=C), np.int64)
    return order[:, :1], order[:, 1:2] + np.arange(L)


_WITH_OPTIONS: dict = {}


def with_core_options(cls, *options: str):
    """A subclass of the engine class *cls* (:class:`SystolicEngine`, or a subclass of it such as one
    that sets ``c_gram``) whose core has the scaling *options* (:data:`CORE_OPTIONS`); *cls* itself when
    none.  One class per (*cls*, options), so its instances key alike: the options move the core's
    module identity -- and its calibrated phase -- and the engine's top, and nothing else's."""
    opts = tuple(sorted(set(options)))
    unknown = set(opts) - set(CORE_OPTIONS)
    if unknown:
        raise ValueError(f"unknown core options {sorted(unknown)} (known: {sorted(CORE_OPTIONS)})")
    if not opts:
        return cls
    key = (cls, opts)
    if key not in _WITH_OPTIONS:
        name = cls.__name__ + "".join(o.title().replace("_", "") for o in opts)
        _WITH_OPTIONS[key] = type(name, (cls,), {"core_options": opts, "__module__": cls.__module__,
                                                 "__qualname__": name})
    return _WITH_OPTIONS[key]


# --- the tasks -------------------------------------------------------------------------------------


@dataclass
class _EnginePart(FreeRunMod):
    """The parameters every task of the engine shares."""

    word_bits: HwParam[int] = DEFAULT_WORD_BITS
    Mmax: HwParam[int] = 8
    Kmax: HwParam[int] = 8
    Nmax: HwParam[int] = 32
    Pmax: HwParam[int] = 4
    L: HwParam[int] = 4
    R: HwParam[int] = 4
    C: HwParam[int] = 8
    form: HwParam[int] = 4
    sob_depth: HwParam[int] = 2
    lane_bits: HwParam[int] = DEFAULT_LANE_BITS
    a: Format | None = None
    b: Format | None = None
    c: Format | None = None
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: Run no process: the engine's flat pysim (``SystolicEngine(pysim="flat")``) does this task's
    #: work.  The task still exists -- its ports, its body, its place in the generated top.
    passive: bool = False
    #: The formats are build inputs that are not template parameters.
    build_fields: ClassVar[tuple[str, ...]] = ("a", "b", "c")
    #: ``GRAM``'s output format, when it is not ``c`` -- the width of ``c``, its own binary point: one
    #: engine running both the Gram matrix and a product that rounds elsewhere (the emitter search's
    #: ``Q`` and ``W``, ``examples/aoa_detect/search_unit.py``).  A class attribute, set by a subclass of
    #: the composite, which hands it to its tasks: a field would move every module identity.
    c_gram: ClassVar[Format | None] = None
    #: The core's scaling options (:data:`CORE_OPTIONS`), sorted: set by a subclass of the composite
    #: (:func:`with_core_options`), which hands them to its core -- as ``c_gram``, a field would move
    #: every module identity.
    core_options: ClassVar[tuple[str, ...]] = ()

    def run_proc(self):
        return None if self.passive else super().run_proc()

    @property
    def c_lane_bits(self) -> int:
        """``C``'s lane width in messages: ``lane_bits``, or 32 or 64 when ``c`` is wider (an engine whose
        output needs more bits than its operands, as the emitter search's 24-bit ``W`` of 16-bit
        operands).  Before this, a ``c`` wider than a lane was refused, so no engine's words move."""
        lb, w = int(self.lane_bits), int(self.c.W)
        return lb if w <= lb else (32 if w <= 32 else 64)

    def out_format(self, op: int) -> Format:
        """The format a command's outputs are rounded to: ``c_gram`` for ``GRAM`` when set, else ``c``."""
        return self.c_gram if (self.c_gram is not None and int(op) == MatmulOp.GRAM) else self.c

    def __post_init__(self) -> None:
        super().__post_init__()
        if None in (self.a, self.b, self.c):
            raise ValueError(f"{self.name}: the engine needs the formats a, b and c")
        check_signed(self.name, self.a, self.b, self.c)
        M, N, L, R, C = int(self.Mmax), int(self.Nmax), int(self.L), int(self.R), int(self.C)
        if L < 1 or L & (L - 1):
            raise ValueError(f"the lane count L = {L} is not a power of two")
        if C % L or N % C or M % R:
            raise ValueError(f"need L | C, C | Nmax and R | Mmax (L={L}, C={C}, R={R})")
        if R > L:
            raise ValueError(f"the drain schedule needs R <= L (R={R}, L={L})")
        self.lw = elems_per_word(int(self.lane_bits), int(self.word_bits))
        if C % self.lw:
            raise ValueError(f"B's banks need the word's {self.lw} values to divide C = {C}")
        for fmt in (self.a, self.b):
            mem_format(fmt, int(self.lane_bits))
        mem_format(self.c, self.c_lane_bits)
        elems_per_word(self.c_lane_bits, int(self.word_bits))
        if self.c_gram is not None:
            check_signed(self.name, self.c_gram)
            if int(self.c_gram.W) != int(self.c.W):
                raise ValueError(f"{self.name}: c_gram must be as wide as c ({self.c_gram.W} != {self.c.W})")
        unknown = set(self.core_options) - set(CORE_OPTIONS)
        if unknown:
            raise ValueError(f"{self.name}: unknown core options {sorted(unknown)} (known: {sorted(CORE_OPTIONS)})")
        if "hls_array" in self.core_options and int(self.Pmax) != 1:
            raise ValueError(f"{self.name}: hls_array models the RTL array, which is Pmax 1 (Pmax = {self.Pmax})")
        if int(self.Pmax) == 1 and int(self.form) != 4:
            raise ValueError(f"{self.name}: at Pmax 1 the array is the RTL one, form 4 (form = {self.form}); "
                             f"form 3 is the HLS core's (Pmax > 1)")
        # the accumulator covers a whole K: Kmax products per panel, Pmax panels
        # at Pmax 1 the array is RTL (or its C++ model): its words' lanes go through generated array utils
        self.core_traits = systolic_traits(
            self.a, self.b, self.c, int(self.Kmax) * int(self.Pmax),
            rtl_array=(int(self.R), int(self.C), int(self.L)) if int(self.Pmax) == 1 else None)
        self.io_traits = systolic_io_traits(self.a, self.b, self.c, int(self.lane_bits),
                                            self.c_lane_bits)

    @property
    def gram_traits(self):
        """``cg_t``'s traits (``GRAM``'s output register) when ``c_gram`` is set."""
        return None if self.c_gram is None else systolic_gram_traits(self.c_gram)

    @property
    def array_kind(self) -> str:
        """Which array this engine has: ``"rtl"`` (``Pmax`` 1, :class:`SystolicArray`), ``"hls"`` (``Pmax`` 1
        with ``hls_array``: the RTL's C++ model as HLS tasks) or ``"core"`` (``Pmax`` > 1, the HLS core)."""
        if int(self.Pmax) != 1:
            return "core"
        return "hls" if "hls_array" in self.core_options else "rtl"

    @property
    def array_shape(self):
        """The RTL array's :class:`~waveflow.linalg.array_protocol.ArrayShape` (``Pmax`` 1)."""
        from waveflow.linalg.array_protocol import ArrayShape

        w = rtl_widths(self.a, self.b, int(self.Kmax) * int(self.Pmax), R=int(self.R), C=int(self.C),
                       L=int(self.L))
        return ArrayShape(int(self.R), int(self.C), int(self.L), w["AW"], w["BW"], w["ACCW"])

    def _ep(self, cls, name: str, bits: int, tlast: bool):
        ep = cls(name=f"{self.name}_{name}", sim=self.sim, bitwidth=int(bits), has_tlast=tlast)
        self.add_endpoint(ep)
        return ep

    def _block(self, cls, name: str, fmt: Format, n_elems: int, L: int):
        ep = cls(name=f"{self.name}_{name}", sim=self.sim,
                 element_type=block_type(fmt.W, -(-int(n_elems) // L), L))
        self.add_endpoint(ep)
        return ep

    def status(self, c) -> Status:
        return command_status(c, Mmax=int(self.Mmax), Kmax=int(self.Kmax), Nmax=int(self.Nmax),
                              Pmax=int(self.Pmax), R=int(self.R), C=int(self.C),
                              same_ab=self.a == self.b)

    def a_load_cycles(self, op: int, m: int, kp: int) -> int:
        """The A loader's cycles for one block (``systolic_engine_load_a_task``): a word a cycle when it
        transposes (``MUL_AH``, ``GRAM``) a stored row of whole words at a wide word (256 bits or more:
        the word's values land in distinct rows of ``X``, a bank each); otherwise a value a cycle."""
        if int(self.word_bits) >= 256 and is_adjoint(op) and int(m) % int(self.lw) == 0:
            return int(m) * int(kp) // int(self.lw)
        return int(m) * int(kp)

    def _words(self, n_elems: int) -> int:
        return nwords(int(n_elems), int(self.lane_bits), int(self.word_bits))

    def _targs(self, *extra) -> tuple:
        return (int(self.word_bits), int(self.Mmax), int(self.Kmax), int(self.Nmax), int(self.Pmax),
                int(self.L), int(self.R), int(self.C), *extra)

    def linalg_parts(self) -> LinalgParts:
        traits = (self.core_traits, self.io_traits) + (() if self.gram_traits is None
                                                        else (self.gram_traits,))
        return LinalgParts(traits, (*ENGINE_HELPERS, *ENGINE_HEADERS), SCHEMAS)

    def _job_words(self, job: EngineJob) -> np.ndarray:
        return np.asarray(job.serialize(word_bw=CTRL_BITS), np.uint64)

    @property
    def group_bits(self) -> int:
        """A lane group of ``C``: ``L`` complex values of the register format."""
        return 2 * int(self.c.W) * int(self.L)


@dataclass
class EngineRx(_EnginePart):
    """Validates each command, routes the job, and forwards the operand bursts -- ``A`` to one
    loader, ``B`` to the other.  A refused command is answered and is fatal: the receiver stops."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_rx"

    def __post_init__(self) -> None:
        super().__post_init__()
        w = int(self.word_bits)
        self.s_in = self._ep(FramedStreamIFSlave, "s_in", w, True)
        self.a_job = self._ep(StreamIFMaster, "a_job", CTRL_BITS, False)
        self.b_job = self._ep(StreamIFMaster, "b_job", CTRL_BITS, False)
        self.core_job = self._ep(StreamIFMaster, "core_job", CTRL_BITS, False)
        self.reply = self._ep(StreamIFMaster, "reply", CTRL_BITS, False)
        self.pay_a = self._ep(StreamIFMaster, "pay_a", w, True)
        self.pay_b = self._ep(StreamIFMaster, "pay_b", w, True)
        self.halted = False

    def resource_structure(self):
        from waveflow.linalg.cost import engine_rx_structure

        return engine_rx_structure(self)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_rx_task", cls, platform)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_rx_task", ENGINE_HEADERS[0],
                          ("s_in", "a_job", "b_job", "core_job", "reply", "pay_a", "pay_b"),
                          framed=("s_in",), template_args=self._targs(self.io_traits.id))

    def run_iter(self) -> ProcessGen[None]:
        if self.halted:                       # fatal: never take input again (a reset clears it)
            yield self.env.event()
        c = yield from self.s_in.get_schema(EngineCmd)
        st = self.status(c)
        r = EngineReply()
        r.tx_id, r.status, r.m, r.n = int(c.tx_id), int(st), int(c.m), int(c.n)
        r.nb = int(c.nb) if st == Status.OK else 0
        if st != Status.OK:
            yield from self.reply.write(self._job_words(r))
            self.halted = True
            return
        job = EngineJob()
        for f in ("op", "keep_a", "m", "kp", "n", "npanels", "nb"):
            setattr(job, f, int(getattr(c, f)))
        words = self._job_words(job)
        for ep in (self.a_job, self.b_job, self.core_job):
            yield from ep.write(words)
        yield from self.reply.write(self._job_words(r))
        # Forwarded a word a cycle, as the RTL's loop does: each burst goes out one cycle behind its
        # first word in, not after its last (store-and-forward would cost every burst twice).
        period = self.clk.period
        gram = int(c.op) == MatmulOp.GRAM
        for name, _ob, _p in operand_order(c):
            burst = np.asarray((yield from self.s_in.get()))
            t0 = self.env.now - (len(burst) - 1) * period
            if gram:                              # the one operand to both loaders, a word a cycle
                yield from self.pay_a.write_pipelined(burst, t0 + period)
                yield from self.pay_b.write_pipelined(burst, t0 + period)
            else:
                yield from (self.pay_a if name == "A" else self.pay_b).write_pipelined(burst, t0 + period)


@dataclass
class _EngineLoad(_EnginePart):
    """A loader: one operand, straight into its banked block."""

    operand: ClassVar[str] = ""

    def __post_init__(self) -> None:
        super().__post_init__()
        M, K, N = int(self.Mmax), int(self.Kmax), int(self.Nmax)
        self.job_in = self._ep(StreamIFSlave, "job_in", CTRL_BITS, False)
        self.s_in = self._ep(StreamIFSlave, "s_in", int(self.word_bits), True)
        if self.operand == "A":
            self.blk = self._block(SobIFMaster, "blk", self.a, M * K, 1)
        else:
            self.blk = self._block(SobIFMaster, "blk", self.b, K * N, 1)

    def resource_structure(self):
        from waveflow.linalg.cost import engine_load_structure

        return engine_load_structure(self)

    def kernel_task(self) -> KernelTask:
        return KernelTask(f"systolic_engine_load_{self.operand.lower()}_task", ENGINE_HEADERS[1],
                          ("job_in", "s_in", "blk"),
                          template_args=self._targs(int(self.sob_depth), int(self.lw),
                                                    self.core_traits.id, self.io_traits.id))

    def run_iter(self) -> ProcessGen[None]:
        job = yield from self.job_in.get_schema(EngineJob)
        op, m, kp, n = int(job.op), int(job.m), int(job.kp), int(job.n)
        count = int(job.nb) * int(job.npanels)       # a block per output and panel
        fmt, shape = (self.a, stored_shape(op, m, kp)) if self.operand == "A" else (self.b, (kp, n))
        keep = self.operand == "A" and bool(int(job.keep_a))
        held = None
        period = self.clk.period
        for q in range(count):
            # As the HLS body: the block first (hls::write_lock), then its words.  The A loader writes
            # it an element a cycle (the ELEMS loop, II 1 an element; keep_a's repeat copied as
            # fast), from the later of the block and its first word; the B loader a word a cycle, no
            # slower than its words come.
            blk = yield from self.blk.acquire_write()
            t_from = self.env.now
            if keep and q > 0:                           # keep_a: the one A, repeated
                re, im = held
            else:
                words = yield from self.s_in.get()
                t_from = max(t_from, self.env.now - (len(words) - 1) * period)
                re, im = from_words(words, shape[0] * shape[1], fmt, int(self.lane_bits),
                                    int(self.word_bits))
                re, im = re.reshape(shape), im.reshape(shape)
                if self.operand == "A" and is_adjoint(op):
                    re, im = re.T.copy(), im.T.copy()       # the block holds X = Aᵀ
                held = (re, im)
            if self.operand == "A":
                t_done = t_from + self.a_load_cycles(op, m, kp) * period
                if t_done > self.env.now:
                    yield self.timeout(t_done - self.env.now)
            blk.payload = (re, im)
            yield from self.blk.commit_write(blk)


@dataclass
class EngineLoadA(_EngineLoad):
    """Loads ``A`` (or ``Aᵀ`` for ``MUL_AH``) into the ``X`` block, a bank per row and word lane."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_load_a"
    operand: ClassVar[str] = "A"

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_load_a_task", cls, platform)


@dataclass
class EngineLoadB(_EngineLoad):
    """Loads ``B`` into its block, a bank per array column."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_load_b"
    operand: ClassVar[str] = "B"

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_load_b_task", cls, platform)


@dataclass
class EngineCore(_EnginePart):
    """The streaming systolic array (``systolic_engine_core_task.h``): per output, per panel, it
    sweeps the ``X`` and ``B`` blocks in place, accumulating exactly; the last panel rounds once, and
    ``C`` leaves on ``c_out`` in drain order (:func:`drain_order`), a lane group a word.  At RTL the
    array runs continuously across a command's panels and outputs, and runs its last tile out at the
    command's end; pysim times each panel."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_core"

    def __post_init__(self) -> None:
        super().__post_init__()
        M, K, N, L = int(self.Mmax), int(self.Kmax), int(self.Nmax), int(self.L)
        self.job_in = self._ep(StreamIFSlave, "job_in", CTRL_BITS, False)
        self.a_blk = self._block(SobIFSlave, "a_blk", self.a, M * K, 1)
        self.b_blk = self._block(SobIFSlave, "b_blk", self.b, K * N, 1)
        self.col_job = self._ep(StreamIFMaster, "col_job", CTRL_BITS, False)
        self._out_port()
        # pysim's time: a panel from its B's acquire to its release (the core holds X and B for its
        # tiles and frees both at their end) -- the tiles at the period; continuous at RTL, so no fill
        # or drain per panel.  Seeded, not measured: calibrated once, at the end.
        self.panel = TimedPhase(
            "panel", spans={"panel": (self.b_blk.first, self.b_blk.last)}, features=("steps",),
            seed={"panel": {"intercept": 2.0, "steps": 1.0}}, calib_dir=CALIB_DIR)
        self.add_timing_phase(self.panel)

    def _out_port(self) -> None:
        self.c_out = self._ep(StreamIFMaster, "c_out", self.group_bits, False)

    def resource_structure(self):
        from waveflow.linalg.cost import engine_core_structure

        return engine_core_structure(self)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_core_task", cls, platform)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_core_task", ENGINE_HEADERS[2],
                          ("job_in", "a_blk", "b_blk", "col_job", "c_out"),
                          template_args=(int(self.Mmax), int(self.Kmax), int(self.Nmax),
                                         int(self.Pmax), int(self.L), int(self.R), int(self.C),
                                         int(self.form), int(self.sob_depth), int(self.lw),
                                         self.core_traits.id, *self._gid_opt()))

    def _gid_opt(self) -> tuple:
        """``GID`` when ``c_gram`` is set, else nothing (as before the options)."""
        return () if self.gram_traits is None else (self.gram_traits.id,)

    def steps(self, m: int, kp: int, n: int, last: bool = True, run_out: bool = False) -> int:
        """A panel's steps: ``tiles · P``; the gap a panel that is not an output's last may need; and
        on a command's last panel the empty tile that runs its last tile out (``L + R·C/L``)."""
        L, R, C = int(self.L), int(self.R), int(self.C)
        gap = 0 if last else panel_gap(m, kp, n, L=L, R=R, C=C)
        tail = L + R * C // L if run_out else 0
        return (m // R) * (n // C) * period(kp, L=L, R=R, C=C) + gap + tail

    def run_iter(self) -> ProcessGen[None]:
        from waveflow.utils import fixputils as fx

        job = yield from self.job_in.get_schema(EngineJob)
        yield from self.col_job.write(self._job_words(job))
        op = int(job.op)
        m, kp, n, npan, nb = int(job.m), int(job.kp), int(job.n), int(job.npanels), int(job.nb)
        adj = is_adjoint(op)
        # every panel takes an X block (with keep_a the A loader repeats its one A) and a B block
        for _ob in range(nb):
            accr = acci = None
            for _p in range(npan):
                ablk = yield from self.a_blk.acquire_read()
                bblk = yield from self.b_blk.acquire_read()
                (xr, xi), (br, bi) = ablk.payload, bblk.payload
                ar, ai = (xr.T, xi.T) if adj else (xr, xi)   # the model takes A as stated
                pr, pi, fmt = mm.matmul_exact(ar, ai, self.a, br, bi, self.b, adjoint=adj,
                                              form=int(self.form))
                accr, acci = (pr, pi) if accr is None else (accr + pr, acci + pi)
                yield self.panel.timeout(steps=self.steps(m, kp, n, _p == npan - 1,
                                                          _p == npan - 1 and _ob == nb - 1))
                yield from self.b_blk.release_read()
                yield from self.a_blk.release_read()
            out = self.out_format(op)
            cr, ci = fx.quantize(accr, fmt, out), fx.quantize(acci, fmt, out)
            # The groups drain while the tiles run (each tile while the next computes; the last in
            # the run-out), so they are out when the panel ends -- not one burst after it.
            groups = self.groups_of(cr, ci)
            yield from self.c_out.write_pipelined(
                groups, self.env.now - len(groups) * self.clk.period)

    def groups_of(self, cr, ci) -> np.ndarray:
        """``C``'s stored integers as ``c_out`` words: its lane groups in drain order."""
        L, W = int(self.L), int(self.c.W)
        m, n = cr.shape
        rows, cols = _drain_index(m, n, L=L, R=int(self.R), C=int(self.C))
        return pack_groups(np.asarray(cr)[rows, cols], np.asarray(ci)[rows, cols], W)


@dataclass
class EngineCollect(_EnginePart):
    """Per output, ``C``'s lane groups off ``c_in`` in the core's drain order, each into its place in
    a ``C`` block for the store."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_collect"

    def __post_init__(self) -> None:
        super().__post_init__()
        self.job_in = self._ep(StreamIFSlave, "job_in", CTRL_BITS, False)
        self.c_in = self._ep(StreamIFSlave, "c_in", self.group_bits, False)
        self.c_blk = self._block(SobIFMaster, "c_blk", self.c, int(self.Mmax) * int(self.Nmax),
                                 int(self.L))

    def resource_structure(self):
        from waveflow.linalg.cost import engine_collect_structure

        return engine_collect_structure(self)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_collect_task", cls, platform)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_collect_task", ENGINE_HEADERS[2],
                          ("job_in", "c_in", "c_blk"),
                          template_args=self._targs(int(self.sob_depth), self.core_traits.id))

    def run_iter(self) -> ProcessGen[None]:
        job = yield from self.job_in.get_schema(EngineJob)
        m, n, L, W = int(job.m), int(job.n), int(self.L), int(self.c.W)
        order = drain_order(m, n, L=L, R=int(self.R), C=int(self.C))
        for _ob in range(int(job.nb)):
            words = yield from self.c_in.get(nwords_max=len(order))
            cr, ci = np.zeros((m, n), np.int64), np.zeros((m, n), np.int64)
            rows, cols = _drain_index(m, n, L=L, R=int(self.R), C=int(self.C))
            cr[rows, cols], ci[rows, cols] = unpack_groups(words, W, L)
            out = yield from self.c_blk.acquire_write()
            out.payload = (cr, ci)
            yield from self.c_blk.commit_write(out)


@dataclass
class EngineFeed(EngineCore):
    """The core at ``Pmax`` 1: the RTL array's feeder (``systolic_engine_array_feed_task``).  Per job, per output,
    it holds the ``X`` and ``B`` blocks and sends the array one edge word a step
    (:func:`~waveflow.linalg.array_protocol.feed_steps`): every tile's values, a flag on each tile's first
    step, then on the job's last output the run-out.  pysim: the output handed to the array whole
    (:class:`~waveflow.linalg.array_protocol.FeedOutput`, no edge word built) in two bursts as long as the
    words they stand for -- the first step at once, the rest over the output's steps, the blocks held for
    them (the ``panel`` phase, as the HLS core's)."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_array_feed"

    def _out_port(self) -> None:
        self.e_out = self._ep(StreamIFMaster, "e_out", self.array_shape.EW, False)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_array_feed_task", ENGINE_HEADERS[2],
                          ("job_in", "a_blk", "b_blk", "col_job", "e_out"),
                          template_args=(int(self.Mmax), int(self.Kmax), int(self.Nmax),
                                         int(self.Pmax), int(self.L), int(self.R), int(self.C),
                                         int(self.form), int(self.sob_depth), int(self.lw),
                                         self.core_traits.id))

    def steps(self, m: int, kp: int, n: int, last: bool = True, run_out: bool = False) -> int:
        """An output's steps: ``tiles · P`` (the RTL array's period), and on a job's last output the
        ``L``-step run-out (a draining flag and ``L - 1`` empty steps: the array drains on its own)."""
        L, R, C = int(self.L), int(self.R), int(self.C)
        return (m // R) * (n // C) * period(kp, L=L, R=R, C=C, rtl=True) + (L if run_out else 0)

    def run_iter(self) -> ProcessGen[None]:
        from waveflow.linalg.array_protocol import FeedOutput, feed_burst

        job = yield from self.job_in.get_schema(EngineJob)
        yield from self.col_job.write(self._job_words(job))
        op, kp, nb = int(job.op), int(job.kp), int(job.nb)
        m, n = int(job.m), int(job.n)
        adj = op == MatmulOp.MUL_AH or (self.a == self.b and op == MatmulOp.GRAM)
        shape = self.array_shape
        for ob in range(nb):
            ablk = yield from self.a_blk.acquire_read()
            bblk = yield from self.b_blk.acquire_read()
            (xr, xi), (br, bi) = ablk.payload, bblk.payload       # X as the array reads it (m x kp)
            run_out = ob == nb - 1
            out = FeedOutput(xr, xi, br, -np.asarray(bi) if adj else bi, kp, ob == 0, run_out)
            nsteps = out.steps(shape)
            # The first step at once: its flag drains the last output's last tile, at the RTL's first
            # step -- the array's model would otherwise see it only with the rest, a panel late.
            yield from self.e_out.write_pipelined(feed_burst(out, 0, 1), self.env.now)
            yield self.panel.timeout(steps=self.steps(m, kp, n, True, run_out))
            yield from self.b_blk.release_read()
            yield from self.a_blk.release_read()
            # the rest a step a cycle, while the blocks were held
            yield from self.e_out.write_pipelined(feed_burst(out, 1, nsteps - 1),
                                                  self.env.now - (nsteps - 1) * self.clk.period)

    def resource_structure(self):
        from waveflow.linalg.cost import engine_array_feed_structure

        return engine_array_feed_structure(self)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_array_feed_task", cls, platform)


@dataclass
class EngineCollectAcc(EngineCollect):
    """The collector at ``Pmax`` 1: the array's exact sums, a group a word in the drain order
    (``wf_engine::group_word``), each rounded once and placed in a ``C`` block
    (``systolic_engine_collect_acc_task``)."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_collect_acc"

    def __post_init__(self) -> None:
        _EnginePart.__post_init__(self)
        self.job_in = self._ep(StreamIFSlave, "job_in", CTRL_BITS, False)
        self.a_in = self._ep(StreamIFSlave, "a_in", self.array_shape.OW, False)
        self.c_blk = self._block(SobIFMaster, "c_blk", self.c, int(self.Mmax) * int(self.Nmax),
                                 int(self.L))

    def kernel_task(self) -> KernelTask:
        gid = self.gram_traits.id if self.gram_traits is not None else 0
        return KernelTask("systolic_engine_collect_acc_task", ENGINE_HEADERS[2],
                          ("job_in", "a_in", "c_blk"),
                          template_args=self._targs(int(self.sob_depth), self.core_traits.id, gid))

    def run_iter(self) -> ProcessGen[None]:
        from waveflow.utils import complexutils as cx
        from waveflow.utils import fixputils as fx

        job = yield from self.job_in.get_schema(EngineJob)
        op, m, n, L = int(job.op), int(job.m), int(job.n), int(self.L)
        adj = op == MatmulOp.MUL_AH or (self.a == self.b and op == MatmulOp.GRAM)
        acc = mm.acc_format(self.a, cx.conj_format(self.b), int(self.Kmax) * int(self.Pmax))
        out = self.out_format(op)
        rows, cols = _drain_index(m, n, L=L, R=int(self.R), C=int(self.C))
        total = len(rows)
        for _ob in range(int(job.nb)):
            got: list = []
            n_got = 0
            while n_got < total:     # the array writes a tile's groups at a time
                got.append((yield from self.a_in.get(nwords_max=total)))
                n_got += len(got[-1])
            # pysim's groups are the lane sums, (G, 2, L) a tile (array_protocol.TileModel): the
            # RTL's group words unpacked (wf_engine::group_word)
            sums = np.concatenate(got)[:total]
            sr, si = sums[:, 0, :], sums[:, 1, :]
            if adj:
                si = -si                                 # conj before the rounding
            cr, ci = np.zeros((m, n), np.int64), np.zeros((m, n), np.int64)
            cr[rows, cols], ci[rows, cols] = fx.quantize(sr, acc, out), fx.quantize(si, acc, out)
            blk = yield from self.c_blk.acquire_write()
            blk.payload = (cr, ci)
            yield from self.c_blk.commit_write(blk)


    def resource_structure(self):
        from waveflow.linalg.cost import engine_collect_acc_structure

        return engine_collect_acc_structure(self)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_collect_acc_task", cls, platform)


@dataclass
class EngineArrayHls(_EnginePart):
    """The RTL array's C++ model as an HLS task (``systolic_engine_array_task``: ``systolic_array.v``'s
    design, a step a firing, static state, no blocking access), for ``hls_array``: C simulation runs it in
    the RTL's place.  The chains' ends on ``m_even`` / ``m_odd``, credits back on ``credit``.  pysim: the
    array's (:class:`SystolicArray`), here on two streams merged by :class:`EngineMergeHls`."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_array"

    @property
    def NT(self) -> int:
        """Tiles of results the chains' streams hold: the array's credits (``systolic_array.v``'s ``NT``)."""
        return self.array_shape.NT

    def __post_init__(self) -> None:
        super().__post_init__()
        shape = self.array_shape
        self.s_in = self._ep(StreamIFSlave, "s_in", shape.EW, False)
        self.m_even = self._ep(StreamIFMaster, "m_even", shape.OW, False)
        self.m_odd = self._ep(StreamIFMaster, "m_odd", shape.OW, False)
        self.credit = self._ep(StreamIFSlave, "credit", 8, False)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_array_task", ENGINE_HEADERS[2],
                          ("s_in", "m_even", "m_odd", "credit"),
                          template_args=(int(self.R), int(self.C), int(self.L), self.core_traits.id,
                                         int(self.NT)))

    def run_iter(self) -> ProcessGen[None]:
        # the even chain carries the whole drain in pysim; the odd one stays empty (the merge's model
        # reads the even one only)
        yield from _array_pysim(self, self.s_in, self.m_even)


@dataclass
class EngineMergeHls(_EnginePart):
    """``hls_array``'s merge: the two chains' groups in the drain order to the collector, a credit back
    to the array each tile (``systolic_engine_merge_task``)."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_merge"

    def __post_init__(self) -> None:
        super().__post_init__()
        shape = self.array_shape
        self.s_even = self._ep(StreamIFSlave, "s_even", shape.OW, False)
        self.s_odd = self._ep(StreamIFSlave, "s_odd", shape.OW, False)
        self.m_out = self._ep(StreamIFMaster, "m_out", shape.OW, False)
        self.credit = self._ep(StreamIFMaster, "credit", 8, False)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_merge_task", ENGINE_HEADERS[2],
                          ("s_even", "s_odd", "m_out", "credit"),
                          template_args=(int(self.R), int(self.C), int(self.L), self.core_traits.id,
                                         int(self.array_shape.NT)))

    def run_iter(self) -> ProcessGen[None]:
        groups = yield from self.s_even.get(nwords_max=1 << 30)
        yield from self.m_out.write_pipelined(groups, self.env.now)


def _array_pysim(mod, s_in, m_out) -> ProcessGen[None]:
    """The array's pysim, one burst of the feed a call (:func:`~waveflow.linalg.array_protocol.feed_burst`):
    each tile drained (at its draining flag's step), its ``G`` groups of exact sums leave at the RTL's
    schedule after that step (:func:`~waveflow.linalg.array_protocol.exit_cycles`), a tile's groups as one
    burst of lane sums (:class:`~waveflow.linalg.array_protocol.TileModel`)."""
    from waveflow.linalg.array_protocol import TileModel, exit_cycles

    if getattr(mod, "_model", None) is None:
        mod._model = TileModel(mod.array_shape)
        mod._exits = exit_cycles(mod.array_shape)
    burst = yield from s_in.get(nwords_max=1 << 30)
    period = mod.clk.period
    t_last = mod.env.now                       # the burst's last step, a step a cycle before it
    for k, groups in mod._model.take(burst):
        # each tile's groups from its own draining flag's time, which may be past: the RTL drained it
        # while the rest of the burst was still coming
        t_flag = t_last - (len(burst) - 1 - k) * period
        yield from m_out.write_pipelined(groups, t_flag + mod._exits[0] * period)


@dataclass
class SystolicArray(HwModule):
    """The processing-element array as hand-written RTL (``waveflow/build/rtl/systolic_array.v``), beside
    the engine's HLS at ``Pmax`` 1: edge words in on ``s_in`` (:class:`EngineFeed`'s), a group of exact
    sums out on ``m_out`` (to :class:`EngineCollectAcc`).  pysim: the array's model at the level of outputs
    (:class:`~waveflow.linalg.array_protocol.TileModel`, exact: the drained tiles' lane sums, not group
    words) with the RTL's schedule as its latency (:func:`~waveflow.linalg.array_protocol.exit_cycles`).
    ``plans/systolic_core_v2.md``."""

    R: HwParam[int] = 4
    C: HwParam[int] = 4
    L: HwParam[int] = 4
    AW: HwParam[int] = 12
    BW: HwParam[int] = 13
    ACCW: HwParam[int] = 34
    EW: HwParam[int] = 208
    OW: HwParam[int] = 272
    #: Tiles of results the array's output FIFOs hold: its input's credits.
    NT: HwParam[int] = 4
    clk: Clock = field(default_factory=lambda: Clock(freq=250e6))
    #: Run no process (the engine's flat pysim does the work).
    passive: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_in = StreamIFSlave(name=f"{self.name}_s_in", sim=self.sim, bitwidth=int(self.EW),
                                  has_tlast=False)
        self.m_out = StreamIFMaster(name=f"{self.name}_m_out", sim=self.sim, bitwidth=int(self.OW),
                                    has_tlast=False)
        self.add_endpoint(self.s_in)
        self.add_endpoint(self.m_out)

    @property
    def array_shape(self):
        from waveflow.linalg.array_protocol import ArrayShape

        return ArrayShape(int(self.R), int(self.C), int(self.L), int(self.AW), int(self.BW), int(self.ACCW))

    def run_proc(self):
        if self.passive:
            return None
        return self._forever()

    def _forever(self) -> ProcessGen[None]:
        while True:
            yield from _array_pysim(self, self.s_in, self.m_out)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import array_resource_model

        return array_resource_model(platform)

    def rtl_module(self):
        from waveflow.build.rtl_gen import RtlModule

        return RtlModule(
            module="systolic_array", files=("systolic_array.v",),
            ports={"s_in": {"tdata": "s_in_TDATA", "tvalid": "s_in_TVALID", "tready": "s_in_TREADY"},
                   "m_out": {"tdata": "m_out_TDATA", "tvalid": "m_out_TVALID",
                             "tready": "m_out_TREADY"}},
            params=tuple((k, int(getattr(self, k))) for k in
                         ("R", "C", "L", "AW", "BW", "ACCW", "EW", "OW", "NT")),
            clock="ap_clk", reset="ap_rst_n")


@dataclass
class EngineStore(_EnginePart):
    """Per output, its ``Resp`` and ``C``; then the command's ``Status``."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine_store"

    def __post_init__(self) -> None:
        super().__post_init__()
        self.reply = self._ep(StreamIFSlave, "reply", CTRL_BITS, False)
        self.c_blk = self._block(SobIFSlave, "c_blk", self.c, int(self.Mmax) * int(self.Nmax),
                                 int(self.L))
        self.s_out = self._ep(FramedStreamIFMaster, "s_out", int(self.word_bits), True)
        self.m_status = self._ep(FramedStreamIFMaster, "m_status", CTRL_BITS, True)

    def resource_structure(self):
        from waveflow.linalg.cost import engine_store_structure

        return engine_store_structure(self)

    @classmethod
    def get_rm(cls, platform):
        from waveflow.linalg.cost import resource_model

        return resource_model("systolic_engine_store_task", cls, platform)

    def kernel_task(self) -> KernelTask:
        return KernelTask("systolic_engine_store_task", ENGINE_HEADERS[3],
                          ("reply", "c_blk", "s_out", "m_status"), framed=("s_out", "m_status"),
                          template_args=self._targs(int(self.sob_depth), self.core_traits.id,
                                                    self.io_traits.id))

    def run_iter(self) -> ProcessGen[None]:
        w = int(self.word_bits)
        r = yield from self.reply.get_schema(EngineReply)
        m, n = int(r.m), int(r.n)
        for ob in range(int(r.nb)):
            blk = yield from self.c_blk.acquire_read()
            cr, ci = blk.payload
            resp = EngineResp()
            resp.tx_id, resp.index, resp.m, resp.n = int(r.tx_id), ob, m, n
            yield from self.s_out.write(np.asarray(resp.serialize(word_bw=w), np.uint64))
            yield from self.s_out.write(np.asarray(
                to_words(cr, ci, self.c, self.c_lane_bits, w), np.uint64))
            yield from self.c_blk.release_read()
        st = EngineStatus()
        st.tx_id, st.status = int(r.tx_id), int(r.status)
        yield from self.m_status.write(np.asarray(st.serialize(word_bw=CTRL_BITS), np.uint64))


# --- the composite ---------------------------------------------------------------------------------


@dataclass
class SystolicEngine(_EnginePart):
    """The engine: commands and operands in on ``s_in``, outputs on ``s_out``, a status per command
    on ``m_status`` (see the module doc)."""

    cpp_kernel_name: ClassVar[str | None] = "systolic_engine"
    endpoint_port_widths: ClassVar[bool] = True     # m_status stays 64 bits beside wider data words
    #: The pysim's granularity.  ``"tasks"`` (default): one process per task, every internal channel
    #: timed -- the hardware's structure, the core's calibrated phase on its own blocks.  ``"flat"``:
    #: one process for the engine -- read a command and its operands at ``s_in``, compute every output
    #: with the bit-exact model, write them at ``s_out`` -- the tasks built but passive.  Its timing is
    #: the tasks' when nothing inside stalls: each panel starts when its operands have arrived and the
    #: previous panel is done, at the core's calibrated phase; the outputs leave after the last panel,
    #: one command's after another.  An output that is back-pressured, or buffers that fill, are the
    #: tasks' model's to show.  Calibration runs with ``"tasks"`` (the phase is fitted on the core's
    #: own events).
    pysim: str = "tasks"
    build_fields: ClassVar[tuple[str, ...]] = ("a", "b", "c", "pysim")

    @classmethod
    def get_rm(cls, platform):
        """The kernel, whole -- every task's model, the buffers and FIFOs, summed
        (:class:`~waveflow.linalg.cost.EngineKernelModel`): what ``estimate_system`` asks a kernel's
        class.  In a composed estimate the composite installs only its own share (``add_rm_self``)."""
        from waveflow.linalg.cost import engine_kernel_model

        return engine_kernel_model(platform)

    def add_rm_self(self, platform) -> None:
        """In a composed estimate the engine contributes its own share -- its buffers and FIFOs
        (:class:`~waveflow.linalg.cost.EngineShareModel`); its six tasks carry their own models.
        :meth:`get_rm` answers for the kernel whole, which here would count the tasks twice."""
        from waveflow.linalg.cost import engine_share_model

        self._resource_model = engine_share_model(platform)

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.pysim not in ("tasks", "flat"):
            raise ValueError(f"SystolicEngine.pysim must be 'tasks' or 'flat', got {self.pysim!r}")
        flat = self.pysim == "flat"
        p = {f: getattr(self, f) for f in ("word_bits", "Mmax", "Kmax", "Nmax", "Pmax", "L", "R",
                                           "C", "form", "sob_depth", "lane_bits", "a", "b", "c")}
        p = {**p, "sim": self.sim, "clk": self.clk, "passive": flat}
        kind = self.array_kind                      # "rtl" (Pmax 1), "hls" (its model), "core" (Pmax > 1)
        rtl, hlsa = kind == "rtl", kind == "hls"
        self.rx = EngineRx(name=f"{self.name}_rx", **p)
        self.load_a = EngineLoadA(name=f"{self.name}_load_a", **p)
        self.load_b = EngineLoadB(name=f"{self.name}_load_b", **p)
        # At Pmax 1 the core is the array's feeder and the collector rounds its sums.
        core_cls, coll_cls = (EngineFeed, EngineCollectAcc) if (rtl or hlsa) else (EngineCore, EngineCollect)
        self.core = core_cls(name=f"{self.name}_core", **p)
        if self.c_gram is not None:   # GRAM's output format reaches the core, which rounds to it
            self.core.c_gram = self.c_gram
        if self.core_options:         # and the options (hls_array)
            self.core.core_options = tuple(self.core_options)
        self.collect = coll_cls(name=f"{self.name}_collect", **p)
        if self.c_gram is not None:
            self.collect.c_gram = self.c_gram
        self.store = EngineStore(name=f"{self.name}_store", **p)
        tasks = [self.rx, self.load_a, self.load_b, self.core, self.collect, self.store]
        if hlsa:
            self.array_t = EngineArrayHls(name=f"{self.name}_array", **p)
            self.merge = EngineMergeHls(name=f"{self.name}_merge", **p)
            tasks[4:4] = [self.array_t, self.merge]
        for comp in tasks:
            self.add_comp(comp)
        w = int(self.word_bits)
        # Each control message is 2 words; every channel holds two, so a task that keeps one for
        # its whole firing never stops the receiver on the next (plans/systolic_characterization.md).
        for name, src, dst in (("ajob", self.rx.a_job, self.load_a.job_in),
                               ("bjob", self.rx.b_job, self.load_b.job_in),
                               ("cjob", self.rx.core_job, self.core.job_in),
                               ("reply", self.rx.reply, self.store.reply),
                               ("kjob", self.core.col_job, self.collect.job_in)):
            self._stream(name, src, dst, CTRL_BITS, depth=4)
        # A's words wait here: its loader takes a value a cycle (half the word rate), and the receiver
        # forwards A and then B in order, so a channel holding one whole A lets it move on to B at once
        # (206 -> 175 cycles a job, input-bound: plans/systolic_characterization.md).
        self._stream("paya", self.rx.pay_a, self.load_a.s_in, w, framed=True,
                     depth=max(2, self._words(int(self.Mmax) * int(self.Kmax))))
        self._stream("payb", self.rx.pay_b, self.load_b.s_in, w, framed=True)
        M, K, N, lw, C = int(self.Mmax), int(self.Kmax), int(self.Nmax), self.lw, int(self.C)
        # X [Mmax][Kmax]: a bank per row -- the loader writes a value a cycle, each array row reads
        # its bank a value a cycle.
        self._blocks("a", self.load_a.blk, self.core.a_blk).bank((M, K), ((1, "complete", 0),))
        # B [Kmax][Nmax/C][C/lw][lw]: a bank per array column, (j/lw, j%lw).  A word's lw values land
        # in lanes 0..lw-1 of one (row, tile, group) -- n is a multiple of C, so no word crosses a
        # row -- so the loader writes a word a cycle into banks the compiler can tell apart.
        self._blocks("b", self.load_b.blk, self.core.b_blk).bank(
            (K, N // C, C // lw, lw), ((3, "complete", 0), (4, "complete", 0)))
        # C in drain order: a tile's G groups come a step apart, so two tiles' worth lets the
        # collector place them a cycle each without holding the array back.
        G = int(self.R) * int(self.C) // int(self.L)
        if rtl:
            # the array beside the HLS: two wrapper wires, its ends boundary ports of the HLS top
            w = rtl_widths(self.a, self.b, int(self.Kmax) * int(self.Pmax), R=int(self.R),
                           C=int(self.C), L=int(self.L))
            self.array = SystolicArray(name=f"{self.name}_array", sim=self.sim, R=int(self.R),
                                       C=int(self.C), L=int(self.L), clk=self.clk, passive=flat, **w)
            self.add_rtl_mod(self.array)
            # The feed port's register slice: FEED_REGISTER_MODE (Vitis's default; "off" measured worse).
            for name, src, dst, bits, mode in (("feed", self.core.e_out, self.array.s_in, w["EW"], FEED_REGISTER_MODE),
                                               ("sums", self.array.m_out, self.collect.a_in, w["OW"], None)):
                iface = StreamIF(name=f"{self.name}_{name}_if", sim=self.sim, clk=self.clk,
                                 bitwidth=bits, has_tlast=False)
                iface.bind("master", src)
                iface.bind("slave", dst)
                self.add_rtl_if(iface, register_mode=mode)
        elif hlsa:
            # the array task's internal streams: each chain's end holds NT tiles of its rows' groups
            w = rtl_widths(self.a, self.b, int(self.Kmax) * int(self.Pmax), R=int(self.R),
                           C=int(self.C), L=int(self.L))
            R_, CG, NT = int(self.R), int(self.C) // int(self.L), w["NT"]
            first = last = self.array_t
            self._stream("feed", self.core.e_out, first.s_in, w["EW"])
            self._stream("even", last.m_even, self.merge.s_even, w["OW"],
                         depth=max(2, NT * (R_ - R_ // 2) * CG))
            self._stream("odd", last.m_odd, self.merge.s_odd, w["OW"],
                         depth=max(2, NT * max(1, R_ // 2) * CG))
            self._stream("sums", self.merge.m_out, self.collect.a_in, w["OW"])
            self._stream("credit", self.merge.credit, first.credit, 8, depth=NT + 1)
        else:
            self._stream("cg", self.core.c_out, self.collect.c_in, self.core.group_bits, depth=2 * G)
        self._blocks("c", self.collect.c_blk, self.store.c_blk)
        # under rtl_array the array's two wires end at boundary ports of the HLS top ("feed",
        # "sums"), joined inside the wrapper: not pins of the engine
        # (the names follow the unwired endpoints in graph order: the receiver's, the core's, the
        # collector's, the store's)
        self.boundary = (["s_in", "feed", "sums", "s_out", "m_status"] if rtl
                         else ["s_in", "s_out", "m_status"])
        self.s_in = self.rx.s_in
        self.s_out = self.store.s_out
        self.m_status = self.store.m_status
        if rtl:
            self.feed, self.sums = self.core.e_out, self.collect.a_in
        self.extra_includes = ["hls_streamofblocks.h"]
        # The array's words pass ap_int's default 1,024 bits: its width limit, set before the top's
        # first vendor include (wf_apint.h).  Pmax > 1 has no such word, and its top renders as before.
        self.prelude_includes = ("wf_apint.h",) if self.array_kind in ("rtl", "hls") else ()
        if flat:
            import simpy

            self._core_free = 0.0                 # when the core finishes its last panel so far
            self._a_free = 0.0                    # when the A loader finishes its last block so far
            self._a_rel: list = []                # when the core released its last X blocks
            self._out_lock = simpy.Resource(self.sim.env, capacity=1)   # one command's outputs at a time
            self._array_exit = 0                  # Pmax 1: the RTL schedule's last group, cycles
            if self.array_kind != "core":
                from waveflow.linalg.array_protocol import exit_cycles

                self._array_exit = exit_cycles(self.array_shape)[-1]

    # -- the flat pysim (pysim="flat") ----------------------------------------------------------
    def run_proc(self):
        if self.pysim != "flat" or self._sim_passive:
            return super().run_proc()
        return self._flat_forever()

    def _flat_forever(self) -> ProcessGen[None]:
        while True:
            yield from self._flat_command()

    def _flat_command(self) -> ProcessGen[None]:
        """One command: the receiver's read, the loaders' unpacking, the core's arithmetic and time,
        the store's write -- what the tasks do, without the channels between them."""
        period = self.clk.period
        lb, w = int(self.lane_bits), int(self.word_bits)
        c = yield from self.rx.s_in.get_schema(EngineCmd)
        st = self.status(c)
        sw = EngineStatus()
        sw.tx_id, sw.status = int(c.tx_id), int(st)
        status_words = np.asarray(sw.serialize(word_bw=CTRL_BITS), np.uint64)
        if st != Status.OK:                       # answered, and fatal: no input is taken again
            self.call_after(0, self._flat_store, self.store.s_out, self.store.m_status, [],
                            status_words, self.now, self._out_lock)
            yield self.env.event()
        op, m, kp, n = int(c.op), int(c.m), int(c.kp), int(c.n)
        npan, nb, keep = int(c.npanels), int(c.nb), bool(int(c.keep_a))
        adj = is_adjoint(op)
        gram = op == MatmulOp.GRAM
        from waveflow.utils import fixputils as fx

        order = operand_order(c)                  # the bursts in arrival order: (name, output, panel)
        ops, arrived, first = {}, {}, {}
        t = self._core_free
        for ob in range(nb):
            # this output's operands, read as they arrive (the ones before it are read already), so
            # its write is scheduled as soon as it can be -- not after the command's last operand
            while order and order[0][1] <= ob:
                name, o, pp = order.pop(0)
                words = yield from self.rx.s_in.get()
                arrived[name, o, pp] = self.now
                first[name, o, pp] = self.now - (len(words) - 1) * period
                fmt, shape = (self.a, stored_shape(op, m, kp)) if name == "A" else (self.b, (kp, n))
                re, im = from_words(words, shape[0] * shape[1], fmt, lb, w)
                ops[name, o, pp] = (re.reshape(shape), im.reshape(shape))
                if gram:                          # the one operand is B too (kp x m = kp x n)
                    ops["B", o, pp] = ops[name, o, pp]
                    arrived["B", o, pp], first["B", o, pp] = arrived[name, o, pp], first[name, o, pp]
            accr = acci = fmt = None
            for pp in range(npan):
                akey = ("A", 0, 0) if keep else ("A", ob, pp)
                (ar, ai), (br, bi) = ops[akey], ops["B", ob, pp]
                pr, pi, fmt = mm.matmul_exact(ar, ai, self.a, br, bi, self.b, adjoint=adj,
                                              form=int(self.form))
                accr, acci = (pr, pi) if accr is None else (accr + pr, acci + pi)
                # the panel starts when its blocks are loaded (a cycle behind their last word in)
                # and the core is free, and takes the core's calibrated phase.  The A loader writes a
                # block an element a cycle (the ELEMS loop), from its first word -- or, keep_a's
                # repeat, at once -- once it is done with the block before: it can bind.
                # It writes into one of sob_depth blocks, so it waits for the core to free one.
                last = pp == npan - 1
                a_from = self._a_free if keep and (ob, pp) != (0, 0) else first[akey]
                sd = int(self.sob_depth)
                slot = self._a_rel[-sd] if len(self._a_rel) >= sd else 0.0
                self._a_free = max(a_from, self._a_free, slot) + self.a_load_cycles(op, m, kp) * period
                ready = max(arrived[akey] + period, self._a_free + period, arrived["B", ob, pp] + period)
                steps = self.core.steps(m, kp, n, last, last and ob == nb - 1)
                t = max(t, ready) + self.core.panel.predict(steps=steps)["panel"] * period
                self._a_rel = (self._a_rel + [t])[-sd:]
            out = self.out_format(op)
            cr, ci = fx.quantize(accr, fmt, out), fx.quantize(acci, fmt, out)
            resp = EngineResp()
            resp.tx_id, resp.index, resp.m, resp.n = int(c.tx_id), ob, m, n
            # each output leaves when its last panel is done, as the store takes each C block; the
            # command's Status after its last output
            burst = [(np.asarray(resp.serialize(word_bw=w), np.uint64),
                      np.asarray(to_words(cr, ci, self.c, self.c_lane_bits, w), np.uint64))]
            # at Pmax 1 the array's last group leaves its schedule's last offset after the feeder's
            # last step (array_protocol.exit_cycles); the HLS core drains within its run-out
            t_out = t + (self._array_exit * period if self._array_exit else 0)
            self.call_after(0, self._flat_store, self.store.s_out, self.store.m_status, burst,
                            status_words if ob == nb - 1 else None, t_out, self._out_lock)
        self._core_free = t

    @staticmethod
    def _flat_store(s_out, m_status, bursts, status_words, start: float, lock) -> ProcessGen[None]:
        """The deferred write -- an output's Resp and C, and after a command's last output its
        Status -- from *start*, one after another in the order they were deferred: a pure function of
        its arguments, as ``call_after`` requires."""
        with lock.request() as req:
            yield req
            env = s_out.env
            if start > env.now:
                yield env.timeout(start - env.now)
            for resp, cw in bursts:
                yield from s_out.write(resp)
                yield from s_out.write(cw)
            if status_words is not None:
                yield from m_status.write(status_words)

    def _stream(self, name, master, slave, bits: int, framed: bool = False, depth=None) -> None:
        kw = {"framed": True} if framed else {}
        if depth is not None:
            kw["depth"] = depth
        iface = StreamIF(name=f"{self.name}_{name}_if", sim=self.sim, clk=self.clk, bitwidth=bits,
                         **kw)
        iface.bind("master", master)
        iface.bind("slave", slave)
        self.add_if(iface)

    def _blocks(self, name, master, slave) -> StreamOfBlocksIF:
        iface = StreamOfBlocksIF(name=f"{self.name}_{name}_if", sim=self.sim, clk=self.clk,
                                 element_type=master.element_type, depth=int(self.sob_depth))
        iface.bind("master", master)
        iface.bind("slave", slave)
        self.add_if(iface)
        return iface

    # -- scenarios ----------------------------------------------------------------------------------
    #: Panel lengths (the core's ``steps``) held out of the calibration's fit, to score it: an output's
    #: last panel at three tiles and at six (``8·T + L + R·C/L`` at the centre).
    calib_holdout: ClassVar[dict] = {"steps": (36, 60)}

    def jobs(self, kind: str = "test") -> list[dict]:
        """The commands :meth:`workload` sends, as :func:`command` keywords.  ``"calib"``: every tile
        count the configuration allows -- each row count and column count -- with one panel and with
        two (one where ``Pmax`` is 1), then an ``Aᴴ`` command and a ``kp = 1`` command of three panels:
        the spread of panel lengths the core's ``panel`` phase is fitted on.  ``"fed"``: the fed
        engine's options -- ``Aᴴ`` at full ``Kmax`` and ``Pmax`` (at 256 or 512 bits its block lands a
        word a cycle), with ``keep_a``, and ``GRAM`` (when ``a == b``) with panels and outputs."""
        M, K, N, P = int(self.Mmax), int(self.Kmax), int(self.Nmax), int(self.Pmax)
        R, C = int(self.R), int(self.C)
        if kind == "test":
            return [dict(op=MatmulOp.MUL, m=M, kp=K, n=N),
                    dict(op=MatmulOp.MUL_AH, m=R, kp=K, n=C),
                    dict(op=MatmulOp.MUL, m=M, kp=K, n=2 * C, npanels=min(P, 3)),
                    dict(op=MatmulOp.MUL, m=R, kp=3, n=N, nb=2, keep_a=True),
                    dict(op=MatmulOp.MUL_AH, m=M, kp=5, n=C, npanels=2, nb=2),
                    dict(op=MatmulOp.MUL, m=M, kp=1, n=N)]
        if kind == "steady" or kind.startswith("steady_"):     # steady_<count>: that many
            count = 4 if kind == "steady" else int(kind.split("_", 1)[1])
            return [dict(op=MatmulOp.MUL, m=M, kp=K, n=N) for _ in range(count)]
        if kind == "short":                      # short panels: the output, not the input, binds
            return ([dict(op=MatmulOp.MUL, m=M, kp=1, n=N) for _ in range(4)]
                    + [dict(op=MatmulOp.MUL, m=M, kp=2, n=N) for _ in range(4)])
        if kind == "batch":                      # one command's fixed costs over four outputs
            return [dict(op=MatmulOp.MUL, m=M, kp=K, n=N, nb=4) for _ in range(2)]
        if kind == "fed":                        # the fed engine's options (plans/systolic_engine_fed.md)
            g = max(R, C)                        # GRAM's m = n: a multiple of R and of C
            out = [dict(op=MatmulOp.MUL_AH, m=M, kp=K, n=C, npanels=P),   # X = Aᵀ at the word rate
                   dict(op=MatmulOp.MUL, m=M, kp=K, n=N),
                   dict(op=MatmulOp.MUL_AH, m=R, kp=3, n=N, nb=2, keep_a=True),
                   dict(op=MatmulOp.MUL, m=M, kp=1, n=N)]
            if self.a == self.b:                 # GRAM reads its one operand as both: one format
                out[2:2] = [dict(op=MatmulOp.GRAM, m=g, kp=K, n=g, npanels=P),
                            dict(op=MatmulOp.GRAM, m=M, kp=1, n=M, nb=2),
                            dict(op=MatmulOp.GRAM, m=g, kp=5, n=g, npanels=P, nb=2)]
            return out
        if kind == "calib":
            out = [dict(op=MatmulOp.MUL, m=m, kp=K, n=n, npanels=np_)
                   for m in range(R, M + 1, R) for n in range(C, N + 1, C)
                   for np_ in sorted({1, min(P, 2)})]
            return out + [dict(op=MatmulOp.MUL_AH, m=M, kp=min(K, 3), n=N),
                          dict(op=MatmulOp.MUL, m=M, kp=1, n=C, npanels=min(P, 3))]
        raise ValueError(f"no workload {kind!r}")

    def _operands(self, kind: str):
        rng = np.random.default_rng(11)
        fa, fb = self.a, self.b
        lo = lambda f: -(1 << (f.W - 1))  # noqa: E731
        hi = lambda f: 1 << (f.W - 1)  # noqa: E731
        for j, kw in enumerate(self.jobs(kind)):
            c = command(100 + j, **kw)
            ops = {}
            for name, ob, pp in operand_order(c):
                if name == "A":
                    shape = stored_shape(int(c.op), int(c.m), int(c.kp))
                    ops[name, ob, pp] = tuple(rng.integers(lo(fa), hi(fa), shape) for _ in range(2))
                    if int(c.op) == MatmulOp.GRAM:   # B is A
                        ops["B", ob, pp] = ops[name, ob, pp]
                else:
                    shape = (int(c.kp), int(c.n))
                    ops[name, ob, pp] = tuple(rng.integers(lo(fb), hi(fb), shape) for _ in range(2))
            yield c, ops

    def workload(self, kind: str = "test") -> dict:
        from waveflow.utils.burst_io import StreamBurst

        lb, w = int(self.lane_bits), int(self.word_bits)
        bursts = []
        for c, ops in self._operands(kind):
            bursts.append(StreamBurst(np.asarray(c.serialize(word_bw=w), np.uint64), True))
            for name, ob, pp in operand_order(c):
                re, im = ops[name, ob, pp]
                fmt = self.a if name == "A" else self.b
                bursts.append(StreamBurst(np.asarray(to_words(re, im, fmt, lb, w), np.uint64), True))
        return {"s_in": bursts}

    def golden(self, kind: str = "test") -> dict:
        """``s_out`` and ``m_status`` from the bit-exact model on the whole ``K`` of each output."""
        lb, w = int(self.lane_bits), int(self.word_bits)
        out, status = [], []
        for c, ops in self._operands(kind):
            st = self.status(c)
            adj = is_adjoint(int(c.op))
            if st == Status.OK:
                for ob in range(int(c.nb)):
                    if int(c.keep_a):
                        a_parts, b_parts = [ops["A", 0, 0]], [ops["B", ob, 0]]
                    else:
                        a_parts = [ops["A", ob, pp] for pp in range(int(c.npanels))]
                        b_parts = [ops["B", ob, pp] for pp in range(int(c.npanels))]
                    axis = 0 if adj else 1           # A is k x m for A^H: panels stack its rows
                    ar = np.concatenate([a[0] for a in a_parts], axis=axis)
                    ai = np.concatenate([a[1] for a in a_parts], axis=axis)
                    br = np.concatenate([b[0] for b in b_parts], axis=0)
                    bi = np.concatenate([b[1] for b in b_parts], axis=0)
                    cr, ci = mm.matmul(ar, ai, self.a, br, bi, self.b, self.out_format(int(c.op)),
                                       adjoint=adj, form=int(self.form))
                    resp = EngineResp()
                    resp.tx_id, resp.index, resp.m, resp.n = int(c.tx_id), ob, int(c.m), int(c.n)
                    out.append(np.asarray(resp.serialize(word_bw=w), np.uint64))
                    out.append(np.asarray(to_words(cr, ci, self.c, self.c_lane_bits, w), np.uint64))
            s = EngineStatus()
            s.tx_id, s.status = int(c.tx_id), int(st)
            status.append(np.asarray(s.serialize(word_bw=CTRL_BITS), np.uint64))
        return {"s_out": out, "m_status": status}
