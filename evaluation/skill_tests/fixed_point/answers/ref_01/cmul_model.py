"""The equalizer tap's golden: ``y = x * h / 2^SH``, rounded to nearest, into CxOut (reference answer).

The formats (NOTES.md has the reasoning):

    x, h      CxIn   ap_fixed<18,4>          x within +-2 a component, h within +-1
    x * h     cmult  ap_fixed<37,9>          full precision: nothing rounded
    / 2^SH    cshift ap_fixed<37,7>          the binary point moved: no bit changes
    y         Req    ap_fixed<16,2,AP_RND,AP_SAT>   the one quantization; stored as CxOut

The largest product component is |ar br| + |ai bi| <= 2*1 + 2*1 = 4, reached at a corner
(x = 2 + 2j, h = 1 - 1j gives re = 4).  CxOut holds [-2, 2): /2 puts 4 on 2 and saturates, /4 puts it
on 1.  So SH = 2, and the output keeps 14 fraction bits of x*h/4.
"""
from __future__ import annotations

import numpy as np

from waveflow.hw.arrayutils import array
from waveflow.hw.complexfield import ComplexField, cquantize, cshift
from waveflow.hw.dataschema import DataArray
from waveflow.hw.fixpoint import FixedField
from waveflow.utils import complexutils as cx
from waveflow.utils.fixputils import OMode, QMode

from cmul_types import CxIn, CxOut, Out

#: The scale: y = x * h / 2^SH.
SH = 2
#: The one quantization: CxOut's width and binary point, rounded to nearest and saturating.  CxOut
#: itself carries AP_TRN, AP_WRAP (it is what the next block reads), so it is not the target.
Req = FixedField.specialize(Out.bitwidth, Out.int_bits, q_mode=QMode.AP_RND, o_mode=OMode.AP_SAT)
CxReq = ComplexField.specialize(Req)


def cmul_scale(x: DataArray, h: DataArray) -> DataArray:
    """``x * h / 2^SH`` element-wise: the full-precision product, the point moved, one quantization.
    The HLS twin is ``cmul_scale.h``: ``cx_requantize<out, req_t>(cshift<-SH>(cmult(x, h)))``."""
    return cquantize(cshift(x * h, -SH), CxReq)


def cx_array(elem: type[ComplexField], re, im) -> DataArray:
    """A DataArray of *elem* from stored integers."""
    return array(elem, cx.make_complex(np.asarray(re), np.asarray(im), elem.inner_format()))


def to_complex(y: DataArray) -> np.ndarray:
    """The real values of a fixed-point complex array, as numpy complex."""
    f = y.element_type.inner_format().frac_bits
    return (np.asarray(y.val["re"], np.float64) + 1j * np.asarray(y.val["im"], np.float64)) * 2.0 ** -f


if __name__ == "__main__":
    rng = np.random.default_rng(0)
    lim_x, lim_h = 2 << 14, 1 << 14                     # +-2 and +-1 in ap_fixed<18,4> (14 fraction bits)
    x = cx_array(CxIn, rng.integers(-lim_x, lim_x + 1, 8), rng.integers(-lim_x, lim_x + 1, 8))
    h = cx_array(CxIn, rng.integers(-lim_h, lim_h + 1, 8), rng.integers(-lim_h, lim_h + 1, 8))
    y = cmul_scale(x, h)
    d = to_complex(y) - to_complex(x) * to_complex(h) / 2 ** SH
    err = max(np.max(np.abs(d.real)), np.max(np.abs(d.imag)))      # per component
    print(f"{y.element_type.cpp_type}: worst error {err:.2e} (bound 2^-15 = {2.0 ** -15:.2e})")
    assert err <= 2.0 ** -15
    print("ok")
