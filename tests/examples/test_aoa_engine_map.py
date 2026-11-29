"""The golden's search is SystolicEngine's two commands and a dot product (``plans/aoa_search_engine.md``):
conj(Q) = Aᴴ·B with A = B = the ring's block as stored (MUL_AH), conj(W) = conj(Q)·conj(U) (MUL), each a
stored register in its format, then p per direction -- bit-exact against ``waveflow.linalg.matmul``."""
from __future__ import annotations

import numpy as np

from examples.aoa_detect.golden import AoaGolden, GoldenConfig, requant
from examples.aoa_detect.workload import Workload, accuracy_workload
from waveflow.linalg.matmul import matmul
from waveflow.utils.fixputils import Format, OMode, QMode


def _fmt(bits: int, shift: int) -> Format:
    """Stored = value >> shift, rounded half up, saturated: the golden's ``requant``."""
    return Format(bits, bits + shift, True, QMode.AP_RND, OMode.AP_SAT)


def test_the_search_is_the_engines_two_commands():
    g = AoaGolden(GoldenConfig())
    c = g.cfg
    X = U = Format(16, 16)
    Ur, Ui = g.Ur.T.astype(np.int64), g.Ui.T.astype(np.int64)
    blocks = list(Workload(accuracy_workload(seed=3)).blocks(6))
    n = 0
    for _, re, im in blocks:
        for j in range(c.C):
            xr, xi = re[j].astype(np.int64), im[j].astype(np.int64)
            qr, qi = matmul(xr, xi, X, xr, xi, X, _fmt(c.q_bits, g.q_shift), adjoint=True)
            wr, wi = matmul(qr, qi, _fmt(c.q_bits, g.q_shift), Ur, -Ui, U,
                            _fmt(c.w_bits, g.q_shift + g.w_shift))
            p = requant((Ur * wr - Ui * wi).sum(axis=0), g.p_shift, c.p_bits, c.mode, True)
            assert np.array_equal(p, g.search(xr, xi))
            n += 1
    assert n == 48
