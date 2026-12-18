"""The complex product by a sign, ``cmult_sign``, equals ``cmult`` (Python twin).

Its C++ form, ``complex_utils::cmult_sign``, is checked against the same values in the complex
conformance harness (``tests/examples/test_complex_conformance.py``, the ``cmult_sign_*`` cases) and
its result type in ``tests/hw/test_complex_utils_hpp.py``.
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from waveflow.hw.complexfield import ComplexField, cmult, cmult_sign
from waveflow.hw.dataschema import DataArray
from waveflow.hw.fixpoint import FixedField
from waveflow.utils import complexutils as cx
from waveflow.utils.fixputils import Format, quantize


def corners(fmt: Format, n_rand: int, seed: int) -> np.ndarray:
    """Every pair of the corner codes (min, max, 0, +-1 LSB, a middle value), then random values."""
    lo, hi = -(1 << (fmt.W - 1)), (1 << (fmt.W - 1)) - 1
    codes = [lo, hi, 0, 1, -1, lo // 3]
    re, im = (np.array(c, dtype=np.int64) for c in zip(*itertools.product(codes, codes)))
    rng = np.random.default_rng(seed)
    re = np.concatenate([re, rng.integers(lo, hi + 1, n_rand)])
    im = np.concatenate([im, rng.integers(lo, hi + 1, n_rand)])
    return cx.make_complex(re, im, fmt)


def signs(n: int, s: Format) -> np.ndarray:
    """``n`` signs ``+-1 +- j`` in format *s*, cycling through the four."""
    one = 1 << s.frac_bits
    k = np.arange(n)
    return cx.make_complex(np.where(k % 2, -one, one), np.where((k // 2) % 2, -one, one), s)


FORMATS = [Format(16, 3), Format(8, 4), Format(4, 2), Format(8, 8)]   # the last: integers
SIGN_FORMATS = [Format(2, 2), Format(3, 3), Format(8, 4)]


@pytest.mark.parametrize("a", FORMATS, ids=str)
@pytest.mark.parametrize("s", SIGN_FORMATS, ids=str)
def test_cmult_sign_equals_cmult(a, s):
    # Every corner pair under every sign: each value repeated four times, the signs cycling.
    va = np.repeat(corners(a, 200, seed=a.W), 4)
    vs = signs(va.size, s)
    got, f = cx.cmult_sign(va, a, vs, s)
    want, fw = cx.cmult(va, a, vs, s)
    assert f == cx.cmult_sign_format(a) == Format(a.W + 2, a.int_bits + 2)
    # The same values: cmult's result, put in cmult_sign's format, changes nothing.
    for part in (cx.re_of, cx.im_of):
        assert np.array_equal(part(got), quantize(part(want), fw, f))


def test_the_format_needs_two_bits():
    """``-ar - ai`` at the minimum is ``2^I``: one bit narrower, (W+1, I+1), cannot hold it."""
    a = Format(16, 3)
    lo = -(1 << (a.W - 1))
    va = cx.make_complex(np.array([lo]), np.array([lo]), a)                 # -4 - 4j
    vs = cx.make_complex(np.array([-1]), np.array([-1]), Format(2, 2))      # -1 - j
    got, f = cx.cmult_sign(va, a, vs, Format(2, 2))
    # (-4 - 4j)(-1 - j) = 0 + 8j
    assert cx.re_of(got)[0] == 0 and cx.im_of(got)[0] == 8 << f.frac_bits
    narrow = Format(a.W + 1, a.int_bits + 1)
    assert cx.im_of(got)[0] > (1 << (narrow.W - 1)) - 1


def test_conj_of_a_pilot_sign():
    """The estimator's use: ``Y conj(Xq)`` with ``Xq`` a ``<2, 2>`` sign, conj'd to ``<3, 3>``."""
    a, s = Format(16, 3), Format(2, 2)
    va = corners(a, 100, seed=3)
    xq = signs(va.size, s)
    xc, sc = cx.conj(xq, s)
    got, _ = cx.cmult_sign(va, a, xc, sc)
    want, fw = cx.cmult(va, a, xc, sc)
    f = cx.cmult_sign_format(a)
    assert np.array_equal(cx.re_of(got), quantize(cx.re_of(want), fw, f))
    assert np.array_equal(cx.im_of(got), quantize(cx.im_of(want), fw, f))


@pytest.mark.parametrize("bad", [0, 2, -2])
def test_refuses_what_is_not_a_sign(bad):
    s = Format(3, 3)
    va = corners(Format(8, 4), 0, seed=0)[:1]
    vs = cx.make_complex(np.array([1]), np.array([bad]), s)
    with pytest.raises(ValueError, match="sign"):
        cx.cmult_sign(va, Format(8, 4), vs, s)


def test_refuses_unsigned():
    u = Format(8, 4, False)
    with pytest.raises(NotImplementedError):
        cx.cmult_sign(corners(Format(8, 4), 0, 0)[:1], u, signs(1, Format(2, 2)), Format(2, 2))


def test_dataarray_operator():
    a, s = Format(8, 4), Format(2, 2)
    ca = ComplexField.specialize(FixedField.specialize(a.W, a.int_bits))
    cs = ComplexField.specialize(FixedField.specialize(s.W, s.int_bits))
    va = corners(a, 20, seed=1)
    da = DataArray.specialize(ca, max_shape=(va.size,))(va)
    ds = DataArray.specialize(cs, max_shape=(va.size,))(signs(va.size, s))
    got, want = cmult_sign(da, ds), cmult(da, ds)
    f = got.element_type.inner_format()
    assert (f.W, f.int_bits) == (a.W + 2, a.int_bits + 2)
    fw = want.element_type.inner_format()
    assert np.array_equal(cx.re_of(got.val), quantize(cx.re_of(want.val), fw, f))
    assert np.array_equal(cx.im_of(got.val), quantize(cx.im_of(want.val), fw, f))
