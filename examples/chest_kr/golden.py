"""golden.py -- the channel estimator's golden (step C3, brief.md): what the hardware must compute.

Three layers, each checked against the one before it:

* **The host's weights** (:func:`kr_weights`): Gaussian kernel (Nadaraya-Watson) regression from the
  pilots to every subcarrier, normalized, truncated to the pilots within ``ceil(3 sigma)`` subcarriers, for each ``sigma`` of a small menu (:data:`SIGMAS`).  Computed
  once per configuration, in floating point, by the host; the exponential and the division never
  reach the hardware.  Away from the allocation's edges a row depends only on ``k - p``, so the
  interpolator is a 2-phase polyphase FIR (:func:`polyphase_rows`).
* **The float reference** (:func:`estimate_float`): least squares on the pilots, then the weights.
  With the baselines it is compared against -- linear interpolation (:func:`estimate_linear`) and the
  genie LMMSE that knows each slot's true power-delay profile (:func:`estimate_lmmse`) -- it gives the
  curves the algorithm is chosen on (``curves.py``).  The measure is operational: the **SNDR loss**
  (:func:`sndr_loss_db`), how much effective SNR an MMSE equalizer loses by trusting the estimate
  instead of the true channel; channel NMSE (:func:`nmse_db`) is kept beside it.
* **The fixed-point golden** (:func:`estimate_fixed`): the same in the hardware's arithmetic, bit for
  bit, on stored integers through ``waveflow.utils.fixputils`` / ``complexutils``.

The formats (decided before the code; checked by ``tests/examples/test_chest_kr_golden.py``):

==========================  =========================  =================================================
value                       format                     why
==========================  =========================  =================================================
``Y`` on a pilot            complex ``<16, 3>``        the FFT's output: a unit-power RE uses a quarter of
                                                       ``[-4, 4)``, the rest is headroom for fading peaks
``Xq`` the pilot's sign     complex ``<2, 2>``          ``+-1 +-j``: the QPSK pilot times sqrt(2); its
                                                       ``1/sqrt(2)`` is folded into the weights, so the LS
                                                       product is adds and subtracts in hardware
``Hp = Y conj(Xq)``         complex ``<19, 6>``         the complex product, at full precision
``w`` a weight              real ``<18, 1>``            ``w / sqrt(2)`` in ``[0, 0.71)``; step ``2^-17``
``w Hp`` a tap              complex ``<37, 7>``         real times complex: two real products
``sum over T taps``         complex ``<37+c, 7+c>``     ``c = ceil(log2 T)``, T <= 19: full precision
``H_hat``                   complex ``<16, 3>``         ONE quantization: round half up, saturate
==========================  =========================  =================================================
"""

from __future__ import annotations

import numpy as np

from examples.chest_kr import workload as wl
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp
from waveflow.utils.fixputils import Format, OMode, QMode

# -- the formats (the module doc's table) -------------------------------------------------------------

Y_FMT = Format(16, 3, q_mode=QMode.AP_RND, o_mode=OMode.AP_SAT)        #: the FFT's output
XQ_FMT = Format(2, 2)                                                   #: +-1 per component
W_FMT = Format(18, 1, q_mode=QMode.AP_RND, o_mode=OMode.AP_SAT)        #: a host-loaded weight
H_FMT = Format(16, 3, q_mode=QMode.AP_RND, o_mode=OMode.AP_SAT)        #: the estimate out

#: The menu of kernel widths, in subcarriers (chosen from the curves, ``curves.py``): the host picks one a
#: slot for each user -- wide for a short delay spread or a low SNR, narrow for a long spread at a high SNR.
SIGMAS = (1.0, 3.0, 6.0)
SIGMA = 3.0   #: the default


def win_for(sigma: float) -> int:
    """The window that goes with *sigma*: pilots within ``ceil(3 sigma)`` subcarriers (the kernel is
    under 1.2 % of its peak beyond it)."""
    return int(np.ceil(3 * sigma))


def n_taps(sigma: float, step: int = wl.PILOT_STEP) -> int:
    """The FIR's length for *sigma*: the pilots a window can hold."""
    return 2 * win_for(sigma) // step + 1


# -- the host's weights -------------------------------------------------------------------------------

def kr_weights(sigma: float = SIGMA, pilots: np.ndarray = wl.PILOTS, n_sc: int = wl.N_SC) -> np.ndarray:
    """The normalized weights ``w[k, p]`` (``[n_sc, n_pilots]``, dense, float): what the host computes."""
    win = win_for(sigma)
    d = np.arange(n_sc)[:, None] - pilots[None, :]
    k = np.where(np.abs(d) <= win, np.exp(-d.astype(float) ** 2 / (2 * sigma**2)), 0.0)
    return k / k.sum(axis=1, keepdims=True)


def taps(sigma: float = SIGMA, step: int = wl.PILOT_STEP) -> tuple[np.ndarray, np.ndarray]:
    """The weights as a FIR: for each subcarrier the indices of its ``T`` window pilots and their
    weights, ``([n_sc, T] int, [n_sc, T] float)``, zero-weight padded at the edges (where the window is
    cut).  ``T = n_taps(sigma)``."""
    w, win = kr_weights(sigma), win_for(sigma)
    n_sc, n_p = w.shape
    t = n_taps(sigma, step)
    first = np.clip((np.arange(n_sc) - win + step - 1) // step, 0, None)       # first pilot in the window
    idx = first[:, None] + np.arange(t)[None, :]
    ok = idx < n_p
    idx = np.where(ok, idx, n_p - 1)
    tw = np.where(ok, np.take_along_axis(w, idx, axis=1), 0.0)
    tw = np.where(np.abs(np.arange(n_sc)[:, None] - wl.PILOTS[idx]) <= win, tw, 0.0)
    return idx, tw


def polyphase_rows(sigma: float = SIGMA, step: int = wl.PILOT_STEP) -> dict:
    """What the host loads: the distinct rows of the FIR.  Away from the edges there is one row per
    phase (``k mod step``); each edge adds the rows where the window is cut.  Returns
    ``{"phases": [step, T], "edge_rows": n}`` -- the table the hardware holds."""
    _, tw = taps(sigma, step)
    rows = {tuple(np.round(r, 12)) for r in tw}
    mid = tw.shape[0] // 2
    phases = np.stack([tw[mid - (mid % step) + ph] for ph in range(step)])
    return {"phases": phases, "edge_rows": len(rows) - step}


# -- the float reference and the baselines ------------------------------------------------------------

def ls(y_p: np.ndarray, x_p: np.ndarray) -> np.ndarray:
    """Least squares on the pilots: ``Y_p conj(X_p)`` (``|X_p| = 1``)."""
    return y_p * np.conj(x_p)


def estimate_float(s: wl.Scenario, sigma: float = SIGMA) -> np.ndarray:
    """``H_hat[slot, rx, k]``: LS on the pilots, then kernel regression, in floating point."""
    return np.einsum("kp,srp->srk", kr_weights(sigma), ls(s.pilots_rx(), s.pilots_tx()[:, None, :]))


def estimate_linear(s: wl.Scenario) -> np.ndarray:
    """The baseline: LS, then linear interpolation between pilots (held flat past the last)."""
    hp = ls(s.pilots_rx(), s.pilots_tx()[:, None, :])
    k = np.arange(wl.N_SC)
    re = np.apply_along_axis(lambda v: np.interp(k, wl.PILOTS, v), -1, hp.real)
    im = np.apply_along_axis(lambda v: np.interp(k, wl.PILOTS, v), -1, hp.imag)
    return re + 1j * im


def estimate_lmmse(s: wl.Scenario) -> np.ndarray:
    """The genie bound: LMMSE with each slot's true frequency correlation, ``r(dk) = sum_l p_l
    exp(-j 2 pi dk df tau_l)`` from its power-delay profile -- which no receiver knows."""
    hp = ls(s.pilots_rx(), s.pilots_tx()[:, None, :])
    k = np.arange(wl.N_SC)
    out = np.empty(s.h.shape, complex)
    for i in range(s.n_slots):
        p, tau = s.pdp(i)
        lags = np.arange(-wl.N_SC + 1, wl.N_SC)                       # r on every lag once, then indexed
        r = np.exp(-2j * np.pi * lags[:, None] * wl.SCS_HZ * tau[None, :]) @ p
        rkp = r[k[:, None] - wl.PILOTS[None, :] + wl.N_SC - 1]
        rpp = r[wl.PILOTS[:, None] - wl.PILOTS[None, :] + wl.N_SC - 1]
        a = rpp + s.noise_var * np.eye(wl.PILOTS.size)
        g = np.linalg.solve(a.T, rkp.T).T                              # R_kp A^-1, [k, p]
        out[i] = hp[i] @ g.T
    return out


def nmse_db(h_hat: np.ndarray, h: np.ndarray) -> float:
    """``10 log10 (E|H_hat - H|^2 / E|H|^2)``."""
    return float(10 * np.log10(np.mean(np.abs(h_hat - h) ** 2) / np.mean(np.abs(h) ** 2)))


def equalize(s: wl.Scenario, h_hat: np.ndarray) -> np.ndarray:
    """The MMSE equalizer that trusts *h_hat*, the antennas combined:
    ``x_hat = sum_r conj(h_r) y_r / (noise_var + sum_r |h_r|^2)``, ``[slot, symbol, k]``."""
    num = np.sum(np.conj(h_hat)[:, :, None, :] * s.y, axis=1)
    return num / (s.noise_var + np.sum(np.abs(h_hat) ** 2, axis=1))[:, None, :]


def sndr_db(s: wl.Scenario, h_hat: np.ndarray) -> float:
    """The effective SNR after equalizing with *h_hat*: the signal to noise and distortion ratio,
    ``rho^2 / (1 - rho^2)`` with ``rho^2 = |E[conj(x_hat) x]|^2 / (E|x|^2 E|x_hat|^2)`` over the data
    resource elements (the DMRS symbol excluded).  The distortion is what the channel error adds."""
    data = np.arange(wl.N_SYM) != wl.DMRS_SYM
    x_hat = equalize(s, h_hat)[:, data].ravel()
    x = s.x[:, data].ravel()
    rho2 = np.abs(np.vdot(x_hat, x)) ** 2 / (np.vdot(x, x).real * np.vdot(x_hat, x_hat).real)
    return float(10 * np.log10(rho2 / (1 - rho2)))


def sndr_loss_db(s: wl.Scenario, h_hat: np.ndarray) -> float:
    """What the estimate costs: the SNDR with the true channel minus the SNDR with *h_hat* (commercial
    estimators keep it under 0.25 dB)."""
    return sndr_db(s, s.h) - sndr_db(s, h_hat)


# -- the fixed-point golden ---------------------------------------------------------------------------

def quantize_y(y: np.ndarray) -> np.ndarray:
    """The FFT's output on the pilots, as stored integers of complex :data:`Y_FMT`."""
    return cx.make_complex(fp.quantize_real(y.real, Y_FMT), fp.quantize_real(y.imag, Y_FMT), Y_FMT)


def pilot_signs(x_p: np.ndarray) -> np.ndarray:
    """``Xq = sqrt(2) X_p``: the pilot's signs, ``+-1 +-j``, as complex :data:`XQ_FMT`."""
    return cx.make_complex(np.sign(x_p.real).astype(np.int64), np.sign(x_p.imag).astype(np.int64), XQ_FMT)


def quantize_weights(sigma: float = SIGMA) -> tuple[np.ndarray, np.ndarray]:
    """What the host loads: the FIR's indices and its weights divided by sqrt(2), stored in :data:`W_FMT`."""
    idx, tw = taps(sigma)
    return idx, fp.quantize_real(tw / np.sqrt(2), W_FMT)


def estimate_fixed(yq_p: np.ndarray, xq_p: np.ndarray, idx: np.ndarray, wq: np.ndarray) -> tuple[np.ndarray, Format]:
    """``H_hat`` as stored integers of complex :data:`H_FMT`, bit for bit what the hardware computes.

    *yq_p* ``[..., n_pilots]`` (complex :data:`Y_FMT`), *xq_p* broadcastable to it (complex
    :data:`XQ_FMT`), *idx* / *wq* ``[n_sc, T]`` from :func:`quantize_weights`."""
    hp, hp_fmt = cx.cmult(yq_p, Y_FMT, cx.conj(xq_p, XQ_FMT)[0], cx.conj_format(XQ_FMT))   # <19, 6>
    g = hp[..., idx]                                                       # [..., n_sc, T]
    re, f = fp.mult(cx.re_of(g), hp_fmt, wq, W_FMT)                        # <37, 7>
    im, _ = fp.mult(cx.im_of(g), hp_fmt, wq, W_FMT)
    re, acc = fp.fixed_sum(re, f, axis=-1)                                 # <37 + c, 7 + c>
    im, _ = fp.fixed_sum(im, f, axis=-1)
    out = cx.make_complex(fp.quantize(re, acc, H_FMT), fp.quantize(im, acc, H_FMT), H_FMT)
    return out, H_FMT


def to_complex(v: np.ndarray, f: Format) -> np.ndarray:
    """Stored complex integers as complex floats (for the checks and the curves)."""
    return fp.to_float(cx.re_of(v), f) + 1j * fp.to_float(cx.im_of(v), f)


def estimate_fixed_scenario(s: wl.Scenario, sigma: float = SIGMA) -> np.ndarray:
    """:func:`estimate_fixed` on a scenario, returned as complex floats ``[slot, rx, k]``."""
    idx, wq = quantize_weights(sigma)
    yq = quantize_y(s.pilots_rx())
    xq = pilot_signs(s.pilots_tx())[:, None, :]
    v, f = estimate_fixed(yq, xq, idx, wq)
    return to_complex(v, f)
