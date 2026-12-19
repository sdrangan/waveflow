"""Stage 1 of plans/nco_cordic.md: the bit-exact core against floating point and its own laws."""
import numpy as np
import pytest

from waveflow.dsp.nco import model as m
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp
from waveflow.utils.fixputils import Format

LSB = 2.0 ** -15                                    # SINCOS_OUT's step


def _cplx(v, f):
    return fp.to_float(cx.re_of(v), f) + 1j * fp.to_float(cx.im_of(v), f)


def _sincos_err(cfg):
    """Max |error| over every angle, in output steps, against float (clipped as the output saturates)."""
    a = np.arange(1 << cfg.wa, dtype=np.uint64)
    c, s = m.sincos(a, cfg)
    th = 2 * np.pi * a.astype(float) / 2 ** cfg.wa
    top = 1 - 2.0 ** -cfg.out_fmt.frac_bits
    step = 2.0 ** -cfg.out_fmt.frac_bits
    ec = fp.to_float(c, cfg.out_fmt) - np.minimum(np.cos(th), top)
    es = fp.to_float(s, cfg.out_fmt) - np.minimum(np.sin(th), top)
    return max(np.abs(ec).max(), np.abs(es).max()) / step


def _sfdr(cfg, dphase, n=1 << 16):
    """Spur-free range of a tone, dBc: the error against the exact exponential, so no window."""
    t, _ = m.tone(0, dphase, n, cfg)
    z = _cplx(t, cfg.sincos.out_fmt)
    ph, _ = m.phase_acc(0, dphase, n, cfg.wp)
    ideal = np.exp(2j * np.pi * ph.astype(float) / 2 ** cfg.wp)
    amp = np.vdot(ideal, z) / n
    spur = np.max(np.abs(np.fft.fft(z - amp * ideal)) ** 2)
    return 10 * np.log10((abs(amp) * n) ** 2 / spur)


# --------------------------------------------------------------------------- phase accumulator
def test_phase_acc_wraps_and_returns_the_next_phase():
    ph, nxt = m.phase_acc((1 << 32) - 3, 2, 4, 32)
    assert ph.tolist() == [(1 << 32) - 3, (1 << 32) - 1, 1, 3]
    assert nxt == 5


@pytest.mark.parametrize("s", [1, 4])
def test_phase_acc_is_the_lane_form_for_every_s(s):
    """The hardware computes phi + k*dphase per lane and advances phi by S*dphase a word."""
    p0, dp, n, wp = 0xDEADBEEF, 0x9E3779B9, 64, 32
    ph, _ = m.phase_acc(p0, dp, n, wp)
    mask, phi, lanes = (1 << wp) - 1, p0, []
    for _ in range(n // s):
        lanes += [(phi + k * dp) & mask for k in range(s)]
        phi = (phi + s * dp) & mask
    assert ph.tolist() == lanes


def test_continue_phase_is_one_long_command():
    ph, _ = m.phase_acc(77, 0x01234567, 100, 32)
    a, nxt = m.phase_acc(77, 0x01234567, 37, 32)
    b, _ = m.phase_acc(nxt, 0x01234567, 63, 32)
    assert np.array_equal(ph, np.concatenate([a, b]))


def test_phase_to_angle_truncates_to_the_top_bits():
    assert m.phase_to_angle(np.array([0xFFFFFFFF, 0x00003FFF, 0x00004000]), 32, 18).tolist() \
        == [(1 << 18) - 1, 0, 1]


# --------------------------------------------------------------------------- sincos
@pytest.mark.parametrize("impl,bound", [("cordic", 2.0), ("lut", 1.0)])
def test_sincos_every_angle_within_its_bound(impl, bound):
    """Every one of the 2**18 angles at the defaults: CORDIC within 2 steps, the table within 1."""
    assert _sincos_err(m.SinCosConfig(impl=impl)) <= bound


@pytest.mark.parametrize("n_iter", [8, 10, 12, 14, 16, 18])
def test_cordic_error_halves_with_each_iteration(n_iter):
    """The residual angle after n iterations is below atan(2**(1-n)) ~ 2**(1-n) rad: the error
    bound is that, in output steps, plus the roundings (1.5 steps)."""
    assert _sincos_err(m.SinCosConfig(n_iter=n_iter)) <= 2.0 ** (16 - n_iter) + 1.5


@pytest.mark.parametrize("impl", ["cordic", "lut"])
def test_quadrant_edges(impl):
    """0, 1/4, 1/2, 3/4 turn and an eighth: within one step of the true values (+1 saturates)."""
    cfg = m.SinCosConfig(impl=impl)
    q = 1 << (cfg.wa - 2)
    a = np.array([0, q, 2 * q, 3 * q, q // 2, q - 1, q + 1], dtype=np.uint64)
    c, s = m.sincos(a, cfg)
    th = 2 * np.pi * a.astype(float) / 2 ** cfg.wa
    top = 1 - LSB
    assert np.all(np.abs(fp.to_float(c, cfg.out_fmt) - np.minimum(np.cos(th), top)) <= LSB)
    assert np.all(np.abs(fp.to_float(s, cfg.out_fmt) - np.minimum(np.sin(th), top)) <= LSB)


@pytest.mark.parametrize("impl,wa,lut_addr", [("cordic", 12, 8), ("cordic", 14, 9), ("cordic", 18, 10),
                                              ("lut", 12, 8), ("lut", 14, 9), ("lut", 18, 10)])
def test_tone_sfdr_follows_the_angle_bits(impl, wa, lut_addr):
    """Truncating the phase to wa bits puts the worst spur near -6.02 wa dBc; allow 3 dB."""
    cfg = m.NcoConfig(sincos=m.SinCosConfig(impl=impl, wa=wa, lut_addr=lut_addr))
    for dp in (int(1234.37 * 2 ** 16), 0x12345679):
        assert _sfdr(cfg, dp) >= 6.02 * wa - 3


def test_tone_lands_on_its_bin():
    cfg = m.NcoConfig()
    n = 1 << 12
    t, nxt = m.tone(0, 37 << (32 - 12), n, cfg)
    assert int(np.argmax(np.abs(np.fft.fft(_cplx(t, cfg.sincos.out_fmt))))) == 37
    assert nxt == 0                                 # whole turns


def test_cordic_gain_constant():
    assert m.cordic_gain(16) == pytest.approx(1.6467602581, abs=1e-9)


# --------------------------------------------------------------------------- rotation (mixer)
def _data(n, fmt, peak=0.5, seed=0):
    rng = np.random.default_rng(seed)
    lim = int(peak * 2 ** fmt.frac_bits)
    return cx.make_complex(rng.integers(-lim, lim, n), rng.integers(-lim, lim, n), fmt)


@pytest.mark.parametrize("datapath", ["cordic", "multiply"])
def test_rotate_matches_float(datapath):
    cfg = m.NcoConfig(datapath=datapath)
    d = _data(4096, cfg.data_fmt)
    out, _ = m.rotate(d, 5, 123456789, cfg)
    ph, _ = m.phase_acc(5, 123456789, 4096, cfg.wp)
    ref = _cplx(d, cfg.data_fmt) * np.exp(2j * np.pi * ph.astype(float) / 2 ** cfg.wp)
    e = _cplx(out, cfg.out_fmt) - ref
    assert max(np.abs(e.real).max(), np.abs(e.imag).max()) <= 2 * LSB


def test_rotate_to_dc():
    """A tone mixed by its own negative frequency is a constant."""
    cfg = m.NcoConfig()
    dp = 0x0BADF00D
    t, _ = m.tone(0, dp, 512, cfg)
    t = cx.make_complex(*(fp.quantize(v, cfg.sincos.out_fmt, Format(16, 1)) for v in (cx.re_of(t), cx.im_of(t))),
                        Format(16, 1))
    out, _ = m.rotate(t, 0, (1 << 32) - dp, cfg)
    z = _cplx(out, cfg.out_fmt)
    assert np.all(np.abs(z - 1.0) <= 4 * LSB)


def test_without_gain_comp_the_gain_is_k():
    on, off = m.NcoConfig(), m.NcoConfig(gain_comp=False, shift=-1)
    d = _data(1024, on.data_fmt, peak=0.4)
    a, _ = m.rotate(d, 0, 987654321, on)
    b, _ = m.rotate(d, 0, 987654321, off)
    ratio = np.abs(_cplx(b, off.out_fmt)) / np.maximum(np.abs(_cplx(a, on.out_fmt)), 1e-9)
    k = m.cordic_gain(16) / 2
    assert np.median(ratio) == pytest.approx(k, rel=1e-3)


def test_shift_scales_and_saturates():
    base = m.NcoConfig()
    d = _data(1024, base.data_fmt, peak=0.6)         # |z| < 0.85: no output saturates at shift 0
    a, _ = m.rotate(d, 0, 1234567, base)
    half, _ = m.rotate(d, 0, 1234567, m.NcoConfig(shift=-1))
    assert np.max(np.abs(_cplx(half, base.out_fmt) - _cplx(a, base.out_fmt) / 2)) <= 2 * LSB
    big, _ = m.rotate(_data(1024, base.data_fmt, peak=0.9), 0, 1234567, m.NcoConfig(shift=3))
    top = (1 << 15) - 1
    assert cx.re_of(big).max() == top and cx.re_of(big).min() == -top - 1   # held, not wrapped


def test_multiply_datapath_is_sincos_then_cmult():
    cfg = m.NcoConfig(datapath="multiply", shift=0)
    d = _data(256, cfg.data_fmt)
    out, _ = m.rotate(d, 99, 31415926, cfg)
    ph, _ = m.phase_acc(99, 31415926, 256, cfg.wp)
    c, s = m.sincos(m.phase_to_angle(ph, cfg.wp, cfg.sincos.wa), cfg.sincos)
    v, f = cx.cmult(d, cfg.data_fmt, cx.make_complex(c, s, cfg.sincos.out_fmt), cfg.sincos.out_fmt)
    assert np.array_equal(cx.re_of(out), fp.quantize(cx.re_of(v), f, cfg.out_fmt))
    assert np.array_equal(cx.im_of(out), fp.quantize(cx.im_of(v), f, cfg.out_fmt))


# --------------------------------------------------------------------------- refusals
@pytest.mark.parametrize("kw", [{"impl": "poly"}, {"wa": 3}, {"n_iter": 0},
                                {"out_fmt": Format(16, 0)}, {"impl": "lut", "wa": 12, "lut_addr": 10}])
def test_sincos_config_refusals(kw):
    with pytest.raises(ValueError):
        m.SinCosConfig(**kw)


def test_nco_config_refusals():
    with pytest.raises(ValueError):
        m.NcoConfig(datapath="mult")
    with pytest.raises(ValueError):
        m.NcoConfig(wp=16)                          # narrower than wa = 18


def test_sincos_refuses_a_wide_angle():
    with pytest.raises(ValueError):
        m.sincos(np.array([1 << 18], dtype=np.uint64), m.SinCosConfig())
