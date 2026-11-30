"""The 32-antenna design space (``examples/aoa_detect/dse/wide.py``): its size, its costs, the risky flag,
and that a design runs at 32 antennas.  The sweeps are run by ``wide.py sweep``."""
from __future__ import annotations

from examples.aoa_detect.dse.wide import WORD_BITS, WideDesign, designs, resources, system_kw
from examples.aoa_detect.ring import RECORDED_BITS


def test_the_space():
    ds = designs()
    assert WORD_BITS == 1024 and len(ds) == 768 and len({d.key for d in ds}) == 768
    assert {d.n_banks for d in ds} == {1, 2, 4, 8}
    assert all(d.risky == (d.bus_bits == 1024) for d in ds)


def test_the_costs():
    narrow, wide = resources(WideDesign(bus_bits=128)), resources(WideDesign(bus_bits=512))
    assert wide["lut"] > narrow["lut"]                         # a wider crossbar costs more
    per, shared = resources(WideDesign(front="per_bank")), resources(WideDesign(front="shared"))
    assert per["lut"] > shared["lut"]                          # ... and so do more ports
    u, b = resources(WideDesign(mem="uram", R=8)), resources(WideDesign(mem="bram", R=8))
    assert u["uram"] > 0 and b["uram"] == 0 and b["bram"] > u["bram"]
    assert resources(WideDesign(A=32, n_search=2))["util"] > 1  # two 32 x 32 arrays do not fit


def test_truth_and_the_proxy():
    t = system_kw(WideDesign(A=16), "truth")
    assert t["lanes"] == 8 and "xbar" in t["perturb"]
    assert 256 in RECORDED_BITS and 1024 not in RECORDED_BITS   # 256 measured (Part C); 1,024 from 512
