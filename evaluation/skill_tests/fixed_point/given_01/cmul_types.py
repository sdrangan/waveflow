"""The equalizer tap's element types (given: do not change this file).

s_x, s_h: complex samples CxIn, several a bus word
m_y:      complex results CxOut, the next block's input format
"""
from waveflow.hw.complexfield import ComplexField
from waveflow.hw.fixpoint import FixedField

INC = "include"

#: One component of an input: ap_fixed<18, 4>, range [-8, 8).
In = FixedField.specialize(18, 4, include_dir=INC)
#: One component of a result: ap_fixed<16, 2>, range [-2, 2), as the next block reads it.
Out = FixedField.specialize(16, 2, include_dir=INC)

#: std::complex<ap_fixed<18, 4>>
CxIn = ComplexField.specialize(In, include_dir=INC)
#: std::complex<ap_fixed<16, 2>>
CxOut = ComplexField.specialize(Out, include_dir=INC)

ELEM_TYPES = [CxIn, CxOut]
