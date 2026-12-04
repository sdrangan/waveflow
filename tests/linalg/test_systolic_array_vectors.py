"""The systolic array's three representations tied bit for bit by one set of vectors
(``waveflow/linalg/array_gate.py``; ``plans/systolic_core_v2.md``, Phase 2a): the bit-exact model
(``matmul.py`` through ``array_protocol``), the RTL (``waveflow/build/rtl/systolic_array.v``) and its C++
model (``systolic_engine_array_task``).

* fast: the protocol's words round-trip; the Python array (``ArrayModel``) gives ``matmul_exact``'s groups on
  every shape's vectors; pysim's array at the level of outputs (``TileModel``, no word built) drains the same
  tiles at the same flags, exactly; the RTL's schedule (``exit_cycles``) is in order, a group a cycle at most;
* ``-m xsi``: the RTL under xsim (2025.1) on each shape's vectors, the input gapped and the output
  back-pressured -- every group the model's -- and once neither, every group on the schedule's cycle;
* ``-m vitis``: the C++ model under Vitis HLS 2025.1 C simulation on the same vectors.

The shapes: R x C / L = 4 x 4 / 4, 4 x 8 / 4 (two column groups a row), 2 x 8 / 4 (R < L: the period's
C - L + 1 floor), 8 x 8 / 8, 16 x 16 / 16 at the systolic unit's 16-bit operands (42-bit sums).
"""
from __future__ import annotations

import numpy as np
import pytest

from waveflow.linalg import array_gate as AG
from waveflow.linalg.array_protocol import (
    ArrayModel,
    FeedOutput,
    TileModel,
    decode_edge,
    edge_words,
    exit_cycles,
    feed_burst,
    feed_steps,
    group_sums,
    tile_period,
)
from waveflow.linalg.systolic_engine import SystolicEngine
from waveflow.simulation.simulation import Simulation
from waveflow.toolchain import toolchain
from waveflow.utils.fixputils import Format, OMode, QMode


def _reg(W, I):  # noqa: E741
    return Format(W, I, True, QMode.AP_RND, OMode.AP_SAT)


def _engine(R, C, L, W, word_bits):
    return SystolicEngine(name="systolic_engine", sim=Simulation(), Mmax=4 * R, Kmax=256, Nmax=4 * C, Pmax=1,
                          R=R, C=C, L=L, word_bits=word_bits, a=_reg(W, 4), b=_reg(W, 4), c=_reg(12, 5))


#: name -> (R, C, L, operand bits, word bits)
SHAPES = {"r4c4l4": (4, 4, 4, 12, 128), "r4c8l4": (4, 8, 4, 12, 128), "r2c8l4": (2, 8, 4, 12, 128),
          "r8c8l8": (8, 8, 8, 12, 256), "r16c16l16w16": (16, 16, 16, 16, 512)}
SEED = 7


def _case(name):
    e = _engine(*SHAPES[name])
    return e, e.array_shape, AG.vectors(e.array_shape, seed=SEED, n_jobs=4)


def test_the_edge_words_round_trip():
    e, s, _v = _case("r4c8l4")
    rng = np.random.default_rng(1)
    n = 9
    x = [rng.integers(-(1 << (s.AW - 1)), 1 << (s.AW - 1), (n, s.R)) for _ in range(2)]
    b = [rng.integers(-(1 << (s.BW - 1)), 1 << (s.BW - 1), (n, s.C)) for _ in range(2)]
    fl, dr = rng.integers(0, 2, n).astype(bool), rng.integers(0, 2, n).astype(bool)
    back = decode_edge(s, edge_words(s, x[0], x[1], b[0], b[1], fl, dr))
    for got, want in zip(back, (x[0], x[1], b[0], b[1], fl, dr)):
        assert (np.asarray(got) == np.asarray(want)).all()


@pytest.mark.parametrize("name", list(SHAPES))
def test_the_python_array_gives_matmul_exacts_groups(name):
    _e, s, v = _case(name)
    got = [g for _k, gs in ArrayModel(s).step(*decode_edge(s, v["words"])) for g in gs]
    assert len(got) == len(v["groups"]) > 0
    assert all((a == b).all() for a, b in zip(got, v["groups"]))


@pytest.mark.parametrize("name", list(SHAPES))
def test_the_output_level_array_drains_what_the_word_level_one_does(name):
    """pysim's array (``TileModel`` on ``FeedOutput`` bursts: one product an output, no word built) against
    the word-level one (``ArrayModel`` on the edge words of ``feed_steps``) over random jobs -- each output in
    the feeder's two bursts, its first step then the rest, the state carried across outputs and jobs: the same
    step count, the same draining flags, the same sums."""
    _e, s, _v = _case(name)
    rng = np.random.default_rng(SEED + 1)
    amax, bmax = 1 << (s.AW - 1), 1 << (s.BW - 2)
    words_model, tile_model = ArrayModel(s), TileModel(s)
    drained = 0
    for _job in range(6):
        adj = bool(rng.integers(2))
        mt, nt, nb = (int(x) for x in rng.integers(1, 4, 3))
        kp = int(rng.choice([1, 2, s.L - 1, s.L, 2 * s.L + 3, tile_period(1, s) + 5]))
        for ob in range(nb):
            X = rng.integers(-amax, amax, (2, mt * s.R, kp))
            B = rng.integers(-bmax, bmax, (2, kp, nt * s.C))
            st = feed_steps(s, X[0], X[1], B[0], B[1], kp=kp, adj=adj, first=ob == 0, run_out=ob == nb - 1)
            out = FeedOutput(X[0], X[1], B[0], -B[1] if adj else B[1], kp, ob == 0, ob == nb - 1)
            n = out.steps(s)
            assert n == len(st[4])
            words = edge_words(s, *st)
            for a, b in ((0, 1), (1, n)):
                want = words_model.step(*decode_edge(s, words[a:b]))
                got = tile_model.take(feed_burst(out, a, b - a))
                assert [k for k, _g in got] == [k for k, _g in want]
                for (_k, g), (_k2, w) in zip(got, want):
                    wr, wi = group_sums(s, w)
                    assert g.shape == (s.G, 2, s.L) and g.dtype == np.int64
                    assert (g[:, 0] == wr).all() and (g[:, 1] == wi).all()
                drained += len(got)
    assert drained > 10


@pytest.mark.parametrize("name", list(SHAPES))
def test_the_rtls_schedule_is_a_group_a_cycle_at_most(name):
    _e, s, _v = _case(name)
    ex = exit_cycles(s)
    assert len(ex) == s.G and all(b > a for a, b in zip(ex, ex[1:]))


def _tool(tmp_path_factory, name, vivado):
    if not toolchain.find_vitis_path():
        pytest.skip("Vitis HLS not found; the gate needs it")
    if vivado and not toolchain.find_vivado_path():
        pytest.skip("Vivado (xsim) not found; the gate needs it")
    return tmp_path_factory.mktemp(name)


@pytest.mark.xsi
@pytest.mark.parametrize("name", list(SHAPES))
def test_xsi_the_rtl_gives_the_models_groups(tmp_path_factory, name):
    root = _tool(tmp_path_factory, f"rtl_{name}", True)
    _e, s, v = _case(name)
    assert AG.run_rtl(s, v, root)["groups"] == len(v["groups"])


@pytest.mark.xsi
@pytest.mark.parametrize("name", ["r4c8l4", "r16c16l16w16"])
def test_xsi_the_rtl_keeps_its_schedule(tmp_path_factory, name):
    root = _tool(tmp_path_factory, f"rtlt_{name}", True)
    _e, s, v = _case(name)
    assert AG.run_rtl(s, v, root, timed=True)["timed"]


@pytest.mark.vitis
@pytest.mark.parametrize("name", list(SHAPES))
def test_csim_the_cpp_model_gives_the_models_groups(tmp_path_factory, name):
    root = _tool(tmp_path_factory, f"model_{name}", False)
    e, _s, v = _case(name)
    assert AG.run_model(e, v, root)["groups"] == len(v["groups"])
