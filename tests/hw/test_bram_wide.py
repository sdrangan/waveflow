"""T2pBram / BramIF with words wider than 64 bits: stored as rows of 64-bit chunks, lowest first."""
from __future__ import annotations

import numpy as np
import pytest

from waveflow.hw.arrayutils import array, read_array, write_array
from waveflow.hw.bram import BramIF, BramIFMaster, T2pBram, word_element
from waveflow.hw.clock import Clock
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.dataschema import IntField
from waveflow.simulation.simulation import Simulation

CInt16 = ComplexField.specialize(IntField.specialize(16, signed=True))
CLK = 250e6


def _mem(bits, nelem=64):
    sim = Simulation()
    E = word_element(bits)
    w = BramIFMaster(name="w", sim=sim, element_type=E, nelem=nelem, access="write")
    r = BramIFMaster(name="r", sim=sim, element_type=E, nelem=nelem, access="read")
    mem = T2pBram(name="mem", sim=sim, element_type=E, nelem=nelem)
    for n, ep, port in (("bw", w, mem.wr_port), ("br", r, mem.rd_port)):
        bi = BramIF(name=n, sim=sim, clk=Clock(freq=CLK))
        bi.bind(ep_name="master", endpoint=ep)
        bi.bind(ep_name="slave", endpoint=port)
    return sim, E, w, r, mem


@pytest.mark.parametrize("bits", [128, 512])
def test_a_wide_word_is_a_row_of_chunks(bits):
    _, _, w, _, mem = _mem(bits)
    k = bits // 64
    assert mem.storage.shape == (64, k) and mem.storage.dtype == np.uint64
    v = (1 << (bits - 1)) | (1 << 64) | 5
    w.write(3, v)
    row = mem.load(3)
    assert row.shape == (k,)
    assert sum(int(c) << (64 * j) for j, c in enumerate(row)) == v
    with pytest.raises(ValueError):
        w.write(4, 1 << bits)                    # does not fit
    with pytest.raises(ValueError):
        w.write(4, np.zeros(k + 1, dtype=np.uint64))


@pytest.mark.parametrize("bits", [128, 512])
def test_samples_round_trip_through_the_array_utilities_with_their_cycles(bits):
    sim, E, w, r, _ = _mem(bits)
    n = 64
    x = np.zeros(n, dtype=[("re", "i8"), ("im", "i8")])
    x["re"] = np.arange(n) - 30
    x["im"] = -3 * np.arange(n)
    words = write_array(array(CInt16, x), elem_type=CInt16, word_bw=bits)
    nw = n * 32 // bits
    times = {}

    def run():
        yield from w.write_pipelined(words, 7)
        times["w"] = sim.env.now * CLK
        v, _ = yield from r.read_pipelined(E, nw, 7)
        times["r"] = sim.env.now * CLK - times["w"]
        back = read_array(v, elem_type=CInt16, word_bw=bits, shape=n).val
        times["ok"] = np.array_equal(back["re"], x["re"]) and np.array_equal(back["im"], x["im"])

    sim.env.process(run())
    sim.env.run()
    assert times["ok"]
    assert times["w"] == pytest.approx(nw)                 # a word a cycle
    assert times["r"] == pytest.approx(1 + nw)             # READ_LATENCY, then a word a cycle


def test_a_width_that_is_not_a_power_of_two_bytes_is_refused_at_declaration():
    """96 bits (12 bytes) is refused by the port's own rule (Vitis scales a bram address by a shift),
    so every width that reaches the storage is a power of two bytes, a multiple of 64 above 64 bits."""
    sim = Simulation()
    with pytest.raises(Exception, match="power of two"):
        T2pBram(name="m", sim=sim, element_type=word_element(96), nelem=8)


def test_words_up_to_64_bits_are_unchanged():
    _, _, w, _, mem = _mem(64)
    assert mem.storage.shape == (64,)
    w.write(2, 7)
    assert mem.load(2) == 7
