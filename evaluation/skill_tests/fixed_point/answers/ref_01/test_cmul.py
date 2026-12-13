"""Tests of the golden (reference answer): the formats, a floating-point reference with an error
bound, the corner that sets the scale, and saturation beyond the stated ranges."""
import numpy as np

from cmul_model import SH, cmul_scale, cx_array, to_complex
from cmul_types import CxIn

LSB = 2.0 ** -14            # CxOut's step: ap_fixed<16,2> has 14 fraction bits
F_IN = 14                   # ap_fixed<18,4>: 14 fraction bits


def _rand(rng, lim, n):
    return cx_array(CxIn, rng.integers(-lim, lim + 1, n), rng.integers(-lim, lim + 1, n))


def test_the_formats_grow_as_planned():
    x = cx_array(CxIn, [1], [1])
    assert (x * x).element_type.inner_format().W == 37            # cmult: (2W+1, 2I+1), exact
    assert (x * x).element_type.inner_format().int_bits == 9
    y = cmul_scale(x, x)
    assert y.element_type.inner_format().W == 16 and y.element_type.inner_format().int_bits == 2


def test_within_half_an_lsb_of_floating_point():
    """Only the final rounding loses anything, so the error is at most half an output step."""
    rng = np.random.default_rng(1)
    x, h = _rand(rng, 2 << F_IN, 4096), _rand(rng, 1 << F_IN, 4096)
    ref = to_complex(x) * to_complex(h) / 2 ** SH
    y = to_complex(cmul_scale(x, h))
    assert np.max(np.abs(y.real - ref.real)) <= LSB / 2
    assert np.max(np.abs(y.imag - ref.imag)) <= LSB / 2


def test_the_largest_product_does_not_saturate():
    """x = +-2 +-2j, h = +-1 +-1j: a component reaches |4|, which lands on |1| after /4."""
    v = np.array([2, -2]) << F_IN
    w = np.array([1, -1]) << F_IN
    xr, xi, hr, hi = (a.ravel() for a in np.meshgrid(v, v, w, w))
    y = to_complex(cmul_scale(cx_array(CxIn, xr, xi), cx_array(CxIn, hr, hi)))
    ref = (xr + 1j * xi) * (hr + 1j * hi) * 2.0 ** (-2 * F_IN) / 2 ** SH
    assert np.array_equal(y, ref)
    assert np.max(np.abs(y.real)) == 1.0


def test_beyond_the_ranges_it_saturates_not_wraps():
    big = cx_array(CxIn, [7 << F_IN, -(7 << F_IN)], [0, 0])        # 7 * 7 / 4 = 12.25: out of [-2, 2)
    y = to_complex(cmul_scale(big, big))
    assert np.all(y.real == 2.0 - LSB)                            # both are +49 / 4: saturated high
