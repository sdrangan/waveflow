"""The design-space benchmark's pieces (``examples/aoa_detect/dse``): the space, the cost model, the
truth oracle's deviations, the hypervolume.  The sweeps themselves are run by ``dse/sweep.py``."""
from __future__ import annotations

import pytest

from examples.aoa_detect.dse.bench import hypervolume, pareto, proxy_order
from examples.aoa_detect.dse.oracle import evaluate, system_kw
from examples.aoa_detect.dse.space import Design, designs, resources


def test_the_space_and_what_fits():
    ds = designs()
    assert len(ds) == 432 and len({d.key for d in ds}) == 432
    fit = [d for d in ds if resources(d)["util"] <= 1]
    assert 300 < len(fit) < 432
    # four 16 x 16 arrays and four vector units exceed the part's 4,272 DSPs
    assert resources(Design(A=16, n_search=4, n_check=4))["util"] > 1


def test_the_costs_v2():
    r = resources(Design(n_banks=1, A=16, n_search=2, n_check=2, R=8), version="v2")
    assert r["dsp"] == 2 * 256 * 4 + 2 * (16 * 4 + 2)
    assert r["uram"] == 32                                  # 512 bits x 16,384 words in 4K x 72
    assert resources(Design(R=16))["uram"] == 64
    # the 512-bit crossbar costs more LUTs than the 128-bit one, but on this part it is not what binds
    wide, narrow = resources(Design(n_banks=1), version="v2"), resources(Design(n_banks=4), version="v2")
    assert wide["lut"] > narrow["lut"] and wide["util"] == pytest.approx(wide["dsp"] / 4272)


def test_the_costs_v3_the_search_unit_as_built():
    # one 16 x 16 unit on the fed engine, implemented: about 95k LUT and 1,066 DSP; two fit, four do not
    from examples.aoa_detect.dse.space import SEARCH_UNIT

    one = resources(Design(n_banks=1, A=16, n_search=1, n_check=1, R=4))
    assert one["lut"] > SEARCH_UNIT[16]["lut"] and one["dsp"] == SEARCH_UNIT[16]["dsp"] + 66
    assert resources(Design(n_banks=1, A=16, n_search=2, n_check=1, R=4))["util"] < 1
    assert resources(Design(n_banks=1, A=16, n_search=4, n_check=1, R=4))["util"] > 1      # the DSPs


def test_truth_differs_from_pysim_where_stated(monkeypatch):
    import examples.aoa_detect.dse.oracle as oracle

    monkeypatch.setattr(oracle, "MODEL_VERSION", "v2")
    d = Design(A=16, n_banks=1)
    assert "perturb" not in system_kw(d, "pysim")
    t = system_kw(d, "truth")
    assert t["lanes"] == 8 and t["perturb"]["search_scale"] > 1 and "xbar" in t["perturb"]
    assert "xbar" not in system_kw(Design(n_banks=4), "truth")["perturb"]


def test_a_design_that_does_not_fit_is_not_simulated():
    r = evaluate(Design(A=16, n_search=4, n_check=4), "pysim", cache=False)
    assert r["fits"] is False and r["loss"] is None


def test_hypervolume_and_pareto():
    assert hypervolume([(0.25, 15000.0, 0.5)]) == pytest.approx(0.125)
    assert hypervolume([]) == 0.0
    assert hypervolume([(0.6, 1.0, 0.1)]) == 0.0                 # beyond the reference
    assert pareto([(1, 1, 1), (0, 2, 1), (1, 1, 2), (2, 2, 2)]) == [0, 1]


def test_the_proxy_is_blind_to_catch_up_and_depth():
    order = proxy_order()
    assert order and all(not d.catch_up and d.R == 4 and d.n_cred == 4 for d in order)


def test_v3_times_the_search_unit_as_measured_or_estimated():
    from examples.aoa_detect.dse.oracle import FED_ESTIMATE

    assert system_kw(Design(A=16), "pysim")["engine"] == "fed"
    kw8 = system_kw(Design(A=8), "pysim")
    assert kw8["engine"] == "analytic" and kw8["perturb"]["search_scale"] > 1 and FED_ESTIMATE[8] > 1715
    with pytest.raises(ValueError):
        system_kw(Design(A=16), "truth")
