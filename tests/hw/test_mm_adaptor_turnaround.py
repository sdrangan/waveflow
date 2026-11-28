"""A slave adaptor's front takes the turnaround of the view each transaction reaches
(``waveflow.hw.mm_adaptor.MemSlaveAdaptor._front_timing``): a view's measured turnaround is declared
on its own ``s_mem``, which the adaptor bypasses, and describes the front the views share."""
from __future__ import annotations

from waveflow.hw.clock import Clock
from waveflow.hw.mm_adaptor import MemSlaveAdaptor
from waveflow.hw.mm_bram import MemSlaveBramWindow
from waveflow.simulation.simulation import Simulation


def test_the_front_takes_its_views_turnaround():
    sim, clk = Simulation(), Clock(freq=250e6)
    a = MemSlaveBramWindow(name="a", sim=sim, mem_dwidth=128, nelem=1024, window=16384, clk=clk)
    b = MemSlaveBramWindow(name="b", sim=sim, mem_dwidth=128, nelem=256, window=4096, clk=clk)
    a.s_mem.turnaround = {"read": 1.0, "write": 1.0}
    ad = MemSlaveAdaptor(name="ad", sim=sim, views=[a, b], mem_dwidth=128)
    ad._front_timing(a)
    assert ad.s_mem.turnaround == {"read": 1.0, "write": 1.0}
    ad._front_timing(b)
    assert ad.s_mem.turnaround is None
    ad._front_timing(None)                         # the hole
    assert ad.s_mem.turnaround is None
