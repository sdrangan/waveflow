"""The NCO and CORDIC core, bit-exact: the arithmetic the HLS twins compute.

``plans/nco_cordic.md`` is the design. This module holds the shared core: functions that the
kernels' ``run_iter`` and their goldens call. Each one is the hardware's arithmetic on stored
integers, through ``waveflow.utils.fixputils`` / ``complexutils``, and is vectorized over samples
(the only Python loop is over CORDIC iterations, which are hardware stages).

* :func:`phase_acc` -- the NCO's phase accumulator: ``ap_uint<Wp>`` arithmetic that wraps.
* :func:`sincos` -- an angle in turns -> ``(cos, sin)``, by CORDIC or by a quarter-wave table with a
  first-order Taylor correction (``SinCosConfig.impl``).
* :func:`cordic_rotate` -- a complex sample rotated by an angle. No multiplier; the CORDIC gain
  ``K`` is left on the result, and :func:`rotate` optionally removes it.
* :func:`rotate` / :func:`tone` -- the mixer's two datapaths and the tone generator, whole:
  each ends in **one** quantization to the output format, after a ``shift`` (D9).

**Phase and angle** (D4): a phase is an unsigned ``Wp``-bit word in turns (``2**Wp`` = one turn).
The sincos core reads its top ``Wa`` bits (truncated; no dither). Only stored integers are used, so
every result is independent of how many lanes (``S``) compute it.

**The quadrant** (D5): the angle is reduced to a residual in ``[-1/8, 1/8)`` turn (CORDIC) or
``[0, 1/4)`` turn (the table). The quarter-turn rotation is then a swap and a negation: exact.
The residual is the angle *wrapped* into a narrower format (``quantize`` with ``AP_WRAP`` into a
format whose integer bits are ``-2``, i.e. modulo a quarter turn). In C++ the same is a bit slice.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp
from waveflow.utils.fixputils import Format, OMode, QMode

#: The default output format of a sincos or a tone: Q1.15, rounded, saturating (+1 -> 1 - 2**-15).
SINCOS_OUT = Format(16, 1, True, QMode.AP_RND, OMode.AP_SAT)
#: The default data format of the mixer: Q1.15.
DATA_FMT = Format(16, 1)


# --------------------------------------------------------------------------- configuration
@dataclass(frozen=True)
class SinCosConfig:
    """The build parameters of the sincos core.

    ``impl``: ``"cordic"`` or ``"lut"``. ``wa``: the angle bits read (turns). ``out_fmt``: the
    output's format and modes. ``n_iter`` / ``guard``: the CORDIC's iterations and the guard bits on
    its internal x / y path (default ``ceil(log2 n_iter) + 2``). ``lut_addr`` / ``lut_guard``: the
    table's address bits (``2**lut_addr`` entries a quarter wave) and its guard bits.
    """
    impl: str = "cordic"
    wa: int = 18
    out_fmt: Format = SINCOS_OUT
    n_iter: int = 16
    guard: int | None = None
    lut_addr: int = 10
    lut_guard: int = 2

    def __post_init__(self) -> None:
        if self.impl not in ("cordic", "lut"):
            raise ValueError(f"impl is 'cordic' or 'lut', got {self.impl!r}")
        if not 4 <= self.wa <= 32:
            raise ValueError(f"wa (angle bits) must be 4..32, got {self.wa}")
        if not self.out_fmt.signed:
            raise ValueError("out_fmt must be signed: cos and sin take both signs")
        if self.out_fmt.int_bits < 1:
            raise ValueError("out_fmt needs at least one integer bit (the sign) to hold [-1, 1)")
        if not 1 <= self.n_iter <= 40:
            raise ValueError(f"n_iter must be 1..40, got {self.n_iter}")
        if self.impl == "lut" and not 2 <= self.lut_addr <= self.wa - 3:
            raise ValueError(f"lut_addr must be 2..wa-3 = {self.wa - 3}, got {self.lut_addr}")

    @property
    def xy_guard(self) -> int:
        return self.guard if self.guard is not None else math.ceil(math.log2(self.n_iter)) + 2


@dataclass(frozen=True)
class NcoConfig:
    """The NCO's build parameters: the phase width, the sincos core and the mixer's datapath.

    ``datapath``: ``"cordic"`` (rotate the sample with CORDIC; no multiplier) or ``"multiply"``
    (``sincos`` then a complex multiply). ``gain_comp``: on the CORDIC datapath, multiply by
    ``1/K`` (a ``kinv_bits``-bit constant). ``data_fmt`` / ``out_fmt`` / ``shift``: the mixer's
    input, its output, and the power of two the result is scaled by before the one quantization.
    """
    wp: int = 32
    sincos: SinCosConfig = field(default_factory=SinCosConfig)
    datapath: str = "cordic"
    gain_comp: bool = True
    kinv_bits: int = 18
    data_fmt: Format = DATA_FMT
    out_fmt: Format = SINCOS_OUT
    shift: int = 0

    def __post_init__(self) -> None:
        if not self.sincos.wa <= self.wp <= 48:
            raise ValueError(f"wp must be wa..48 ({self.sincos.wa}..48), got {self.wp}")
        if self.datapath not in ("cordic", "multiply"):
            raise ValueError(f"datapath is 'cordic' or 'multiply', got {self.datapath!r}")
        if not (self.data_fmt.signed and self.out_fmt.signed):
            raise ValueError("data_fmt and out_fmt must be signed (complex samples)")


# --------------------------------------------------------------------------- phase
def phase_format(wp: int) -> Format:
    """A phase: ``ap_ufixed<wp, 0>``, a fraction of a turn that wraps."""
    return Format(wp, 0, signed=False)


def angle_format(wa: int) -> Format:
    """An angle the sincos core reads: ``ap_ufixed<wa, 0>`` (turns)."""
    return Format(wa, 0, signed=False)


def phase_acc(phase0: int, dphase: int, n: int, wp: int) -> tuple[NDArray[np.uint64], int]:
    """The phases of ``n`` samples, ``phase0 + k * dphase`` modulo ``2**wp``, and the next phase.

    This is integer arithmetic on ``ap_uint<wp>``, which wraps: the hardware computes it as
    ``phi + k * dphase`` for lane ``k`` of a word and advances ``phi`` by ``S * dphase`` a word.
    Modulo ``2**wp`` the two are the same number for every ``S``; ``uint64`` wraps modulo
    ``2**64``, a multiple of ``2**wp``, so the mask after it is exact.
    """
    if not 1 <= wp <= 48:
        raise ValueError(f"wp must be 1..48, got {wp}")
    mask = np.uint64((1 << wp) - 1)
    p0, dp = np.uint64(int(phase0) & int(mask)), np.uint64(int(dphase) & int(mask))
    k = np.arange(n, dtype=np.uint64)
    with np.errstate(over="ignore"):
        phases = (p0 + k * dp) & mask
        nxt = int((p0 + np.uint64(n) * dp) & mask)
    return phases, nxt


def phase_to_angle(phase: NDArray, wp: int, wa: int) -> NDArray:
    """The top ``wa`` bits of a phase (truncation, no dither): ``ap_ufixed<wa, 0>``."""
    return fp.quantize(np.asarray(phase, dtype=np.uint64), phase_format(wp), angle_format(wa))


# --------------------------------------------------------------------------- CORDIC
def cordic_gain(n_iter: int) -> float:
    """``K = prod sqrt(1 + 2**-2i)`` over ``n_iter`` iterations (-> 1.64676...)."""
    return float(np.prod(np.sqrt(1.0 + 2.0 ** (-2.0 * np.arange(n_iter)))))


def z_format(wa: int, n_iter: int) -> Format:
    """The CORDIC's angle path: turns in ``[-1/4, 1/4)``, ``wa + ceil(log2 n_iter) + 1`` fraction
    bits so the table's roundings stay below the angle's step."""
    frac = wa + math.ceil(math.log2(max(2, n_iter))) + 1
    return Format(frac - 1, -1)


def atan_table(n_iter: int, zfmt: Format) -> NDArray[np.int64]:
    """``atan(2**-i)`` in turns, rounded to the angle path's step: the C++ ROM's contents."""
    vals = np.arctan(2.0 ** -np.arange(n_iter)) / (2 * np.pi)
    return fp.quantize_real(vals, Format(zfmt.W, zfmt.int_bits, True, QMode.AP_RND))


def _residual(angle: NDArray, wa: int) -> tuple[NDArray, NDArray, Format]:
    """Nearest quadrant ``q`` (0..3) and the residual in ``[-1/8, 1/8)`` turn, exact.

    ``q`` is the top two bits of the angle plus an eighth turn; the residual is the angle wrapped
    modulo a quarter turn into ``ap_fixed<wa-2, -2>`` (its step is the angle's: nothing is lost)."""
    afmt = angle_format(wa)
    eighth = np.uint64(1 << (wa - 3))
    shifted, sfmt = fp.add(angle, afmt, np.full_like(angle, eighth), afmt)
    shifted = fp.quantize(shifted, sfmt, afmt)                          # mod one turn
    q = fp.quantize(shifted, afmt, Format(2, 0, signed=False)).astype(np.int64)
    rfmt = Format(wa - 2, -2)                                           # [-1/8, 1/8) turn, wraps
    return q, fp.quantize(angle, afmt, rfmt), rfmt


def _quarter_turns(x: NDArray, y: NDArray, fmt: Format, q: NDArray) -> tuple[NDArray, NDArray, Format]:
    """Rotate ``(x, y)`` by ``q`` quarter turns: a swap and a negation, exact (one bit of growth)."""
    zero = np.zeros_like(x)
    nx, nfmt = fp.sub(zero, fmt, x, fmt)                                # -x, full precision
    ny, _ = fp.sub(zero, fmt, y, fmt)
    px, py = fp.quantize(x, fmt, nfmt), fp.quantize(y, fmt, nfmt)       # exact widen
    ox = np.select([q == 0, q == 1, q == 2], [px, ny, nx], default=py)
    oy = np.select([q == 0, q == 1, q == 2], [py, px, ny], default=nx)
    return ox.astype(nfmt.dtype), oy.astype(nfmt.dtype), nfmt


def _cordic_core(x: NDArray, y: NDArray, xyfmt: Format, z: NDArray, zfmt: Format,
                 n_iter: int) -> tuple[NDArray, NDArray]:
    """``n_iter`` rotation-mode iterations in place on ``xyfmt`` / ``zfmt`` (truncating, wrapping).

    Iteration ``i``: ``d = sign(z)``; ``x -= d y 2**-i``; ``y += d x 2**-i``; ``z -= d atan(2**-i)``.
    ``y 2**-i`` is a point move then a truncation back into ``xyfmt`` (``fixed_utils::shift<-i>``
    assigned to the internal type: an arithmetic shift right); each sum is full precision, then
    back into its format."""
    table = atan_table(n_iter, zfmt)
    for i in range(n_iter):
        pos = z >= 0
        xs = fp.quantize(*fp.shift(x, xyfmt, -i), xyfmt)
        ys = fp.quantize(*fp.shift(y, xyfmt, -i), xyfmt)
        xa, f = fp.add(x, xyfmt, ys, xyfmt)
        xm, _ = fp.sub(x, xyfmt, ys, xyfmt)
        ya, _ = fp.add(y, xyfmt, xs, xyfmt)
        ym, _ = fp.sub(y, xyfmt, xs, xyfmt)
        t = np.full_like(z, table[i])
        za, fz = fp.add(z, zfmt, t, zfmt)
        zm, _ = fp.sub(z, zfmt, t, zfmt)
        x = fp.quantize(np.where(pos, xm, xa), f, xyfmt)
        y = fp.quantize(np.where(pos, ya, ym), f, xyfmt)
        z = fp.quantize(np.where(pos, zm, za), fz, zfmt)
    return x, y


def cordic_rotate(re: NDArray, im: NDArray, data_fmt: Format, angle: NDArray, wa: int,
                  n_iter: int, guard: int | None = None) -> tuple[NDArray, NDArray, Format]:
    """Rotate ``re + j im`` by ``angle`` (``ap_ufixed<wa, 0>`` turns), gain ``K`` left on.

    The internal format has two more integer bits than the data (a quarter turn's negation and
    ``K < 2``) and ``guard`` more fraction bits (default ``ceil(log2 n_iter) + 2``). Returns the
    rotated components in that format: the caller removes ``K`` or folds it into a later scale."""
    g = guard if guard is not None else math.ceil(math.log2(max(2, n_iter))) + 2
    ifmt = Format(data_fmt.W + 2 + g, data_fmt.int_bits + 2)
    angle = np.asarray(angle, dtype=np.uint64)
    q, r, rfmt = _residual(angle, wa)
    x, y, nfmt = _quarter_turns(np.asarray(re, dtype=np.int64), np.asarray(im, dtype=np.int64),
                                data_fmt, q)
    x, y = fp.quantize(x, nfmt, ifmt), fp.quantize(y, nfmt, ifmt)      # exact widen
    zfmt = z_format(wa, n_iter)
    x, y = _cordic_core(x, y, ifmt, fp.quantize(r, rfmt, zfmt), zfmt, n_iter)
    return x, y, ifmt


# --------------------------------------------------------------------------- sincos
def _sincos_cordic(angle: NDArray, cfg: SinCosConfig) -> tuple[NDArray, NDArray, Format]:
    """Sincos as CORDIC rotation of the constant ``(1/K, 0)``: rotate the residual, then the
    quadrant (D1: the same core as :func:`cordic_rotate`, on a fixed input)."""
    f_out = cfg.out_fmt.frac_bits
    xyfmt = Format(f_out + cfg.xy_guard + 2, 2)                         # |x|, |y| <= ~1: [-2, 2)
    q, r, rfmt = _residual(angle, cfg.wa)
    x0 = fp.quantize_real(1.0 / cordic_gain(cfg.n_iter), Format(xyfmt.W, 2, True, QMode.AP_RND))
    x = np.full(angle.shape, x0, dtype=np.int64)
    y = np.zeros(angle.shape, dtype=np.int64)
    zfmt = z_format(cfg.wa, cfg.n_iter)
    x, y = _cordic_core(x, y, xyfmt, fp.quantize(r, rfmt, zfmt), zfmt, cfg.n_iter)
    return _quarter_turns(x, y, xyfmt, q)


def lut_formats(cfg: SinCosConfig) -> tuple[Format, Format, Format]:
    """The table's entries, the residual ``delta`` (turns) and ``delta`` in radians."""
    a = cfg.lut_addr
    f_tab = cfg.out_fmt.frac_bits + cfg.lut_guard
    tab = Format(f_tab + 1, 1)                                          # sin in (0, 1)
    dfmt = Format(cfg.wa - a - 2, -(a + 2))                             # [-2**-(a+3), 2**-(a+3)) turn
    radfmt = Format(f_tab + 1 - a, 1 - a)                               # |2 pi delta| < 2**-a
    return tab, dfmt, radfmt


def lut_table(cfg: SinCosConfig) -> NDArray[np.int64]:
    """``sin`` at the centres of ``2**lut_addr`` cells of a quarter wave: the C++ ROM.

    ``cos`` at cell ``k`` is ``sin`` at cell ``N-1-k`` (the centres mirror), so one table serves
    both, through a dual-port block's two ports."""
    n = 1 << cfg.lut_addr
    tab, _, _ = lut_formats(cfg)
    centres = (np.arange(n) + 0.5) / n / 4.0                            # turns
    # Rounded and saturated: the cell nearest a quarter turn rounds to 1.0, held at 1 - 2**-F.
    return fp.quantize_real(np.sin(2 * np.pi * centres),
                            Format(tab.W, tab.int_bits, True, QMode.AP_RND, OMode.AP_SAT))


def two_pi_format() -> Format:
    """The constant ``2 pi``: ``ap_fixed<18, 4>``, rounded (one DSP operand)."""
    return Format(18, 4, True, QMode.AP_RND)


def _sincos_lut(angle: NDArray, cfg: SinCosConfig) -> tuple[NDArray, NDArray, Format]:
    """A quarter-wave table at cell centres plus ``sin(t0 + d) = s0 + d c0``, ``cos = c0 - d s0``."""
    a = cfg.lut_addr
    afmt = angle_format(cfg.wa)
    tab_fmt, dfmt, radfmt = lut_formats(cfg)
    q = fp.quantize(angle, afmt, Format(2, 0, signed=False)).astype(np.int64)
    rfmt = Format(cfg.wa - 2, -2, signed=False)                         # [0, 1/4) turn
    r = fp.quantize(angle, afmt, rfmt)
    addr = fp.quantize(r, rfmt, Format(a, -2, signed=False))            # the cell
    rem, remf = fp.sub(r.astype(np.int64), Format(rfmt.W + 1, -1), addr.astype(np.int64),
                       Format(a + 1, -1))                               # [0, cell)
    half = np.full_like(rem, 1)                                         # 2**-(a+3): half a cell
    d, df = fp.sub(rem, remf, half, Format(2, -(a + 1)))
    d = fp.quantize(d, df, dfmt)                                        # exact
    two_pi = fp.quantize_real(2 * np.pi, two_pi_format())
    drad, drf = fp.mult(d, dfmt, np.full_like(d, two_pi), two_pi_format())
    drad = fp.quantize(drad, drf, Format(radfmt.W, radfmt.int_bits, True, QMode.AP_RND))
    table = lut_table(cfg)
    k = addr.astype(np.int64)
    s0, c0 = table[k], table[(1 << a) - 1 - k]
    ps, pf = fp.mult(drad, radfmt, c0, tab_fmt)                         # d c0
    pc, _ = fp.mult(drad, radfmt, s0, tab_fmt)                          # d s0
    s, sf = fp.add(s0, tab_fmt, ps, pf)
    c, _ = fp.sub(c0, tab_fmt, pc, pf)
    return _quarter_turns(c, s, sf, q)


def sincos(angle: NDArray, cfg: SinCosConfig) -> tuple[NDArray, NDArray]:
    """``(cos, sin)`` of ``angle`` (``ap_ufixed<wa, 0>`` turns) in ``cfg.out_fmt``: one quantization."""
    angle = np.asarray(angle, dtype=np.uint64)
    if angle.size and int(angle.max()) >> cfg.wa:
        raise ValueError(f"an angle has more than wa = {cfg.wa} bits")
    c, s, f = (_sincos_cordic if cfg.impl == "cordic" else _sincos_lut)(angle, cfg)
    return fp.quantize(c, f, cfg.out_fmt), fp.quantize(s, f, cfg.out_fmt)


# --------------------------------------------------------------------------- tone and mixer
def tone(phase0: int, dphase: int, n: int, cfg: NcoConfig) -> tuple[NDArray, int]:
    """``n`` samples of ``exp(j 2 pi phase)``, a structured complex array in ``cfg.sincos.out_fmt``,
    and the next phase (the source form of the NCO)."""
    ph, nxt = phase_acc(phase0, dphase, n, cfg.wp)
    c, s = sincos(phase_to_angle(ph, cfg.wp, cfg.sincos.wa), cfg.sincos)
    return cx.make_complex(c, s, cfg.sincos.out_fmt), nxt


def kinv_format(bits: int) -> Format:
    """``1/K`` (about 0.607): ``ap_fixed<bits, 1>``, rounded."""
    return Format(bits, 1, True, QMode.AP_RND)


def rotate(data: NDArray, phase0: int, dphase: int, cfg: NcoConfig) -> tuple[NDArray, int]:
    """The mixer: ``data * exp(j 2 pi phase)``, scaled by ``2**shift``, quantized once to
    ``cfg.out_fmt``. ``data`` is a structured complex array in ``cfg.data_fmt``."""
    data = np.asarray(data)
    ph, nxt = phase_acc(phase0, dphase, data.shape[0], cfg.wp)
    angle = phase_to_angle(ph, cfg.wp, cfg.sincos.wa)
    if cfg.datapath == "cordic":
        x, y, f = cordic_rotate(cx.re_of(data), cx.im_of(data), cfg.data_fmt, angle,
                                cfg.sincos.wa, cfg.sincos.n_iter, cfg.sincos.guard)
        if cfg.gain_comp:                                               # a real constant, 2 mults
            kf = kinv_format(cfg.kinv_bits)
            k = np.full(x.shape, fp.quantize_real(1.0 / cordic_gain(cfg.sincos.n_iter), kf))
            (x, pf), (y, _) = fp.mult(x, f, k, kf), fp.mult(y, f, k, kf)
            f = pf
        v = cx.make_complex(x, y, f)
    else:
        c, s = sincos(angle, cfg.sincos)
        v, f = cx.cmult3(data, cfg.data_fmt, cx.make_complex(c, s, cfg.sincos.out_fmt),
                         cfg.sincos.out_fmt)
    v, f = cx.cshift(v, f, cfg.shift)
    out = cx.make_complex(fp.quantize(cx.re_of(v), f, cfg.out_fmt),
                          fp.quantize(cx.im_of(v), f, cfg.out_fmt), cfg.out_fmt)
    return out, nxt
