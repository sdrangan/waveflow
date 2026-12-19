"""NCO and CORDIC: a sincos core, a rotation core, and the kernels on them (``plans/nco_cordic.md``).

Stage 1: the bit-exact core in :mod:`.model`. The kernels follow.
"""
from .model import (
    SINCOS_OUT,
    NcoConfig,
    SinCosConfig,
    cordic_gain,
    cordic_rotate,
    phase_acc,
    phase_to_angle,
    rotate,
    sincos,
    tone,
)

__all__ = [
    "SINCOS_OUT",
    "NcoConfig",
    "SinCosConfig",
    "cordic_gain",
    "cordic_rotate",
    "phase_acc",
    "phase_to_angle",
    "rotate",
    "sincos",
    "tone",
]
