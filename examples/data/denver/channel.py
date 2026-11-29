"""channel.py -- channel values from a traced Denver drop.

A drop (:func:`examples.data.denver.scenario.load_drop`) stores each path traced with one element per
sector.  :func:`channel` applies any ``n x n`` sector array and takes the frequency response on a
band's grid; :func:`power_control` sets each UE's serving sector and transmit scale from it.

* **Array.** Each path's coefficient times ``exp(j 2 pi / lambda * r_ant . k_rx)``, exactly
  Sionna's synthetic array (``sionna/rt/path_solvers/paths.py``, ``_apply_synthetic_array``), with
  the element positions from Sionna's own ``PlanarArray.rotate`` so the order and geometry are
  Sionna's (needs ``.[sionna]``).
* **Bands.** ``"1.44MHz"``: 69 points over one resource block's 12 x 120 kHz; ``"100MHz"``: 66
  samples spanning 792 subcarriers at 120 kHz.  Any other grid: pass ``freqs`` [Hz] directly.
* **Power control.** Each UE is served by its strongest sector; a UE whose SNR at full power is
  below the target range is in outage; the rest are scaled so the SNR summed over the array lands
  at ``min(SNR at full power, upper target)``, with the noise normalised to unit variance.

**Provenance.** The general part of ``examples/ltbf_cg_mem_dse/ltbf_link.py`` (the LTBF CG DSE
study), which follows the SALSA LTBF paper's ``ray_tracing.py`` (``control_ue_power``,
``compute_mimo_matrix``).  The study's SRS draw and long-term statistics stay there.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import numpy as np

from examples.data.denver import scenario as sc

#: Link constants (the paper's ``ray_tracing.py`` defaults and ``salsa_main.py``).
SCS = 120e3
N_SC_RB = 12
N_RB = 69
#: ``used_bw``: the bandwidth the noise floor is computed over (``ray_tracing.py:245-251``).
USED_BW = 64 * 3 * SCS
NOISE_FIGURE_DB = 2.0
PTX_MAX_DBM = 26.0
NOISE_FLOOR_DBM = -174.0 + 10.0 * np.log10(USED_BW) + NOISE_FIGURE_DB
#: Array sizes (rows = columns).
ARRAYS = {"8x8": 8, "16x16": 16, "32x32": 32}
#: SINR target ranges, dB.
TARGETS = {"-6_3": (-6.0, 3.0), "-6_14": (-6.0, 14.0)}


def band_frequencies(band: str) -> np.ndarray:
    """Baseband frequency samples [Hz] of a named band."""
    if band == "1.44MHz":
        return np.linspace(-0.5, 0.5, N_RB) * (SCS * N_SC_RB)
    if band == "100MHz":
        return np.linspace(-0.5, 0.5, 66) * (792 * SCS)
    raise ValueError(f"unknown band {band!r}")


@cache
def element_positions(n: int, yaw: float) -> np.ndarray:
    """(3, n*n) element positions [m] of an n x n tr38901 array rotated by ``yaw``: Sionna's own
    ``AntennaArray.rotate``, so the element order and geometry are Sionna's."""
    rt, mi = sc.import_sionna()
    arr = rt.PlanarArray(
        num_rows=n,
        num_cols=n,
        vertical_spacing=0.5,
        horizontal_spacing=0.5,
        pattern="tr38901",
        polarization="V",
    )
    p = arr.rotate(sc.WAVELENGTH, mi.Point3f(float(yaw), 0.0, 0.0))
    return np.array([np.array(p.x), np.array(p.y), np.array(p.z)], dtype=np.float64)


def channel(
    drop: dict,
    snapshot: int,
    n: int,
    band: str = "100MHz",
    freqs: np.ndarray | None = None,
) -> np.ndarray:
    """``H[s, ant, u, f]``: sector ``s``'s ``n x n`` array, UE ``u``, frequency sample ``f``.

    Each path's coefficient times ``exp(j 2 pi / lambda * r_ant . k_rx)`` (the synthetic array),
    summed with ``exp(-j 2 pi f tau)``.  ``freqs`` [Hz, baseband] overrides ``band``.  Absolute
    delays: a per-link delay offset multiplies a UE's whole response by one phase per frequency.
    """
    a = drop[f"a{snapshot}"] * drop[f"valid{snapshot}"]
    tau = np.where(drop[f"valid{snapshot}"], drop[f"tau{snapshot}"], 0.0)
    k = drop[f"k_rx{snapshot}"]
    f = band_frequencies(band) if freqs is None else np.asarray(freqs, dtype=np.float64)
    n_sect, n_ue, _ = a.shape
    out = np.empty((n_sect, n * n, n_ue, f.size), dtype=np.complex128)
    for s in range(n_sect):
        r = element_positions(n, float(drop["yaws"][s]))  # (3, N)
        phase = np.einsum("dn,upd->nup", r, k[s]) * (2.0 * np.pi / sc.WAVELENGTH)
        ant = a[s][None] * np.exp(1j * phase)  # (N, U, P)
        rot = np.exp(-2j * np.pi * tau[s][:, :, None] * f[None, None, :])  # (U, P, F)
        out[s] = np.einsum("nup,upf->nuf", ant, rot)
    return out


@dataclass(frozen=True)
class PowerControl:
    """``control_ue_power`` of the paper: serving sector, connected UEs, channel scale."""

    gnb_idx: np.ndarray  # (U,), -1 in outage
    iconn: np.ndarray  # connected UEs
    scale: np.ndarray  # (U,), 0 in outage


def power_control(h: np.ndarray, target: tuple[float, float]) -> PowerControl:
    """Per-UE serving sector, outage and scale, from the unscaled channel ``h[s, ant, u, f]``."""
    gain = (np.abs(h) ** 2).mean(axis=3).sum(axis=1)  # (S, U)
    gmax = np.maximum(gain.max(axis=0), 1e-30)
    gnb = gain.argmax(axis=0)
    snr_max = PTX_MAX_DBM + 10.0 * np.log10(gmax) - NOISE_FLOOR_DBM
    conn = np.where(snr_max >= target[0])[0]
    gnb = np.where(snr_max >= target[0], gnb, -1)
    htgt = 10.0 ** (0.1 * np.minimum(snr_max, target[1]))
    scale = np.zeros(h.shape[2])
    scale[conn] = np.sqrt(htgt[conn] / gmax[conn])
    return PowerControl(gnb, conn, scale)


def scaled(h: np.ndarray, pc: PowerControl) -> np.ndarray:
    """The power-controlled channel, data noise normalised to unit variance."""
    return h * pc.scale[None, None, :, None]
