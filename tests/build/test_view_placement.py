"""Views of their own sizes in one adaptor (``plans/stream_width_and_views.md``, Part B), without tools.

One rule, :func:`waveflow.hw.mm_adaptor.place_views`: every window a power of two of at least 4 KB,
placed largest first, each right after the one before -- so aligned to its size -- in a power-of-two
span; the rest is the hole.  pysim's ``MemSlaveAdaptor`` routes by it, and the RTL's
``render_adaptor_slot`` generates its decoder from it.  Here the two are checked against each other:
the decoder's select is read back **from the generated Verilog** and evaluated at every view's first
and last word and at the hole's, beside pysim's route of the same address.  That every adaptor of 4 KB
views renders as before is ``tests/build/test_adaptor_rtl_unchanged.py`` and
``test_system_top_unchanged.py``; the RTL gate is ``tests/examples/test_wide_ring_xsi.py``.
"""
from __future__ import annotations

import re

import pytest

from waveflow.build.mm_adaptor_gen import (
    BramView,
    BramViewPipe,
    QueueView,
    RegBankView,
    adaptor_law,
    adaptor_placement,
    order_fifo_params,
    render_adaptor_slot,
)
from waveflow.hw.mm_adaptor import VIEW_BYTES, MemSlaveAdaptor, place_views, window_bytes

KB = 1024

#: Mixes of window sizes, 4 KB to 256 KB, in declaration order (not sorted: the placement sorts).
MIXES = {
    "front_end": [256 * KB] * 4 + [4 * KB],              # the emitter's banks and a register view
    "mixed": [4 * KB, 256 * KB, 16 * KB, 4 * KB, 64 * KB, 256 * KB, 8 * KB],
    "small_first": [4 * KB, 4 * KB, 64 * KB],
    "fills_span": [64 * KB, 32 * KB, 16 * KB, 8 * KB, 4 * KB, 4 * KB],  # no hole
    "one_big": [128 * KB],
    "uniform5": [4 * KB] * 5,
}


def test_window_bytes():
    assert [window_bytes(b) for b in (0, 512, 4096, 4097, 64 * KB, 64 * KB + 16)] == [
        4096, 4096, 4096, 8192, 64 * KB, 128 * KB]


@pytest.mark.parametrize("mix", MIXES)
def test_the_rule(mix):
    """Each view aligned to its size, placed largest first (equal sizes in declaration order), the
    views back to back from 0, the span the smallest power of two that holds them."""
    sizes = MIXES[mix]
    p = place_views(sizes)
    assert p.sizes == tuple(sizes)
    assert all(o % s == 0 for o, s in zip(p.offsets, p.sizes))
    order = sorted(range(len(sizes)), key=lambda k: p.offsets[k])
    assert order == sorted(range(len(sizes)), key=lambda k: (-sizes[k], k))
    ends = 0
    for k in order:
        assert p.offsets[k] == ends
        ends += sizes[k]
    assert p.used == ends == sum(sizes)
    assert p.span & (p.span - 1) == 0 and p.span >= p.used and p.span // 2 < max(p.used, VIEW_BYTES + 1)


@pytest.mark.parametrize("n", range(1, 10))
def test_every_view_4kb_is_the_layout_it_always_was(n):
    p = place_views([VIEW_BYTES] * n)
    assert p.uniform and p.offsets == tuple(k * VIEW_BYTES for k in range(n))
    k = 1
    while k < n:
        k *= 2
    assert p.span == k * VIEW_BYTES and p.law == adaptor_law(n)


def test_off_the_rule_is_refused():
    for bad in ([], [2 * KB], [12 * KB], [4 * KB, 3 * KB]):
        with pytest.raises(ValueError):
            place_views(bad)


# --- pysim's route against the generated decoder ---------------------------------------------------

DW = 128
BPW = DW // 8


def _rtl_views(sizes):
    """One RTL view a size: a 4 KB one alternately a register bank and a queue, a larger one a BRAM
    window of that many bytes (``mm_bram_port_pipe``, so the decoder has its order FIFO)."""
    out = []
    for k, s in enumerate(sizes):
        law = s.bit_length() - 1
        if s > VIEW_BYTES:
            out.append(BramViewPipe(f"v{k}", kport=f"v{k}_b", baw=(s // BPW).bit_length() - 1, law=law))
        elif k % 2:
            out.append(QueueView(f"v{k}", "out", axis=f"v{k}_s", depth=16))
        else:
            out.append(RegBankView(f"v{k}", ncfg=2, nstat=2, cfg_axis=f"v{k}_c", status_axis=f"v{k}_t"))
    return out


def _pysim_adaptor(sizes):
    """A ``MemSlaveAdaptor`` over real views of those windows: BRAM windows for the large ones,
    register banks for the 4 KB ones."""
    from waveflow.hw.dataschema import DataList, IntField
    from waveflow.hw.mm_bram import MemSlaveBramWindow
    from waveflow.hw.mm_regbank import MemSlaveRegBank
    from waveflow.simulation.simulation import Simulation

    U = IntField.specialize(bitwidth=64, signed=False)

    class C(DataList):
        elements = {"a": U}

    sim = Simulation()
    views = []
    for k, s in enumerate(sizes):
        if s > VIEW_BYTES:
            views.append(MemSlaveBramWindow(name=f"v{k}", sim=sim, mem_dwidth=DW, nelem=s // BPW,
                                            window=s))
        else:
            views.append(MemSlaveRegBank(name=f"v{k}", sim=sim, cfg_type=C, status_type=C,
                                         mem_dwidth=DW))
    return MemSlaveAdaptor(name="ad", sim=sim, views=views, mem_dwidth=DW)


def _decoder(text: str, name: str, nviews: int):
    """The select the generated decoder makes, read back from its Verilog: ``a -> (view index or
    None, the view's local address)``.  Both decoder forms: every view 4 KB (the index bits) or a
    hit a view (the bits above its size against a constant)."""
    local = {int(k): int(hi) for k, hi in
             re.findall(rf"assign v(\d+)_req_addr  = {name}_req_addr\[(\d+):0\];", text)}
    assert sorted(local) == list(range(nviews))
    hits = dict(re.findall(rf"wire {name}_hit(\d+) = (.*?);", text))
    uni = re.search(rf"wire (?:\[\d+:0\] )?{name}_sel = {name}_req_addr\[(\d+):(\d+)\];", text)
    hole_rhs = re.search(rf"wire {name}_hole = (.*?);", text).group(1)

    def field(a, hi, lo):
        return (a >> lo) & ((1 << (hi - lo + 1)) - 1)

    def hit(k, a):
        rhs = hits[str(k)]
        if rhs == "1'b1":
            return True
        hi, lo, val = map(int, re.fullmatch(rf"\({name}_req_addr\[(\d+):(\d+)\] == \d+'d(\d+)\)",
                                            rhs).groups())
        return field(a, hi, lo) == val

    def route(a):
        if hits:
            got = [k for k in range(nviews) if hit(k, a)]
            assert len(got) <= 1, f"address 0x{a:x} hits views {got}"
            hole = (not got) if hole_rhs != "1'b0" else False
            assert hole == (not got), f"0x{a:x}: the hole and the hits disagree"
            k = got[0] if got else None
        else:
            sel = field(a, int(uni.group(1)), int(uni.group(2))) if uni else 0
            m = re.fullmatch(rf"\({name}_sel >= (\d+)\)", hole_rhs)
            k = None if (m and sel >= int(m.group(1))) else sel
        return (k, a & ((1 << (local[k] + 1)) - 1)) if k is not None else (None, None)

    return route


def _edges(p):
    """Every view's first and last word, and the hole's (when there is one)."""
    out = []
    for o, s in zip(p.offsets, p.sizes):
        out += [o, o + s - BPW]
    if p.used < p.span:
        out += [p.used, p.span - BPW]
    return out


@pytest.mark.parametrize("mix", MIXES)
def test_pysim_and_the_rtl_decoder_agree_on_every_edge(mix):
    sizes = MIXES[mix]
    views = _rtl_views(sizes)
    p = adaptor_placement(views)
    assert p == place_views(sizes)
    text = render_adaptor_slot("ad", views, "mi0_axi", DW, 32, 1)
    assert f"(LAW {p.law})" in text and f".LAW({p.law})" in text           # the front spans it all
    rtl = _decoder(text, "ad", len(sizes))
    ad = _pysim_adaptor(sizes)
    assert ad.span() == p.span and [ad.offset_of(v) for v in ad.views] == list(p.offsets)
    edges = _edges(p)
    assert len(edges) >= 2 * len(sizes)
    for a in edges:
        view, off = ad._route(a)
        k, local = rtl(a)
        if view is None:
            assert k is None, f"{mix}: 0x{a:x} is the hole in pysim, view {k} at RTL"
        else:
            assert (ad.views.index(view), off) == (k, local), f"{mix}: 0x{a:x}"
    # each leaf is given its own window's address bits
    for v, s in zip(views, sizes):
        assert f".LAW({s.bit_length() - 1})" in text.split(f" u_{v.name} (")[0].rsplit("\n", 1)[-1]


def test_the_order_fifo_holds_a_view_index():
    """With views of their own sizes the order FIFO still holds the view's index (and the hole bit),
    not address bits: ``ceil(log2 n) + 1`` bits wide, as for 4 KB views."""
    views = _rtl_views(MIXES["front_end"])
    assert order_fifo_params(views) == {"W": 4, "DEPTH": 4}
    assert order_fifo_params(_rtl_views([VIEW_BYTES] * 4)) is None      # no pipelined leaf: none


# --- the device: its layout, its windows, its slave map -------------------------------------------

@pytest.mark.parametrize("bank_words", [256, 4096, 16384])
def test_the_device_places_its_windows_by_the_rule(bank_words):
    """The wide ring's four banks (4 KB, 64 KB, 256 KB) and its 4 KB register view: the type's layout
    (``layout_of``, no instance), the built adaptor's placement, its slave map and the system top's
    decoder are one layout."""
    from examples.bram_ring.wide_ring import wide_ring_system, wide_ring_writer
    from waveflow.build.system_top import SystemTopSpec
    from waveflow.hw.mm_host import MemSlaveLayout

    sysm = wide_ring_system(bank_words)
    dev, lay = sysm.device, wide_ring_writer(bank_words).layout()
    bank = bank_words * BPW
    assert [lay[f"ring{b}"].window for b in range(4)] == [bank] * 4 and lay["regs"].window == VIEW_BYTES
    assert [lay[f"ring{b}"].base for b in range(4)] == [b * bank for b in range(4)]
    assert lay["regs"].base == 4 * bank
    got = MemSlaveLayout.from_adaptor(dev.adaptor)
    assert got.span == lay.span and {n.removeprefix("wr_"): (v.base, v.window)
                                     for n, v in got.views.items()} == {
        n: (v.base, v.window) for n, v in lay.views.items()}
    smap = dev.adaptor.slave_map()
    assert smap["wr_ring3"].base == 3 * bank and smap["wr_ring3"].window == bank
    assert smap["wr_regs"].status_addr == 4 * bank + 3 * VIEW_BYTES // 4
    spec = SystemTopSpec.from_system(sysm)
    (slot,) = [s for s in spec.mi if s.kind == "adaptor"]
    assert [1 << v.law for v in slot.views] == [bank] * 4 + [VIEW_BYTES]
    text = spec.render_sub_verilog("wr")
    rtl = _decoder(text.replace("wr_ring", "v").replace("wr_regs", "v4"), "wr_mm", 5)
    p = adaptor_placement(slot.views)
    for a in _edges(p):
        view, off = dev.adaptor._route(a)
        k, local = rtl(a)
        assert (None if view is None else (dev.adaptor.views.index(view), off)) == (
            None if k is None else (k, local))
    front = next(i for i in spec.instances() if i.module == "axi_slave_front")
    assert front.params["LAW"] == p.law == lay.span.bit_length() - 1


def test_views_on_ports_of_their_own_take_their_windows():
    """Without one front (``one_front=False``) each view is its own crossbar slave: its range is its
    window at its offset in the same layout."""
    from examples.bram_ring.wide_ring import BUS_BITS, wide_ring_writer
    from waveflow.hw.clock import Clock
    from waveflow.hw.mm_device import build_mm_device
    from waveflow.simulation.simulation import Simulation

    sim, clk = Simulation(), Clock(freq=250e6)
    k = wide_ring_writer(16384)(name="wr", sim=sim, clk=clk)
    dev = build_mm_device(k, sim=sim, clk=clk, mem_dwidth=BUS_BITS, one_front=False)
    _slaves, ranges = dev.ranges(0x4000_0000)
    assert ranges == [(0x4000_0000 + b * 256 * KB, 256 * KB) for b in range(4)] + [
        (0x4000_0000 + KB * KB, VIEW_BYTES)]
    assert all(base % size == 0 for base, size in ranges)
