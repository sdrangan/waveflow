"""ring.py -- the ring's layout and memories (``docs/examples/aoa_detect/arch.md``, *The ring*).

One definition of where every word is, shared by the writer (the capture kernel) and the readers (the
units), so the two cannot disagree:

* ``n_banks`` banks of ``bank_bits``-bit words, ``n_banks * bank_bits`` = ``wpc`` sample words (a
  sample word is ``n_rx`` complex int16, 512 bits at ``n_rx = 16``): what the capture writes a cycle,
  one sample word at ``wpc = 1``, two at ``wpc = 2`` (``C = 12``, three sectors of four channels, whose
  line rate is 1.5 words a cycle).  Channel ``j`` is in bank ``j % n_banks``.
* A bank holds ``R`` slots; a slot is its ``C / n_banks`` channels' blocks, channel after channel, each
  ``B * n_rx`` samples (``[sample][antenna]``).  At ``C = 8`` a bank is a power of two deep, with nothing
  padded, as a ``bram_t2p`` needs; at ``C = 12`` it is not (12,288 words at ``R = 8``), which the HLS
  build checks (:meth:`RingLayout.check_t2p`), not the model.
* The **header memory**: ``R`` words of ``bank_bits`` bits, one :class:`SlotHeader` a slot.  It is as
  wide as a bank because each memory's port A is a bus word.

On the bus every memory is a :class:`~waveflow.hw.mm_bram.MemSlaveBramWindow`; :func:`ring_memories`
makes them and :meth:`RingLayout.bus_map` places them (each bank at a multiple of its size, the header
memory after).  Addresses a unit sends a ``MemRStream`` are word offsets on that map.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from examples.aoa_detect.schemas import SlotHeader
from waveflow.hw.arrayutils import array, write_array
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.dataschema import IntField

#: A sample: complex int16.
CInt16 = ComplexField.specialize(IntField.specialize(16, signed=True))


@dataclass(frozen=True)
class RingLayout:
    C: int = 8
    n_rx: int = 16
    B: int = 256
    R: int = 8
    n_banks: int = 4
    #: Sample words the capture writes a cycle, across the banks.
    wpc: int = 1

    def __post_init__(self) -> None:
        word_bits = 32 * self.n_rx * self.wpc
        if self.wpc not in (1, 2):
            raise ValueError(f"wpc is 1 or 2 sample words a cycle, got {self.wpc}")
        if word_bits % self.n_banks or self.C % self.n_banks:
            raise ValueError(f"n_banks must divide {word_bits} bits a cycle and C = {self.C}")
        if self.bank_bits % 64:
            raise ValueError(f"a bank word of {self.bank_bits} bits is not a multiple of 64")
        if self.R & (self.R - 1):
            raise ValueError(f"R = {self.R} is not a power of two (the slot arithmetic)")

    def check_t2p(self) -> None:
        """A bank's depth a power of two with nothing padded, as the ``C = 8`` HLS bodies assume."""
        if self.bank_words != self.mem_words:
            raise ValueError(f"a bank's depth = {self.bank_words} is not a power of two (a bram_t2p's "
                             f"depth)")

    @property
    def mem_words(self) -> int:
        """A bank memory's depth: ``bank_words`` up to a power of two, as a window (``bram_t2p``) must
        be.  Equal at ``C = 8``; at ``C = 12`` the top of each bank is unused (``R = 8``: 12,288 words in
        16,384, four URAM deep instead of three)."""
        return 1 << (self.bank_words - 1).bit_length()

    @property
    def bank_bits(self) -> int:
        return 32 * self.n_rx * self.wpc // self.n_banks

    @property
    def word_bytes(self) -> int:
        return self.bank_bits // 8

    @property
    def chan_words(self) -> int:
        """Words one channel's block takes in its bank."""
        return self.B * self.n_rx * 32 // self.bank_bits

    @property
    def slot_words(self) -> int:
        """Words one slot takes in a bank: its ``C / n_banks`` channels' blocks."""
        return (self.C // self.n_banks) * self.chan_words

    @property
    def bank_words(self) -> int:
        """A bank's depth: ``R`` slots."""
        return self.R * self.slot_words

    def bank_of(self, channel: int) -> int:
        return int(channel) % self.n_banks

    def chan_addr(self, slot: int, channel: int) -> int:
        """The first word of *channel*'s block in *slot* of its bank."""
        return int(slot) * self.slot_words + (int(channel) // self.n_banks) * self.chan_words

    def header_addr(self, slot: int) -> int:
        """*slot*'s word in the header memory."""
        return int(slot)

    # -- on the bus --------------------------------------------------------------------------------
    @property
    def bank_bytes(self) -> int:
        return self.mem_words * self.word_bytes

    @property
    def header_bytes(self) -> int:
        """The header memory's window: at least 4 KB, a power of two."""
        return max(4096, 1 << (self.R * self.word_bytes - 1).bit_length())

    def bus_map(self, base: int = 0) -> tuple[list[int], int]:
        """``(bank bases, header base)`` in bytes: bank ``b`` at ``base + b * bank_bytes``, the header
        memory after the banks (every window aligned to its size)."""
        banks = [int(base) + b * self.bank_bytes for b in range(self.n_banks)]
        return banks, int(base) + self.n_banks * self.bank_bytes

    # -- the words -----------------------------------------------------------------------------------
    def block_words(self, re: np.ndarray, im: np.ndarray) -> np.ndarray:
        """One channel's block ``(B, n_rx)`` as its bank's words (rows of 64-bit chunks)."""
        x = np.zeros(re.shape, dtype=[("re", "i8"), ("im", "i8")])
        x["re"], x["im"] = re, im
        return write_array(array(CInt16, x.reshape(-1)), elem_type=CInt16, word_bw=self.bank_bits)

    def header_word(self, block: int) -> np.ndarray:
        return np.asarray(SlotHeader(block=int(block)).serialize(word_bw=self.bank_bits),
                          dtype=np.uint64)


@dataclass(frozen=True)
class PoolLayout(RingLayout):
    """**The buffer pool** (``plans/aoa_buffer_pool.md``): the same memories as a ring of ``R`` slots
    (each bank ``mem_words`` deep, the ring's depth padded to a power of two), used as a pool of
    single-channel buffers, each one channel's block (``chan_words``).  A bank holds
    ``bufs_per_bank = mem_words // chan_words`` buffers; the pool's **global** buffer ``g`` is buffer
    ``g // n_banks`` of bank ``g % n_banks``, so a channel ``j`` (in bank ``j % n_banks``) only ever
    uses buffers ``g`` with ``g % n_banks == j % n_banks``.  ``C`` buffers are always being written
    (channel ``j`` starts in buffer ``j``); the rest, ``held``, are what notifications can keep.  No
    header: a held buffer is never written until it is freed, so a read is never late."""

    @property
    def ring_words(self) -> int:
        return self.R * self.slot_words

    @property
    def mem_words(self) -> int:
        return 1 << (self.ring_words - 1).bit_length()

    @property
    def bank_words(self) -> int:
        return self.mem_words

    @property
    def bufs_per_bank(self) -> int:
        return self.mem_words // self.chan_words

    @property
    def n_bufs(self) -> int:
        return self.n_banks * self.bufs_per_bank

    @property
    def held(self) -> int:
        """Buffers beyond the ``C`` being written: the most notifications outstanding."""
        return self.n_bufs - self.C

    def chan_addr(self, slot: int, channel: int) -> int:
        """The first word of buffer *slot* (a global buffer index) in *channel*'s bank."""
        g = int(slot)
        if g % self.n_banks != self.bank_of(channel):
            raise ValueError(f"buffer {g} is not in channel {channel}'s bank")
        return (g // self.n_banks) * self.chan_words

    def check_t2p(self) -> None:
        return None


#: The widths the platform has window records for: 128 and 512 bits (``plans/bram_fullrate_port.md``) and 256
#: (``plans/aoa_site_c12_rtl.md``, Part C: the full-rate leaf's fit there is the 512-bit one -- read 2 + 0 n,
#: write 1 + 0 n, serialized -- its turnaround 1 cycle, the crossbar 2 / 1; xsim 2025.1).  1,024 is proxied.
RECORDED_BITS = (128, 256, 512)


def _window_class():
    from waveflow.hw.mm_bram import MemSlaveBramWindow

    class ProxyTimedWindow(MemSlaveBramWindow):
        """A window at a width the platform has no record for (1,024 bits): timed from the
        512-bit record, an **extrapolation** (a word a cycle, the same latency and turnaround) until the
        width is measured (``plans/aoa_wide_ring_calib.md``)."""

        def _apply_stored_timing(self) -> None:
            from waveflow.calib.mem_timing import apply_mem_timing, load_mem_timing
            from waveflow.hw.mm_bram import window_memory

            self._mem_timing = None
            if self.calib_dir is None:
                return
            found = load_mem_timing(self.calib_dir, window_memory(self.bram_leaf, 512))
            if found is not None:
                self._mem_timing = found[0]
                apply_mem_timing(self.s_mem, *found)

    return MemSlaveBramWindow, ProxyTimedWindow


def ring_memories(sim, layout: RingLayout, clk, *, calib_dir=None, leaf: str = "mm_bram_port_pipe"):
    """The ring's ``n_banks`` bank windows and its header window, port B write (the capture's), port A
    on the bus with leaf *leaf* (timed from the records in *calib_dir*, the platform directory; at a
    width with no record, from the 512-bit one: :class:`ProxyTimedWindow`)."""
    Recorded, Proxy = _window_class()
    MemSlaveBramWindow = Recorded if layout.bank_bits in RECORDED_BITS else Proxy

    banks = [MemSlaveBramWindow(name=f"bank{b}", sim=sim, mem_dwidth=layout.bank_bits,
                                nelem=layout.mem_words, window=layout.bank_bytes, bram_leaf=leaf,
                                clk=clk, calib_dir=calib_dir, port_b_access="write")
             for b in range(layout.n_banks)]
    hdr = MemSlaveBramWindow(name="hdr", sim=sim, mem_dwidth=layout.bank_bits, nelem=layout.R,
                             window=layout.header_bytes, bram_leaf=leaf, clk=clk, calib_dir=calib_dir,
                             port_b_access="write")
    return banks, hdr


def fill_slot(layout: RingLayout, banks, hdr, block: int, re: np.ndarray, im: np.ndarray) -> None:
    """Write block *block* (``(C, B, n_rx)`` integer parts) into its slot directly, as the capture
    leaves it: for a unit's bench, which has no capture kernel."""
    slot = int(block) % layout.R
    hdr.mem[layout.header_addr(slot)] = layout.header_word(block).reshape(hdr.mem[0].shape)
    for j in range(layout.C):
        a = layout.chan_addr(slot, j)
        banks[layout.bank_of(j)].mem[a:a + layout.chan_words] = layout.block_words(re[j], im[j])


__all__ = ["CInt16", "PoolLayout", "RingLayout", "fill_slot", "ring_memories"]
