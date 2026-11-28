"""mm_adaptor_gen.py — Verilog wiring for the memory-mapped slave adaptor (``plans/mm_slave_adaptor.md``).

The adaptor is hand-written leaves (``waveflow/build/rtl/``) joined by generated wiring.  This module
is the wiring: it emits the nets and instances that put :file:`axi_slave_front.v` and the leaves
behind an AXI4 port group, and lists the leaf sources xvlog needs.  It writes no datapath — the
leaves are fixed files whose widths and depths ride on Verilog parameters.

Two shapes:

* :func:`render_view_slot` — one view per front, each view its own crossbar MI slot (Stages 1-2);
* :func:`render_adaptor_slot` — several views behind ONE front, with a generated address decoder
  (Stage 4).  The decoder is the only generated logic, and it is a table.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from waveflow.hw.mm_adaptor import VIEW_BYTES, ViewPlacement, place_views

from waveflow.build.axi_xbar import axi_signals

RTL_DIR = Path(__file__).resolve().parent / "rtl"

#: The AXI4 signals axi_slave_front has a pin for.  The rest of a full AXI4 group (LOCK, CACHE, PROT,
#: QOS, REGION) carry nothing a FIFO or register bank can honour, so they stay unconnected nets.
_FRONT_SIGS = ("AWID", "AWADDR", "AWLEN", "AWSIZE", "AWBURST", "AWVALID", "AWREADY", "WDATA", "WSTRB",
               "WLAST", "WVALID", "WREADY", "BID", "BRESP", "BVALID", "BREADY", "ARID", "ARADDR",
               "ARLEN", "ARSIZE", "ARBURST", "ARVALID", "ARREADY", "RID", "RDATA", "RRESP", "RLAST",
               "RVALID", "RREADY")


@dataclass(frozen=True)
class QueueView:
    """One queue window.  ``kind`` is ``"in"`` (bus writes push a stream to the kernel) or ``"out"``
    (the kernel's stream is drained by bus reads).  ``axis`` names the kernel-side AXIS port group:
    nets ``<axis>_TDATA`` / ``_TVALID`` / ``_TREADY`` / ``_TLAST``."""

    name: str
    kind: str
    axis: str
    depth: int = 512
    law: int = 12
    #: The pysim object this view realizes (its ``MemSlave*`` module) -- what the instance inventory
    #: records as the leaf's owner.  Not part of the view's value.
    owner: object = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.kind not in ("in", "out"):
            raise ValueError(f"QueueView kind must be 'in' or 'out', got {self.kind!r}")
        if self.depth < 2 or self.depth & (self.depth - 1):
            raise ValueError(f"QueueView depth must be a power of two >= 2, got {self.depth}")
        if self.law < 12:
            raise ValueError("a queue window is at least 4 KB (law >= 12): one AXI burst may not "
                             "cross a 4 KB boundary, and the window must hold a maximal burst")

    #: Read requests the front keeps outstanding for this view to stream a beat a cycle
    #: (:func:`rd_outst_of`): its leaf answers the cycle after a request.
    rd_outst = 1

    @property
    def module(self) -> str:
        return "mm_queue_in" if self.kind == "in" else "mm_queue_out"

    @property
    def inst(self) -> str:
        return f"u_{self.name}"

    def leaf_params(self, dw: int) -> dict[str, int]:
        return {"DW": dw, "LAW": self.law, "DEPTH": self.depth}


@dataclass(frozen=True)
class RegBankView:
    """A register-bank window (``mm_regbank.v``): ``ncfg`` config words behind shadow-and-commit,
    sent to the kernel on the AXIS group ``cfg_axis``; ``nstat`` status words, taken from the
    kernel's AXIS group ``status_axis``.  Layout: shadow at ``[0, W/2)``, COMMIT at ``W/2``, status
    at ``3W/4`` (``W = 2**law`` bytes)."""

    name: str
    ncfg: int
    nstat: int
    cfg_axis: str
    status_axis: str
    law: int = 12
    owner: object = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.law < 12:
            raise ValueError("a register-bank window is at least 4 KB (law >= 12)")
        if not 1 <= self.ncfg or not 1 <= self.nstat:
            raise ValueError("a register bank needs at least one config and one status word")

    module = "mm_regbank"
    rd_outst = 1

    @property
    def inst(self) -> str:
        return f"u_{self.name}"

    def leaf_params(self, dw: int) -> dict[str, int]:
        return {"DW": dw, "LAW": self.law, "NCFG": self.ncfg, "NSTAT": self.nstat}

    def commit_offset(self) -> int:
        return 1 << (self.law - 1)

    def status_offset(self) -> int:
        return 3 << (self.law - 2)


@dataclass(frozen=True)
class CreditInView:
    """A credit-in window (``mm_credit_in.v``): the producer end of a routed credit stream
    (``plans/mm_credit_stream.md`` D2).  Bus writes replace a latest-value register; the kernel
    receives each new value on the AXIS group ``axis``.  A write never waits."""

    name: str
    axis: str
    law: int = 12
    owner: object = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.law < 12:
            raise ValueError("a credit window is at least 4 KB (law >= 12)")

    module = "mm_credit_in"
    rd_outst = 1

    @property
    def inst(self) -> str:
        return f"u_{self.name}"

    def leaf_params(self, dw: int) -> dict[str, int]:
        return {"DW": dw, "LAW": self.law}


@dataclass(frozen=True)
class BramView:
    """A BRAM window (``mm_bram_port.v`` on port A of a ``bram_t2p`` holding ``2**baw`` words).

    The memory is instantiated with the view; its port B -- the kernel's -- lands on the nets
    ``<kport>_addr`` / ``_en`` / ``_we`` / ``_din`` / ``_dout``.  The leaf's read latency is read from
    ``bram_t2p.v``'s published ``READ_LATENCY`` (:func:`bram_read_latency`), never declared here."""

    name: str
    kport: str
    baw: int = 9
    law: int = 12
    owner: object = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.law < 12:
            raise ValueError("a BRAM window is at least 4 KB (law >= 12)")
        if self.baw < 1:
            raise ValueError("a BRAM needs at least one address bit")

    module = "mm_bram_port"
    mem_module = "bram_t2p"
    #: One read in flight at the leaf itself (``LAT + 1`` cycles a word): more outstanding at the
    #: front would not make it faster.
    rd_outst = 1
    #: The memory's port B -- the kernel's -- tied off, when no kernel holds it (an on-chip memory
    #: reached only over the bus): its inputs low, its read data left open.  What the system top
    #: renders, stated here so the memory's identity can carry it (``RtlInstance.ties``).
    IDLE_TIES = (("b_addr", "0"), ("b_en", "0"), ("b_din", "0"), ("b_we", "0"), ("b_dout", ""))

    @property
    def inst(self) -> str:
        return f"u_{self.name}"

    @property
    def mem_inst(self) -> str:
        """The memory itself: a second instance, brought by the view."""
        return f"u_{self.name}_mem"

    def leaf_params(self, dw: int) -> dict[str, int]:
        return {"DW": dw, "LAW": self.law, "BAW": self.baw, "LAT": bram_read_latency()}

    def mem_params(self, dw: int) -> dict[str, int]:
        return {"DW": dw, "AW": self.baw}


@dataclass(frozen=True)
class BramViewP1(BramView):
    """A BRAM window whose leaf is ``mm_bram_port_p1.v``: a read word every cycle, its response the
    memory's own output register, unregistered on its way to the read channel
    (:class:`~waveflow.hw.memory.PipelinedMemoryMod`).  Measured to close at 4 ns on ``xczu48dr``
    alone and behind the crossbar (the leaf's header has the numbers); everything else is
    :class:`BramView`'s."""

    module = "mm_bram_port_p1"


@dataclass(frozen=True)
class BramViewPipe(BramView):
    """A BRAM window whose leaf is ``mm_bram_port_pipe.v``: a read word every cycle **and** a registered
    response (the memory's output register, then a response register), so no timing path runs from the
    memory to the read data (``plans/bram_fullrate_port.md``).  Its answer comes ``LAT + 1``
    cycles after a request, so the front keeps that many reads outstanding (:attr:`rd_outst`, the
    front's ``RD_OUTST``); everything else is :class:`BramView`'s."""

    module = "mm_bram_port_pipe"

    @property
    def rd_outst(self) -> int:
        """``LAT + 1``: the BRAM's output register and the response register."""
        return bram_read_latency() + 1


#: The BRAM window of each memory leaf a memory class may name (``MemoryMod.BRAM_LEAF``).
BRAM_VIEWS: dict[str, type[BramView]] = {"mm_bram_port": BramView, "mm_bram_port_p1": BramViewP1,
                                         "mm_bram_port_pipe": BramViewPipe}


def bram_read_latency() -> int:
    """``bram_t2p.v``'s published read latency -- the single source the leaf's ``LAT`` comes from."""
    from waveflow.build.rtl_gen import RtlModule, rtl_read_latency
    lat = rtl_read_latency(RtlModule(module="bram_t2p", files=("bram_t2p.v",), ports={}, params=(),
                                     clock="clk"))
    if lat is None:                                     # pragma: no cover - guarded by the file
        raise ValueError("bram_t2p.v publishes no READ_LATENCY")
    return lat


#: Every hand-written leaf (``<module>.v`` in :data:`RTL_DIR`) -> the leaves it instantiates.
LEAF_DEPS: dict[str, tuple[str, ...]] = {
    "mm_sync_fifo": (), "axi_slave_front": (), "mm_queue_in": ("mm_sync_fifo",),
    "mm_queue_out": ("mm_sync_fifo",), "mm_regbank": (), "mm_bram_port": (), "bram_t2p": (),
    "mm_credit_in": (), "mm_bram_port_p1": (), "mm_bram_port_pipe": (),
}


def leaf_module_sources(module: str) -> tuple[Path, ...]:
    """The sources one instance of leaf *module* needs: its own file, then the files of every leaf
    it instantiates (transitively)."""
    if module not in LEAF_DEPS:
        raise KeyError(f"{module!r} is not a hand-written leaf in {RTL_DIR}")
    mods = [module]
    for m in mods:
        mods += [d for d in LEAF_DEPS[m] if d not in mods]
    return tuple(RTL_DIR / f"{m}.v" for m in mods)


def leaf_sources() -> list[Path]:
    """Every hand-written adaptor source, for an xvlog file list (order-independent).  A system top
    compiles only the ones its instances use (``SystemTopSpec.sources``)."""
    return [RTL_DIR / f"{m}.v" for m in LEAF_DEPS]


def front_inst(n: str) -> str:
    """The instance name of the ``axi_slave_front`` serving view or adaptor *n*."""
    return f"u_{n}_front"


def rd_outst_of(views) -> int:
    """The front's ``RD_OUTST`` for a slot holding *views*: the most read requests any of them needs
    outstanding to stream a beat a cycle (each view's ``rd_outst``).  The one place it is decided:
    the renderers and the instance inventory (``system_top``) all ask here."""
    return max((int(getattr(v, "rd_outst", 1)) for v in views), default=1)


def front_params(dw: int, addr_width: int, id_width: int, law: int,
                 rd_outst: int = 1) -> dict[str, int]:
    """The front's parameters.  ``RD_OUTST`` appears only when it is not the default 1, so every
    adaptor without a pipelined leaf renders -- and keys -- exactly as before it existed."""
    out = {"DW": dw, "AW": addr_width, "IDW": id_width, "LAW": law}
    if int(rd_outst) != 1:
        if int(rd_outst) < 1:
            raise ValueError(f"RD_OUTST must be at least 1, got {rd_outst}")
        out["RD_OUTST"] = int(rd_outst)
    return out


def order_fifo_inst(n: str) -> str:
    """The instance name of the order FIFO in the decoder of adaptor *n* (``RD_OUTST > 1``)."""
    return f"u_{n}_order"


def order_fifo_params(views) -> dict[str, int] | None:
    """The order FIFO's ``mm_sync_fifo`` parameters for an adaptor holding *views*, or ``None`` when it
    needs none (``RD_OUTST = 1``: a select latched at the request is enough).  Each entry is the view
    index and a hole bit.

    The depth is ``RD_OUTST + 1`` rounded up to a power of two (the FIFO's own rule), not
    ``RD_OUTST``: with ``RD_OUTST`` reads outstanding the front issues the next in the same cycle it
    takes a response, and ``mm_sync_fifo`` refuses a push while full even when it pops in that cycle.
    At ``DEPTH = RD_OUTST`` that push was dropped, the FIFO fell behind the front, and a read of the
    hole was never answered (``tests/build/test_mm_bram_pipe_xsi.py``, the first run)."""
    rd = rd_outst_of(views)
    if rd == 1:
        return None
    sb = view_index_bits(len(views))
    depth = 2
    while depth < rd + 1:
        depth *= 2
    return {"W": max(sb, 1) + 1, "DEPTH": depth}


def verilog_params(params: dict[str, int]) -> str:
    """``#(.K(v), ...)``: an instance's parameter list, from the dict the inventory records."""
    return "#(" + ", ".join(f".{k}({v})" for k, v in params.items()) + ")"


# ---------------------------------------------------------------------------
# Pieces: the request-bus nets, the front, a leaf
# ---------------------------------------------------------------------------

_AXIS = ("TDATA", "TVALID", "TREADY", "TLAST")
_ZERO1 = "1'b0"


def _axis_conns(side: str, prefix: str) -> str:
    return ",\n".join(f"    .{side}_{s}({prefix}_{s})" for s in _AXIS)


def _req_conns(n: str) -> list[str]:
    return [
        f"    .req_valid({n}_req_valid), .req_ready({n}_req_ready), .req_we({n}_req_we),",
        f"    .req_addr({n}_req_addr), .req_wdata({n}_req_wdata),",
        f"    .rsp_valid({n}_rsp_valid), .rsp_ready({n}_rsp_ready), .rsp_rdata({n}_rsp_rdata),",
        f"    .rsp_err({n}_rsp_err)",
    ]


def _req_wires(n: str, law: int, dw: int) -> list[str]:
    """The request-bus nets ``<n>_req_*`` / ``<n>_rsp_*`` (the contract in axi_slave_front.v)."""
    return [
        f"  wire {n}_req_valid, {n}_req_ready, {n}_req_we, {n}_rsp_valid, {n}_rsp_ready, {n}_rsp_err;",
        f"  wire [{law - 1}:0] {n}_req_addr;",
        f"  wire [{dw - 1}:0] {n}_req_wdata, {n}_rsp_rdata;",
    ]


def _front_inst(n: str, law: int, axi: str, dw: int, addr_width: int, id_width: int,
                rd_outst: int = 1) -> list[str]:
    """``axi_slave_front`` behind the AXI4 nets ``<axi>_<SIG>``, driving the request bus ``<n>_req_*``."""
    params = front_params(dw, addr_width, id_width, law, rd_outst)
    lines = [f"  axi_slave_front {verilog_params(params)} "
             f"{front_inst(n)} (", "    .ap_clk(ap_clk), .ap_rst_n(ap_rst_n),"]
    lines += [f"    .s_axi_{s}({axi}_{s})," for s in _FRONT_SIGS]
    lines += _req_conns(n)
    lines.append("  );")
    return lines


def _leaf_inst(view, dw: int) -> list[str]:
    """The view's hand-written leaf on the request bus ``<view.name>_req_*``."""
    n = view.name
    if not isinstance(view, (QueueView, CreditInView, RegBankView, BramView)):
        raise TypeError(f"no adaptor leaf for view type {type(view).__name__}")
    head = f"  {view.module} {verilog_params(view.leaf_params(dw))} {view.inst} ("
    if isinstance(view, QueueView):
        side = "m_axis" if view.kind == "in" else "s_axis"
        # The interrupt (plans/mm_irq.md): the net <view>_irq, for the top to route to its host.
        streams = [_axis_conns(side, view.axis) + ",", f"    .irq({n}_irq)"]
        req = _req_conns(n)
        req[-1] += ","
        return [f"  wire {n}_irq;", head, "    .ap_clk(ap_clk), .ap_rst_n(ap_rst_n),", *req,
                *streams, "  );"]
    elif isinstance(view, CreditInView):
        streams = [_axis_conns("m_axis", view.axis)]
    elif isinstance(view, RegBankView):
        streams = [_axis_conns("m_cfg", view.cfg_axis) + ",", _axis_conns("s_status", view.status_axis)]
    else:
        k = view.kport
        mem = [
            f"  wire [31:0] {n}_a_addr; wire {n}_a_en; wire [1:0] {n}_a_we;",
            f"  wire [{dw - 1}:0] {n}_a_din, {n}_a_dout;",
            f"  {view.mem_module} {verilog_params(view.mem_params(dw))} {view.mem_inst} (",
            "    .clk(ap_clk),",
            f"    .a_addr({n}_a_addr), .a_en({n}_a_en), .a_din({n}_a_din), .a_we({n}_a_we), "
            f".a_dout({n}_a_dout),",
            f"    .b_addr({k}_addr), .b_en({k}_en), .b_din({k}_din), .b_we({k}_we), .b_dout({k}_dout)",
            "  );",
        ]
        streams = [f"    .bram_addr({n}_a_addr), .bram_en({n}_a_en), .bram_we({n}_a_we),",
                   f"    .bram_din({n}_a_din), .bram_dout({n}_a_dout)"]
        req = _req_conns(n)
        req[-1] += ","
        return [*mem, head, "    .ap_clk(ap_clk), .ap_rst_n(ap_rst_n),", *req, *streams, "  );"]
    req = _req_conns(n)
    req[-1] += ","
    return [head, "    .ap_clk(ap_clk), .ap_rst_n(ap_rst_n),", *req, *streams, "  );"]


def _title(view) -> str:
    if isinstance(view, QueueView):
        return f"queue view '{view.name}' ({view.module}, depth {view.depth})"
    if isinstance(view, CreditInView):
        return f"credit-in view '{view.name}' (mm_credit_in)"
    if isinstance(view, BramView):
        return f"BRAM view '{view.name}' ({1 << view.baw} words, kernel on port B '{view.kport}')"
    return f"regbank view '{view.name}' (ncfg {view.ncfg}, nstat {view.nstat})"


# ---------------------------------------------------------------------------
# Shape 1: one view per front
# ---------------------------------------------------------------------------

def render_view_slot(view, axi: str, data_width: int, addr_width: int, id_width: int) -> str:
    """One front + one leaf (any view type) behind the AXI4 nets ``<axi>_<SIG>`` (which must already
    exist).  The leaf's stream side lands on nets the enclosing module provides as ports or wires."""
    lines = [f"  // --- {_title(view)} ---"]
    lines += _req_wires(view.name, view.law, data_width)
    lines += _front_inst(view.name, view.law, axi, data_width, addr_width, id_width,
                         rd_outst_of([view]))
    lines += _leaf_inst(view, data_width)
    return "\n".join(lines) + "\n"


def render_queue_slot(view: QueueView, axi: str, data_width: int, addr_width: int,
                      id_width: int) -> str:
    """:func:`render_view_slot` for a queue view (the Stage 1 name, kept for its callers)."""
    return render_view_slot(view, axi, data_width, addr_width, id_width)


# ---------------------------------------------------------------------------
# Shape 2: several views behind one front (Stage 4)
# ---------------------------------------------------------------------------

#: The smallest view window's address bits: 12, a 4 KB view.  Derived from the pysim adaptor's
#: ``VIEW_BYTES`` -- ONE definition both decoders apply (``plans/bus_address_map.md`` D4).
VIEW_LAW = VIEW_BYTES.bit_length() - 1
assert 1 << VIEW_LAW == VIEW_BYTES, "VIEW_BYTES must be a power of two"


def adaptor_placement(views) -> ViewPlacement:
    """Where the RTL *views* of one adaptor sit: :func:`~waveflow.hw.mm_adaptor.place_views` of their
    windows (``2**view.law`` bytes each) -- the rule pysim's ``MemSlaveAdaptor`` applies to the same
    views' ``window``\\ s (``plans/stream_width_and_views.md``, Part B)."""
    return place_views(1 << int(v.law) for v in views)


def adaptor_law(nviews: int) -> int:
    """Local address bits of an adaptor holding *nviews* 4 KB windows (a power-of-two span); for views
    of other sizes, :func:`adaptor_placement`'s ``law``."""
    return place_views([VIEW_BYTES] * int(nviews)).law


def view_index_bits(nviews: int) -> int:
    """Bits of the decoder's view index (its select and the order FIFO's entry): ``ceil(log2 n)``."""
    return max(int(nviews) - 1, 0).bit_length()


def _mux(views, sig: str, sel: str, default: str) -> str:
    expr = default
    for k in reversed(range(len(views))):
        expr = f"({sel} == {k}) ? {views[k].name}_{sig} : {expr}"
    return expr


def render_adaptor_slot(name: str, views, axi: str, data_width: int, addr_width: int,
                        id_width: int) -> str:
    """Several views behind ONE front: the Stage 4 adaptor (``plans/mm_slave_adaptor.md``).

    Each view sits where :func:`adaptor_placement` puts its window (``2**view.law`` bytes: largest
    first, each aligned to its size; every view 4 KB is view *k* at ``k * 0x1000``) -- the rule pysim's
    ``MemSlaveAdaptor`` routes by.  The generated decoder:

    * routes a request to the view its address selects, passing the view's own low bits as its local
      address.  Every view 4 KB: the view index is ``req_addr[LAW-1:12]`` (the decoder as it always
      was).  Otherwise each view has a hit, ``req_addr[LAW-1:law_k] == offset_k >> law_k`` -- the bits
      above its own size against one constant -- and the index is the hit's;
    * takes the read response from the view that accepted the read, selected by a register latched at
      the request handshake -- correct because the front has at most one read outstanding.  When a
      view needs more (``RD_OUTST > 1``, :func:`rd_outst_of`), the select is an **order FIFO**
      instead (``mm_sync_fifo``, :func:`order_fifo_params`): the view -- or the hole -- of every
      outstanding read, oldest first, pushed at the request and popped as its response is taken, so
      each response is taken from the view it is owed by, in request order, and every read of the
      hole is answered;
    * accepts an address in the span's unused tail (the hole, past the last view: when the windows do
      not fill a power of two) and answers a read there SLVERR with data 0, so a stray read cannot hang
      the bus.

    ORDERING -- the plan's guarantee 1 -- is the front's: it serves one AXI transaction at a time, so a
    write to one view has reached it before a later transaction is even decoded.
    """
    views = list(views)
    if not views:
        raise ValueError("an adaptor needs at least one view")
    names = [v.name for v in views]
    if len(set(names)) != len(names):
        raise ValueError(f"view names must be unique, got {names}")
    place = adaptor_placement(views)
    dw, n = data_width, name
    law = place.law
    sb = view_index_bits(len(views))
    sel, rsel, hole, hole_rsp = f"{n}_sel", f"{n}_rsel", f"{n}_hole", f"{n}_hole_rsp"
    zero_dw = "{" + str(dw) + "{1'b0}}"
    rd = rd_outst_of(views)
    order = order_fifo_params(views)

    def hit(k: int) -> str:
        """Request *k*'s select: the hit of view *k* (its index bits, when every view is 4 KB)."""
        return f"({sel} == {k})" if place.uniform else f"{n}_hit{k}"

    lines = [f"  // --- adaptor '{n}': {len(views)} views behind one front (LAW {law}) ---"]
    lines += _req_wires(n, law, dw)
    lines += _front_inst(n, law, axi, dw, addr_width, id_width, rd)
    rng = f"[{sb - 1}:0] " if sb else ""
    if place.uniform:
        lines.append(f"  wire {rng}{sel} = " + (f"{n}_req_addr[{law - 1}:{VIEW_LAW}];" if sb else "1'b0;"))
    else:
        # Views of their own sizes: each hit compares the address bits above the view's own size
        # with its offset's (natural alignment makes that one constant); the index is the hit's.
        for k in range(len(views)):
            b = place.bits(k)
            lines.append(f"  wire {n}_hit{k} = " + (
                f"({n}_req_addr[{law - 1}:{b}] == {law - b}'d{place.select(k)});" if b < law
                else "1'b1;") + f"   // {views[k].name}: 0x{place.offsets[k]:x}, {place.sizes[k]} bytes")
        idx = "1'b0" if not sb else "".join(f"{n}_hit{k} ? {sb}'d{k} : " for k in range(len(views) - 1)) \
            + f"{sb}'d{len(views) - 1}"
        lines.append(f"  wire {rng}{sel} = {idx};")
    lines.append(f"  {'reg ' if order is None else 'wire'} {rng}{rsel};")
    if place.uniform:
        lines.append(f"  wire {hole} = " + (f"({sel} >= {len(views)});" if (1 << sb) > len(views)
                                            else "1'b0;"))
    else:
        lines.append(f"  wire {hole} = " + ("!(" + " || ".join(f"{n}_hit{k}" for k in range(len(views)))
                                            + ");" if place.used < place.span else "1'b0;")
                     + f"   // past 0x{place.used:x}: no view")
    if order is None:
        lines.append(f"  reg  {hole_rsp};")
    else:
        oh, oe = f"{n}_ohole", f"{n}_oempty"
        lines += [
            f"  // order FIFO (RD_OUTST {rd}): the view -- or the hole -- of each outstanding read, oldest",
            "  // first, pushed at the request and popped as its response is taken",
            f"  wire {oh}, {oe};",
            f"  mm_sync_fifo {verilog_params(order)} {order_fifo_inst(n)} (",
            "    .clk(ap_clk), .rst_n(ap_rst_n),",
            f"    .push({n}_req_valid && {n}_req_ready && !{n}_req_we), .din({{{hole}, {sel}}}),",
            f"    .pop({n}_rsp_valid && {n}_rsp_ready), .dout({{{oh}, {rsel}}}),",
            f"    .full(), .empty({oe}), .count()",
            "  );",
            f"  wire {hole_rsp} = !{oe} && {oh};",
        ]
    for k, v in enumerate(views):
        vn, b = v.name, place.bits(k)
        lines.append(f"  // view {k}: {_title(v)} at local 0x{place.offsets[k]:x}")
        lines += _req_wires(vn, b, dw)
        lines += [
            f"  assign {vn}_req_valid = {n}_req_valid && {hit(k)};",
            f"  assign {vn}_req_we    = {n}_req_we;",
            f"  assign {vn}_req_addr  = {n}_req_addr[{b - 1}:0];",
            f"  assign {vn}_req_wdata = {n}_req_wdata;",
            f"  assign {vn}_rsp_ready = {n}_rsp_ready && !{hole_rsp} && ({rsel} == {k});",
        ]
        lines += _leaf_inst(v, dw)
    lines += [
        f"  assign {n}_req_ready = {hole} ? 1'b1 : ({_mux(views, 'req_ready', sel, _ZERO1)});",
        f"  assign {n}_rsp_valid = {hole_rsp} ? 1'b1 : ({_mux(views, 'rsp_valid', rsel, _ZERO1)});",
        f"  assign {n}_rsp_rdata = {hole_rsp} ? {zero_dw} : ({_mux(views, 'rsp_rdata', rsel, zero_dw)});",
        f"  assign {n}_rsp_err   = {hole_rsp} ? 1'b1 : ({_mux(views, 'rsp_err', rsel, _ZERO1)});",
    ]
    if order is not None:
        return "\n".join(lines) + "\n"
    lines += [
        "  always @(posedge ap_clk) begin",
        f"    if (!ap_rst_n) begin {rsel} <= 0; {hole_rsp} <= 1'b0; end",
        "    else begin",
        f"      if ({n}_req_valid && {n}_req_ready && !{n}_req_we) begin",
        f"        {rsel} <= {sel};",
        f"        {hole_rsp} <= {hole};",
        f"      end else if ({hole_rsp} && {n}_rsp_ready) begin",
        f"        {hole_rsp} <= 1'b0;",
        "      end",
        "    end",
        "  end",
    ]
    return "\n".join(lines) + "\n"


def axis_port_decls(prefix: str, data_width: int, kernel_reads: bool) -> list[str]:
    """Top-level ports for a kernel-side AXIS group.  ``kernel_reads=True``: the queue pushes to the
    kernel (TDATA/TVALID/TLAST are outputs of the adaptor)."""
    o, i = ("output", "input ") if kernel_reads else ("input ", "output")
    return [f"{o} wire [{data_width - 1}:0] {prefix}_TDATA", f"{o} wire {prefix}_TVALID",
            f"{i} wire {prefix}_TREADY", f"{o} wire {prefix}_TLAST"]


def mi_wire_signals(data_width: int, addr_width: int, id_width: int):
    """The AXI4 signal set of a crossbar MI slot (what the slot renderers connect to)."""
    return axi_signals(data_width, addr_width, id_width, region=True)
