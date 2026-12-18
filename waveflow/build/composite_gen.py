"""composite_gen.py — the graph-derived free-running (``ap_ctrl_none``) ``hls::task`` top generator.

:func:`composite_top_spec` walks a built hierarchical component's graph — ``ordered_subcomps``
(``add_comp``), ``internal_edges`` (``add_if``), and ``boundary`` ports — and derives the
:class:`TopSpec` for one free-running top, resolving each sub-component's ``hls::task`` signature
(endpoint attr names, from :meth:`~waveflow.hw.mem_stream.KernelTask`) to a top-level port or an
internal edge.  :func:`render_top` emits it.

**What this generates, and what it does not.**  The **top** — ports, interface pragmas, internal
channel declarations, and one ``hls::task`` per active child — is derived from the graph.  The task
**bodies** it instantiates are separate artifacts: hand-written headers (``mem_r_stream_task.h``) or,
for a stream-only leaf, generated ones (:func:`~waveflow.build.hwgen.task_files_to_str`).  This
module never writes a body.

Edge kinds: an edge declares how it lowers.  A :class:`StreamEdge` emits an ``hls::stream`` FIFO; a
:class:`SobEdge` emits an ``hls::stream_of_blocks<T[N], 2>`` (the SOBIF depth-2 ping-pong).  The walk
and arg resolution are otherwise identical.

Framework, not example code: a standalone kernel (one node, no edges), a memcpy composite (stream
edges), and a SOBIF toy (a block edge) all fall out of this *same* generator.  Per-example drivers
(which components, which output dirs) live in the examples.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePath

from waveflow.build.hwcodegen import LoweringError
from waveflow.hw.hw_module import declares_hook
from waveflow.hw.interface import DEFAULT_STREAM_DEPTH

#: Directory convention shared by the generated tops and their csynth .tcl
#: (``plans/source_layout.md``): ``src/`` holds the hand-written sources and is tracked; ``include/``
#: and ``gen/`` are build output -- untracked, and deleting them is a clean build.  ``gen/`` also
#: holds each top's ``<top>.tcl`` (see :func:`tcl_path`).
SRC_DIR = "src"
INCLUDE_DIR = "include"
GEN_DIR = "gen"
DEFAULT_MEM_DW = 64


# ---------------------------------------------------------------------------
# Top model (a standalone kernel = the 1-task degenerate case of a composite)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ExtPort:
    """One external interface port of the generated top: its C++ param decl + interface pragmas.

    ``name`` / ``kind`` / ``bundle`` are kept alongside the rendered strings so the spec stays
    *answerable* rather than only renderable.  A testbench needs to bind the same ports this port
    declares (``s_cmd`` -> ``s_cmd_TVALID``; a ``maxi_read`` on ``gmem0`` -> ``m_axi_gmem0_ARVALID``),
    and deriving both from ONE spec is what stops the TB drifting from the kernel — see
    :func:`render_ports_h`.  Without these the triple is lost in the ``decl`` string.
    """
    decl: str
    pragmas: tuple[str, ...]
    name: str = ""                  # the boundary port name, e.g. "s_cmd" / "m_in"
    kind: str = ""                  # axis_in | axis_out | maxi_read | maxi_write | bram
    bundle: str | None = None       # m_axi bundle for maxi_* kinds, else None
    #: Payload width in bits.  Kept because a **wrapper** has to declare the same pins in Verilog
    #: (``input [15:0] rx_str_TDATA``), and recovering a width by parsing ``ap_uint<W>`` back out of
    #: :attr:`decl` is the kind of second derivation that drifts.  0 where nothing needed it.
    width: int = 0
    #: AXIS only: the port carries the **AXI4-Stream side channels** (``ap_axis``), so Vitis gives it
    #: TLAST — and TKEEP/TSTRB with it.  Kept beside :attr:`kind` rather than folded into it because
    #: the direction and the side channels are independent questions, and a kind vocabulary of four
    #: (``axis_in_full``, ...) would have to be spelled out in ``BFM_DUALS``, ``_boundary_trace`` and
    #: the wrapper's signal table — three places that would then each need to know the product rather
    #: than the two factors.
    axi4s: bool = False
    #: AXIS only: the port's ``register_mode`` where the design names one (a stream joined to RTL,
    #: :meth:`~waveflow.hw.hw_module.HwModule.add_rtl_if`); ``None``, Vitis's default (``both``).
    register_mode: str | None = None

    @property
    def xsi_prefix(self) -> str:
        """The RTL port-name prefix this port presents to a testbench.

        Mechanical, per Vitis: an AXIS port keeps its own name (``s_cmd`` -> ``s_cmd_TDATA``), an
        ``m_axi`` port is named after its BUNDLE, not the port (``m_in`` on ``gmem0`` ->
        ``m_axi_gmem0_ARVALID``).  That asymmetry is exactly the sort of thing a hand-written TB gets
        wrong once and then carries.
        """
        if self.kind in ("maxi_read", "maxi_write"):
            return f"m_axi_{self.bundle}"
        return self.name


@dataclass(frozen=True)
class TaskInst:
    """One ``hls::task`` instantiation inside the top: the templated body + its call args.

    ``template_args`` are the baked-concrete template arguments in order — ``(64,)`` for a
    width-templated mem-stream body (``mem_r_stream_task<64>``), ``(32, 256)`` for the
    ``<EW, N>``-templated compute tiles (``fill_task<32, 256>``)."""
    task_fn: str            # e.g. "mem_r_stream_task"
    template_args: tuple[int, ...]   # baked-concrete template args, e.g. (64,) or (32, 256)
    args: tuple[str, ...]   # arg names (external ports and/or internal streams), in signature order
    header: str             # the task-body header to include
    #: The C++ word types of the body's framed ports (``KernelTask.framed``), template arguments after
    #: ``template_args``.  Vitis names them in the instance too (:func:`_vitis_type_name`).
    word_types: tuple[str, ...] = ()
    #: The body's parameter names, in signature order (``KernelTask.signature``): Vitis names a
    #: task's stream-of-blocks pins after the PARAMETER (``<inst>_a_blk_write``), not the channel.
    params: tuple[str, ...] = ()
    #: A sub-composite's generated block function (:func:`hls_block`), CALLED once rather than run as an
    #: ``hls::task``: it holds its own channels and tasks (:func:`render_block`).
    call: bool = False

    @property
    def inst_name(self) -> str:
        """The RTL instance name Vitis gives this task: ``<task_fn>_<template args>_U0``.

        Verified against the csynth RTL of both traced designs (``mem_seq_framed_task`` + ``(64,)``
        -> ``mem_seq_framed_task_64_U0``; ``il_compute_task`` + ``(64, 128)`` ->
        ``il_compute_task_64_128_U0``) -- 9 instances, no mismatches.  Everything but the ``_U0``
        suffix is codegen-owned, which is what makes the nets bindable from Python at all.

        The suffix is a **prediction**: a second instance of the same body at the same template
        args would be ``_U1``, and nothing here could tell them apart.  :meth:`TopSpec.trace_manifest`
        rejects that case rather than emitting names that silently bind to the wrong instance.

        A framed port's word type is a template argument too, and Vitis spells it into the name
        (:func:`_vitis_type_name`; observed on markov's chain core, Vitis 2025.1)."""
        return "_".join([self.task_fn, *(str(a) for a in self.template_args),
                         *(_vitis_type_name(w) for w in self.word_types)]) + "_U0"


def _vitis_type_name(word_type: str) -> str:
    """How Vitis spells a framed port's word type in a task instance's name, as its csynth RTL shows
    (Vitis 2025.1, markov's chain core): ``streamutils::axi4s_word<64>`` (an ``ap_axis``) ->
    ``axis``, ``streamutils::framed_word<64>`` -> ``framed_word_64``.  A prediction only: the same
    Vitis spells it ``framed_word`` in an arbiter-demux pair's tasks, and with the width on the last
    of three only in a dispatcher pool's arbiter; :func:`~waveflow.utils.trace.load_trace` binds such
    an instance by its ``<body>_<template args>`` prefix."""
    import re

    m = re.fullmatch(r"streamutils::(axi4s_word|framed_word)<(\d+)>", word_type.replace(" ", ""))
    if m is None:
        raise ValueError(f"no known Vitis spelling for word type {word_type!r}")
    return "axis" if m.group(1) == "axi4s_word" else f"framed_word_{m.group(2)}"


@dataclass(frozen=True)
class BfmModel:
    """The XSI testbench model a participant lowers to — the testbench twin of :class:`TaskInst`.

    A testbench participant does not *lower* to C++; it **maps** to a pre-written, cycle-exact model
    in :mod:`waveflow.build.xsi` (``AxisMaster``, ``AxiMmReadSlave``, ...).  Extracting an equivalent
    FSM from Python would be re-deriving verified code, so a participant just declares which model it
    is — exactly as :meth:`~waveflow.hw.mem_stream.KernelTask` declares which hand-written
    ``hls::task`` body a component uses.  That is what makes the TB emitter a *resolver* rather than
    an extractor.

    * ``cls`` — the C++ model class, e.g. ``"AxisMaster"``.
    * ``ports`` — the participant's endpoint attribute names, in constructor order.  **Each resolves
      by its own kind** (:func:`_resolve_model_binding`): an endpoint facing a DUT boundary port
      contributes ``sim.dut(), <ports_ns>::<port>``; an endpoint on a behavioral edge contributes
      that edge's channel variable.

      An entry may also be a **tuple of attribute names — a port group**, which resolves to ONE
      constructor argument: ``sim.dut(), {<ns>::<a>, <ns>::<b>}``, a braced list the C++ model takes
      as an array of port prefixes.  That is what a model spanning a *variable* number of like ports
      needs — an ``n_ch`` converter presents one AXIS port per channel and one model owns them all,
      because the RF edge behind them carries every channel in one block.  A group of **one** renders
      as the bare port name, so a design whose shape did not change generates the C++ it always did.
      Every member of a group must resolve the same way; mixing a boundary port and a channel into
      one argument is refused.
    * ``extra_args`` — literal C++ expressions appended after the resolved ports, e.g. the words an
      ``AxisMaster`` presents or the arena an ``AxiMmReadSlave`` serves.  They name things the
      hand-written half of the testbench declares.
    * ``shared`` — if set, this model is constructed once and *shared* by name rather than per
      endpoint (the arena behind two m_axi bundles is one ``FlatMemory``, not two).

    **A module may declare more than one.**  ``bfm_model()`` returns one of these or a sequence of
    them (see :func:`bfm_models`), because two facts turned out not to be per-*module*:

    1. **The class is per data path, not per module.**  ``bfm_dual_class`` hands back the
       participant's declared class for AXI-Stream, so one declaration cannot give a converter's
       receive port an ``RfdcAdcMaster`` and its transmit port an ``RfdcDacSlave``.
    2. **The constructor shape is per port.**  A model that spans *both* sides of the cut — RTL pins
       on one side, a behavioral edge on the other — is exactly what a converter is, and its ports
       cannot all resolve the same way.

    A single ``BfmModel`` whose ports are all boundary ports resolves precisely as it always did,
    which is every design that existed before this generalization.

    * ``header`` — the model lives **beside the example**, not in the framework library
      (``plans/xsi_system_top.md`` S2).  A path relative to the directory of the file that defines
      the module's class (or absolute).  ``check`` then looks ``cls`` up in *that* header instead of
      the framework's, the harness includes it by file name, and :attr:`TbSpec.local_headers` carries
      its path so a workspace can copy it in.  The use: a host program, whose C++ is per-example by
      nature, as a ``.h`` beside its Python twin rather than C++ in a Python string.  A local model is
      the participant's own class on every port it spans -- each port's BFM dual is still checked to
      exist, but the class is not looked up from it.
    * ``generated_files`` -- files the model needs **generated** beside the harness, as
      ``(file name, render)`` with *render* a no-argument function returning the text.  Rendered when
      the harness is, not when the model is declared, so declaring it never needs a fully wired
      participant.  The use: a software host's generated ``<Host>_endpoints.h``, which its hand-written
      header includes (``plans/system_model.md`` D5) -- declared by the host, so the harness generator
      names no participant type.
    * ``reports_counters`` -- the C++ model keeps its own counters (a converter's dropped words, a
      channel's transfers) and writes them as JSON in ``post_sim`` when its ``counters_out`` is set.
      The **system** flow sets it -- ``vectors/counters/<model>.json`` -- and gathers the directory as
      a recording, checked by the example (``plans/system_model.md`` S3d).  The kernel flow leaves
      it unset, so its harness is unchanged.
    """
    cls: str
    ports: tuple[str | tuple[str, ...], ...] = ()
    extra_args: tuple[str, ...] = ()
    shared: str | None = None
    header: str | None = None
    generated_files: tuple = ()
    reports_counters: bool = False


@dataclass(frozen=True)
class ChannelModel:
    """The XSI **channel** a behavioral edge lowers to — the edge-side twin of :class:`BfmModel`.

    A ``BfmModel`` says "this *module* is realized as model *X*, bound to these RTL pins".  A
    ``ChannelModel`` says "this *interface* is realized as channel *X*, bound by these two peer
    models".  The difference is the whole of what a behavioral edge is: both its endpoints lie
    outside the cut, so there is no DUT port between them and no BFM dual to look up — but the edge
    is not therefore invisible, because the endpoint set is invariant across backends.

    * ``cls`` — the C++ channel class, e.g. ``"BlockChannel<uint64_t>"``.  Template arguments are
      part of the name; the registry check strips them (a class exists, a specialization is a use).
    * ``peers`` — this interface's **endpoint side names** (keys of ``Interface.endpoints``), the
      producer first.  Side names rather than attribute names because an interface *owns* its sides —
      the naming problem :class:`BfmModel` has, where ``ports`` must be attribute names because C++
      constructor order is recorded nowhere else, simply does not arise here.
    * ``extra_args`` — literal C++ ctor args, e.g. the depth.  What the channel needs and the graph
      does not carry.

    Order matters and is stated rather than inferred: ``peers[0]`` is the side that *pushes*.  A
    channel is one-producer/one-consumer (multi-producer is deferred, ``plans/behavioral_edges.md``
    S5), so a wrong order is a direction error, not a cosmetic one.

    * ``reports_counters`` -- the C++ model keeps its own counters (a converter's dropped words, a
      channel's transfers) and writes them as JSON in ``post_sim`` when its ``counters_out`` is set.
      The **system** flow sets it -- ``vectors/counters/<model>.json`` -- and gathers the directory as
      a recording, checked by the example (``plans/system_model.md`` S3d).  The kernel flow leaves
      it unset, so its harness is unchanged.
    """
    cls: str
    peers: tuple[str, ...] = ()
    extra_args: tuple[str, ...] = ()
    reports_counters: bool = False


@dataclass(frozen=True)
class IntChannel:
    """One internal channel of the generated top: its ``hls_thread_local`` decl + what it connects.

    The internal-edge counterpart of :class:`ExtPort`, and for the same reason.  ``composite_top_spec``
    used to keep only ``edge.decl(width)`` — a rendered string — so the spec could *emit* a channel
    but could not *answer* anything about it.  Recovering the name from the decl means parsing C++
    back out of a string, and the endpoints were simply gone.

    What needs answering is the same question :class:`ExtPort` already answers for boundary ports:
    which RTL nets does this become?  A channel named ``cmd`` between two ``hls::task`` bodies
    lowers to the top-scope nets ``cmd_dout`` / ``cmd_empty_n`` / ``cmd_full_n``, plus
    ``<producer_inst>_cmd_din`` / ``_cmd_write`` and ``<consumer_inst>_cmd_read`` — Vitis lifts
    dataflow channel wires into the top scope beside the task instances.  Deriving those names from
    THIS spec is what stops a trace/timing consumer drifting from the kernel.

    * ``kind``  — ``stream`` (``ap_uint`` FIFO) | ``framed`` (``framed_word``, packet boundary in the
      bit above the payload) | ``sob`` (``stream_of_blocks`` ping-pong).
    * ``width`` — payload width ``W``.  For a ``framed`` channel the RTL net is ``W+1`` bits with
      ``last`` on top; for ``sob`` it is the element width.
    * ``master_task`` / ``slave_task`` — indices into :attr:`TopSpec.tasks`, i.e. the producer and
      consumer.  Indices rather than names because two instances of the same task body are
      distinct RTL instances but share a ``task_fn``.
    """
    decl: str
    name: str = ""                      # the C++ channel variable, e.g. "cmd" / "copy_data"
    kind: str = ""                      # stream | framed | sob
    width: int = 0                      # payload width W
    master_task: int | None = None      # index into TopSpec.tasks (producer)
    slave_task: int | None = None       # index into TopSpec.tasks (consumer)
    #: A banked ``sob`` channel's first bank, as Vitis suffixes its nets (``_0``, ``_0_0``: one
    #: index per partitioned dimension).  Every bank of a block is acquired and released together,
    #: so the first bank's lock nets are the block's events.  Empty: one bank.
    bank: str = ""


@dataclass(frozen=True)
class TopSpec:
    """A generated free-running (``ap_ctrl_none``) ``hls::task`` top.  For a standalone kernel there
    is one task and no internal streams; a composite adds tasks + ``hls_thread_local`` streams (or
    ``stream_of_blocks``) wiring their internal edges, keeping the external ports the boundary."""
    top_name: str
    ports: tuple[ExtPort, ...]              # external interface ports (signature order)
    tasks: tuple[TaskInst, ...]
    cmd_headers: tuple[str, ...]            # command struct headers to include
    channels: tuple[IntChannel, ...] = ()   # internal edges (empty for a standalone kernel)
    extra_includes: tuple[str, ...] = ()    # extra system headers (e.g. hls_streamofblocks.h)
    #: Headers included **first**, ahead of ``hls_task.h`` and ``<ap_int.h>``: a configuration a vendor
    #: header reads at its first inclusion (``wf_apint.h``, ap_int's width limit, for the systolic array's
    #: words past 1,024 bits).  Declared by any module of the graph (``prelude_includes``); empty -- the
    #: usual case -- renders the top as before.
    prelude_includes: tuple[str, ...] = ()
    #: The module a simulator actually elaborates, when it is **not** the kernel.  ``None`` — the
    #: usual case — means the kernel *is* the top.  A design with hand-written RTL beside the kernel
    #: sets it to the wrapper (``<top>_top``), because from that point on the kernel is an internal
    #: instance: the snapshot, the ``.f`` and the shared library are all named for the wrapper, and a
    #: testbench that bound to the kernel's name would load a design that is not the one being run.
    rtl_top: str | None = None
    #: The AXI-Stream boundary ports joined to hand-written RTL **inside** the wrapper
    #: (``add_rtl_if`` on a stream, ``plans/systolic_core_v2.md``): ports of the kernel, not pins of
    #: the elaborated design -- as a ``bram`` port is.  Empty for every design without one.
    joined: tuple[str, ...] = ()

    @property
    def elab_top(self) -> str:
        """The name a simulator elaborates: :attr:`rtl_top` when wrapped, else the kernel."""
        return self.rtl_top or self.top_name

    @property
    def pin_ports(self) -> tuple[ExtPort, ...]:
        """The boundary ports that are **pins on the elaborated top**.

        Every port, until a memory came along.  A ``bram`` port is joined to its memory *inside* the
        wrapper, so it is not a pin on the elaborated design and nothing outside may bind to it — a
        testbench that tried would be driving a wire that does not exist on the module it loaded.
        This is what keeps the BFM untouched by ``plans/rtl_module.md`` S3: the testbench still sees
        only AXI-Stream, because that is genuinely all there is.
        """
        return tuple(p for p in self.ports if p.kind != "bram" and p.name not in self.joined)

    @property
    def internal_streams(self) -> tuple[str, ...]:
        """The ``hls_thread_local`` decls, in channel order.

        Derived from :attr:`channels` rather than stored, so there is one source for a channel and
        the decl cannot drift from what the channel says it is."""
        return tuple(c.decl for c in self.channels)

    def trace_manifest(self) -> dict:
        """The RTL net names this top lowers to, as a JSON-ready dict.

        Turns the spec into the one thing a waveform consumer needs and cannot safely guess:
        *which exact net* carries each channel, port and task boundary.  Derived entirely at
        elaborate time -- no RTL is read, no simulation is run -- so it is cheap, DAG-cacheable and
        unit-testable without Vivado.

        **Why a manifest instead of matching names in the trace.**  Substring matching is not merely
        fragile here, it is wrong: an interleaver trace contains both ``ywords_fifo_cap[2:0]`` (the
        channel) and ``il_store_..._U0_ywords_fifo_cap[31:0]`` (the instance's own copy).  They differ
        in width and meaning, and a matcher picks whichever it sees first.  The names are already
        known here -- codegen chose them -- so binding is exact, and a name that has gone missing
        fails loudly instead of silently extracting nothing.

        Names are stored bare, without the ``[hi:lo]`` suffix a VCD appends to a vector; the loader
        resolves that (see :func:`waveflow.utils.trace.load_trace`).

        Scope is the top's own scope: boundary ports, inter-task channels, and per-task ``ap_*``
        pins.  That is exactly what a level-1 ``$dumpvars`` of the top captures, because Vitis lifts
        dataflow channel wires up beside the task instances.  Tracing *inside* a task body needs a
        hierarchical path and a scan of the generated Verilog, and is not covered here.

        Raises
        ------
        ValueError
            If two tasks share a ``(task_fn, template_args)`` pair.  Both would predict the same
            ``_U0`` instance, and every net derived from them would bind to whichever Vitis happened
            to name first.  Neither current design does this; the guard exists so the day one does,
            it is a build error rather than a wrong timing model.
        """
        blocks = [t.task_fn for t in self.tasks if t.call]
        if blocks:
            raise ValueError(
                f"{self.top_name}: {blocks} are block calls, whose tasks are a level down in the RTL "
                f"hierarchy; the manifest names the top's own nets only, so it declines rather than "
                f"bind a block's channels to nets that are not at this scope.")
        seen: dict[tuple, str] = {}
        for t in self.tasks:
            key = (t.task_fn, t.template_args)
            if key in seen:
                raise ValueError(
                    f"{self.top_name}: two tasks share the body {t.task_fn}{list(t.template_args)}, "
                    f"so both predict instance {t.inst_name}. Vitis would name them _U0/_U1 and the "
                    f"manifest cannot tell which is which -- resolving this needs the generated "
                    f"Verilog, so the manifest declines rather than guess.")
            seen[key] = t.inst_name

        return {
            "version": _TRACE_MANIFEST_VERSION,
            "top": self.top_name,
            # HLS names the generated kernel's clock and reset; they are not derived from the graph.
            "clock": "ap_clk",
            "reset": "ap_rst_n",
            "tasks": [_task_trace(t) for t in self.tasks],
            "boundary": _boundary_trace(self.ports),
            "channels": [_channel_trace(c, self.tasks) for c in self.channels],
        }


# ---------------------------------------------------------------------------
# Trace manifest — the RTL net names the spec lowers to.
#
# Every rule below was checked against the csynth RTL of mem_copy and interleaver_canon.  They are
# the whole reason the manifest can be derived from Python: Vitis picks only the `_U0` instance
# suffix, and codegen owns everything else (channel names are the C++ variable names, port names
# are the boundary names, `m_axi` nets are named after the bundle).
# ---------------------------------------------------------------------------

_TRACE_MANIFEST_VERSION = 1

#: Control pins Vitis puts on every task instance.  In a free-running (`ap_ctrl_none`) top these are
#: mostly degenerate -- `ap_idle` never asserts, so a task reads as busy for the whole run -- but
#: `ap_done` pulses once per firing and is a free per-job completion event.
_TASK_PINS = ("ap_start", "ap_done", "ap_idle", "ap_ready", "ap_continue")

#: AXI4-Full signal groups.  `AWLEN`/`WLAST`/`ARLEN`/`RLAST` are absent on an AXI4-Lite bundle; the
#: manifest names them anyway and the loader treats absence as "not this flavour" rather than an
#: error (see `waveflow.utils.trace`).
_AXI_WRITE_SIGS = ("AWADDR", "AWVALID", "AWREADY", "AWLEN",
                   "WDATA", "WVALID", "WREADY", "WLAST", "BVALID", "BREADY")
_AXI_READ_SIGS = ("ARADDR", "ARVALID", "ARREADY", "ARLEN",
                  "RDATA", "RVALID", "RREADY", "RLAST")

#: The seven signals Vitis puts on **each half** of a ``mode=bram`` interface, and the two halves.
#: One C++ array parameter therefore becomes **fourteen** RTL ports: Vitis emits a true-dual-port
#: pair whether or not the kernel uses both sides (the witness wires the A half of each interface and
#: ties the B halves off — ``plans/rtl_module.md``, open question 4).
#:
#: Capitalization is Vitis's, not a choice: ``buf_w_Addr_A``, ``buf_w_EN_A``, ``buf_w_WEN_A``.
_BRAM_SIGS = ("Addr", "EN", "Din", "Dout", "WEN", "Clk", "Rst")
_BRAM_HALVES = ("A", "B")


def bram_port_signals(name: str, halves: tuple[str, ...] = _BRAM_HALVES) -> dict[str, str]:
    """The RTL nets a ``mode=bram`` port named *name* lowers to: ``{'Addr_A': 'buf_w_Addr_A', ...}``.

    The third row of the same table :func:`_boundary_trace` already holds for AXIS and ``m_axi``, and
    it exists for the same reason: *Vitis picks only the ``_U0`` instance suffix; codegen owns every
    other name*.  An AXIS port keeps its own name, an ``m_axi`` port takes its bundle's, and a
    ``bram`` port takes its own name plus a signal-and-half suffix.

    This is the **contract** end of the port-name chain — Waveflow endpoint → C++ parameter name →
    Vitis port names — and it is what lets a wrapper joining the kernel to a hand-written memory be
    written from Python at all.  Checked against the witness's ``rx_top.v``, whose kernel
    instantiation names all 28 nets of a two-interface design
    (``tests/build/test_rtl_module.py::test_derived_port_names_match_the_witness``).

    *halves* is which of the pair Vitis actually declares — both for ``storage_type=ram_1wnr``, only
    ``A`` for ``ram_1p`` (see :func:`~waveflow.hw.bram.bram_emits_b_half`).  Naming a half that does
    not exist is an elaboration error in whatever consumes this, so the caller passes what the port
    declares rather than this assuming a pair.
    """
    return {f"{s}_{h}": f"{name}_{s}_{h}" for h in halves for s in _BRAM_SIGS}


def _port_halves(p) -> tuple[str, ...]:
    """Which halves of *p*'s bram pair exist, from the pragma the port itself carries."""
    from waveflow.hw.bram import bram_emits_b_half

    pragma = " ".join(p.pragmas)
    storage = next((t.split("=", 1)[1] for t in pragma.split() if t.startswith("storage_type=")),
                   "ram_1wnr")
    return _BRAM_HALVES if bram_emits_b_half(storage) else ("A",)


def _task_trace(task: TaskInst) -> dict:
    # `args` are the channel / boundary-port names this task is wired to, in signature order.  They
    # are what makes a component's OWN surface answerable -- "which streams does this component
    # touch" is otherwise only derivable by scanning every channel for a matching endpoint.
    #
    # `id` is the CONFIGURATION-QUALIFIED id, not the bare `task_fn`.  A measured span belongs to the
    # body at the template args it was synthesized with -- `config_id` says so, and says it is shared
    # "between the resource path and the timing path, so the two cannot drift on what counts as the
    # same configuration".  This side had drifted: it emitted `mem_w_stream_framed_done_task` while
    # the attached StreamTimingModel keyed itself `mem_w_stream_framed_done_task_64_8`, so
    # `collect_rtl` -- which matches the two by equality -- filed an EMPTY rtl corpus beside a full
    # pysim one, and the fit died on a headerless csv.  That is why mem_copy's RTL spans were
    # hand-typed constants: the automated path silently produced nothing.
    #
    # `body` keeps the bare name alongside it, so "look this component up by its task body" -- which
    # ComponentView documents and callers use -- still works without anyone having to know the
    # template args.  Two fields rather than one lossy field: the qualified id is what a measurement
    # is keyed by, the body is what a human names.
    from waveflow.calib.module_key import config_id
    return {"id": config_id(task),
            "body": task.task_fn,
            "inst": task.inst_name,
            "args": list(task.args),
            "signals": {p: f"{task.inst_name}_{p}" for p in _TASK_PINS}}


def _boundary_trace(ports: tuple[ExtPort, ...]) -> list[dict]:
    """Boundary ports, keyed the way the RTL names them.

    Note the asymmetry :class:`ExtPort` exists to record: an AXIS port keeps its own name
    (``s_cmd`` -> ``s_cmd_TVALID``) while an ``m_axi`` port is named after its BUNDLE
    (``m_in`` on ``gmem0`` -> ``m_axi_gmem0_ARVALID``).  Two ports sharing a bundle are therefore
    ONE entry here, carrying whichever directions they collectively use."""
    entries: list[dict] = []
    bundles: dict[str, set[str]] = {}          # insertion-ordered, so the output is deterministic
    bundle_ports: dict[str, list[str]] = {}    # bundle -> the port names folded into it

    for p in ports:
        if p.kind in ("axis_in", "axis_out"):
            entries.append({
                "id": p.name,
                "kind": p.kind,
                "ports": [p.name],
                "signals": {"tdata": f"{p.name}_TDATA",
                            "tvalid": f"{p.name}_TVALID",
                            "tready": f"{p.name}_TREADY",
                            # Optional: a plain hls::stream<ap_uint<W> > boundary port has no TLAST
                            # wire at all (mem_copy's s_cmd).  Named so a framed port still binds.
                            "tlast": f"{p.name}_TLAST"},
            })
        elif p.kind == "bram":
            # One entry per port, unlike `m_axi`: a bram interface is never bundled with another
            # (each is its own memory port pair), so the port name IS the id.
            # Only the halves the port actually emits: a trace manifest naming a net that is not
            # in the design binds to nothing, and a scan that finds nothing reads as "no problem".
            entries.append({"id": p.name, "kind": "bram", "ports": [p.name],
                            "signals": bram_port_signals(p.name, _port_halves(p))})
        elif p.kind in ("maxi_read", "maxi_write"):
            bundle = p.bundle or p.name
            bundles.setdefault(bundle, set()).add(
                "read" if p.kind == "maxi_read" else "write")
            bundle_ports.setdefault(bundle, []).append(p.name)

    for bundle, dirs in bundles.items():
        sigs: dict[str, str] = {}
        if "read" in dirs:
            sigs.update({s: f"m_axi_{bundle}_{s}" for s in _AXI_READ_SIGS})
        if "write" in dirs:
            sigs.update({s: f"m_axi_{bundle}_{s}" for s in _AXI_WRITE_SIGS})
        # `ports` recovers the port -> bundle mapping.  A task's args name the PORT (`m_in`) while
        # the RTL nets are named after the BUNDLE (`m_axi_gmem0_*`), and two ports can share one
        # bundle -- without this, a task arg cannot be resolved back to its boundary entry.
        entries.append({"id": bundle, "kind": "maxi", "ports": bundle_ports[bundle],
                        "directions": sorted(dirs), "signals": sigs})
    return entries


def _channel_trace(ch: IntChannel, tasks: tuple[TaskInst, ...]) -> dict:
    """One internal channel's nets, both ends.

    The two ends are not redundant: the write side shows when the producer offered a word, the read
    side when the consumer took it, and the gap between them is the channel's occupancy -- which is
    the quantity a latency model actually wants."""
    prod = tasks[ch.master_task].inst_name if ch.master_task is not None else None
    cons = tasks[ch.slave_task].inst_name if ch.slave_task is not None else None
    entry = {"id": ch.name, "kind": ch.kind, "width": ch.width,
             "producer": prod, "consumer": cons}

    if ch.kind == "sob":
        # A stream_of_blocks is a ping-pong block RAM plus a lock handshake, not a FIFO, so it has no
        # burst view.  Its events are the locks: each side's release pulse (`<inst>_<param>_write` /
        # `_read`, named after the task's PARAMETER) and its first access to the block (`_ce0`),
        # beside the buffer's own `<ch>_i_full_n` / `<ch>_t_empty_n` (Vitis 2025.1 RTL,
        # plans/systolic_characterization.md, Stage 0).  Optional roles: a trace that lacks them is
        # a design without block events, not a broken binding.
        def _param(t: int | None) -> str | None:
            if t is None or not tasks[t].params or ch.name not in tasks[t].args:
                return None
            return tasks[t].params[tasks[t].args.index(ch.name)]

        # A banked block (StreamOfBlocksIF.bank) is a ping-pong per bank, each with its own nets,
        # suffixed by its indices (`a_0_i_full_n`, `<inst>_a_blk_0_read`; Vitis 2025.1, the systolic
        # engine): the first bank's stand for the block.
        mp, sp, k = _param(ch.master_task), _param(ch.slave_task), ch.bank
        if prod is not None and mp is not None:
            entry["write"] = {"blk_release": f"{prod}_{mp}{k}_write",
                              "blk_ce0": f"{prod}_{mp}{k}_ce0",
                              "blk_full_n": f"{ch.name}{k}_i_full_n"}
        if cons is not None and sp is not None:
            entry["read"] = {"blk_release": f"{cons}_{sp}{k}_read",
                             "blk_ce0": f"{cons}_{sp}{k}_ce0",
                             "blk_empty_n": f"{ch.name}{k}_t_empty_n"}
        return entry

    entry["write"] = {"din": f"{prod}_{ch.name}_din",
                      "write": f"{prod}_{ch.name}_write",
                      "full_n": f"{ch.name}_full_n"}
    entry["read"] = {"dout": f"{ch.name}_dout",
                     "read": f"{cons}_{ch.name}_read",
                     "empty_n": f"{ch.name}_empty_n"}
    # The FIFO's own occupancy counters.  These are the only RELIABLE way to see backpressure: HLS
    # gates the write enable, so a task blocked on a full channel stalls its pipeline WITHOUT ever
    # asserting `write` -- a `write & !full_n` metric reads zero even while the producer is stuck.
    # Comparing `level` against `cap` is what actually located mem_copy's 30 cycles/job of blocking.
    entry["depth"] = {"level": f"{ch.name}_num_data_valid", "cap": f"{ch.name}_fifo_cap"}
    return entry


def _axis_port(name: str, width: int, kind: str = "axis_in", *, axi4s: bool = False,
               register_mode: str | None = None) -> ExtPort:
    """An AXIS boundary port.  *kind* (``axis_in``/``axis_out``) does not change the emitted C++ — a
    kernel's ``hls::stream&`` is the same either way — but it records the DIRECTION, which is what a
    testbench needs to know whether to model a master or a slave against it.

    *axi4s* DOES change the C++, and it is the one thing that decides whether the port has a **TLAST
    pin**.  The pragma is identical either way — ``axis`` describes the protocol; the **word type**
    decides the pins:

    ==================================  ===========================================================
    ``hls::stream<ap_uint<W> >``        TDATA/TVALID/TREADY, and nothing else
    ``hls::stream<axi4s_word<W> >``     the above **plus TLAST**, TKEEP and TSTRB
    ==================================  ===========================================================

    ``streamutils::axi4s_word<W>`` is ``ap_axis<W,0,0,0>``, and it has to be that rather than the
    plain ``{data, last}`` ``framed_word`` — **measured, 2026-08-31**.  A ``framed_word`` boundary
    port compiles, and Vitis packs the whole struct into one wide TDATA: at ``W=64`` the port came
    out ``[127:0] s_in_TDATA`` with no TLAST anywhere.  The side channels are a property of
    ``ap_axis``, not of having a ``last`` member.  (``framed_word`` remains right for an INTERNAL
    channel, where ``ap_axis`` is refused outright — HLS 214-208.)

    It is off by default because those pins are not free: they are wires someone has to connect in a
    block diagram, and every design in this repo that does not read the frame boundary is better
    without them.  See :attr:`waveflow.hw.interface.StreamIFSlave.boundary_tlast` for when to ask.
    """
    decl = (f"hls::stream<streamutils::axi4s_word<{width}> >& {name}" if axi4s
            else f"hls::stream<ap_uint<{width}> >& {name}")
    mode = f" register_mode={register_mode}" if register_mode is not None else ""
    return ExtPort(decl, (f"#pragma HLS INTERFACE axis port={name}{mode}",),
                   name=name, kind=kind, bundle=None, width=width, axi4s=axi4s, register_mode=register_mode)


def _maxi_port(name: str, width: int, *, const: bool, bundle: str = "gmem0",
               burst: bool = False) -> ExtPort:
    """An ``m_axi`` master port on *bundle* (one AXI bundle per distinct memory port — a composite
    with independent read/write memories places them on ``gmem0``/``gmem1``).  The read owner is
    ``const`` (the ``@port_read`` capability -> a stray write is a compile error); the write owner is
    plain.

    **``offset=off`` + ``stable``, on every pointer -- not ``offset=slave``.**  UG1399 (HLS Task
    Library) supports an ``m_axi`` pointer passed to an ``hls::task`` only as a ``stable`` argument
    with ``offset=off``.  With ``offset=slave`` Vitis 2025.1 still synthesizes it, but hands each task
    its pointer through a small FIFO of its own, refilled by one ``entry_proc`` that writes every such
    FIFO together; a task pops its FIFO each firing.  A reader that fires more often per job than the
    writer drains its FIFO while the writer's fills, the entry process blocks, and the pipeline stops
    -- at RTL only, after a number of jobs set by the FIFO depth (``interleaver_inband``: 6 jobs, then
    a hang; ``plans/maxi_pointer_fifo.md``).  ``stable`` alone does not remove the FIFOs (measured);
    ``offset=off`` does: no entry process, no pointer FIFOs, no ``s_axi_control`` slave.

    The cost is the relocatable base: the bus address is the command's word coordinate times the
    word size, from 0.  Every flow already ran that way -- the XSI testbenches and the system top
    pinned the base register to 0.

    *burst* (the endpoint's ``burst_maxi = True``): the port is an ``hls::burst_maxi<ap_uint<W> >``,
    passed by value, instead of a pointer -- the body issues ``read_request`` / ``write_request``
    ahead of the data, so bursts queue in the adapter and the port does not idle between them (the
    systolic engine's feeder, Vitis 2025.1).  Same interface pragmas, same RTL ports."""
    qual = "const " if const else ""
    pragmas = [f"#pragma HLS INTERFACE m_axi port={name} offset=off bundle={bundle} depth=8192",
               f"#pragma HLS stable variable={name}"]
    decl = (f"hls::burst_maxi<ap_uint<{width}> > {name}" if burst
            else f"{qual}ap_uint<{width}>* {name}")
    return ExtPort(decl, tuple(pragmas),
                   name=name, kind=("maxi_read" if const else "maxi_write"), bundle=bundle,
                   width=width)


def wrapper_name(top_name: str) -> str:
    """The wrapper module's name for kernel *top_name* — ``bram_access`` -> ``bram_access_top``.

    One artifact keeps the name it has: csynth names the kernel, and renaming it to make room for the
    wrapper would make every report, every ``.f`` entry and every waveform scope disagree with the
    tool that produced them.  The new artifact is the one that takes a new name, and ``_top`` says
    which layer it is.
    """
    return f"{top_name}_top"


def _bram_port(name: str, width: int, depth: int, *, latency: int, storage_type: str) -> ExtPort:
    """A ``mode=bram`` boundary port — the kernel's half of a memory that lives *outside* it.

    Two details here are load-bearing rather than stylistic, and both were measured
    (``plans/rtl_module.md``, "Notes carried in"):

    * **The array is SIZED, never a pointer.**  ``mode=bram`` on an *unsized* pointer parameter
      silently produces an ``ap_vld`` scalar port — no warning, no error, and the design elaborates
      against a memory that is not there.  Emitting ``ap_uint<W> name[DEPTH]`` is what makes the
      pragma take effect, so the depth is not decoration.
    * **``latency`` is not authored here.**  It is read from the memory's own Verilog
      (:func:`~waveflow.build.rtl_gen.rtl_read_latency`) and passed in, because a pragma latency
      that disagrees with the memory's read latency shifts every value by a cycle — silently.  One
      number, two halves; see ``docs/guide/comp_codegen/rtl_module.md``.

    * **``storage_type`` is not authored here either.**  It is
      :attr:`~waveflow.hw.bram.BramIFMaster.storage_type`, derived from the port's declared
      ``access``, and it enforces the invariant that **the wrapper wires ONE physical memory port
      per declared bram port, so the pragma must forbid Vitis from using two**.  A constant here
      was correct only while every port was unidirectional — for a read-write port ``ram_1wnr``
      lets Vitis reach II=1 by reading on port B while writing on port A, and the wrapper never
      wired that B half.  See :func:`~waveflow.hw.bram.bram_storage_type` for the measurement.
    """
    return ExtPort(f"ap_uint<{width}> {name}[{depth}]",
                   (f"#pragma HLS INTERFACE mode=bram port={name} storage_type={storage_type} "
                    f"latency={latency}",),
                   name=name, kind="bram", bundle=None, width=width)


# ---------------------------------------------------------------------------
# Internal-edge kinds — each knows how it lowers to a C++ channel declaration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StreamEdge:
    """A stream internal edge (the default) -> ``hls_thread_local hls::stream<ap_uint<W> >``.

    ``depth`` (optional) sets the FIFO depth via ``#pragma HLS STREAM`` — the only edge that needs it
    is the interleaver's ``p_words`` (P is loaded first and buffered whole while X fills the block, so
    the FIFO must hold ``>= n/LW`` words; this is exactly sob3's ``#pragma HLS STREAM ... depth=1024``).
    ``None`` uses the default depth-2 FIFO.  This is edge configuration, not a new codegen kind."""
    name: str
    master_ep: object
    slave_ep: object
    depth: int | None = None
    #: The channel's OWN word width, when it differs from the design's boundary word.
    #:
    #: Every composite before this one had a single width throughout, so ``decl(width)`` took the
    #: design's and that was right by coincidence rather than by rule.  An internal channel's width
    #: is a property of the **channel** — ``StreamIF`` already stores it, checked against both
    #: endpoints at bind — and a design whose internal edge is wider than its ports (a tagged sample
    #: on a 16-bit sample port) would otherwise have its tag silently truncated by the generated top.
    #: ``None`` keeps the old behaviour exactly.
    bitwidth: int | None = None

    def decl(self, width: int) -> str:
        w = width if self.bitwidth is None else int(self.bitwidth)
        line = f"hls_thread_local hls::stream<ap_uint<{w}> > {self.name};"
        if self.depth is not None and self.depth != DEFAULT_STREAM_DEPTH:
            # The HLS default IS DEFAULT_STREAM_DEPTH, so emitting a pragma for it would only churn
            # the generated C++ (and force a re-csynth) for identical RTL.  Emit only a non-default.
            line += f"\n    #pragma HLS STREAM variable={self.name} depth={self.depth}"
        return line


@dataclass(frozen=True)
class FramedEdge:
    """A **framed** internal edge -> ``hls_thread_local hls::stream<streamutils::framed_word<W> >``.

    Like :class:`StreamEdge`, but the channel word carries a per-beat packet boundary
    (``framed_word{data, last}``) so a consumer can relay an opaque packet it refuses to parse (a
    countless read needs a boundary, not a count).  ``ap_axis`` cannot be used on an internal FIFO
    (Vitis HLS 214-208), so the boundary rides on the ``framed_word`` struct instead; the real TLAST
    lives only on the top-level ``axi4s`` boundary ports.  See ``plans/memstream_inband.md``.

    Produced by ``derive_internal_edges`` for a ``StreamIF`` whose ``framed`` flag is set; a plain
    ``StreamIF`` still lowers to a :class:`StreamEdge`, so nothing existing changes."""
    name: str
    master_ep: object
    slave_ep: object
    depth: int | None = None
    #: The channel's own payload width, as :attr:`StreamEdge.bitwidth`: a framed link wider than the
    #: design's boundary (16 correlations a codeword between two stages on 64-bit ports) is declared at
    #: its own width, which is what the tasks' ``framed_word<W>`` template arguments already say.
    #: ``None`` keeps the old behaviour exactly.
    bitwidth: int | None = None

    def decl(self, width: int) -> str:
        w = width if self.bitwidth is None else int(self.bitwidth)
        line = (f"hls_thread_local hls::stream<streamutils::framed_word<{w}> > "
                f"{self.name};")
        if self.depth is not None and self.depth != DEFAULT_STREAM_DEPTH:
            # See StreamEdge.decl: the default depth is HLS's own, so no pragma for it (keeps the
            # generated C++ and its RTL byte-identical).
            line += f"\n    #pragma HLS STREAM variable={self.name} depth={self.depth}"
        return line


@dataclass(frozen=True)
class SobEdge:
    """A block (SOBIF) internal edge -> ``hls_thread_local hls::stream_of_blocks<T[N], 2>`` (the
    depth-2 ping-pong)."""
    name: str
    master_ep: object
    slave_ep: object
    elem_bw: int
    block_n: int
    depth: int = 2
    #: The block's C++ dimensions (``StreamOfBlocksIF.bank``); empty: one dimension of ``block_n``.
    shape: tuple[int, ...] = ()
    #: ``(dim, kind, factor)`` per ``#pragma HLS ARRAY_PARTITION`` on the channel (a bank each).
    partition: tuple = ()

    def decl(self, width: int) -> str:
        dims = "".join(f"[{d}]" for d in (self.shape or (self.block_n,)))
        line = (f"hls_thread_local hls::stream_of_blocks<ap_uint<{self.elem_bw}>{dims}, "
                f"{self.depth}> {self.name};")
        for dim, kind, factor in self.partition:
            extra = f" factor={factor}" if kind == "cyclic" else ""
            line += f"\n    #pragma HLS ARRAY_PARTITION variable={self.name} dim={dim} {kind}{extra}"
        return line


#: Returned by :func:`_declared_boundary_kind` when the endpoint's class declares nothing at all.
#: A distinct object rather than ``None``, because ``None`` is itself a DECLARATION -- "this type
#: under-specifies its port" -- and the two refusals are different diagnoses.
_KIND_NOT_DECLARED = object()


def _declared_boundary_kind(ep):
    """The endpoint class's ``boundary_kind``, or :data:`_KIND_NOT_DECLARED`.

    Read off the **class**, not the instance: ``_DirectionalMMIFMaster`` intercepts instance
    attribute access to police read/write capability, and a class-level read has nothing to do with
    that machinery.
    """
    return getattr(type(ep), "boundary_kind", _KIND_NOT_DECLARED)


def kind_of_endpoint(ep) -> str:
    """The boundary kind an endpoint lowers to — a **lookup of** ``ep.boundary_kind``.

    Endpoints own what they ARE; ``build/`` owns what is DONE with them.  The kind is declared as a
    class attribute on the endpoint (see
    :class:`~waveflow.hw.interface.InterfaceEndpoint` for the three-state contract), and this
    function reads it and applies the one piece of real logic there is: the two refusals.

    **This was an eight-branch ``isinstance`` chain, and the chain had a silent ordering
    dependency.**  ``RegMapMMIFSlave`` had to be tested before ``MMIFSlave``, and ``MMIFReadMaster``
    before ``MMIFMaster`` — subclass before base.  Reorder those lines and there is no error: an
    ``axilite_slave`` quietly lowers as ``mm_slave``, and the first symptom is RTL that does not
    match the design.  A class attribute has no such hazard, because inheritance resolves it: a
    subclass's own declaration wins, and a subclass that declares nothing inherits the right answer.
    Adding an endpoint type no longer means editing a chain in another package.

    Two refusals, and they are different diagnoses:

    * **not declared** — the endpoint is not a kernel boundary port at all (a ``BramIFSlave`` is the
      far end of a wrapper wire; a ``SobIFMaster`` is internal to a kernel).
    * **declared ``None``** — a bare :class:`~waveflow.hw.memif.MMIFMaster`.  It is legal hardware (a
      read+write ``m_axi`` lowers to a plain pointer with all channels), but it under-specifies:
      guessing a direction here is exactly the side-channel this design deletes, and guessing wrong
      emits a ``const`` pointer for a port that is written.

    ``BFM_DUALS`` and the port emitters stay in ``build/`` on purpose: *which C++ class drives this
    port from outside* is a fact about the testbench library, not about the endpoint.  The endpoint
    says ``axis_in``; the testbench decides that means ``AxisMaster``.
    """
    kind = _declared_boundary_kind(ep)
    if kind is _KIND_NOT_DECLARED:
        raise LoweringError(
            f"no boundary kind for endpoint type {type(ep).__name__}: it declares no "
            f"`boundary_kind`, so it is not a kernel boundary port. Declare one on the class if it "
            f"should be."
        )
    if kind is None:
        raise LoweringError(
            f"{type(ep).__name__} '{getattr(ep, 'name', '?')}' does not declare a direction, so its "
            f"pointer cannot be lowered (const + stable, or plain?). Construct it as an "
            f"MMIFReadMaster or MMIFWriteMaster — the direction is the type."
        )
    return kind


def _edge_name(comp, iface) -> str:
    """The C++ channel variable name for *iface*: its own name, minus the owner prefix and ``_if``.

    The interface is named ``f"{comp.name}_{edge}_if"`` by convention, so the edge name is already
    written down — it does not need restating in a parallel list.
    """
    name = iface.name
    prefix = f"{comp.name}_"
    if name.startswith(prefix):
        name = name[len(prefix):]
    if name.endswith("_if"):
        name = name[: -len("_if")]
    return name


def derive_internal_edges(comp) -> list:
    """The internal edges of *comp*, **derived from the interfaces it registered with ``add_if``**.

    ``add_if`` already "records the master↔slave connection so the composite codegen can lower it",
    which is the whole content of an edge: the two endpoints, the channel name, and how it lowers.
    So a composite that wires its children with ``add_if`` has already declared its edges, and a
    parallel ``internal_edges`` list could only restate them — or disagree with them.

    The lowering kind is the interface's TYPE, exactly as a boundary port's direction is its
    endpoint's type (:func:`kind_of_endpoint`): a :class:`~waveflow.hw.interface.StreamIF` is a FIFO,
    a :class:`~waveflow.hw.interface.StreamOfBlocksIF` is a ping-pong block channel whose element
    width and block length come from its ``element_type`` (the single source the SOBIF refactor made
    typed — restating them word-granularly on an edge is how the two drift apart).
    """
    from waveflow.hw.interface import StreamIF, StreamOfBlocksIF

    edges: list = []
    # EXPAND FIRST, THEN DISPATCH.  A composite interface is not a new kind of edge to add a case
    # for -- an AckedStreamIF is two FIFOs that a module wants to talk about as one thing, and in
    # C++ there is no acked stream at all.  `physical_interfaces()` returns `[self]` for everything
    # else, so this loop is unchanged for every interface that was already lowering.
    for iface in [phys for i in comp.interfaces.values() for phys in i.physical_interfaces()]:
        name = _edge_name(comp, iface)
        master = iface.endpoints.get("master")
        slave = iface.endpoints.get("slave")
        if master is None or slave is None:
            raise LoweringError(
                f"derive_internal_edges: interface {iface.name!r} on {type(comp).__name__} is not "
                f"bound on both sides (master={master!r}, slave={slave!r}) — an internal edge needs "
                f"both, so this is a wiring bug, not an edge.")
        if isinstance(iface, StreamOfBlocksIF):
            et = iface.element_type
            if et is None:
                raise LoweringError(
                    f"derive_internal_edges: SOBIF {iface.name!r} has no element_type, so its block "
                    f"width/length cannot be derived. Construct it with element_type=<DataArray>.")
            edges.append(SobEdge(name, master, slave, elem_bw=int(et.element_type.bitwidth),
                                 block_n=int(et.max_shape[0]), depth=int(iface.depth),
                                 shape=tuple(getattr(iface, "block_shape", ())),
                                 partition=tuple(getattr(iface, "block_partition", ()))))
        elif isinstance(iface, StreamIF):
            # A framed StreamIF lowers to a FramedEdge (framed_word FIFO, carries the packet
            # boundary); a plain one to a StreamEdge (ap_uint FIFO).  See plans/memstream_inband.md.
            # The channel's `depth` is single-source (pysim queue_size + this pragma).  `None` is
            # explicit-unbounded -- fine for pysim exploration, but a FIFO going to hardware must
            # have a depth, so reject it at the synthesis boundary rather than emit an unsized FIFO.
            depth = getattr(iface, "depth", DEFAULT_STREAM_DEPTH)
            if depth is None:
                raise LoweringError(
                    f"derive_internal_edges: internal channel {name!r} on {type(comp).__name__} has "
                    f"depth=None (explicit unbounded). An unbounded FIFO is not synthesizable — give "
                    f"the StreamIF a depth (default {DEFAULT_STREAM_DEPTH}), or keep it unbounded only "
                    f"for pysim exploration, not for codegen.")
            if getattr(iface, "framed", False):
                edges.append(FramedEdge(name, master, slave, depth=depth,
                                        bitwidth=getattr(iface, "bitwidth", None)))
            else:
                edges.append(StreamEdge(name, master, slave, depth=depth,
                                        bitwidth=getattr(iface, "bitwidth", None)))
        else:
            raise LoweringError(
                f"derive_internal_edges: no edge lowering for interface type "
                f"{type(iface).__name__} ({iface.name!r}). Add one here rather than hand-declaring "
                f"the edge, so every composite lowers the same way.")
    return edges


def hls_block(m) -> bool:
    """Whether *m* is a composite that offers its own generated **block function** (``kernel_block()``,
    a :class:`~waveflow.hw.mem_stream.KernelTask` naming it): a top holding *m* then calls that function
    once, and *m*'s channels and tasks live inside it (:func:`render_block`), rather than being
    flattened into the top.  Vitis 2025.1 keeps II = 1 across that call at no cost in latency or
    resources (``plans/ssr_fft_as_block.md`` Stage 0).  *m* as the top is unaffected: its own tasks are
    the top's."""
    return bool(getattr(m, "sub_comps", None)) and callable(getattr(m, "kernel_block", None))


def kernel_tasks(comp) -> list:
    """*comp*'s sub-tasks **flattened to leaves** — the list the generated top emits one task per.

    A generated top is a list of tasks joined by channels.  A design that *reuses* a composite —
    ``RfSampBufRx`` inside a signal-processing loop — reaches the generator as the leaves it is made
    of, not as the composite.  (A function holding its own ``hls_thread_local`` channels and tasks may
    be called from a free-running top with no loss -- measured, Vitis 2025.1,
    ``plans/ssr_fft_as_block.md`` Stage 0 -- and a composite that generates such a function is one
    entry here: :func:`hls_block`.)

    The flattening lives here rather than on
    :attr:`~waveflow.hw.hw_freerun.FreeRunMod.ordered_subcomps` because that property has a second
    reader with the opposite need: :func:`tb_top_spec` walks it to find the DUT *among* a testbench's
    children, and a flattening there would dissolve the node it is looking for.  One level for the
    graph, all levels for the kernel.

    Recursion needs no base case beyond the leaf rule: a leaf's ``ordered_subcomps`` is ``[self]``.
    A composite that offers a block function (:func:`hls_block`) is NOT descended into: it is one
    entry, called once.
    """
    out: list = []
    for sub in comp.ordered_subcomps:
        out += kernel_tasks(sub) if getattr(sub, "sub_comps", None) and not hls_block(sub) else [sub]
    return out


def _all_interfaces(comp) -> list:
    """*comp*'s own ``add_if`` interfaces plus those of any composite child, recursively.

    The peer of :func:`kernel_tasks`, and it has to exist for the same reason: once a reused
    sub-composite's tasks are flattened into the top, the channels joining *those* tasks are internal
    to the top too.  A boundary port is a child endpoint bound to no internal interface, so an
    interface this walk missed would turn a wired channel into a phantom boundary port — and the
    failure would surface as a boundary-name count mismatch far from its cause.
    """
    out = list(comp.interfaces.values())
    for child in comp.sub_comps.values():
        if getattr(child, "sub_comps", None) and not hls_block(child):     # a block keeps its own
            out += _all_interfaces(child)
    return out


def derive_boundary(comp, names) -> tuple[tuple[str, object], ...]:
    """Pair *names* with *comp*'s boundary endpoints, **derived from the component graph**.

    A boundary port is simply a child endpoint that is *not* bound to one of this composite's own
    internal interfaces — the graph already knows which those are, and in what order, because
    ``add_endpoint`` records every port on its owner (insertion-ordered, exactly as ``add_comp``
    records children).  So the endpoints and their order are derived; only the external *names* are
    the declarer's to say, and they must be, because local port names collide: both ``MemRStream``
    and ``MemWStream`` call their AXI port ``m_mem``, and the top needs ``m_in`` / ``m_out``.

    Order is significant — :func:`bundle_map` assigns ``gmem`` bundles in boundary order — and it is
    the walk order (children in ``add_comp`` order, ports in ``add_endpoint`` order).
    """
    # Both sides are taken in PHYSICAL terms, and they have to be the same terms or a composite
    # endpoint would look unwired: `child.endpoints` holds the composite (`to_player`), while the
    # interface holds it too -- but the *ports* the top needs are its two streams.  Expanding both
    # keeps the "bound to an internal interface" test an identity comparison, which is what makes it
    # cheap and exact.  `physical_endpoints()` is `[self]` for everything that is not a composite.
    # EXPAND THE INTERFACES TOO, not only the endpoints — for the reason `derive_internal_edges`
    # expands before it dispatches.  A composite interface whose channels do NOT all lower the same
    # way is the case this catches: a `LockedT2pMemIF` is two FIFOs *and* two `mode=bram` port pairs,
    # and only the FIFOs are internal.  Reading the composite's own `endpoints` instead would put its
    # memory ports in this set and make them vanish from the boundary — a kernel with no way to reach
    # its memory, and no error until the wrapper has nothing to join.
    internal = {id(phys) for iface in _all_interfaces(comp)
                for sub in iface.physical_interfaces()
                for ep in sub.endpoints.values() if ep is not None
                for phys in ep.physical_endpoints()}
    eps = [phys for child in kernel_tasks(comp)
           for ep in _task_endpoints(child)
           for phys in ep.physical_endpoints() if id(phys) not in internal]

    if len(names) != len(eps):
        got = ", ".join(getattr(e, "name", "?") for e in eps)
        raise LoweringError(
            f"{type(comp).__name__}.boundary names {len(names)} port(s) {tuple(names)!r} but the "
            f"graph has {len(eps)} unwired child endpoint(s): [{got}]. Every child endpoint not "
            f"bound to an internal interface is a boundary port, so either a name is missing or a "
            f"port was left unwired.")
    return tuple(zip(names, eps))


def _task_endpoints(child) -> list:
    """The endpoints of one entry of :func:`kernel_tasks`: a leaf's own, or a block's ports (its
    ``kernel_block()`` signature, which are its children's endpoints)."""
    if hls_block(child):
        return [getattr(child, a) for a in child.kernel_block().signature]
    return list(child.endpoints.values())


def _unpack_boundary(entry) -> tuple[str, object]:
    """A boundary entry is ``(name, endpoint)``. Nothing else is the declarer's to say.

    It used to be ``(name, ep, kind, bundle)``. Both extra fields are gone:

    * ``kind`` is the endpoint's TYPE (:func:`kind_of_endpoint`) — restating it could only disagree.
    * ``bundle`` is the assembler's allocation, and :func:`bundle_map` decides it by policy.

    Legacy 3- and 4-tuples are still accepted so old boundaries keep working, but a stated ``kind``
    must AGREE with the type, and a stated ``bundle`` must agree with the policy. Silently trusting a
    stated value is how a ``const`` pointer ends up on a port that gets written.
    """
    if len(entry) == 2:
        return entry[0], entry[1]
    name, ep = entry[0], entry[1]
    if len(entry) == 4:
        kind = entry[2]
        derived = kind_of_endpoint(ep)
        if kind != derived:
            raise LoweringError(
                f"boundary port '{name}' declares kind {kind!r} but its endpoint "
                f"({type(ep).__name__}) implies {derived!r}. The type is the source of truth — drop "
                f"the kind from the boundary entry, or construct the endpoint with the direction you "
                f"meant."
            )
    return name, ep


def bundle_map(boundary) -> dict[str, str]:
    """Assign an ``m_axi`` bundle to each memory port: **gmem0, gmem1, ... in declaration order.**

    A bundle is an allocation decision by whoever assembles the top, not a fact about the port — the
    same ``MemWStream.m_mem`` is ``gmem0`` standalone and ``gmem1`` inside ``MemCopy``. So it was the
    one field a boundary still had to state by hand. A policy deletes that field rather than
    relocating it, and unlike a hand-written value it cannot disagree with itself. It reproduces every
    value that was hand-written here (verified byte-identical).

    **The policy is one bundle per m_axi port**, so two ports CANNOT share a bundle. Nothing wants
    that today. If something ever does — sharing costs AXI ports and serialises the traffic, so it is
    a real design choice — it needs a way to be *asked for*, and that ask belongs on the assembler
    (which allocates), not back on the port. AXIS ports have no bundle; they are named for themselves.
    """
    n = 0
    out: dict[str, str] = {}
    for entry in boundary:
        name, ep = _unpack_boundary(entry)
        if kind_of_endpoint(ep) in ("maxi_read", "maxi_write"):
            out[name] = f"gmem{n}"
            n += 1
        if len(entry) == 4 and entry[3] is not None and out.get(name, None) != entry[3]:
            raise LoweringError(
                f"boundary port '{name}' declares bundle {entry[3]!r} but the assembler's policy "
                f"(gmem0, gmem1, ... in declaration order) gives {out.get(name)!r}. Drop the bundle "
                f"from the boundary entry; if the order is wrong, reorder the boundary."
            )
    return out


def _boundary_port(name: str, kind: str, width: int, bundle: str | None, ep=None, *,
                   framed: bool = False, register_mode: str | None = None) -> ExtPort:
    """Map one boundary (name, kind, bundle) to its :class:`ExtPort` (decl + interface pragmas).

    *bundle* comes from :func:`bundle_map` (the assembler's policy) for the m_axi kinds, and is
    ``None`` for AXIS. There is deliberately no per-kind default here: a default would be a second
    place that decides bundles, and the two could drift.

    *ep* is the endpoint itself, needed only by the ``bram`` kind — whose port is not a function of
    ``(name, kind, width)`` alone: its **size** is the accessor's array size and its **latency** is
    the bound memory's published number.  Passing the endpoint rather than three more scalars keeps
    those facts where they are declared; a caller that only wants a port's RTL prefix may omit it and
    is refused for ``bram``, which is correct — that caller is asking about a port the wrapper hides.
    """
    if kind in ("axis_in", "axis_out"):
        # The framing is the ENDPOINT's declaration, never a build-side default: a port that carries
        # TLAST does so because the design reads the frame boundary, which is a fact about the
        # design.  `getattr` with a default keeps every non-stream endpoint (and any third-party
        # one) working unchanged rather than needing the attribute added to it.
        # A kernel's framed port at a top (`KernelTask.framed`) carries TLAST too.
        return _axis_port(name, width, kind=kind,
                          axi4s=framed or bool(getattr(ep, "boundary_tlast", False)),
                          register_mode=register_mode)
    if kind in ("maxi_read", "maxi_write"):
        if bundle is None:
            raise LoweringError(f"_boundary_port: m_axi port {name!r} has no bundle (see bundle_map)")
        return _maxi_port(name, width, const=(kind == "maxi_read"), bundle=bundle,
                          burst=bool(getattr(ep, "burst_maxi", False)))
    if kind == "bram":
        if ep is None:
            raise LoweringError(
                f"_boundary_port: bram port {name!r} needs its endpoint — the array size and the "
                f"latency come from the port and the memory it is wired to, never from a default."
            )
        return _bram_port(name, int(ep.bitwidth), int(ep.nelem), latency=int(ep.read_latency),
                          storage_type=str(ep.storage_type))
    raise LoweringError(f"composite_top_spec: unknown boundary kind {kind!r} for port {name!r}")


def _check_boundary_depth(comp, name: str, ep) -> None:
    """Refuse a declared FIFO depth on a **boundary** port — Vitis cannot honour it.

    ``StreamIF.depth`` is documented as *"a physical property, single-source for both backends"*.
    That is true of an **internal** edge, which lowers to ``#pragma HLS STREAM depth=N``.  It is
    **false at a boundary port**, and measured to be false: a top-level argument gets the HLS default
    of 2 whatever is declared, and Vitis says so —

        WARNING: [HLS 214-387] Ignore depth setting for top argument 's_in'
        WARNING: [HLS 214-191] The stream pragma on function argument, in 'call' is unsupported

    Worse, in one pragma placement it says *nothing at all* and silently ignores the request.  So the
    declaration cannot be honoured and cannot be relied on to complain, which leaves pysim modelling
    a queue the hardware does not have — the exact gap that hid an ADC dropping 72 of 512 words while
    pysim reported a clean run.

    Refused rather than warned: a depth that is silently 2 is worse than no depth, because the number
    in the Python reads like a fact.  A design that needs deeper buffering at the boundary must put a
    real FIFO *inside* the kernel, where a depth pragma does work.
    """
    from waveflow.hw.interface import DEFAULT_STREAM_DEPTH, StreamIF

    iface = getattr(ep, "interface", None)
    if not isinstance(iface, StreamIF):
        return
    depth = getattr(iface, "depth", None)
    if depth is None or int(depth) == DEFAULT_STREAM_DEPTH:
        return
    raise LoweringError(
        f"{type(comp).__name__}: boundary port '{name}' is on interface '{iface.name}', which "
        f"declares depth={int(depth)} — but a top-level argument cannot carry a FIFO depth. Vitis "
        f"ignores it (HLS 214-387 / 214-191) and the RTL gets the default of "
        f"{DEFAULT_STREAM_DEPTH}, so the declaration would make pysim model a queue the hardware "
        f"does not have. Drop the depth (the boundary is {DEFAULT_STREAM_DEPTH} deep, and pysim "
        f"should say so), or buffer inside the kernel where a depth pragma is honoured."
    )


def _int_channel(edge, width: int, ep_task: dict[int, int]) -> IntChannel:
    """Lower one internal edge to an :class:`IntChannel`.

    The kind is the edge's TYPE, exactly as ``derive_internal_edges`` derives the edge from the
    interface's type -- no table, no flag to keep in sync.  ``width`` is the payload ``W``: a
    ``framed`` channel's RTL net is one bit wider (``last`` on top, see
    :func:`waveflow.utils.vcd.split_framed_word`), and a ``sob`` channel carries its own element
    width."""
    bank = ""
    if isinstance(edge, SobEdge):
        kind, payload = "sob", edge.elem_bw
        # one index per partitioned dimension -- but a dimension of one element is one bank, and
        # Vitis gives it no index (2025.1: the systolic engine's B block at C = LW, ``b_blk_0_read``)
        bank = "".join("_0" for dim, kind_, _f in edge.partition
                       if not (kind_ == "complete" and edge.shape and int(edge.shape[dim - 1]) == 1))
    elif isinstance(edge, FramedEdge):
        kind, payload = "framed", (width if edge.bitwidth is None else int(edge.bitwidth))
    else:
        # The channel's own width when it has one -- see StreamEdge.bitwidth.  This number is read
        # back by the VCD tooling to split a trace, so it has to be the width the RTL net actually
        # is, not the width the design's ports happen to be.
        kind, payload = "stream", (width if edge.bitwidth is None else int(edge.bitwidth))
    return IntChannel(
        decl=edge.decl(width),
        name=edge.name,
        kind=kind,
        width=payload,
        master_task=ep_task.get(id(edge.master_ep)),
        slave_task=ep_task.get(id(edge.slave_ep)),
        bank=bank,
    )


def _kernel_task_of(sub, comp):
    """*sub*'s ``kernel_task()`` descriptor, or a :class:`LoweringError` naming the missing hook.

    ``kernel_task()`` is the realization hook of a module **inside** the cut: it says *"here is my
    pre-written ``hls::task`` body"* (or, for a generated leaf, is derived from the module itself).
    A module that does not declare one has no body to place in a top, and that is a *verdict* about
    this (module, cut) pair, not a bug — so it must read as one.  Without this the walk raised a bare
    ``AttributeError``, which :func:`~waveflow.build.codegen_check.check` correctly refuses to swallow.

    The message names the peer hook when it is present, because that is the actual diagnosis: a
    module carrying only ``bfm_model()`` is not un-realizable, it is realized on the *other* side of
    the cut.  See ``plans/design_cut.md``.
    """
    if hls_block(sub):
        return sub.kernel_block()
    kt = getattr(sub, "kernel_task", None)
    if kt is None:
        outside = " It does declare bfm_model(), which is the realization hook for a module " \
                  "OUTSIDE the cut (an XSI testbench model) — so it belongs beside the top, not " \
                  "inside it." if declares_hook(sub, "bfm_model") else ""
        raise LoweringError(
            f"composite_top_spec: {type(sub).__name__} (a child of {type(comp).__name__}) declares "
            f"no kernel_task() hook, so it has no hls::task body to instantiate inside the top."
            f"{outside}"
        )
    return kt()


def composite_top_spec(comp, width: int = DEFAULT_MEM_DW, *,
                       port_widths: dict[str, int] | None = None) -> TopSpec:
    """Derive the composite :class:`TopSpec` from *comp*'s component/interface graph.

    Reads four things off the built parent, nothing hand-written per top:

    1. ``comp.internal_edges`` -> one :class:`IntChannel` per edge (its ``hls_thread_local`` decl —
       an ``hls::stream`` for a :class:`StreamEdge`, an ``hls::stream_of_blocks`` for a
       :class:`SobEdge` — plus the name, kind, width and the producer/consumer task it connects),
       and a map *endpoint -> edge name* (both the master and slave side resolve to the same name).
    2. ``comp.boundary`` -> the external ports (AXIS / ``m_axi`` bundles) and a map
       *endpoint -> top-port name*.
    3. ``comp.ordered_subcomps`` -> one ``hls::task`` per active child; each child's
       :meth:`~waveflow.hw.mem_stream.KernelTask` signature (endpoint attr names) is resolved through
       the two maps above to concrete call args, and its ``template_args`` are baked in.
    4. Optional ``comp.cmd_headers`` / ``comp.extra_includes`` -> extra ``#include``s for the top.

    Because the args and channel decls come from the graph, the standalone kernel (one node, no
    edges), the memcpy composite (stream edges), and the SOBIF toy (a block edge) all fall out of this
    *same* generator.

    *port_widths* overrides *width* for the named AXIS boundary ports, for a design whose ports do not
    share one word width -- ``VitisFft``'s output word is wider than its input, because the FFT's
    output format grows with ``log2 L``.  It is opt-in rather than read off every endpoint's
    ``bitwidth`` because existing designs declare endpoints narrower than the design width (credit
    ports at 16 bits on a 64-bit design) and are gated on exact RTL cycle counts for the top as it is
    emitted today.  A name that is not an AXIS boundary port is refused."""
    port_widths = dict(port_widths or {})
    ep_arg: dict[int, str] = {}

    # Two identical stateful blocks would be one C++ function sharing its statics: number them into
    # copies first (or refuse), so every task below names a function of its own.
    from waveflow.build.hls_copies import assign_hls_copies
    if getattr(comp, "sub_comps", None):
        assign_hls_copies(comp)

    seen: dict[str, object] = {}
    for edge in comp.internal_edges:
        # Two channels with one name would emit two declarations of the same C++ variable and wire
        # the second channel's tasks to the first.  It is a real hazard once a top reuses a module
        # twice (both instances name their channels the same), so it is refused rather than left to
        # surface as a compiler redeclaration with no hint of which edges collided.
        if edge.name in seen:
            raise LoweringError(
                f"composite_top_spec: {type(comp).__name__} has two internal channels named "
                f"{edge.name!r} ({seen[edge.name]} and {edge}). A channel name is the C++ variable "
                f"name, so the two would collapse into one and silently join the wrong tasks. If "
                f"they come from two instances of the same sub-module, the hoist should be "
                f"qualifying them by child name — see FreeRunMod.internal_edges.")
        seen[edge.name] = edge
        ep_arg[id(edge.master_ep)] = edge.name
        ep_arg[id(edge.slave_ep)] = edge.name

    # The endpoints of the kernels' framed ports: such a port is TLAST-carrying wherever it lands.
    framed_eps: set[int] = set()
    for sub in kernel_tasks(comp):
        for attr in _kernel_task_of(sub, comp).framed:
            framed_eps.update(id(p) for p in getattr(sub, attr).physical_endpoints())

    ports: list[ExtPort] = []
    bundles = bundle_map(comp.boundary)
    reg_modes = rtl_joined_register_modes(comp)
    for entry in comp.boundary:
        name, ep = _unpack_boundary(entry)
        bundle = bundles.get(name)
        ep_arg[id(ep)] = name
        _check_boundary_depth(comp, name, ep)
        kind = kind_of_endpoint(ep)
        w = width
        if (getattr(comp, "endpoint_port_widths", False) and kind in ("axis_in", "axis_out")
                and getattr(ep, "bitwidth", None)):
            w = int(ep.bitwidth)
        if name in port_widths:
            if kind not in ("axis_in", "axis_out"):
                raise LoweringError(
                    f"composite_top_spec: port_widths names {name!r}, a {kind} port; only AXIS "
                    f"boundary ports take a per-port width.")
            w = int(port_widths.pop(name))
        ports.append(_boundary_port(name, kind, w, bundle, ep, framed=id(ep) in framed_eps,
                                    register_mode=reg_modes.get(id(ep))))
    if port_widths:
        raise LoweringError(
            f"composite_top_spec: port_widths names {sorted(port_widths)}, which are not boundary "
            f"ports of {type(comp).__name__}.")

    # Tasks are built before channels so a channel can record WHICH task drives it: the producer
    # and consumer task indices are what turn a channel name into RTL net names
    # (`<producer_inst>_<ch>_write`), and only this loop knows which endpoint belongs to which task.
    tasks: list[TaskInst] = []
    ep_task: dict[int, int] = {}
    for sub in kernel_tasks(comp):
        kt = _kernel_task_of(sub, comp)
        args: list[str] = []
        for attr in kt.signature:
            # A composite endpoint occupies ONE name in the signature and SEVERAL arguments in the
            # C++, spliced in here in `physical_endpoints()` order.  That is why a hand-written body
            # must keep such a pair adjacent: the alternative is a second naming scheme
            # (`"to_player.ack"`) that only this resolver would understand.
            for phys in getattr(sub, attr).physical_endpoints():
                arg = ep_arg.get(id(phys))
                if arg is None:
                    raise LoweringError(
                        f"composite_top_spec: {type(sub).__name__}.{attr} (physical channel "
                        f"{getattr(phys, 'name', '?')!r}) is not wired to any internal edge or "
                        f"boundary port of {type(comp).__name__} — cannot resolve its task arg")
                args.append(arg)
                ep_task[id(phys)] = len(tasks)
        # A framed port's word type: axi4s_word at the top's port, framed_word on an internal FIFO.
        boundary = {p.name: p for p in ports}
        word_types = []
        for attr in kt.framed:
            (phys,) = getattr(sub, attr).physical_endpoints()
            arg = ep_arg[id(phys)]
            if arg in boundary:
                word_types.append(f"streamutils::axi4s_word<{boundary[arg].width}>")
            else:
                w = int(getattr(phys, "bitwidth", width))
                word_types.append(f"streamutils::framed_word<{w}>")
        tasks.append(TaskInst(kt.task_fn, tuple(kt.template_args), tuple(args), kt.header,
                              tuple(word_types), params=tuple(kt.signature), call=hls_block(sub)))

    channels = tuple(_int_channel(edge, width, ep_task) for edge in comp.internal_edges)

    # A graph with RTL modules beside the kernel is elaborated as its WRAPPER, not as the kernel.
    # Derived here rather than declared, so a design cannot end up with a wrapper the ports header
    # does not know about: one registry decides both.
    from waveflow.hw.hw_module import kernel_name

    return TopSpec(
        top_name=kernel_name(comp),
        ports=tuple(ports),
        tasks=tuple(tasks),
        cmd_headers=tuple(getattr(comp, "cmd_headers", ())),
        channels=channels,
        extra_includes=tuple(getattr(comp, "extra_includes", ())),
        prelude_includes=_prelude_includes(comp),
        rtl_top=(wrapper_name(kernel_name(comp))
                 if getattr(comp, "rtl_mods", None) else None),
        joined=rtl_joined_ports(comp),
    )


def rtl_joined_eps(comp) -> set[int]:
    """The ids of *comp*'s endpoints on a **stream** wrapper wire (``add_rtl_if``): the kernel-side
    ends of the streams joining it to hand-written RTL beside it.  A ``bram`` wire is not counted
    here -- its port is kind ``bram`` and every consumer already skips it by kind."""
    from waveflow.hw.interface import StreamIF

    out: set[int] = set()
    for iface in (getattr(comp, "rtl_ifs", None) or {}).values():
        if isinstance(iface, StreamIF):
            out.update(id(ep) for ep in iface.endpoints.values())
    return out


def rtl_joined_register_modes(comp) -> dict[int, str]:
    """The ``register_mode`` of each kernel-side endpoint of a stream wrapper wire whose
    :meth:`~waveflow.hw.hw_module.HwModule.add_rtl_if` named one, by endpoint id; ``{}`` for a design
    with none (every design before them: its ports render as they did)."""
    modes = getattr(comp, "rtl_if_register_modes", None) or {}
    if not modes:
        return {}
    ifs = getattr(comp, "rtl_ifs", None) or {}
    return {id(ep): mode for name, mode in modes.items() for ep in ifs[name].endpoints.values()}


def rtl_joined_ports(comp) -> tuple[str, ...]:
    """The names of *comp*'s boundary ports joined to RTL by a stream (:func:`rtl_joined_eps`), in
    boundary order; ``()`` for a design with none."""
    joined = rtl_joined_eps(comp)
    if not joined:
        return ()
    names = []
    for entry in comp.boundary:
        name, ep = _unpack_boundary(entry)
        if id(ep) in joined:
            names.append(name)
    return tuple(names)


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def _prelude_includes(comp) -> tuple[str, ...]:
    """The ``prelude_includes`` every module of *comp*'s graph declares, in order, without repeats: a
    configuring header must precede the top's first vendor include whichever module needs it."""
    out: list[str] = []

    def visit(m) -> None:
        for h in getattr(m, "prelude_includes", ()) or ():
            if h not in out:
                out.append(h)
        for child in getattr(m, "sub_comps", {}).values():
            visit(child)

    visit(comp)
    return tuple(out)


def render_top(spec: TopSpec) -> str:
    """Emit the generated free-running ``ap_ctrl_none`` ``hls::task`` top .cpp for *spec*.

    Iterates *spec.ports* (external boundary), *spec.internal_streams* (``hls_thread_local`` FIFOs —
    empty for a standalone kernel), and *spec.tasks* (``hls::task`` instances at a baked concrete
    width).  No ``#define MEM_DW`` and no ``while`` — the width is a template argument and the
    ``hls::task`` runtime re-fires each single-firing body."""
    task_headers = tuple(dict.fromkeys(t.header for t in spec.tasks))  # unique, order-preserving
    includes = ["hls_task.h", "hls_stream.h"]
    lines = [
        f"// {spec.top_name}.cpp — GENERATED by waveflow (build/composite_gen.py::render_top).",
        "// DO NOT EDIT: regenerate instead.  Free-running (ap_ctrl_none) hls::task top, derived from",
        "// the component/interface graph — ports, pragmas, channels, one task per active child.",
        "// The task BODIES instantiated below are separate artifacts and are not generated here.",
        "// Verify via XSI — ap_ctrl_none Vitis cosim is unreliable.",
    ]
    lines += [f'#include "{h}"' for h in spec.prelude_includes]
    lines += [f'#include "{h}"' for h in includes]
    lines.append("#include <ap_int.h>")
    lines.append('#include "memmgr.hpp"')
    # A side-channel boundary port's type IS streamutils::axi4s_word, so the header that defines it
    # is not optional and is not the design's to remember: derived from the ports, like the pragmas.
    # (`extra_includes` may name it too; dict.fromkeys below is not applied here, so the guard is.)
    if any(p.axi4s for p in spec.ports) and "streamutils_hls.h" not in spec.extra_includes:
        lines.append('#include "streamutils_hls.h"')
    if any(p.decl.startswith("hls::burst_maxi<") for p in spec.ports):
        lines.append('#include "hls_burst_maxi.h"')
    lines += [f'#include "{h}"' for h in spec.extra_includes]   # e.g. hls_streamofblocks.h (SOBIF)
    lines += [f'#include "{h}"' for h in spec.cmd_headers]
    lines += [f'#include "{h}"' for h in task_headers]
    lines.append("")

    port_decls = ",\n".join(f"    {p.decl}" for p in spec.ports)
    lines.append(f"void {spec.top_name}(")
    lines.append(port_decls)
    lines.append(") {")
    for p in spec.ports:
        lines += list(p.pragmas)
    lines.append("#pragma HLS INTERFACE ap_ctrl_none port=return")
    lines += _body_lines(spec)
    lines.append("}")
    return "\n".join(lines) + "\n"


def _body_lines(spec: TopSpec) -> list[str]:
    """A top's body (or a block's): its channels, then one ``hls::task`` per task -- or one call per
    block (:attr:`TaskInst.call`)."""
    lines = [f"    {s}" for s in spec.internal_streams]       # empty for a standalone kernel
    for i, t in enumerate(spec.tasks):
        call_args = ", ".join(t.args)
        # A body with no template args is a plain function: `f<>` is a compile error on a
        # non-template, so the brackets appear only when there is something to put in them.
        # (Reachable since a GENERATED task body bakes its width when the endpoints were built
        # from an already-int()'d HwParam — nothing stays symbolic to template on.)
        targs = ", ".join([*(str(a) for a in t.template_args), *t.word_types])
        fn = f"{t.task_fn}<{targs}>" if targs else t.task_fn
        if t.call:
            lines.append(f"    {fn}({call_args});")
        else:
            lines.append(f"    hls_thread_local hls::task t{i}({fn}, {call_args});")
    return lines


def render_block(spec: TopSpec, fn: str) -> str:
    """A composite's **block function** *fn*, as a header: the body :func:`render_top` would give its
    top -- the same channels and tasks -- with the top's ports as plain stream parameters and no
    interface pragmas.  A top holding the composite calls it once (:func:`hls_block`).

    Only plain AXI-Stream ports: a framed port's word type depends on where the block sits (an
    ``axi4s_word`` at a top's port, a ``framed_word`` on a channel), and no block offers one yet."""
    bad = [p.name for p in spec.ports if p.kind not in ("axis_in", "axis_out") or p.axi4s]
    if bad:
        raise LoweringError(
            f"render_block: {fn} has ports {bad} that are not plain AXI-Stream; a block function takes "
            f"plain hls::stream ports only.")
    guard = f"WAVEFLOW_{fn.upper()}_H"
    lines = [f"#ifndef {guard}", f"#define {guard}",
             f"// {fn} -- GENERATED by waveflow (build/composite_gen.py::render_block).  DO NOT EDIT.",
             "// A block's channels and tasks in one function: a top calls it once.",
             '#include "hls_task.h"', '#include "hls_stream.h"', "#include <ap_int.h>"]
    lines += [f'#include "{h}"' for h in spec.extra_includes]
    lines += [f'#include "{h}"' for h in spec.cmd_headers]
    lines += [f'#include "{h}"' for h in dict.fromkeys(t.header for t in spec.tasks)]
    lines += ["", f"static void {fn}({', '.join(p.decl for p in spec.ports)}) {{"]
    lines += _body_lines(spec)
    lines += ["}", "", f"#endif  // {guard}", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Testbench graph -> XSI model resolution
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BfmDual:
    """What a testbench must present against a DUT boundary port of one kind — its **dual**.

    A testbench port is never free: it is the *opposite role* of the DUT port it faces.  The DUT
    drives an AXIS output, so the TB answers as a slave; the DUT is the ``m_axi`` master, so the TB
    supplies the missing memory slave.  This records that pairing once, per ``(protocol, role)``.

    * ``protocol`` / ``role`` — the pair, spelled out.  They exist so a *missing* entry can be
      reported as "no BFM presents the **slave** role of **AXI4-Lite**" rather than as a ``KeyError``
      on a kind string.
    * ``model`` — the C++ class in :mod:`waveflow.build.xsi`, or ``None`` when no model drives this
      kind.  ``needs_model`` says which of the two ``None`` means.
    * ``needs_model`` — whether a testbench port is owed here **at all**.  ``True`` with
      ``model=None`` is a **known gap**: the protocol and role are real and nothing implements them
      yet, so a DUT with such a port cannot be XSI-lowered and should hear that.  ``False`` is
      **by design**: the port's counterpart is not a BFM, so there is nothing missing and nothing to
      implement.  A single ``None`` could not carry both — *"needs a model, none exists"* and
      *"needs no model at all"* are different answers, and only the first is a hole.
    * ``participant_declares`` — whether the *participant* picks the concrete class.

    On that last field, which is the one asymmetry in the table.  For AXI-Stream the role still fixes
    the direction, but which specialization plays it is the participant's to say: a source is an
    ``AxisMaster``, a sink an ``AxisSlave``, and a peer whose *protocol behaviour* differs (one that
    never backpressures, say) is a third class in the same role.  For ``m_axi`` there is nothing to
    choose — a memory does not get to decide whether it is read or written; the DUT's port kind
    decides, and the participant supplies only the arena.
    """
    protocol: str
    role: str
    model: str | None
    participant_declares: bool = False
    needs_model: bool = True


#: **The** protocol × role table: which BFM serves a DUT boundary port of each kind.
#:
#: Lifted out of a two-entry ``_SLAVE_FOR_KIND`` dict whose AXIS rows were *implicit* — they lived in
#: whatever class each participant happened to declare, so "which duals exist?" had no single answer
#: and a kind with no dual surfaced as a ``KeyError`` rather than as a named gap.
#:
#: Keys are :func:`kind_of_endpoint`'s vocabulary, so this table and the boundary-port lowering cannot
#: disagree about what kinds there are.  See ``docs/guide/build/bfm.md``.
BFM_DUALS: dict[str, BfmDual] = {
    "axis_in":       BfmDual("AXI4-Stream", "master", "AxisMaster", participant_declares=True),
    "axis_out":      BfmDual("AXI4-Stream", "slave", "AxisSlave", participant_declares=True),
    "maxi_read":     BfmDual("AXI4-MM", "read slave", "AxiMmReadSlave"),
    "maxi_write":    BfmDual("AXI4-MM", "write slave", "AxiMmWriteSlave"),
    # A DUT port that is an AXI-MM *slave* -- a system top's crossbar SI, reached by a host
    # (plans/xsi_system_top.md S1).  The testbench masters the bus into it with `AxiMmMaster`, which
    # carries both directions on one port; a host program's queue / register endpoints
    # (`xsi_mm_host.h`) issue their reads and writes through it.  Once "none is planned" -- stale since
    # the mm_fir and markov gates drove their system tops this way.
    "mm_slave":      BfmDual("AXI4-MM", "master", "AxiMmMaster"),
    # A DUT's interrupt OUTPUT (an `IrqIFSource` crossing the cut -- a queue view's `irq`): a one-bit
    # level the testbench samples every cycle.  `IrqPin` (`xsi_mm_host.h`) is the C++ end of an
    # `IrqIF`, as `IrqIFSink` is the pysim end.
    "irq_out":       BfmDual("interrupt", "sampler", "IrqPin"),
    # The other direction -- a DUT that TAKES an interrupt (an `IrqIFSink` inside the cut) -- would
    # need a model that drives the line.  None does: no design has one.  A hole, recorded as a row.
    "irq_in":        BfmDual("interrupt", "driver", None),
    # THE KNOWN GAP.  A regmap / HostActivated DUT presents an AXI4-Lite control slave, and no model
    # in waveflow/build/xsi/ answers it — so such a DUT cannot be XSI-lowered at all today.  Recorded
    # here, as a row with no model, rather than in prose: "which duals exist" is one lookup, and the
    # hole is part of the answer.  Deferred to plans/design_cut.md S7.
    "axilite_slave": BfmDual("AXI4-Lite", "master", None),
    # NOT A GAP — the only row where `model=None` means "none is owed".  A `mode=bram` port's
    # counterpart is the WRAPPER, which joins it to a memory compiled into the simulation beside the
    # kernel (`bram_t2p.v`, visible in `rtl_<top>.f`).  There is no second implementation for a BFM
    # to be, which is the argument that a hand-written memory is *more* verifiable than an emulated
    # one; if a BRAM port ever did need a model, the wrapper would be the thing that is wrong.
    #
    # The row exists because `bram` was ABSENT from this table while `mm_slave` and `axilite_slave`
    # recorded their holes as rows -- so "which kinds have duals?" had two answers, one of them a
    # `continue` in a walk 900 lines away.  Now every kind `kind_of_endpoint` can produce has a row,
    # and the table says which of them are holes.
    "bram":          BfmDual("BRAM", "wrapper-joined memory", None, needs_model=False),
}


def bfm_dual_class(kind: str, declared: str | None) -> str:
    """The C++ BFM class for a DUT boundary port of *kind*, given the participant's *declared* class.

    The one place the choice is made.  Raises a :class:`~waveflow.build.hwcodegen.LoweringError`
    naming the protocol and the role when there is no dual — which is what turns "this design cannot
    be XSI-lowered" from a ``KeyError`` into an answer.
    """
    dual = BFM_DUALS.get(kind)
    if dual is None:
        raise LoweringError(
            f"no BFM dual is registered for boundary kind {kind!r}, so nothing can drive or answer a "
            f"DUT port of that kind. Add a row to composite_gen.BFM_DUALS naming the protocol, the "
            f"role the testbench must present, and the model that implements it. Registered kinds: "
            f"{sorted(BFM_DUALS)}."
        )
    if dual.model is None and not dual.needs_model:
        raise LoweringError(
            f"boundary kind {kind!r} needs no BFM: its counterpart is the {dual.role}, not a model, "
            f"so asking for one means a walk reached a port it should have skipped. This is not a "
            f"gap in the BFM library — see composite_gen.BFM_DUALS."
        )
    if dual.model is None:
        raise LoweringError(
            f"no BFM implements the {dual.role} role of {dual.protocol} (boundary kind {kind!r}), so "
            f"a DUT exposing such a port cannot be driven at RTL. This is a known gap, recorded in "
            f"composite_gen.BFM_DUALS; see plans/design_cut.md S7."
        )
    if dual.participant_declares and declared is not None:
        return declared
    return dual.model


@dataclass(frozen=True)
class BfmInst:
    """One model construction in the generated testbench.

    Two shapes, and which one applies is decided by :attr:`channel`:

    * a **boundary** model — ``<cls> <name>(sim.dut(), ports::<name>, <args>);`` — binds RTL pins;
    * a **peer** model — ``<cls> <name>(<channel>, <args>);`` — binds a
      :class:`ChannelInst` instead, because the port it would otherwise drive does not exist: both
      ends of its edge lie outside the cut.

    ...and a model may be **both at once**: a converter binds RTL pins on its fabric side and a
    channel on its RF side, in one object.  Which is why the leading arguments are *resolved* into
    :attr:`binds` rather than derived from a flag at render time.
    """
    cls: str
    name: str
    xsi_prefix: str                  # the RTL port prefix this model drives ("" for a peer model)
    args: tuple[str, ...] = ()       # extra C++ args after the resolved binds
    #: Init-time config to emit after construction as ``<name>.<field> = <expr>;`` -- one entry per
    #: DynParam the participant carries (field name, rendered C++ initializer).
    dyn_params: tuple[tuple[str, str], ...] = ()
    #: The first :class:`ChannelInst` variable this model binds, or ``None``.  **Informational** —
    #: rendering reads :attr:`binds`.  Kept because "does this model touch a behavioral edge?" is a
    #: question about the graph that callers ask, and recovering it from ``binds`` would mean
    #: pattern-matching C++ text.
    channel: str | None = None
    #: The leading constructor arguments, already resolved against the graph and in declaration
    #: order: ``("sim.dut()", "<ns>::<port>")`` per boundary port, one channel variable per edge
    #: port, concatenated across :attr:`BfmModel.ports`.  ``args`` follows.
    #:
    #: Resolved here rather than reconstructed by the renderer because the mapping is a property of
    #: the **graph**, which the renderer does not have: a model spanning two sides of the cut has no
    #: single rule the emitter could apply from the model's name alone.
    binds: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChannelInst:
    """One channel construction in the generated testbench: ``<cls> <name>(<args>);``

    The edge-side counterpart of :class:`BfmInst`, and it takes no ``sim.dut()`` because it binds no
    RTL: a behavioral edge sits *between two models*.  Declared before both of its peers, which is
    what puts its ``sample()`` first in every phase sweep and therefore makes the transfer
    order-independent — see ``waveflow/build/xsi/xsi_channel.h``.
    """
    cls: str
    name: str
    args: tuple[str, ...] = ()
    dyn_params: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class TbSpec:
    """A generated XSI testbench harness, derived from a testbench composite's graph."""
    top_name: str                      # the DUT's top name (-> DESIGN_DLL, ports header)
    #: (cls, name, ctor-args, dyn_params) — e.g. the FlatMemory arena two m_axi bundles share.  Its
    #: DynParams (load_segs/dump_segs) attach here, not to the per-bundle models, so they emit once.
    shared: tuple[tuple[str, str, tuple[str, ...], tuple[tuple[str, str], ...]], ...] = ()
    models: tuple[BfmInst, ...] = ()
    #: Behavioral edges — one per TB interface with **neither** endpoint on the DUT boundary.  Empty
    #: for every design that has only boundary edges, which is every design built before this existed.
    channels: tuple[ChannelInst, ...] = ()
    #: Absolute paths of the example-local model headers (:attr:`BfmModel.header`) this harness
    #: includes, in first-use order.  The harness names them by file name; whoever builds the
    #: workspace copies these files beside it.
    local_headers: tuple[str, ...] = ()
    #: The model whose ``done()`` ends the run, or ``None``.  Set, the harness also has
    #: ``run_until(n_max)``: a **host program** knows when it has everything it asked for, and a run
    #: that stops there is not the drain-tail-as-latency mistake ``run``'s note warns about -- the
    #: host's completion IS the measurement (``plans/xsi_system_top.md``).
    stop_on: str | None = None
    #: Generated files the harness needs beside it, ``(file name, text)`` -- a software host's
    #: ``<Host>_endpoints.h``.
    extra_files: tuple[tuple[str, str], ...] = ()


def _find_dut(tb):
    """The one child that is the DUT: it has a ``boundary`` (RTL ports); participants have
    ``bfm_model()``.  Not ``kernel_task`` — a composite DUT has none, only its children do.

    **The default cut, not the only one.**  Discovery works because today's graphs contain exactly
    one synthesizable child, which is a property of the examples rather than of the design: the whole
    point of ``plans/design_cut.md`` is that a graph of three modules can be cut in several places.
    So this is what :func:`tb_top_spec` falls back to when no ``dut=`` is named, and the refusal below
    is the honest one — *this* graph is ambiguous, name the cut you meant."""
    duts = [c for c in tb.ordered_subcomps if hasattr(c, "boundary")]
    if len(duts) != 1:
        raise LoweringError(
            f"{type(tb).__name__}: expected exactly one child with a `boundary` (the DUT); "
            f"found {[type(d).__name__ for d in duts]}. Discovery only works when the graph has one "
            f"synthesizable child; name the cut explicitly with tb_top_spec(tb, dut=...) when it has "
            f"more (or fewer) than one."
        )
    return duts[0]


def _resolve_dut(tb, dut):
    """Validate an explicitly named *dut* against *tb*'s graph.

    Accepts the child module itself or its ``sub_comps`` name.  Both are checked against the graph
    rather than trusted: a DUT that is not a child of this testbench would produce a harness whose
    models bind to ports no participant is wired to, and the failure would land thousands of cycles
    into an RTL run rather than here.
    """
    children = list(tb.ordered_subcomps)
    if isinstance(dut, str):
        by_name = {c.name: c for c in children}
        if dut not in by_name:
            raise LoweringError(
                f"{type(tb).__name__}: dut={dut!r} is not one of its sub-components "
                f"{sorted(by_name)}."
            )
        dut = by_name[dut]
    elif not any(c is dut for c in children):
        raise LoweringError(
            f"{type(tb).__name__}: dut={type(dut).__name__} is not a sub-component of this "
            f"testbench, so nothing in the graph wires participants to its ports."
        )
    if not hasattr(dut, "boundary"):
        raise LoweringError(
            f"{type(tb).__name__}: dut={type(dut).__name__} has no `boundary`, so it exposes no RTL "
            f"ports for the testbench to drive. A module on the far side of the cut declares "
            f"bfm_model() and is a participant, not the DUT."
        )
    return dut


#: The model library the ``bfm_model()`` hook resolves against.
_XSI_BFM_HEADER = "xsi_bfm.h"

#: Every header that may define a node model, in the order a reader would meet them.  More than one
#: because a model is grouped by **what it binds**, not by being a model: ``xsi_bfm.h`` holds the ones
#: that bind RTL pins and therefore need Vivado's ``xsi.h``; ``xsi_rf_block.h`` holds the file-backed
#: peers of a behavioral edge, which bind nothing and are gated under a plain ``g++``; ``xsi_rfdc.h``
#: holds the converters, which bind both.  Scanning the set rather than one file is what keeps that
#: split from silently shrinking the registry — a model in the "wrong" header would otherwise be
#: reported as not existing.
#: ``xsi_mm_host.h`` holds the host side of a memory-mapped system -- ``IrqPin``, the one model there
#: that is a participant on its own (the queue / register endpoints are not models of their own: they
#: are stepped by a host program).
_XSI_MODEL_HEADERS = ("xsi_bfm.h", "xsi_rf_block.h", "xsi_rfdc.h", "xsi_mm_host.h")


def xsi_model_classes() -> frozenset[str]:
    """Every ``XsiSimObj`` subclass the C++ model library defines, read **from the library itself**.

    Not a Python list of names.  A list would be a second copy of the library's contents, and the two
    would drift the first time a model was added or renamed — the same shadow ``codegen_check``'s
    docstring forbids for extraction rules.  The header is the source, so a model that exists is
    found and one that does not cannot be faked.

    Only ``XsiSimObj`` subclasses count: ``XsiSim`` and ``Dut`` are in the header but are the
    simulator and its handle, not participants, and naming one as a ``bfm_model()`` would compile
    into nonsense rather than a model.
    """
    from pathlib import Path

    xsi = Path(__file__).resolve().parent / "xsi"
    found: set[str] = set()
    for name in _XSI_MODEL_HEADERS:
        found |= header_model_classes(xsi / name)
    return frozenset(found)


def header_model_classes(path) -> frozenset[str]:
    """The ``XsiSimObj`` subclasses one C++ header defines -- the rule :func:`xsi_model_classes`
    applies to the framework library, applied to any header (an example-local model's)."""
    import re
    from pathlib import Path

    text = Path(path).read_text(encoding="utf-8")
    # A software host's model derives from its generated <Host>_endpoints (or SwHostModel directly),
    # which is an XsiSimObj -- see waveflow/build/sw_host_gen.py.  A model may also derive from
    # another model in the same header (MmScript : AxiMmMaster), so the rule is followed through.
    found = set(re.findall(
        r"^(?:class|struct)\s+(\w+)\s*:\s*public\s+(?:XsiSimObj|SwHostModel|\w+_endpoints)\b",
        text, re.M))
    derived = re.findall(r"^(?:class|struct)\s+(\w+)\s*:\s*public\s+(\w+)\b", text, re.M)
    grew = True
    while grew:
        grew = False
        for cls, base in derived:
            if base in found and cls not in found:
                found.add(cls)
                grew = True
    return frozenset(found)


def bfm_model_header(mod, bm: "BfmModel"):
    """The absolute path of *bm*'s example-local header (:attr:`BfmModel.header`), or ``None``.

    A relative path resolves against the directory of the file defining *mod*'s class -- "beside the
    example" -- so the declaration means the same wherever the build runs from."""
    import inspect
    from pathlib import Path

    if bm.header is None:
        return None
    p = Path(bm.header)
    if not p.is_absolute():
        p = Path(inspect.getfile(type(mod))).resolve().parent / p
    return p


def _xsi_type_headers() -> dict[str, str]:
    """``{declared type name: the header that declares it}`` across the model headers.

    Read from the headers rather than listed, for the same reason :func:`xsi_model_classes` is: a
    list would be a second copy of the library and would drift the first time a model moved.  Covers
    ``class`` / ``struct`` / ``using`` declarations, because a harness may name any of the three —
    ``RfdcAdcMaster`` is a class, ``RfdcFormat`` a struct, ``RfChannel`` an alias.
    """
    import re
    from pathlib import Path

    xsi = Path(__file__).resolve().parent / "xsi"
    out: dict[str, str] = {}
    for name in _XSI_MODEL_HEADERS:
        text = (xsi / name).read_text(encoding="utf-8")
        for m in re.findall(r"^(?:class|struct)\s+(\w+)\s*[:{]", text, re.M):
            out.setdefault(m, name)
        for m in re.findall(r"^using\s+(\w+)\s*=", text, re.M):
            out.setdefault(m, name)
    return out


def _harness_extra_includes(spec: "TbSpec") -> list[str]:
    """The framework headers *spec*'s named classes come from, beyond the ones always included.

    ``xsi_bfm.h`` and (when there are channels) ``xsi_channel.h`` are unconditional; anything else a
    model or channel names — a converter, an RF peer, the block message a channel is specialized on —
    has to be included or the harness does not compile.  Derived from the spec so that adding a model
    to a new header needs no generator change.
    """
    import re

    known = _xsi_type_headers()
    named: list[str] = []
    for text in ([m.cls for m in spec.models] + [c.cls for c in spec.channels]
                 + [a for m in spec.models for a in m.args]):
        for ident in re.findall(r"\w+", text):
            hdr = known.get(ident)
            if hdr is not None and hdr != _XSI_BFM_HEADER and hdr not in named:
                named.append(hdr)
    return named


def resolve_bfm_model(mod, crossing=None):
    """Resolve *mod*'s ``bfm_model()`` against the cut, or raise a
    :class:`~waveflow.build.hwcodegen.LoweringError` saying why it cannot be realized beside a top.

    This is the ``xsi_bfm_model`` **target's** rule set, and it lives here — beside the registry and
    the walk that consumes it — rather than in :mod:`waveflow.build.codegen_check`, which converts a
    raise into a verdict and knows no rules of its own.

    Four mechanically checkable things (``plans/design_cut.md``, "the predicate"):

    1. **The hook is declared.**  A module with no ``bfm_model()`` has no pre-written model; that is
       a finding, not an error the module had to anticipate.
    2. **The named class exists** in the C++ library (:func:`xsi_model_classes`).
    3. **Its ``ports`` cover every crossing endpoint.**  An uncovered port is a wire nobody drives —
       at RTL that is a hang thousands of cycles later with no diagnostic.
    4. **Every crossing endpoint has a dual** in :data:`BFM_DUALS`, and every ``DynParam`` the module
       carries renders to a C++ initializer.

    *crossing* names the endpoints that cross the cut, as attribute names.  ``None`` — the default —
    means **every registered endpoint**, which is the strictest and the only *cut-independent* answer:
    a module that passes under it can be placed outside any cut, so the verdict does not silently
    depend on a graph the caller did not supply.  Narrow it when asking about a specific build.

    What this deliberately does **not** check is item 5, behavioural equivalence between the Python
    body and the C++ model.  Nothing here can, and the existence of this function must not be read as
    covering it — see ``docs/guide/custom_hooks/bfm_model.md``.

    A module may declare **several** models (:func:`bfm_models`); every check above then applies per
    model, except coverage, which is the union.  The return is the **first**, which is all a
    single-model module ever had and all any caller uses — the verdict is the raise, not the value.
    """
    from waveflow.hw.hw_module import declares_hook, discover_dyn_params

    name = type(mod).__name__
    if not declares_hook(mod, "bfm_model"):
        raise LoweringError(
            f"{name} declares no bfm_model() hook, so it has no pre-written cycle model to place "
            f"beside a top. A module realized OUTSIDE the cut overrides bfm_model() to name one; a "
            f"module realized INSIDE the cut declares kernel_task() instead."
        )
    models = bfm_models(mod)

    known = xsi_model_classes()
    for bm in models:
        hdr = bfm_model_header(mod, bm)
        if hdr is not None:
            # An example-local model is looked up in ITS header, never the framework's -- a library
            # class of the same name would otherwise answer for a typo in the local one.
            if not hdr.is_file():
                raise LoweringError(
                    f"{name}.bfm_model() names {bm.cls!r} in header {bm.header!r}, but there is no "
                    f"such file ({hdr}). A relative header resolves beside the file that defines "
                    f"{name}."
                )
            local = header_model_classes(hdr)
            if bm.cls not in local:
                raise LoweringError(
                    f"{name}.bfm_model() names the C++ class {bm.cls!r}, which is not an XsiSimObj "
                    f"in {hdr.name}. Classes it defines: {sorted(local)}."
                )
            continue
        if bm.cls not in known:
            raise LoweringError(
                f"{name}.bfm_model() names the C++ class {bm.cls!r}, which is not an XsiSimObj in "
                f"{_XSI_BFM_HEADER}. Known models: {sorted(known)}."
            )

    attrs = list(_endpoint_attrs(mod)) if crossing is None else list(crossing)
    cross = {a: _bfm_port_endpoint(mod, a) for a in attrs}

    # Coverage is the UNION over every declared model: what matters is that no crossing endpoint is
    # left undriven, not which of a module's objects drives it.
    covered = {id(_bfm_port_endpoint(mod, a)) for bm in models for a in _bfm_port_attrs(bm)}
    uncovered = sorted(a for a, ep in cross.items() if id(ep) not in covered)
    if uncovered:
        declared = ", ".join(f"{bm.cls}{list(_bfm_port_attrs(bm))}" for bm in models)
        raise LoweringError(
            f"{name}.bfm_model() ({declared}) leaves {uncovered} "
            f"uncovered. Every endpoint that CROSSES the cut needs a model, or the port is a wire "
            f"nobody drives — at RTL that is a hang with no diagnostic, thousands of cycles later. "
            f"If those endpoints do not cross this particular cut, say so with crossing=(...)."
            + (" (No cut was given, so the strictest one was used: every registered endpoint.)"
               if crossing is None else "")
        )

    # The dual is asked per endpoint, against the class of the model that actually spans it — with
    # several models the question "which class faces this port?" has a different answer per port,
    # which is the whole reason several exist.
    cls_of_ep = {id(_bfm_port_endpoint(mod, a)): bm.cls for bm in models for a in _bfm_port_attrs(bm)}
    for attr, ep in cross.items():
        for facing in _facing_kinds(ep, mod, attr):
            bfm_dual_class(facing, cls_of_ep.get(id(ep)))

    for field, value in sorted(discover_dyn_params(mod).items()):
        try:
            _render_dyn_value(value)
        except LoweringError as e:
            raise LoweringError(
                f"{name}.{field} is a DynParam the harness would emit as "
                f"`<model>.{field} = ...;`, but it cannot be rendered: {e}"
            ) from e
    return models[0]


# ---------------------------------------------------------------------------
# The edge-side hook: xsi_model() -> a channel between two peer models.
# ---------------------------------------------------------------------------
#
# **A separate registry, not rows in BFM_DUALS**, and the reason is structural rather than tidiness:
# `BFM_DUALS` is keyed by the *DUT's boundary port kind*, because the DUT boundary is the spine the
# testbench walk iterates.  A model<->model edge has no DUT port kind — that is the definition of a
# behavioral edge — so the table cannot answer for it and a row would have nothing to key on.  What
# a channel needs answered is a different question with a different shape: "does the named C++
# channel class exist?"

#: The channel library the ``xsi_model()`` hook resolves against — the edge-side peer of
#: :data:`_XSI_BFM_HEADER`.
_XSI_CHANNEL_HEADER = "xsi_channel.h"


def xsi_channel_classes() -> frozenset[str]:
    """Every channel class the C++ library defines, read **from the library itself**.

    The same discipline as :func:`xsi_model_classes`, and for the same reason: a Python list of names
    would be a second copy of the header's contents and would drift the first time a channel was
    added or renamed.

    Tolerates a preceding ``template <...>`` line, because a channel is generic over what it carries
    while a bus model is not — that is the one syntactic difference between the two libraries.
    """
    import re
    from pathlib import Path

    hdr = Path(__file__).resolve().parent / "xsi" / _XSI_CHANNEL_HEADER
    text = hdr.read_text(encoding="utf-8")
    return frozenset(re.findall(
        r"^(?:template\s*<[^>\n]*>\s*\n)?(?:class|struct)\s+(\w+)\s*:\s*public\s+XsiSimObj\b",
        text, re.M))


def _channel_base_class(cls: str) -> str:
    """``"BlockChannel<uint64_t>"`` -> ``"BlockChannel"`` — the name to look up in the registry.

    A template *specialization* is a use of a class, not a class: the library defines
    ``BlockChannel``, and every edge names a different instantiation of it.  Checking the base is
    what makes "you named a channel that does not exist" catchable while leaving the payload type
    free.
    """
    return cls.split("<", 1)[0].strip()


def resolve_channel_model(iface):
    """Resolve *iface*'s ``xsi_model()``, or raise a
    :class:`~waveflow.build.hwcodegen.LoweringError` saying why the edge cannot be realized.

    The edge-side peer of :func:`resolve_bfm_model`, with the checks it can meaningfully make:

    1. **The hook is declared.**  An interface with no ``xsi_model()`` has no channel; that is a
       finding about the graph, not an error the interface had to anticipate.
    2. **The named class exists** in the C++ channel library (:func:`xsi_channel_classes`).
    3. **``peers`` names exactly this interface's two sides**, each of them bound.  A peer naming a
       side that does not exist, or an unbound one, is a channel with nothing on one end — at RTL
       that is a queue nobody fills or nobody drains, and the run simply produces nothing.
    4. **Every ``DynParam`` renders** to a C++ initializer.

    What it deliberately does **not** check — the same gap ``resolve_bfm_model`` documents — is that
    the C++ behaves like the Python ``run_proc``.  Nothing static can, which is exactly why the bar
    for what an edge may own is "obviously the same in ten lines".
    """
    from waveflow.hw.hw_module import declares_hook, discover_dyn_params

    name = f"{type(iface).__name__} '{getattr(iface, 'name', '?')}'"
    if not declares_hook(iface, "xsi_model"):
        raise LoweringError(
            f"{name} declares no xsi_model() hook, so this edge has no pre-written channel model. "
            f"An interface whose endpoints BOTH lie outside the cut is a behavioral edge and must "
            f"override xsi_model() to name one; an interface that crosses the cut is a boundary "
            f"port and takes a BFM dual instead."
        )
    cm = iface.xsi_model()

    known = xsi_channel_classes()
    if _channel_base_class(cm.cls) not in known:
        raise LoweringError(
            f"{name}.xsi_model() names the C++ channel {cm.cls!r}, whose class "
            f"{_channel_base_class(cm.cls)!r} is not an XsiSimObj in {_XSI_CHANNEL_HEADER}. "
            f"Known channels: {sorted(known)}."
        )

    sides = getattr(iface, "endpoints", {})
    if len(cm.peers) != 2:
        raise LoweringError(
            f"{name}.xsi_model() names {list(cm.peers)} as its peers; a channel connects exactly "
            f"two, the producer first. Multi-producer channels are deferred "
            f"(plans/behavioral_edges.md S5)."
        )
    for side in cm.peers:
        if side not in sides:
            raise LoweringError(
                f"{name}.xsi_model() names peer side {side!r}, which is not one of this "
                f"interface's sides {sorted(sides)}. ChannelModel.peers are endpoint SIDE names "
                f"(the keys of Interface.endpoints), not attribute names on a module."
            )
        if sides[side] is None:
            raise LoweringError(
                f"{name}.xsi_model() names peer side {side!r}, but nothing is bound to it — the "
                f"channel would have no model on that end, so at RTL it is a queue nobody fills or "
                f"nobody drains and the run produces nothing with no diagnostic."
            )

    for field, value in sorted(discover_dyn_params(iface).items()):
        try:
            _render_dyn_value(value)
        except LoweringError as e:
            raise LoweringError(
                f"{name}.{field} is a DynParam the harness would emit as "
                f"`<channel>.{field} = ...;`, but it cannot be rendered: {e}"
            ) from e
    return cm


#: A module's **own** endpoint kind → the DUT boundary-port kind(s) it faces across the cut.
#:
#: :data:`BFM_DUALS` is keyed by the *DUT's* port kind, because that is the spine the testbench walk
#: iterates.  Asking the question from the module's side needs this inversion, and it is an inversion
#: rather than a lookup because **a module presents the opposite role of the port it faces**: a module
#: that drives a stream faces a DUT that receives one.
#:
#: A memory slave faces *either* m_axi direction — it is the DUT's port kind that decides, not the
#: memory's — so both are required to have a dual, which is exactly the "a memory does not get to
#: choose whether it is read or written" rule stated from the other end.
#:
#: AXI-Lite maps to itself, and that is not a slip: there is no model in **either** role, so the one
#: row answers the question from both sides.
_FACING_KINDS: dict[str, tuple[str, ...]] = {
    "axis_out": ("axis_in",),
    "axis_in": ("axis_out",),
    "mm_slave": ("maxi_read", "maxi_write"),
    "maxi_read": ("mm_slave",),      # an m_axi master outside the cut would need the TB to be a slave
    "maxi_write": ("mm_slave",),
    "axilite_slave": ("axilite_slave",),
    "irq_in": ("irq_out",),          # a host's IrqIFSink faces the DUT's interrupt output
}


def _facing_kinds(ep, mod, attr: str) -> tuple[str, ...]:
    """What *ep* faces on the other side of the cut — a verdict, never a bare raise.

    ``kind_of_endpoint`` refuses an endpoint type it has no lowering for, which is right for the
    kernel walk and wrong here: "this endpoint type has no BFM" is precisely the answer
    ``xsi_bfm_model`` exists to give, so the refusal is re-framed rather than propagated.
    """
    from waveflow.hw.memif import MMIFMaster

    # A bare (read+write) MMIFMaster OUTSIDE the cut is a host's bus master.  Its kind is declared
    # `None` because a *kernel* pointer must say whether it is const; that question does not arise
    # for a model beside the top -- `AxiMmMaster` carries both directions -- so it faces an AXI-MM
    # slave port, as a directional master does.
    if _declared_boundary_kind(ep) is None and isinstance(ep, MMIFMaster):
        return _FACING_KINDS["maxi_read"]
    try:
        kind = kind_of_endpoint(ep)
    except LoweringError as e:
        raise LoweringError(
            f"{type(mod).__name__}.{attr} ({type(ep).__name__}) has no boundary kind, so no BFM dual "
            f"can be looked up for it: {e}"
        ) from e
    facing = _FACING_KINDS.get(kind)
    if facing is None:
        raise LoweringError(
            f"{type(mod).__name__}.{attr} is kind {kind!r}, which has no entry in _FACING_KINDS — so "
            f"what it faces across the cut is unknown and no dual can be resolved for it."
        )
    return facing


def bfm_models(mod) -> tuple[BfmModel, ...]:
    """The models *mod* declares, always as a tuple.

    ``bfm_model()`` may return one :class:`BfmModel` or a sequence of them.  One is the common case
    and stays exactly what it was; several is what a module needs when its C++ realization is more
    than one object — see :class:`BfmModel` for the two reasons that turned out to be per-*path*
    rather than per-*module*.

    Normalizing here, rather than at each of the four call sites, is what keeps "a module declares a
    model" and "a module declares three" from being two code paths.
    """
    got = mod.bfm_model()
    models = tuple(got) if isinstance(got, (tuple, list)) else (got,)
    if not models:
        raise LoweringError(
            f"{type(mod).__name__}.bfm_model() returned no models. A module that declares the hook "
            f"must name at least one; a module with no C++ realization declares no hook at all, "
            f"which is a finding rather than an empty answer."
        )
    for m in models:
        if not isinstance(m, BfmModel):
            raise LoweringError(
                f"{type(mod).__name__}.bfm_model() returned {type(m).__name__}, not a BfmModel "
                f"(or a sequence of them)."
            )
    return models


def _resolve_model_binding(part, bm: BfmModel, ports_ns: str, boundary_of: dict,
                           channel_of: dict) -> tuple[tuple[str, ...], str, "str | None"]:
    """Resolve *bm*'s ports into constructor arguments — **each by its own kind**.

    This is the per-port half of the generalization.  A port is not asked "are you a boundary port?"
    as a property of the model; it is looked up in the graph, and *where its peer sits relative to
    the cut* decides what it contributes:

    ===========================  ==========================================
    the port's peer is...        it contributes
    ===========================  ==========================================
    a DUT boundary port          ``sim.dut(), <ns>::<port>``  (two arguments)
    on a behavioral edge         that edge's channel variable  (one argument)
    neither                      a refusal
    ===========================  ==========================================

    Returns ``(binds, xsi_prefix, channel)`` — the arguments, the first RTL prefix (informational,
    for traces), and the first channel variable (likewise).

    The refusal is the load-bearing case: a named port bound to nothing the harness can reach is a
    constructor argument that cannot be written, and guessing one would produce C++ that compiles
    against the wrong object or does not compile at all.
    """
    binds: list[str] = []
    prefix = ""
    channel: str | None = None
    for entry in bm.ports:
        group = entry if isinstance(entry, tuple) else (entry,)
        if not group:
            raise LoweringError(
                f"{type(part).__name__}.bfm_model() model {bm.cls!r} names an EMPTY port group. A "
                f"group is one constructor argument, and an argument with no ports in it is not "
                f"something the generator may invent — drop the entry, or name the ports.")
        kinds = set()
        names: list[str] = []
        for attr in group:
            ep = _bfm_port_endpoint(part, attr)
            if id(ep) in boundary_of:
                bname, bport = boundary_of[id(ep)]
                kinds.add("boundary")
                names.append(f"{ports_ns}::{bname}")
                prefix = prefix or bport.xsi_prefix
            elif id(ep) in channel_of:
                chan = channel_of[id(ep)]
                kinds.add("channel")
                names.append(chan)
                channel = channel or chan
            else:
                raise LoweringError(
                    f"{type(part).__name__}.bfm_model() model {bm.cls!r} names port {attr!r}, but "
                    f"that endpoint is neither wired to a DUT boundary port nor bound to a "
                    f"behavioral edge — so there is nothing for the model to bind there. Either wire "
                    f"it, or drop it from this model's ports: a constructor argument the graph "
                    f"cannot supply is not something the generator may guess."
                )
        if len(kinds) != 1:
            raise LoweringError(
                f"{type(part).__name__}.bfm_model() model {bm.cls!r} groups {list(group)} into one "
                f"constructor argument, but they do not all resolve the same way ({sorted(kinds)}). "
                f"A group is a homogeneous array of like ports; a boundary port and a behavioral "
                f"edge are two different C++ arguments and cannot be braced together."
            )
        if kinds == {"channel"}:
            # A channel is already one argument, and there is no C++ shape for a braced list of
            # channel references -- the models that take several take them as separate parameters.
            if len(names) != 1:
                raise LoweringError(
                    f"{type(part).__name__}.bfm_model() model {bm.cls!r} groups {list(group)}, but "
                    f"they are behavioral edges. Only DUT boundary ports group: a channel is passed "
                    f"by reference and there is no braced form for a list of them.")
            binds.append(names[0])
        elif len(names) == 1:
            # A group of one IS the bare argument.  Keeping it unbraced is what makes an n_ch = 1
            # design generate exactly the C++ it generated before groups existed.
            binds += ["sim.dut()", names[0]]
        else:
            binds += ["sim.dut()", "{" + ", ".join(names) + "}"]
    return tuple(binds), prefix, channel


def _bfm_port_attrs(bm: BfmModel) -> tuple[str, ...]:
    """*bm*'s port attribute names, **flattened** — groups are a rendering shape, not a surface.

    Everything that asks "which endpoints does this model span?" (coverage, dual resolution, the
    claimed set) wants the ports themselves; only :func:`_resolve_model_binding` cares that some of
    them share one constructor argument.
    """
    return tuple(a for entry in bm.ports
                 for a in (entry if isinstance(entry, tuple) else (entry,)))


def _bfm_port_endpoint(part, attr: str):
    """*part*'s endpoint named by ``BfmModel.ports`` entry *attr*, validated against its registry.

    Two namespaces meet here, and reconciling them is what this function is for.  ``BfmModel.ports``
    are **attribute names** in the C++ model's constructor order (``"stream_ep"``) — they have to be,
    because constructor order is a fact about the C++ and nothing else records it.  ``add_endpoint``
    keys by ``endpoint.name`` (``"streamdriver3_stream_ep"``), which is a different string entirely.

    Before participants had an endpoint registry there was nothing to check against, so a renamed
    attribute produced a bare ``AttributeError`` — or worse, resolved to some *other* attribute that
    happened to exist and quietly modelled the wrong port.  Now that a participant is an
    :class:`~waveflow.hw.hw_module.HwModule` (``plans/design_cut.md`` S1) the registry exists, so the
    name can be checked at elaboration time and the failure names both namespaces.
    """
    ep = getattr(part, attr, None)
    if ep is None:
        raise LoweringError(
            f"{type(part).__name__}.bfm_model() names port {attr!r}, but the module has no such "
            f"attribute. BfmModel.ports are ATTRIBUTE names in the C++ model's constructor order; "
            f"this module's endpoint attributes are {sorted(_endpoint_attrs(part))}."
        )
    if id(ep) not in {id(e) for e in getattr(part, "endpoints", {}).values()}:
        raise LoweringError(
            f"{type(part).__name__}.bfm_model() names port {attr!r}, which is an attribute but was "
            f"never registered with add_endpoint — so it is not part of the module's surface and "
            f"nothing can resolve it through the graph. Registered endpoints: "
            f"{sorted(getattr(part, 'endpoints', {}))}."
        )
    return ep


def _endpoint_attrs(part) -> list[str]:
    """The **attribute** names under which *part*'s registered endpoints are reachable — what the
    error above needs in order to suggest what the author probably meant.

    Reads the instance ``__dict__`` only.  Walking ``dir(type(part))`` would evaluate every class
    property on the way past (``boundary``, ``internal_edges``, …), several of which raise by design —
    building an error message must not be able to raise a different error.
    """
    reg = {id(e) for e in getattr(part, "endpoints", {}).values()}
    return [a for a, v in vars(part).items() if id(v) in reg]


def _render_dyn_value(value) -> str:
    """Render a ``DynParam`` value as a C++ initializer for a ``<model>.<field> = <expr>;`` line.

    A value that knows its own C++ form provides ``to_cpp()`` (e.g. ``MemSeg``); a list/tuple becomes
    an aggregate initializer of its elements.  Extend the scalar cases per type as needed.
    """
    if hasattr(value, "to_cpp"):
        return value.to_cpp()
    if isinstance(value, (list, tuple)):
        return "{ " + ", ".join(_render_dyn_value(v) for v in value) + " }"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    # `repr` rather than `str`: a float's C++ initializer has to round-trip exactly, and str() drops
    # digits at the precisions a derived rate lands on (0.21333333333333335 -> 0.213333333333).
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return '"' + value + '"'
    raise LoweringError(
        f"DynParam value {value!r} ({type(value).__name__}) has no C++ rendering yet — "
        f"add a case to _render_dyn_value."
    )


def _dut_interior(dut) -> set:
    """``id()`` of *dut* and every module inside it — what "on the far side of the cut" means.

    A TB interface reaching one of these *without* touching a boundary port is reaching **inside**
    the synthesized top, which is a graph error rather than a behavioral edge: at RTL there is no
    such connection point.  Naming it needs the interior set, not just the DUT itself.
    """
    seen: set = set()
    stack = [dut]
    while stack:
        m = stack.pop()
        if id(m) in seen:
            continue
        seen.add(id(m))
        stack.extend(getattr(m, "sub_comps", {}).values())
    return seen


@dataclass(frozen=True)
class _BehavioralEdge:
    """One discovered behavioral edge: its interface, its channel model, and its bound peers."""
    iface: object
    model: ChannelModel
    chan: str
    sides: dict            # side name -> the endpoint bound there


def _discover_behavioral_edges(tb, dut, model_of_ep: dict) -> list[_BehavioralEdge]:
    """Find and validate the TB interfaces with *neither* endpoint on the DUT boundary.

    The first walk iterates ``dut.boundary`` — one model per RTL port — and that spine is what makes
    "did we cover every port?" structural.  It is also blind by construction: an edge with no DUT
    port on either end emits nothing, and is not rejected so much as *invisible*.  This closes that
    blind spot.

    **The two walks must not double-count.**  An interface with at least one endpoint on the DUT
    boundary is the existing case and stays there; this one claims only the rest.  The partition is
    on the interface, not on the model, so no edge can be claimed twice or missed.

    **Discovery is split from emission** because the boundary walk needs the answer *first*: a model
    that spans both sides of the cut has to resolve one of its ports to a channel variable, and that
    variable does not exist until the edges are known.  Emission then happens in
    :func:`_emit_behavioral_edges`, after the boundary walk has said which endpoints it already
    claimed.

    Returns an empty list for a graph whose edges all touch the DUT — which is every design that
    existed before behavioral edges did, hence byte-identical output for them.
    """
    # Through _unpack_boundary, not a bare 2-tuple unpack: a boundary entry may carry a third field,
    # and discovery now runs BEFORE the boundary walk, so a malformed entry would surface here as a
    # ValueError instead of there as the diagnosis the caller needs.
    boundary_eps = {id(_unpack_boundary(entry)[1]) for entry in dut.boundary}
    interior = _dut_interior(dut)
    children = {id(c) for c in tb.ordered_subcomps}

    edges: list[_BehavioralEdge] = []
    for iface in tb.interfaces.values():
        bound = {side: ep for side, ep in getattr(iface, "endpoints", {}).items() if ep is not None}
        if any(id(ep) in boundary_eps for ep in bound.values()):
            continue                                   # walk 1's case
        if len(bound) < 2:
            # Checked before resolving so the message is about the real defect. An interface with
            # nothing (or one thing) bound would otherwise be reported as "declares no xsi_model()",
            # which sends the reader to write a hook for an edge that is simply not wired.
            raise LoweringError(
                f"{type(tb).__name__}: interface '{iface.name}' has {len(bound)} bound endpoint(s) "
                f"({sorted(bound)}), so it connects nothing. Bind both sides, or drop it from the "
                f"graph — an edge in the testbench's interface list is a claim that two things are "
                f"connected."
            )
        cm = resolve_channel_model(iface)              # raises if this edge cannot be realized
        chan = _cpp_ident(iface.name)

        parts: dict[str, object] = {}
        for side in cm.peers:
            ep = bound[side]                           # resolve_channel_model proved it is bound
            part = getattr(ep, "comp", None)
            if part is None:
                raise LoweringError(
                    f"{type(tb).__name__}: interface '{iface.name}' side {side!r} is bound to an "
                    f"endpoint that belongs to no module (add_endpoint was never called), so there "
                    f"is nothing to realize on that end of the channel."
                )
            if id(part) in interior:
                raise LoweringError(
                    f"{type(tb).__name__}: interface '{iface.name}' reaches {type(part).__name__} "
                    f"INSIDE the DUT, but not through a boundary port. At RTL there is no such "
                    f"connection point — a testbench edge either meets a DUT boundary port or joins "
                    f"two modules outside the cut."
                )
            if id(part) not in children:
                raise LoweringError(
                    f"{type(tb).__name__}: interface '{iface.name}' side {side!r} belongs to "
                    f"{type(part).__name__}, which is not a sub-component of this testbench. An "
                    f"edge reaching neither a participant nor the DUT has nothing to emit against."
                )
            if not declares_hook(part, "bfm_model"):
                raise LoweringError(
                    f"{type(tb).__name__}: interface '{iface.name}' side {side!r} belongs to "
                    f"{type(part).__name__}, which declares no bfm_model() — so it is a pysim-only "
                    f"node and this graph has no XSI realization. That is a finding about the "
                    f"graph, not a defect in the module: build a different testbench for RTL, or "
                    f"give the module a model."
                )
            # NOTE: a module with endpoints on BOTH a DUT boundary port and this edge used to be
            # refused here.  It is now the RFDC's shape and it works: one model spans both, and
            # _emit_behavioral_edges below skips a side the boundary walk already claimed.
            #
            # What replaces that refusal is narrower and still true: the endpoint has to be NAMED by
            # one of the module's models.  A module can declare a model for its stream port and
            # simply not mention its edge port, and then there is no class to construct against this
            # channel — which used to be reachable only as a KeyError.
            if id(ep) not in model_of_ep:
                declared = ", ".join(f"{m.cls}{list(m.ports)}" for m in bfm_models(part))
                raise LoweringError(
                    f"{type(tb).__name__}: interface '{iface.name}' side {side!r} is "
                    f"{type(part).__name__}'s endpoint, but none of its declared models names that "
                    f"port — it declares {declared}. An endpoint on a behavioral edge needs a model "
                    f"to bind the channel, whether that is a model of its own or one that also "
                    f"spans a boundary port."
                )
            parts[side] = part

        edges.append(_BehavioralEdge(iface=iface, model=cm, chan=chan,
                                     sides={s: bound[s] for s in cm.peers}))
    return edges


def _emit_behavioral_edges(edges, model_of_ep: dict, claimed_eps: set,
                           dyn_of) -> tuple[list, list]:
    """Turn discovered edges into a channel each, plus a peer model per **unclaimed** side.

    A side is *claimed* when the boundary walk already emitted a model spanning that endpoint — the
    converter case, where one object binds RTL pins on its fabric side and this channel on its RF
    side.  Emitting a separate peer for it would construct a second object against the same edge and
    leave the two disagreeing about what crossed it.

    The channel itself is always emitted: it exists because the edge does, regardless of who binds
    it.  An edge with both sides claimed is two spanning models talking to each other, which is a
    perfectly good graph and needs no peers at all.
    """
    channels: list[ChannelInst] = []
    peers: list[BfmInst] = []
    for e in edges:
        channels.append(ChannelInst(e.model.cls, e.chan, e.model.extra_args, dyn_of(e.iface)))
        for side, ep in e.sides.items():
            if id(ep) in claimed_eps:
                continue
            part, bm, _key = model_of_ep[id(ep)]
            peers.append(BfmInst(bm.cls, f"{e.chan}_{side}", "", bm.extra_args,
                                 dyn_of(part), channel=e.chan, binds=(e.chan,)))
    return channels, peers


def _cpp_ident(name: str) -> str:
    """*name* as a C++ identifier — the generated variable for a channel.

    Interface names are Python-side and already identifier-shaped in every graph today; this is the
    guard for the day one is not, so a bad name is a build error rather than uncompilable C++.
    """
    if not name or not name.isidentifier():
        raise LoweringError(
            f"interface name {name!r} is not a valid C++ identifier, so no channel variable can be "
            f"emitted for it. Name the interface something identifier-shaped."
        )
    return name


def tb_top_spec(tb, dut=None) -> TbSpec:
    """Derive the XSI testbench harness from *tb*'s component/interface graph, cut at *dut*.

    **The cut is an argument.**  *dut* names the child that is synthesized — as the module or as its
    ``sub_comps`` name — and everything else in the graph becomes a testbench model beside it. That
    is what lets ONE graph produce more than one harness: which modules are inside the boundary is a
    property of the build, not of the classes (``plans/design_cut.md``).

    ``None`` (the default) discovers it with :func:`_find_dut`, which is exactly today's behaviour and
    stays the right answer whenever the graph has one synthesizable child.

    **The DUT's boundary is the spine.** Every RTL port the kernel exposes needs exactly one model to
    drive or answer it, so the walk iterates the DUT's boundary rather than the participants — that
    is what makes "did we cover every port?" structural instead of a review question.

    For each boundary port: find which participant is wired to it (through the testbench's own
    interfaces, by endpoint identity), then resolve the model. An AXIS port takes the participant's
    declared class (`AxisMaster`/`AxisSlave`); an ``m_axi`` port takes the class its *kind* implies,
    because the kernel is the master and the TB must supply the slave.

    Participants declaring ``shared`` (a `MemoryMod` -> one `FlatMemory` behind both bundles) are
    constructed once and passed by name.

    **There are two walks.**  The one above claims every interface that touches a DUT boundary port.
    A second, :func:`_behavioral_edge_walk`, claims the rest: an interface whose endpoints *both*
    lie outside the cut is a **behavioral edge**, and it emits a channel plus the two peer models
    bound to it rather than a BFM per port.  The partition is on the interface, so nothing is
    claimed twice, and an interface reaching neither a participant nor the DUT is an error rather
    than a silent no-op — which is what it used to be.
    """
    from waveflow.hw.hw_module import discover_dyn_params, kernel_name

    dut = _find_dut(tb) if dut is None else _resolve_dut(tb, dut)
    ports_ns = f"{kernel_name(dut)}_ports"
    local_headers: list[str] = []

    # endpoint identity -> (participant, the model spanning it, that model's identity).  Built over
    # EVERY declared model, so a module with one and a module with three walk the same path.
    owner: dict[int, object] = {}
    model_of_ep: dict[int, tuple] = {}
    for c in tb.ordered_subcomps:
        if c is dut or not declares_hook(c, "bfm_model"):
            continue
        for i, bm in enumerate(bfm_models(c)):
            for attr in _bfm_port_attrs(bm):
                ep = _bfm_port_endpoint(c, attr)
                owner[id(ep)] = c
                model_of_ep[id(ep)] = (c, bm, (id(c), i))

    # endpoint identity -> the other endpoints on its interface (so a DUT port finds its participant)
    peers: dict[int, list] = {}
    for iface in tb.interfaces.values():
        eps = [ep for ep in getattr(iface, "endpoints", {}).values()]
        for ep in eps:
            peers.setdefault(id(ep), []).extend(e for e in eps if e is not ep)

    def dyn_of(obj) -> tuple[tuple[str, str], ...]:
        return tuple((f, _render_dyn_value(v)) for f, v in sorted(discover_dyn_params(obj).items()))

    # Edges are discovered BEFORE the boundary walk: a model spanning both sides of the cut resolves
    # one of its ports to a channel variable, which does not exist until the edges are known.
    edges = _discover_behavioral_edges(tb, dut, model_of_ep)
    channel_of: dict[int, str] = {id(ep): e.chan for e in edges for ep in e.sides.values()}

    bundles = bundle_map(dut.boundary)
    # participant endpoint -> the DUT boundary port it faces.  Precomputed because a model's ports
    # are resolved as a set, not in the order the boundary happens to be walked.
    boundary_of: dict[int, tuple[str, ExtPort]] = {}
    joined_eps = rtl_joined_eps(dut)
    for entry in dut.boundary:
        name, dep = _unpack_boundary(entry)
        if kind_of_endpoint(dep) == "bram" or id(dep) in joined_eps:
            continue                                   # wrapper-internal: see _is_wrapper_internal
        port = _boundary_port(name, kind_of_endpoint(dep), 0, bundles.get(name))
        for peer in peers.get(id(dep), []):
            boundary_of.setdefault(id(peer), (name, port))

    shared: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    models: list[BfmInst] = []
    #: Endpoints a boundary-walk model already spans.  Emission of the edges consults it so a
    #: converter's RF port does not also get a separate channel peer.
    claimed_eps: set = set()
    #: Models already emitted, by identity.  A model spanning two boundary ports is ONE object; the
    #: second port it covers must not construct it again.  Shared models are exempt — there the same
    #: endpoint faces two bundles and two slave instances are exactly what is wanted.
    emitted: set = set()

    for entry in dut.boundary:
        name, ep = _unpack_boundary(entry)
        bundle = bundles.get(name)
        kind = kind_of_endpoint(ep)
        if kind == "bram" or id(ep) in joined_eps:
            # NOT a pin on the elaborated design: the wrapper joins this port to a memory inside the
            # synthesized scope, so there is nothing here for a testbench to drive and no BFM to look
            # up.  Skipping it is what keeps the BFM library untouched (plans/rtl_module.md S3) —
            # and if a memory ever DID need a model, the wrapper would be the thing that is wrong.
            #
            # The skip and the table now AGREE rather than being two answers to one question:
            # `BFM_DUALS["bram"]` is a row with `needs_model=False`, so `bfm_dual_class` says the
            # same thing this `continue` does if a walk ever reaches here anyway.
            continue
        port = _boundary_port(name, kind, 0, bundle)      # width irrelevant: we want xsi_prefix
        part = pep = None
        for peer in peers.get(id(ep), []):
            if id(peer) in owner:
                part, pep = owner[id(peer)], peer
                break
        if part is None:
            raise LoweringError(
                f"{type(tb).__name__}: DUT boundary port '{name}' is not wired to any testbench "
                f"participant — nothing would drive it, and the run would hang on that port."
            )
        _p, bm, key = model_of_ep[id(pep)]
        # Init-time config: every DynParam the participant carries, rendered to a C++ initializer.
        dyn = dyn_of(part)
        if bm.shared is not None:
            # A shared object's DynParams (a memory's load/dump segs) attach to the shared entry so
            # they emit once as `<shared>.<field> = ...;`; the per-bundle slave models carry none.
            # `bm.cls` here is the SHARED object's class (a `FlatMemory` arena), never the per-port
            # model — so the dual is resolved from the boundary kind alone, with nothing declared.
            shared.setdefault(bm.shared, (bm.cls, bm.shared, bm.extra_args, dyn))
            cls = bfm_dual_class(kind, None)
            models.append(BfmInst(cls, name, port.xsi_prefix, (bm.shared,),
                                  binds=("sim.dut()", f"{ports_ns}::{name}")))
            continue
        if key in emitted:
            continue          # this boundary port is covered by a model already constructed
        binds, prefix, chan = _resolve_model_binding(part, bm, ports_ns, boundary_of, channel_of)
        # The dual is resolved either way (a port with no dual is refused), but an example-local
        # model is the participant's own class on every port it spans.
        cls = bfm_dual_class(kind, bm.cls)
        if bm.header is not None:
            cls = bm.cls
            hdr = str(bfm_model_header(part, bm))
            if hdr not in local_headers:
                local_headers.append(hdr)
        models.append(BfmInst(cls, name, prefix or port.xsi_prefix,
                              bm.extra_args, dyn, channel=chan, binds=binds))
        emitted.add(key)
        claimed_eps.update(id(_bfm_port_endpoint(part, a)) for a in _bfm_port_attrs(bm))

    channels, peer_models = _emit_behavioral_edges(edges, model_of_ep, claimed_eps, dyn_of)
    models.extend(peer_models)

    # Every emitted C++ identifier lives in one struct scope, so a collision would shadow rather than
    # fail to compile -- a model silently binding the wrong thing.  Checked once, over all three
    # sources of names, rather than trusted.
    emitted: dict[str, str] = {}
    for kind, nm in ([("shared", s[1]) for s in shared.values()]
                     + [("channel", c.name) for c in channels]
                     + [("model", m.name) for m in models]):
        if nm in emitted:
            raise LoweringError(
                f"{type(tb).__name__}: the generated harness would declare {nm!r} twice (as a "
                f"{emitted[nm]} and as a {kind}), and the second would shadow the first. Rename the "
                f"interface or the DUT port it collides with."
            )
        emitted[nm] = kind

    return TbSpec(top_name=kernel_name(dut), shared=tuple(shared.values()),
                  models=tuple(models), channels=tuple(channels),
                  local_headers=tuple(local_headers))


def render_tb_harness(spec: TbSpec, ns: str | None = None) -> str:
    """Emit ``<top>_tb_harness.h`` — the testbench's participants, phases and fixed-N loop.

    This is the derivable half of an XSI testbench. What is left for the hand-written half is the
    *test*: what to put in memory, and what to check afterwards. The split is not arbitrary — the
    harness is a function of the component graph, and the golden is the thing the graph cannot know.

    **Why a fixed-N loop with no early termination**, and why that is the whole point: nothing here
    blocks, so there is no sequencing to schedule and the DUT's pipelining survives *by
    construction*. The source keeps offering commands the moment they are accepted, so the kernel is
    already on job j+1 while it is still storing job j. A loop that instead drove one job and awaited
    it would produce a correct result and destroy the overlap — silently.

    Completion time is NOT reported here: the sink timestamps its own words
    (``AxisSlave::cycle_of_word``). The loop's bound is a testbench constant, and conflating the two
    is how three of the four hand-written testbenches came to report a drain tail as latency.
    """
    # *ns* names this harness.  It defaults to the DUT's top, which is right when a DUT has one
    # testbench -- and every design had exactly one until an RF loopback and a DUT-alone gate came to
    # share `rf_pass_through`.  Two harnesses in one workspace need two namespaces and two include
    # guards, or the second silently takes the first's.
    ns = ns or f"{spec.top_name}_tb"
    ports_ns = f"{spec.top_name}_ports"
    guard = f"WAVEFLOW_GEN_{ns.upper()}_HARNESS_H"

    # A ctor param is a value the *test* must supply: a plain identifier that is not already a member
    # of the harness.  A literal ctor arg (e.g. an empty word vector "{}") is not an identifier, so it
    # is not a param; a shared arena or a channel is a member, so neither is one either.
    members = ({name for _cls, name, *_ in spec.shared} | {c.name for c in spec.channels})
    ctor_params: list[str] = []
    for m in spec.models:
        for a in m.args:
            if a.isidentifier() and a not in members and a not in ctor_params:
                ctor_params.append(a)

    lines = [
        f"#ifndef {guard}",
        f"#define {guard}",
        f"// {ns}_harness.h -- GENERATED by waveflow (build/composite_gen.py::render_tb_harness)",
        f"// from the {spec.top_name} testbench graph.  DO NOT EDIT: regenerate instead.",
        "//",
        "// The derivable half of an XSI testbench: which models drive which RTL ports, the three",
        "// per-cycle phases, and the run loop.  What it deliberately does NOT contain is the TEST --",
        "// what goes in memory and what is checked afterwards.  Those are the golden, and the graph",
        "// cannot know them.",
        '#include <cstdint>',
        '#include <string>',
        '#include <vector>',
        '#include "xsi_bfm.h"',
    ]
    # Only when the graph HAS a behavioral edge: a workspace with no channel should not carry a
    # dependency on the channel library, and every harness generated before this existed must stay
    # byte-identical.
    if spec.channels:
        lines.append('#include "xsi_channel.h"')
    # ...and whichever framework headers declare the classes this harness actually names.  Derived,
    # so a model living outside xsi_bfm.h is included because the spec names it, not because someone
    # remembered to.
    for hdr in _harness_extra_includes(spec):
        lines.append(f'#include "{hdr}"')
    # Example-local models (BfmModel.header), by file name: the workspace holds them beside this one.
    for hdr in spec.local_headers:
        lines.append(f'#include "{PurePath(hdr).name}"')
    lines += [
        f'#include "{ports_ns}.h"',
        "",
        f"namespace {ns} {{",
        "",
        "using namespace wfbfm;",
        "",
        "struct Harness {",
        "    // Declaration order IS construction order: the sim must exist before any model can",
        "    // resolve a port against it, and a shared arena before the slaves that serve from it.",
        "    XsiSim sim;",
    ]
    for cls, name, *_ in spec.shared:
        lines.append(f"    {cls} {name};")
    if spec.channels:
        lines.append("    // Behavioral edges. Declared BEFORE their peer models, so each channel's")
        lines.append("    // sample() commits before any peer observes it -- which is what makes the")
        lines.append("    // transfer independent of participant order (see xsi_channel.h).")
        for c in spec.channels:
            lines.append(f"    {c.cls} {c.name};")
    for m in spec.models:
        lines.append(f"    {m.cls} {m.name};")
    lines.append("    // Every participant by base pointer, in construction order (shared arenas")
    lines.append("    // first): the one list the five lifecycle phases iterate, mirroring how")
    lines.append("    // Simulation.run_sim() drives its SimObjs.")
    lines.append("    std::vector<wfbfm::XsiSimObj*> participants_;")

    params = ", ".join(f"const std::vector<uint64_t>& {p}" for p in ctor_params)
    sig = f"    explicit Harness(const std::string& wdb{', ' + params if params else ''})"
    inits = [f"sim({ports_ns}::DESIGN_DLL, wdb)"]
    for _cls, name, args, _dyn in spec.shared:
        inits.append(f"{name}({', '.join(args)})")
    for c in spec.channels:
        inits.append(f"{c.name}({', '.join(c.args)})")
    for m in spec.models:
        # `binds` is already resolved per port against the graph -- `(sim.dut(), ports::X)` for a
        # boundary port, a channel variable for a behavioral-edge port, and both in order for a model
        # that spans the cut.  The renderer does not re-derive it: which side of the cut a port sits
        # on is a fact about the graph, which is not in scope here.
        inits.append(f"{m.name}({', '.join(tuple(m.binds) + m.args)})")
    lines.append("")
    lines.append(sig)
    lines.append("      : " + ",\n        ".join(inits))
    lines.append("    {")
    lines.append("        // Every TB-driven input the models above do not themselves drive.  Absent")
    lines.append("        // names are skipped; an undriven input is X, and X on a handshake hangs.")
    lines.append(f"        sim.pin_low({ports_ns}::ZERO_PORTS, {ports_ns}::ZERO_PORTS_N);")
    lines.append("        // Register participants for the lifecycle phases (shared arenas first, so a")
    lines.append("        // memory's pre_sim runs before the models that serve from it).")
    for _cls, name, *_ in spec.shared:
        lines.append(f"        participants_.push_back(&{name});")
    for c in spec.channels:
        lines.append(f"        participants_.push_back(&{c.name});")
    for m in spec.models:
        lines.append(f"        participants_.push_back(&{m.name});")
    dyn_lines = [f"        {name}.{field} = {expr};"
                 for _cls, name, _args, dyn in spec.shared for field, expr in dyn]
    dyn_lines += [f"        {c.name}.{field} = {expr};"
                  for c in spec.channels for field, expr in c.dyn_params]
    dyn_lines += [f"        {m.name}.{field} = {expr};"
                  for m in spec.models for field, expr in m.dyn_params]
    if dyn_lines:
        lines.append("        // Init-time config (DynParams): each is a knob the pysim participant")
        lines.append("        // carries, emitted here as a member assignment (e.g. a model's bundle).")
        lines.extend(dyn_lines)
    lines.append("    }")

    # The five lifecycle phases, each iterating the one participant list.  A participant that does
    # not override a phase inherits XsiSimObj's no-op, so a passive memory costs only empty calls and
    # the per-cycle model order is unchanged from the old unrolled form.
    for phase in ("pre_sim", "sample", "update", "drive", "post_sim"):
        lines.append(f"    void {phase}() {{ for (auto* p : participants_) p->{phase}(); }}")

    lines += [
        "",
        "    /// Run exactly *n_cycles*.  No early termination: see the note in the file header --",
        "    /// nothing blocks, so the DUT's pipelining survives by construction.  Undersize n and",
        "    /// the caller's own completion check fails loudly rather than passing quietly.",
        "    void run(long n_cycles) {",
        "        pre_sim();                       // participants seed memory / load vectors",
        "        sim.reset([this]{ drive(); });",
        "        for (long c = 0; c < n_cycles; ++c) {",
        "            sim.clock_low();",
        "            sample();",
        "            sim.clock_high();",
        "            update();",
        "            drive();",
        "        }",
        "        post_sim();                      // participants dump results / collect metrics",
        "    }",
        "",
    ]
    if spec.stop_on is not None:
        lines += [
            f"    /// Run until {spec.stop_on}.done() -- the host has taken everything it asked for -- or",
            "    /// *n_max* cycles.  Returns the cycles run: the loop of run(), with the stop test.",
            "    long run_until(long n_max) {",
            "        pre_sim();",
            "        sim.reset([this]{ drive(); });",
            "        long c = 0;",
            f"        for (; c < n_max && !{spec.stop_on}.done(); ++c) {{",
            "            sim.clock_low();",
            "            sample();",
            "            sim.clock_high();",
            "            update();",
            "            drive();",
            "        }",
            "        post_sim();",
            "        return c;",
            "    }",
            "",
        ]
    lines += [
        "    void close() { sim.close(); }",
        "};",
        "",
        f"}}  // namespace {ns}",
        "",
        f"#endif  // {guard}",
    ]
    return "\n".join(lines) + "\n"


#: Channels of an m_axi bundle a testbench does NOT drive, by bundle kind.  The complement of what
#: the BFM's slave model drives: for a READ bundle the TB owns ARREADY/R*, so everything on the write
#: side (plus the R sidebands it does not source) is pinned low; for a WRITE bundle the TB owns
#: AWREADY/WREADY/B*, so the read side (plus the B sidebands) is pinned.  Pinned, not left floating:
#: an undriven input is X, and X on a handshake is a hang with no diagnostic.
_MAXI_UNDRIVEN = {
    "maxi_read": ("AWREADY", "WREADY", "BVALID", "BRESP", "BID", "BUSER",
                  "RRESP", "RID", "RUSER"),
    "maxi_write": ("ARREADY", "RVALID", "RDATA", "RLAST", "RRESP", "RID", "RUSER",
                   "BRESP", "BID", "BUSER"),
}

#: The AXI-Lite control slave Vitis creates for `offset=slave` m_axi ports.  Pinning it quiescent is
#: what makes every offset register read 0, i.e. element coordinates == byte addresses / BPW.  A
#: free-running top's pointers are `offset=off` (see :func:`_maxi_port`) and have no such slave.
_CONTROL_UNDRIVEN = (
    "s_axi_control_AWVALID", "s_axi_control_AWADDR", "s_axi_control_WVALID", "s_axi_control_WDATA",
    "s_axi_control_WSTRB", "s_axi_control_ARVALID", "s_axi_control_ARADDR", "s_axi_control_RREADY",
    "s_axi_control_BREADY",
)


def has_control_slave(ports) -> bool:
    """Whether a kernel with these boundary *ports* has the ``s_axi_control`` slave: Vitis creates it
    for an ``m_axi`` port with ``offset=slave``, so it is read off the pragmas, not assumed."""
    return any("offset=slave" in pr for p in ports for pr in p.pragmas)


def render_ports_h(spec: TopSpec) -> str:
    """Emit ``<top>_ports.h`` — the testbench's port binding, derived from *spec*.

    **Why this exists.**  A TB must name the same RTL ports the top's ``#pragma HLS INTERFACE`` lines
    create.  Hand-written, those two lists drift silently: rename a bundle and the TB keeps compiling
    and starts hanging.  Deriving both from ONE ``TopSpec`` makes that drift impossible by
    construction — this is the same spec :func:`render_top` renders the pragmas from.

    Emits, per boundary port, the RTL name prefix a BFM model binds against (an AXIS port keeps its
    own name; an ``m_axi`` port is named after its bundle), plus ``ZERO_PORTS`` — every TB-driven
    input the models do not otherwise drive, derived from the bundle kinds rather than hand-listed.

    Deliberately NOT parsed out of the generated RTL or the csynth report: those are downstream of
    the thing the TB is supposed to be testing, so binding to them would make a broken kernel look
    self-consistent.
    """
    # The namespace keeps the KERNEL's name (it is the kernel's port map, and every consumer already
    # spells it that way), but TOP and DESIGN_DLL name the module actually elaborated — the wrapper,
    # when there is one.  Those two are what the loader opens; naming the kernel there would load a
    # snapshot that does not exist, or worse, a stale one built from a previous flow.
    ns = f"{spec.top_name}_ports"
    guard = f"WAVEFLOW_GEN_{ns.upper()}_H"
    elab = spec.elab_top
    lines = [
        f"#ifndef {guard}",
        f"#define {guard}",
        f"// {ns}.h -- GENERATED by waveflow (build/composite_gen.py::render_ports_h) from the SAME",
        f"// TopSpec that emits {spec.top_name}'s interface pragmas.  DO NOT EDIT: regenerate instead.",
        "// One spec, two consumers -- so a testbench cannot drift from the kernel it drives.",
        "",
        f"namespace {ns} {{",
        "",
        f'static const char* const TOP        = "{elab}";',
        "",
        "// xelab -dll emits the platform's native shared library, so the name differs by OS.  The",
        "// conditional lives in the generated header rather than in the generator so ONE emitted",
        "// header serves a Windows and a Linux build of the same testbench.",
        "#ifdef _WIN32",
        f'static const char* const DESIGN_DLL = "xsim.dir/{elab}/xsimk.dll";',
        "#else",
        f'static const char* const DESIGN_DLL = "xsim.dir/{elab}/xsimk.so";',
        "#endif",
        "",
    ]
    for p in spec.pin_ports:
        comment = p.kind if p.kind else "?"
        if p.bundle:
            comment += f" on {p.bundle}"
        lines.append(f'static const char* const {p.name:<8} = "{p.xsi_prefix}";   // {comment}')

    zero: list[str] = []
    if has_control_slave(spec.pin_ports):
        zero.extend(_CONTROL_UNDRIVEN)
    for p in spec.pin_ports:
        for ch in _MAXI_UNDRIVEN.get(p.kind, ()):
            zero.append(f"{p.xsi_prefix}_{ch}")

    lines += [
        "",
        "// Every TB-driven input the interface models above do not themselves drive.  Absent names",
        "// are skipped at bind time (XsiSim::pin_low), so this may name channels a given kernel",
        "// does not expose.",
        "static const char* const ZERO_PORTS[] = {",
    ]
    lines += [f'    "{z}",' for z in zero]
    lines += [
        "};",
        "static const int ZERO_PORTS_N = (int)(sizeof(ZERO_PORTS)/sizeof(ZERO_PORTS[0]));",
        "",
        f"}}  // namespace {ns}",
        "",
        f"#endif  // {guard}",
    ]
    return "\n".join(lines) + "\n"


def render_tb_main(spec: TbSpec, n_cycles: int, ns: str | None = None,
                   harness_header: str | None = None, wdb: str | None = None) -> str:
    """Emit ``<top>_bfm_tb.cpp`` — the whole TB ``main``, now derivable from the graph.

    Once every participant loads its inputs in ``pre_sim`` and dumps its outputs in ``post_sim``, the
    main is just: construct the generated harness, run a fixed number of cycles, close.  There is no
    golden here — correctness is checked in Python from the dumped bundles (memory arena + the sink's
    capture with per-word arrival cycles), so nothing example-specific remains in the C++.
    """
    # See render_tb_harness on *ns*: one DUT may carry more than one testbench.
    ns = ns or f"{spec.top_name}_tb"
    harness_header = harness_header or f"{spec.top_name}_tb_harness.h"
    wdb = wdb or f"{spec.top_name}_bfm.wdb"
    lines = [
        f"// {spec.top_name}_bfm_tb.cpp -- GENERATED by waveflow (build/composite_gen.py::render_tb_main)",
        f"// from the {spec.top_name} testbench graph.  DO NOT EDIT: regenerate instead.",
        "//",
        "// The whole TB main: construct the generated harness, run a fixed number of cycles (the",
        "// participants load their input bundles in pre_sim and dump their outputs in post_sim), then",
        "// close.  No golden here -- correctness is checked in Python from the dumped output bundles.",
        f'#include "{harness_header}"',
        "",
        "int main() {",
        f'    {ns}::Harness h("{wdb}");',
        # The bound is the GENERATED default; a run's vectors/run.json may override it (a workload
        # sweep's points then share one compiled testbench -- wfbfm::run_param, xsi_bundle.h).
        f'    h.run(wfbfm::run_param("n_cycles", {int(n_cycles)}));',
        "    h.close();",
        "    return 0;",
        "}",
    ]
    return "\n".join(lines) + "\n"


def render_vectors_h(ns: str, scalars=None, arrays=None, note: str = "") -> str:
    """Emit a plain-C++ header of generated test vectors: ``<ns>.h``.

    **Why data, and not a generated packer.**  An XSI testbench is compiled by mingw g++ against the
    xsim headers ONLY — it cannot include the schema's own C++ (``copy_cmd.h`` needs ``ap_int.h`` /
    ``hls_stream.h``).  So a TB physically cannot call ``CopyCmd::write_stream``, which is why the
    hand-written ones re-implemented the packing (``src | dst<<32``) in C++ and why that
    re-implementation could drift from the schema silently.

    Emitting the **output** of the real ``DataSchema.serialize()`` sidesteps that: the schema stays
    the single source, and no second implementation exists to drift.  The alternative — generating a
    plain-C++ packer from the schema — would create exactly the second implementation we are trying
    to delete.

    Deliberately HLS-free: ``int`` / ``uint64_t`` only, so the header compiles in a host toolchain.

    *scalars* is ``{name: int}``; *arrays* is ``{name: (cpp_type, values)}``.
    """
    scalars = scalars or {}
    arrays = arrays or {}
    guard = f"WAVEFLOW_GEN_{ns.upper()}_H"
    lines = [
        f"#ifndef {guard}",
        f"#define {guard}",
        f"// {ns}.h -- GENERATED by waveflow (build/composite_gen.py::render_vectors_h).",
        "// DO NOT EDIT: regenerate instead.  Plain C++ (no HLS types) so a host-compiled testbench",
        "// can include it.  Command words are the output of the schema's own serialize() -- the",
        "// testbench never re-implements a packing rule, so it cannot drift from the schema.",
    ]
    if note:
        lines += [f"// {ln}" for ln in note.strip().splitlines()]
    lines += ["#include <cstdint>", "", f"namespace {ns} {{", ""]

    for k, v in scalars.items():
        lines.append(f"static const int {k} = {int(v)};")
    if scalars and arrays:
        lines.append("")
    for k, (cpp_t, vals) in arrays.items():
        vals = list(vals)
        body = ", ".join(
            (f"{int(v)}ULL" if cpp_t == "uint64_t" else str(int(v))) for v in vals
        )
        lines.append(f"static const {cpp_t} {k}[{len(vals)}] = {{ {body} }};")

    lines += ["", f"}}  // namespace {ns}", "", f"#endif  // {guard}"]
    return "\n".join(lines) + "\n"


def unlowered_maxi_bundles(root, top_name: str) -> list[str]:
    """The ``m_axi`` bundles *top_name*'s generated source declares with no AXI master adapter in its
    csynth RTL, sorted -- empty when every one was lowered, or when there is no generated source.
    ``run_vitis_hls`` re-runs csynth once on a non-empty answer; :func:`check_maxi_lowered` refuses it."""
    import re
    from pathlib import Path

    src = Path(root) / GEN_DIR / f"{top_name}.cpp"
    if not src.is_file():
        return []
    bundles = set(re.findall(r"#pragma HLS INTERFACE m_axi port=\w+\s.*?bundle=(\w+)",
                             src.read_text(encoding="utf-8")))
    vdir = Path(root) / f"{top_name}_proj" / "solution1" / "syn" / "verilog"
    return sorted(b for b in bundles if not (vdir / f"{top_name}_{b}_m_axi.v").is_file())


def check_maxi_lowered(root, top_name: str) -> None:
    """Refuse a csynth result whose ``m_axi`` ports were not lowered to AXI masters.

    **Seen twice (Vitis 2025.1, 2026-10-10), never reproduced on demand.**  csynth of a top whose
    pragmas declare ``m_axi`` (``offset=off`` + ``stable``) reported success with every pointer lowered
    to a plain register port -- ``HLS 214-450 Ignore address on register port 'm_mem'``, no
    ``<top>_<bundle>_m_axi.v``, no AXI pins -- and an unchanged re-run was correct.  (Since 2026-10-17
``run_vitis_hls`` re-runs such a csynth once by itself: the mimo_cg unit bench hit it in 3 of 5
unchanged runs.  This check is what remains if the re-run drops them too.)  Nothing downstream
    says so until XSI fails to bind a port (``FATAL: port 'ap_rst_n' not found``), or worse, never
    binds it at all.  So right after csynth, before the stamp vouches for it: every ``m_axi`` bundle the
    top's source declares must have its adapter in the RTL.  ``plans/maxi_pointer_fifo.md``.
    """
    missing = unlowered_maxi_bundles(root, top_name)
    if missing:
        raise RuntimeError(
            f"csynth of {top_name} declared m_axi bundle(s) {missing} but produced no AXI master for "
            f"them -- Vitis lowered the pointer to a register port (look for HLS 214-450 in the log). "
            f"Re-run csynth; see composite_gen.check_maxi_lowered.")


def render_rtl_f(top_name: str, root, extra: tuple[str, ...] = (), *,
                 stamp_sources: bool = True) -> str:
    """Emit the ``xvlog`` file list (``rtl_<top>.f``) for *top*'s elaborated RTL.

    *extra* names further sources, **relative to the ``xsi/`` directory the ``.f`` lives in** and
    appended in the order given — the hand-written memory and the wrapper, for a design that has
    them.  They come last because a wrapper instantiates the kernel: not a requirement of ``xvlog``,
    which resolves across the whole file set, but the reading order a human needs.

    Note that a ``.f`` naming only the top does **not** elaborate: the witness needed all four of
    csynth's generated files (``rx.v``, ``rx_read_task.v``, ``rx_write_task.v``,
    ``rx_regslice_both.v``).  That is why the kernel half of this list is a glob of what csynth
    actually produced rather than a list anybody maintains.

    **Why generate it.**  This list was hand-maintained, and it names RTL modules explicitly — so a
    module rename silently invalidates it.  Combined with a cached ``xsimk.dll`` that is how a stale
    ``.f`` fakes a PASS: xvlog compiles a file set that no longer matches the design, xelab reuses
    what it already built, and the run goes green while proving nothing.  It bit us for real when a
    generated task body renamed ``..._s_r_xfer_msg_RAM`` to ``..._s_mr_xfer_msg_RAM`` (the body's
    local is ``mr``, not ``r``).

    *root* is the example directory holding ``<top>_proj/``; paths are emitted relative to the
    sibling ``xsi/`` directory the ``.f`` lives in.  Requires csynth to have run.

    **The one shared post-csynth hook.**  Eleven example builds call this from their ``CSynthStep``
    right after Vitis returns, which makes it the single place that knows "this RTL was just built,
    and these were its sources".  So it also writes the source stamp
    (:func:`~waveflow.build.rtl_digest.write_stamp`) that
    :func:`~waveflow.build.trace_steps.rtl_staleness` compares against -- one hook, not fifteen.

    ``stamp_sources=False`` is for the callers that re-render the ``.f`` **without** having run
    csynth: every XSI gate does that, deliberately, because a committed ``.f`` naming a renamed
    module plus a cached ``xsimk.dll`` is how a run goes green while proving nothing.  Such a caller
    must not stamp -- a stamp written then would record today's sources against yesterday's RTL,
    which is the guard quietly switching itself off.  ``tests/build/test_rtl_digest.py`` asserts
    every call site under ``tests/`` passes it, so the next gate cannot forget.
    """
    from pathlib import Path

    from waveflow.build.rtl_digest import write_stamp

    vdir = Path(root) / f"{top_name}_proj" / "solution1" / "syn" / "verilog"
    if not vdir.is_dir():
        raise FileNotFoundError(
            f"No elaborated RTL at {vdir} — run csynth for '{top_name}' before generating its .f"
        )
    names = sorted(p.name for p in vdir.glob("*.v"))
    if not names:
        raise FileNotFoundError(f"No .v files in {vdir} — csynth for '{top_name}' produced no RTL")
    if stamp_sources:
        check_maxi_lowered(root, top_name)
        write_stamp(root, top_name)
    # ROM initialization data.  csynth writes a constant table it maps to a ROM as a `.dat` beside the
    # `.v`, loaded with `$readmemh("./<name>.dat")` -- a path relative to the SIMULATOR's working
    # directory, which is `xsi/`, not the verilog dir.  Without the copy XSI loads nothing, the ROM
    # reads as zero, and the run completes silently with wrong numbers: VitisFft at L=1024 (its
    # twiddles move into a ROM there) produced 4 correct outputs of 1024 until this was added.
    xsi = Path(root) / "xsi"
    if xsi.is_dir():
        import shutil
        for dat in vdir.glob("*.dat"):
            shutil.copyfile(dat, xsi / dat.name)
    return ("".join(f"../{top_name}_proj/solution1/syn/verilog/{n}\n" for n in names)
            + "".join(f"{e}\n" for e in extra))


#: The default csynth target when no platform is selected — the historical hardcoded values, kept so an
#: example built without a ``platform`` emits byte-identical TCL (and therefore identical RTL).
#:
#: .. warning::
#:
#:    **This part string is wrong as a Pynq-Z2 part and is kept anyway.**  ``xc7z020clg484`` is the
#:    *ZedBoard* package; a Pynq-Z2 is ``xc7z020clg400``.  It is not corrected here because the whole
#:    of ``waveflow/calib/`` — the ``zynq7020_bfm_100mhz`` platform and every resource/timing fit in
#:    it — was measured against *this* string, and every non-RF cycle gate was recorded from RTL
#:    synthesized for it.  Changing it invalidates the corpus and re-records the gates, which is a
#:    separate and larger job than any build touching this constant is doing.  Recorded here so the
#:    next person does not rediscover it.
DEFAULT_PART = "xc7z020clg484-1"
DEFAULT_PERIOD_NS = 10

#: The **RFSoC 4x2** csynth target, selected per example by the RF builds.
#:
#: A part is a per-example choice and the RF examples are the reason it had to become one: an
#: ``xc7z020`` physically cannot host an RF data converter, so ``fire_cycles``, the ``check_rate``
#: ceilings and every number in ``docs/guide/rf/`` were being measured on a device that cannot run
#: the design.  Non-RF examples deliberately keep :data:`DEFAULT_PART`, because their gates and the
#: calibration corpus are fit against it and re-targeting them would invalidate both for no benefit.
RFSOC4X2_PART = "xczu48dr-ffvg1517-2-e"

#: The fabric clock the RF model's arithmetic is written against — ``check_rate``,
#: ``words_per_cycle`` and every ceiling in ``docs/guide/rf/``.  It is also what the RF examples
#: synthesize at, single-sourced here so the model's premise and the RTL's target cannot drift apart
#: (they had: the model assumed 300 MHz while csynth targeted 100, until PR #162).
#:
#: **250 MHz is forced by the geometry, not chosen for headroom.**  The AXIS word carries
#: ``samp_per_word`` samples, so ``f_axis = samp_rate / samp_per_word`` and ``samp_per_word`` is an
#: integer — a sample cannot straddle a slot.  For a 1 GSPS converter that gives
#: ``1000 / 250 = 4`` exactly, where 300 MHz would need ``1000/300 = 3.33`` samples per word, which
#: is not a thing.  300 MHz was never an engineering choice; it came from the guide's illustrative
#: arithmetic and propagated.
#:
#: It also leaves ~40% margin against the measured csynth Fmax (400–547 MHz) rather than ~25%, and
#: those are **pre-route estimates**, so the margin is doing real work.
RFSOC4X2_CLK_HZ = 250e6

#: 4.0 ns — exactly ``1e9 / RFSOC4X2_CLK_HZ``, with no rounding to reason about.  (The 300 MHz it
#: replaced could not be stated exactly: 3.333 ns is 300.03 MHz.)
RFSOC4X2_PERIOD_NS = 4.0


def tcl_target(config) -> tuple[str, float]:
    """The ``(part, period_ns)`` a csynth TCL should pin, taken from *config*'s resolved platform.

    This is the single-source link: a build that selected a :class:`~waveflow.calib.platform.Platform`
    synthesises for *its* part/clock (so the RTL the calibration measures is the RTL the platform's fit
    is valid for); a build with no board or platform falls back to the historical default."""
    if getattr(config, "board", None) is not None:
        return config.part, 1e9 / config.clk_freq
    info = getattr(config, "platform_info", None) if config is not None else None
    if info is None:
        return DEFAULT_PART, DEFAULT_PERIOD_NS
    part = info.part or DEFAULT_PART
    period = info.synth_period_ns or DEFAULT_PERIOD_NS
    return part, period


def tcl_path(root, top_name: str):
    """Where *top_name*'s generated csynth script goes: ``<root>/gen/<top>.tcl``, beside its top.

    In ``gen/`` so the script is deleted with the rest of the build output; run it with
    ``work_dir=<root>`` (its paths, and ``<top>_proj/``, are relative to the example root)."""
    from pathlib import Path
    return Path(root) / GEN_DIR / f"{top_name}.tcl"


def render_tcl(top_name: str, extra_sources: tuple[str, ...] = (), *,
               part: str = DEFAULT_PART, period_ns: float = DEFAULT_PERIOD_NS,
               solution_config: tuple[str, ...] = (),
               include_dirs: tuple[str, ...] = (),
               defines: tuple[str, ...] = ()) -> str:
    """Emit a csynth ``.tcl`` for ``vitis-run --mode hls --tcl`` (concrete width baked in, so the
    cflags carry only the include path — no ``-DMEM_DW``).

    *solution_config* are extra tcl lines emitted after ``create_clock`` and before
    ``csynth_design`` — solution-level settings that change the RTL rather than the schedule.  The
    one this exists for is ``config_rtl -reset state``: an ``hls::task`` that writes before it reads
    advances its state during reset, and the solution-level setting resets every state register,
    the pipeline registers a looped body keeps its state in included.  ``#pragma HLS reset`` in
    the body resets only the statics it names (it does take, Vitis 2025.1: csynth's "power-on
    initialization" warning is printed whether or not it did); whether that alone closes the
    trap in ``tests/gates/rf_repeat_play`` was never measured.

    **Opt-in, and deliberately not the default.**  Turning it on globally would add reset logic to
    every generated top, and several of those are gated on exact RTL cycle counts — so the safe
    change is the one a build asks for.  See ``tests/gates/rf_repeat_play``.

    *extra_sources* are additional ``.cpp`` paths (relative to the example root) to add to the
    project.  A self-contained hand-written task body needs none; a **generated** body whose
    ``@synthesizable`` hooks live in their own translation units needs each hook impl added here, or
    csynth cannot resolve them.

    *part* / *period_ns* pin the synthesis target — pass :func:`tcl_target` of the build's config to
    drive them from the selected platform; the defaults reproduce the historical part and clock.

    The include path is ``-Isrc -Iinclude``, **``src/`` first**: a hand-written body in ``src/`` must
    win over any same-named file in ``include/`` (build output -- a leftover copy there is exactly the
    file that must never be compiled instead).  A ``src/`` that does not exist is harmless.  The
    script runs with the example root as working directory, wherever it is written (:func:`tcl_path`).

    *include_dirs* are additional ``-I`` paths appended to ``$cf``, for a body that includes
    headers living outside the generated ``include/`` directory.  The case this exists for is
    vendor IP: ``waveflow/vitis_l1`` wraps ``xf::dsp::fft::fft<>``, whose headers stay in the Vitis
    install and are reached with an include path rather than copied
    (:mod:`waveflow.build.vitis_l1_step` resolves it).  **Empty by default**, so every existing
    generated top renders byte-for-byte as before — several are gated on exact RTL cycle counts, and
    a changed TCL is a changed build.

    *defines* are preprocessor names appended to ``$cf`` as ``-D<name>``, for a body that needs a
    vendor header configured before its first include -- which a generated top's ``hls_task.h``
    makes impossible from the body itself.  The case this exists for is the vector unit's execute
    task: ``hls::read_buf`` / ``hls::write_buf`` exist only under ``EXPLICIT_ACQUIRE_RELEASE``
    (:data:`waveflow.vecunit.hls.DEFINES`).  **Empty by default**, for the same reason as
    *include_dirs*."""
    extra = "".join(f"add_files {s} -cflags $cf\n" for s in extra_sources)
    # Forward slashes: the flags sit inside a Tcl double-quoted string, where a Windows path's
    # backslashes are escapes (a path under C:/Xilinx/2025.1/tps reached the compiler mangled).
    from pathlib import PureWindowsPath
    incs = "".join(f" -I{PureWindowsPath(d).as_posix()}" for d in include_dirs)
    incs += "".join(f" -D{d}" for d in defines)
    period = int(period_ns) if float(period_ns).is_integer() else period_ns
    cfg = "".join(f"{line}\n" for line in solution_config)
    return f"""\
set part {{{part}}}
set cf "-I{SRC_DIR} -I{INCLUDE_DIR}{incs}"
puts "WAVEFLOW_INFO: {top_name}"
open_project -reset {top_name}_proj
set_top {top_name}
add_files {GEN_DIR}/{top_name}.cpp -cflags $cf
{extra}open_solution -reset "solution1"
set_part $part
create_clock -period {period}
{cfg}if {{[catch {{csynth_design}} res]}} {{ puts "WAVEFLOW_ERROR: csynth"; puts $res; exit 1 }}
puts "WAVEFLOW_CSYNTH_OK"
exit 0
"""
