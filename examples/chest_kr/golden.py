"""golden.py -- the channel estimator's golden (step C3, brief.md): what the hardware must compute.

The hardware is one FIR: for each subcarrier ``k``, ``H_hat[k] = sum_t w[k, t] Hp[idx[k, t]]`` over the
``T`` pilots nearest ``k``, where ``Hp`` is least squares on the pilots and the complex weights ``w`` are a
table the host loads.  The algorithm lives in the host's table.  Three layers, each checked against the
one before it:

* **The host's table.**  The estimator carried forward is the **profile-aware Wiener** filter
  (:func:`host_taps`): the host estimates each user's power-delay profile from that user's earlier DMRS
  (:func:`estimate_pdp`: the pilots' inverse FFT, the noise floor removed), then solves the windowed
  LMMSE filter over the ``T`` nearest pilots (:func:`wiener_taps`).  The frequency correlation is
  stationary, so away from the allocation's edges a row depends only on ``k mod 2``: the table is two
  phase rows plus the rows the edges cut, a hundred or so rows, not 3,276.  The first answer's Gaussian
  kernel regression (:func:`kr_weights`, a menu of widths :data:`SIGMAS`) is kept as a baseline: the
  same hardware runs its table too, with zero imaginary parts.
* **The float reference** (:func:`estimate_wiener`, :func:`estimate_float`): least squares on the pilots,
  then the table.  With the baselines -- linear interpolation (:func:`estimate_linear`) and the genie
  LMMSE that knows each slot's true power-delay profile over all 1,638 pilots (:func:`estimate_lmmse`)
  -- it gives the curves (``curves.py``).  The measure is operational: the **SNDR loss**
  (:func:`sndr_loss_db`), how much effective SNR an MMSE equalizer loses by trusting the estimate
  instead of the true channel.  Commercial estimators keep it under 0.25 dB.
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
``Hp = Y conj(Xq)``         complex ``<18, 5>``         a product by a sign (``cx.cmult_sign``): each part
                                                       ``+-yr +- yi``, exact; two bits, not one, since
                                                       ``-(-4) - (-4) = 8``
``w`` a weight              complex ``<18, 1>``         ``w / sqrt(2)``: every component under 0.75 / sqrt(2)
                                                       on the traced channels; step ``2^-17``
``w Hp`` a tap              complex ``<37, 7>``         the complex product, at full precision
                                                       (``cx.cmult3``: three multiplies, ``cmult``'s bits)
``sum over T taps``         complex ``<37+c, 7+c>``     ``c = ceil(log2 T)``, 7 for T = 65: ``<44, 14>``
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
HP_FMT = cx.cmult_sign_format(Y_FMT)                                    #: LS on a pilot, <18, 5>

#: The menu of kernel widths, in subcarriers (chosen from the curves, ``curves.py``): the host picks one a
#: slot for each user -- wide for a short delay spread or a low SNR, narrow for a long spread at a high SNR.
SIGMAS = (1.0, 3.0, 6.0)
SIGMA = 3.0   #: the default


#: The Wiener filter's length: the pilots nearest each subcarrier (``curves.py``: 17 and 33 miss the
#: 0.25 dB target in Munich, whose echoes reach 2.5 us; 65 meets it in the street canyon and comes close
#: in Munich).
T_WIENER = 65
#: The seed of the history the host estimates each user's delay profile from: earlier DMRS of the same
#: users (the traced channels are static), with noise independent of the slot being estimated.
HISTORY_SEED = 1000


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


# -- the profile-aware Wiener filter: the host's table -------------------------------------------------

N_P = wl.PILOTS.size                          #: pilots on the DMRS symbol
DF_P = wl.PILOT_STEP * wl.SCS_HZ              #: their spacing in Hz: delay bins of 1 / (N_P DF_P), 10.2 ns


def history(env: str, snr_db: float, n_slots: int) -> wl.Scenario:
    """The DMRS the host has already received: the same users (slot ``i`` is user ``i mod 8``, as in
    :func:`workload.make_scenario`), at the same SNR, with independent noise."""
    return wl.make_scenario(seed=HISTORY_SEED, env=env, snr_db=snr_db, n_slots=n_slots)


def estimate_pdp(hp: np.ndarray, noise_var: float, k_floor: float = 4.0) -> tuple[np.ndarray, np.ndarray]:
    """The host's power-delay profile from LS pilots ``hp[..., N_P]`` of one user (any number of slots
    and antennas, averaged): the pilots' inverse FFT, each bin's power less the noise floor
    ``noise_var / N_P``, bins under ``k_floor`` floors dropped.  Returns ``(powers summing to 1,
    delays in s)``; the delays wrap at half the span, so a path a little before the timing reference
    lands at a small negative delay."""
    gd = np.fft.ifft(hp, axis=-1)
    p = np.mean(np.abs(gd.reshape(-1, N_P)) ** 2, axis=0)
    floor = noise_var / N_P
    p = np.where(p > k_floor * floor, p - floor, 0.0)
    n = np.arange(N_P)
    n = np.where(n > N_P // 2, n - N_P, n)
    return p / p.sum(), n / (N_P * DF_P)


def window(t: int = T_WIENER) -> np.ndarray:
    """``idx[k, t]``: the ``t`` pilots nearest each subcarrier, the window held inside the allocation at
    its edges."""
    first = np.clip(np.arange(wl.N_SC) // wl.PILOT_STEP - t // 2, 0, N_P - t)
    return first[:, None] + np.arange(t)[None, :]


def wiener_taps(p: np.ndarray, tau: np.ndarray, noise_var: float, t: int = T_WIENER) -> tuple[np.ndarray, np.ndarray]:
    """The windowed LMMSE filter for the profile ``(p, tau)``: ``w[k] = r_kP (R_PP + noise_var I)^-1``
    over the window ``P`` of :func:`window`.  Returns ``(idx, w)``, ``[n_sc, t]`` int and complex.

    A row depends only on where ``k`` sits relative to its window, so only the distinct positions are
    solved -- the two phases of the interior and the rows the edges cut -- what the host computes."""
    keep = p > 0
    lags = np.arange(-wl.N_SC + 1, wl.N_SC)
    r = np.exp(-2j * np.pi * lags[:, None] * wl.SCS_HZ * tau[None, keep]) @ p[keep]
    idx = window(t)
    rel = np.arange(wl.N_SC) - wl.PILOTS[idx[:, 0]]                   # k's offset from its first pilot
    rows, inverse = np.unique(rel, return_inverse=True)
    pw = wl.PILOT_STEP * np.arange(t)                                   # the window's pilots, from its first
    a = r[pw[:, None] - pw[None, :] + wl.N_SC - 1] + noise_var * np.eye(t)
    b = r[rows[:, None] - pw[None, :] + wl.N_SC - 1]                     # [rows, t]
    w = np.linalg.solve(a.T, b.T).T                                      # b A^-1
    return idx, w[inverse.ravel()]


def row_of(t: int = T_WIENER) -> tuple[np.ndarray, np.ndarray]:
    """``(rows, inverse)``: the distinct positions of a subcarrier relative to its window (the table's
    rows, in order) and, for each subcarrier, its row -- how the hardware finds a subcarrier's row."""
    rel = np.arange(wl.N_SC) - wl.PILOTS[window(t)[:, 0]]
    rows, inverse = np.unique(rel, return_inverse=True)
    return rows, inverse.ravel()


def compress(w: np.ndarray, t: int = T_WIENER) -> np.ndarray:
    """A filter ``w[n_sc, t]`` as the table the host loads: its distinct rows ``[n_rows, t]``."""
    rows, inverse = row_of(t)
    first = np.array([np.flatnonzero(inverse == r)[0] for r in range(rows.size)])
    out = w[first]
    assert np.allclose(out[inverse], w), "the filter is not one row per position"
    return out


def expand(table: np.ndarray, t: int = T_WIENER) -> np.ndarray:
    """The table back to one row per subcarrier: what ``fir`` reads for each ``k``."""
    return table[row_of(t)[1]]


def table_rows(t: int = T_WIENER) -> int:
    """How many distinct rows the hardware's table holds: two phases plus the edges' rows."""
    idx = window(t)
    return np.unique(np.arange(wl.N_SC) - wl.PILOTS[idx[:, 0]]).size


def host_taps(s: wl.Scenario, hist: wl.Scenario, t: int = T_WIENER) -> list[tuple[np.ndarray, np.ndarray]]:
    """The table for each slot of *s*: its user's profile from the same slot of *hist*, then the filter."""
    hh = ls(hist.pilots_rx(), hist.pilots_tx()[:, None, :])
    return [wiener_taps(*estimate_pdp(hh[i], s.noise_var), s.noise_var, t) for i in range(s.n_slots)]


def apply_taps(hp: np.ndarray, idx: np.ndarray, w: np.ndarray) -> np.ndarray:
    """The FIR in floating point: ``H_hat[..., k] = sum_t w[k, t] hp[..., idx[k, t]]``."""
    return np.einsum("kt,...kt->...k", w, hp[..., idx])


# -- the float reference and the baselines ------------------------------------------------------------

def ls(y_p: np.ndarray, x_p: np.ndarray) -> np.ndarray:
    """Least squares on the pilots: ``Y_p conj(X_p)`` (``|X_p| = 1``)."""
    return y_p * np.conj(x_p)


def estimate_float(s: wl.Scenario, sigma: float = SIGMA) -> np.ndarray:
    """``H_hat[slot, rx, k]``: LS on the pilots, then kernel regression, in floating point."""
    return np.einsum("kp,srp->srk", kr_weights(sigma), ls(s.pilots_rx(), s.pilots_tx()[:, None, :]))


def estimate_wiener(s: wl.Scenario, hist: wl.Scenario, t: int = T_WIENER) -> np.ndarray:
    """``H_hat[slot, rx, k]``: LS on the pilots, then the profile-aware Wiener filter, in floating point."""
    hp = ls(s.pilots_rx(), s.pilots_tx()[:, None, :])
    return np.stack([apply_taps(hp[i], *tw) for i, tw in enumerate(host_taps(s, hist, t))])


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


def quantize_taps(w: np.ndarray) -> np.ndarray:
    """A table as the host loads it: complex weights divided by sqrt(2) (the pilots' scale, see
    :func:`pilot_signs`), stored in complex :data:`W_FMT`."""
    w = np.asarray(w, complex) / np.sqrt(2)
    return cx.make_complex(fp.quantize_real(w.real, W_FMT), fp.quantize_real(w.imag, W_FMT), W_FMT)


def quantize_weights(sigma: float = SIGMA) -> tuple[np.ndarray, np.ndarray]:
    """The Gaussian baseline's table: its indices and its real weights as complex :data:`W_FMT` (zero
    imaginary parts: the same hardware runs it)."""
    idx, tw = taps(sigma)
    return idx, quantize_taps(tw)


def ls_fixed(yq_p: np.ndarray, xq_p: np.ndarray) -> np.ndarray:
    """``rx``'s arithmetic: ``Hp = Y conj(Xq)``, complex :data:`HP_FMT` at full precision.  ``Xq`` is
    ``+-1 +-j``, so the product is a product by a sign (``cx.cmult_sign``): negations and adds, no
    multiplier.  *xq_p* broadcastable to *yq_p*."""
    hp, f = cx.cmult_sign(yq_p, Y_FMT, *cx.conj(xq_p, XQ_FMT))
    assert f == HP_FMT, f
    return hp


def fir_fixed(hp: np.ndarray, idx: np.ndarray, wq: np.ndarray) -> np.ndarray:
    """``fir``'s arithmetic: ``H_hat[..., k] = sum_t wq[k, t] hp[..., idx[k, t]]``, each product at full
    precision (``cx.cmult3``: three multiplies, ``cmult``'s bits; the weight first, as the body has it),
    the sum grown by ``ceil(log2 T)``, then ONE quantization to complex :data:`H_FMT`."""
    prod, f = cx.cmult3(wq, W_FMT, hp[..., idx], HP_FMT)                 # <37, 7>
    re, acc = fp.fixed_sum(cx.re_of(prod), f, axis=-1)                     # <37 + c, 7 + c>
    im, _ = fp.fixed_sum(cx.im_of(prod), f, axis=-1)
    return cx.make_complex(fp.quantize(re, acc, H_FMT), fp.quantize(im, acc, H_FMT), H_FMT)


def estimate_fixed(yq_p: np.ndarray, xq_p: np.ndarray, idx: np.ndarray, wq: np.ndarray) -> tuple[np.ndarray, Format]:
    """``H_hat`` as stored integers of complex :data:`H_FMT`, bit for bit what the hardware computes:
    :func:`ls_fixed` then :func:`fir_fixed`.

    *yq_p* ``[..., n_pilots]`` (complex :data:`Y_FMT`), *xq_p* broadcastable to it (complex
    :data:`XQ_FMT`), *idx* ``[n_sc, T]`` and *wq* ``[n_sc, T]`` (complex :data:`W_FMT`, from
    :func:`quantize_taps`)."""
    return fir_fixed(ls_fixed(yq_p, xq_p), idx, wq), H_FMT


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


def estimate_wiener_fixed(s: wl.Scenario, hist: wl.Scenario, t: int = T_WIENER) -> np.ndarray:
    """:func:`estimate_fixed` with the host's Wiener table for each slot, as complex floats ``[slot, rx, k]``."""
    yq = quantize_y(s.pilots_rx())
    xq = pilot_signs(s.pilots_tx())
    out = []
    for i, (idx, w) in enumerate(host_taps(s, hist, t)):
        v, f = estimate_fixed(yq[i], xq[i][None, :], idx, quantize_taps(w))
        out.append(to_complex(v, f))
    return np.stack(out)
