"""mm_adaptor.py — several memory-mapped views behind ONE bus slave port.

``plans/mm_slave_adaptor.md``, Stage 4: the pysim half of
:func:`waveflow.build.mm_adaptor_gen.render_adaptor_slot`.  Each view module
(:class:`~waveflow.hw.mm_queue.MemSlaveWStream`, :class:`~waveflow.hw.mm_queue.MemSlaveRStream`,
:class:`~waveflow.hw.mm_regbank.MemSlaveRegBank`, :class:`~waveflow.hw.mm_bram.MemSlaveBramWindow`)
keeps its own kernel-side streams and its own semantics; this module replaces their individual bus
ports with one:

    adaptor = MemSlaveAdaptor(name="fir_mm", sim=sim, views=[regs, qin, qout])
    xbar.bind("slave_0", adaptor.s_mem)                  # instead of three slave ports
    assign_address_ranges([adaptor.s_mem], [(base, adaptor.span())])

**Where each view sits** is :func:`place_views`, the one rule this module and the RTL decoder both
apply (``plans/bus_address_map.md`` D4; ``plans/stream_width_and_views.md``, Part B): every view's
window is a power of two, at least :data:`VIEW_BYTES` -- a queue, register bank or credit view 4 KB, a
BRAM window its memory's bytes (:func:`window_bytes`) -- and the views are placed largest first, each
right after the one before, so each is aligned to its own size.  Every view 4 KB is the layout it
always was: view *k* at ``k * 4 KB``.  An AXI burst cannot cross a 4 KB boundary and no view is
smaller, so every burst lands in exactly one view (or in the hole).

**Ordering.**  The RTL front serves one AXI transaction at a time, reads and writes alike, from its
address phase to its response -- that is the plan's guarantee 1.  The bus port here says both halves:
``half_duplex`` (reads and writes share one channel) and ``serialize_transactions`` (the crossbar holds
that channel for the whole transfer, not just the callback).  Without the second, a short doorbell
issued after a long data burst reached the views first -- measured, ``tests/hw/test_mm_bram.py``.
The views' own ``s_mem`` endpoints stay unbound.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from waveflow.hw.hw_module import HwModule, HwParam
from waveflow.hw.memif import MMIFSlave, Words
from waveflow.simulation.simobj import ProcessGen

#: The smallest view window, and every queue, register bank and credit view's: 4 KB, the most one AXI
#: burst may span.  The RTL decoder's ``VIEW_LAW = 12`` is derived from it.
VIEW_BYTES = 4096


def window_bytes(nbytes: int) -> int:
    """The window a view of *nbytes* bytes takes in an adaptor: *nbytes* rounded up to a power of two,
    and at least :data:`VIEW_BYTES` -- a BRAM window's is its memory's bytes (``nelem * DW / 8``)."""
    w = VIEW_BYTES
    while w < int(nbytes):
        w *= 2
    return w


@dataclass(frozen=True)
class ViewPlacement:
    """Where the views of one adaptor sit (:func:`place_views`), each by its index in declaration
    order: its window (``sizes``) and its local byte offset (``offsets``); the adaptor's ``span``
    (a power of two: the crossbar's range and the front's ``2**law`` bytes); and the **hole**,
    ``[used, span)``, which no view answers (SLVERR at RTL)."""

    sizes: tuple[int, ...]
    offsets: tuple[int, ...]
    span: int
    used: int

    @property
    def law(self) -> int:
        """Local address bits of the adaptor: ``log2(span)``."""
        return self.span.bit_length() - 1

    def bits(self, k: int) -> int:
        """View *k*'s own address bits: ``log2`` of its window.  Above them, the address selects it."""
        return int(self.sizes[k]).bit_length() - 1

    def select(self, k: int) -> int:
        """The value the address bits above view *k*'s own (``[law-1 : bits(k)]``) have in it."""
        return int(self.offsets[k]) >> self.bits(k)

    @property
    def uniform(self) -> bool:
        """Every view the 4 KB window: view *k* at ``k * 4 KB`` (the layout before views had sizes)."""
        return all(s == VIEW_BYTES for s in self.sizes)

    def route(self, local_addr: int) -> tuple[int | None, int]:
        """``(view index, offset within it)`` for a local byte address, or ``(None, offset within the
        span)`` in the hole -- what both decoders select."""
        a = int(local_addr)
        for k, (o, s) in enumerate(zip(self.offsets, self.sizes)):
            if (a >> self.bits(k)) == self.select(k):
                return k, a - o
        return None, a


def place_views(sizes) -> ViewPlacement:
    """Lay out views of window *sizes* (bytes, in declaration order) in one adaptor -- the one rule
    pysim's :class:`MemSlaveAdaptor` and the RTL's ``render_adaptor_slot`` both apply.

    Each size must be a power of two, at least :data:`VIEW_BYTES`.  The views are placed **largest
    first** (equal sizes in declaration order), each right after the one before: every offset is then a
    multiple of its own size (natural alignment), so a view is selected by comparing the address bits
    above its own size with one constant.  The span is the total rounded up to a power of two; what is
    left after the last view is the hole.  Every view 4 KB places view *k* at ``k * 4 KB``, as always."""
    sizes = tuple(int(s) for s in sizes)
    if not sizes:
        raise ValueError("an adaptor needs at least one view")
    for s in sizes:
        if s < VIEW_BYTES or s & (s - 1):
            raise ValueError(f"a view's window must be a power of two of at least {VIEW_BYTES} "
                             f"bytes, got {s}")
    order = sorted(range(len(sizes)), key=lambda k: (-sizes[k], k))
    offsets = [0] * len(sizes)
    at = 0
    for k in order:
        offsets[k] = at
        at += sizes[k]
    span = VIEW_BYTES
    while span < at:
        span *= 2
    return ViewPlacement(sizes, tuple(offsets), span, at)


@dataclass
class MemSlaveAdaptor(HwModule):
    """One bus slave port in front of *views*, each at the offset :func:`place_views` gives its
    window (view *k* at ``k * 4 KB`` when every window is 4 KB)."""

    views: list = field(default_factory=list)
    mem_dwidth: HwParam[int] = 64

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.views:
            raise ValueError(f"{type(self).__name__} needs at least one view")
        names = [v.name for v in self.views]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            # A bus master reaches a view BY NAME (MemSlaveMap), so a name must pick out one window.
            raise ValueError(f"{self.name}: two views are named {dup[0]!r}; view names must be "
                             f"unique within an adaptor")
        for v in self.views:
            if not hasattr(v, "s_mem"):
                raise TypeError(f"{type(v).__name__} is not a memory-mapped view (no s_mem)")
            if int(getattr(v, "mem_dwidth", self.mem_dwidth)) != int(self.mem_dwidth):
                raise ValueError(f"view '{v.name}' is {int(v.mem_dwidth)} bits wide, the adaptor "
                                 f"{int(self.mem_dwidth)}")
        try:
            #: Where each view sits: the rule the RTL decoder applies too.
            self.placement = place_views(int(getattr(v, "window", VIEW_BYTES)) for v in self.views)
        except ValueError as e:
            windows = {v.name: int(getattr(v, "window", VIEW_BYTES)) for v in self.views}
            raise ValueError(f"{self.name}: {e} (the views' windows: {windows})") from None
        dw = int(self.mem_dwidth)
        self._dt = np.dtype(np.uint32) if dw <= 32 else np.dtype(np.uint64)
        #: A word wider than 64 bits is a ``(k,)`` row of 64-bit chunks (the ``Words`` layout).
        self._k = -(-dw // 64) if dw > 64 else 0
        self.s_mem = MMIFSlave(name=f"{self.name}_s_mem", sim=self.sim, bitwidth=dw,
                               rx_write_proc=self._on_write, rx_read_proc=self._on_read,
                               peek_read=self._peek, half_duplex=True,
                               serialize_transactions=True)
        self.add_endpoint(self.s_mem)
        #: ``(time, kind, local_addr)`` for accesses that hit no view (SLVERR in RTL).
        self.errors: list[tuple[float, str, int]] = []

    def span(self) -> int:
        """Bytes of address space the adaptor needs: its views' windows, placed, rounded up to a power
        of two (the RTL decoder's address field is whole bits)."""
        return self.placement.span

    def offset_of(self, view) -> int:
        """Local byte offset of *view*'s window."""
        return self.placement.offsets[self.views.index(view)]

    def slave_map(self):
        """The address map a bus master needs, as plain data -- every view by name, at its absolute
        bus address.  Call it after :func:`~waveflow.hw.memif.assign_address_ranges` has given
        :attr:`s_mem` a base.  See :class:`~waveflow.hw.mm_host.MemSlaveMap`."""
        from waveflow.hw.mm_host import MemSlaveMap
        return MemSlaveMap.from_adaptor(self)

    def _route(self, local_addr: int):
        k, off = self.placement.route(local_addr)
        return (self.views[k], off) if k is not None else (None, off)

    def _front_timing(self, view) -> None:
        """The front's turnaround for this transaction: the view's.  A view's measured turnaround
        (``waveflow.calib.mem_timing.apply_mem_timing``: the front busy a few cycles after each burst) is
        declared on the view's own ``s_mem``, which the adaptor bypasses; the front it describes is the
        one the views share, so the adaptor's port takes it, for the view each transaction reaches.  The
        port reads it when the transaction ends (``AXIMMCrossBarIF._release``), and it serves one
        transaction at a time, so each sees its own view's."""
        self.s_mem.turnaround = getattr(view.s_mem, "turnaround", None) if view is not None else None

    def _on_write(self, words: Words, local_addr: int) -> ProcessGen[None]:
        view, off = self._route(local_addr)
        self._front_timing(view)
        if view is None:
            self.errors.append((self.env.now, "no_view", int(local_addr)))
            yield self.env.timeout(0)
            return
        yield from view.s_mem.rx_write_proc(words, off)

    def _on_read(self, nwords: int, local_addr: int) -> ProcessGen[Words]:
        view, off = self._route(local_addr)
        self._front_timing(view)
        if view is None:
            self.errors.append((self.env.now, "no_view", int(local_addr)))
            yield self.env.timeout(0)
            return self._zeros(nwords)
        return (yield from view.s_mem.rx_read_proc(nwords, off))

    def _peek(self, nwords: int, local_addr: int) -> Words:
        view, off = self._route(local_addr)
        if view is None:
            return self._zeros(nwords)
        return view.s_mem.peek_read(nwords, off)

    def _zeros(self, nwords: int) -> Words:
        """What a read of the hole returns: *nwords* zero bus words (the RTL answers SLVERR, data 0)."""
        shape = (int(nwords), self._k) if self._k else int(nwords)
        return np.zeros(shape, dtype=self._dt)


__all__ = ["VIEW_BYTES", "MemSlaveAdaptor", "ViewPlacement", "place_views", "window_bytes"]
