"""workload.py -- the scenarios the channel estimator is designed and checked on (step C2, brief.md).

One slot of a 5G NR uplink at 100 MHz and 30 kHz: a front-loaded DMRS symbol (type 1, one port: pilots
on every other subcarrier) and 13 data symbols, received on ``n_rx`` antennas through a multipath
channel with noise.  The golden (C3), the timed model (C4) and later the RTL all run on these.

**The channel is a channel file**, a :class:`waveflow.rfenv.PathSet` -- every path's amplitude, delay
and Doppler, per antenna.  Either **ray-traced** with Sionna RT (``env=``: a street canyon and central
Munich, 8 users each, :mod:`examples.chest_kr.rt_channels`, committed under ``data/``) or **synthetic**:
``n_paths`` paths with an exponential power-delay profile of the given RMS delay spread, the first at
delay 0 (the receiver synchronized to it) and the rest over six delay spreads, independent Rayleigh
amplitudes per antenna, unit power per antenna.  No Doppler in either: one DMRS symbol a slot leaves
nothing to interpolate in time.

**Seeded.**  A scenario is a pure function of ``(seed, delay spread, SNR, n_slots, ...)``.  The channel
and the symbols do not depend on the SNR, so a curve against SNR sees the same channels at every point;
only the noise does.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from waveflow.rfenv.paths import (
    ABSOLUTE_DELAYS,
    SCHEMA_VERSION,
    PathSet,
    channel_map,
    spec_hash,
)

# -- the numerology (brief.md, "The parameters") ------------------------------------------------------

SCS_HZ = 30e3           #: subcarrier spacing
N_SC = 3276             #: subcarriers in the allocation (273 PRB)
N_FFT = 4096            #: FFT size
FS_HZ = N_FFT * SCS_HZ  #: sample rate, 122.88 Msps
CP = 288                #: normal cyclic prefix, in samples
CP_LONG = 352           #: the first symbol of each half-subframe
N_SYM = 14              #: symbols a slot
DMRS_SYM = 2            #: the front-loaded DMRS symbol (mapping type A)
PILOT_STEP = 2          #: DMRS type 1, one CDM group: every other subcarrier
PILOTS = np.arange(0, N_SC, PILOT_STEP)  #: the pilot subcarriers, 1,638 of them
ALL_SC = np.arange(N_SC)                 #: every subcarrier
CARRIER_HZ = 3.5e9      #: for the channel file's manifest only (n78)

DELAY_SPREADS_NS = (30, 100, 300)   #: short, nominal, long
SNRS_DB = tuple(range(-5, 31, 5))   #: per resource element


def qam(bits_per_sym: int, idx: np.ndarray) -> np.ndarray:
    """Gray-coded square QAM of unit average power: QPSK (2) or 16-QAM (4)."""
    m = 1 << (bits_per_sym // 2)                        # levels per axis
    levels = 2 * np.arange(m) - (m - 1)
    gray = np.arange(m) ^ (np.arange(m) >> 1)
    axis = np.empty(m)
    axis[gray] = levels
    i, q = idx // m, idx % m
    return (axis[i] + 1j * axis[q]) / np.sqrt(2 * (m * m - 1) / 3)


def synthetic_channel(delay_spread_s: float, *, n_rx: int = 4, n_paths: int = 24,
                      rng: np.random.Generator) -> PathSet:
    """A multipath channel with an exponential power-delay profile of RMS spread *delay_spread_s*."""
    # Delays spread evenly at random over six spreads, powers falling exponentially: the profile, not
    # the delays, sets the RMS spread (exponential delays *and* powers would halve it).
    tau = np.sort(rng.uniform(0, 6 * delay_spread_s, n_paths))
    tau[0] = 0.0
    power = np.exp(-tau / delay_spread_s)
    power /= power.sum()
    a = np.sqrt(power / 2) * (rng.standard_normal((n_rx, n_paths))
                              + 1j * rng.standard_normal((n_rx, n_paths)))
    a /= np.sqrt(np.sum(np.abs(a) ** 2, axis=1, keepdims=True))     # unit power per antenna
    shape = (n_rx, 1, n_paths)
    spec = {"generator": "exponential PDP", "delay_spread_s": delay_spread_s, "n_paths": n_paths,
            "n_rx": n_rx}
    manifest = {"schema_version": SCHEMA_VERSION, "carrier_hz": CARRIER_HZ, "delays": ABSOLUTE_DELAYS,
                "channels": channel_map([("gnb", i) for i in range(n_rx)], [("ue", 0)]),
                "generator": {"name": "examples.chest_kr.workload.synthetic_channel"},
                "spec": spec, "spec_hash": spec_hash(spec), "created": "in memory"}
    return PathSet(a=a.reshape(shape), tau=np.broadcast_to(tau, shape), doppler=np.zeros(shape),
                   valid=np.ones(shape, bool), manifest=manifest)


def freq_response(ps: PathSet, subcarriers: np.ndarray = ALL_SC, *, tx: int = 0,
                  synchronize: bool = False) -> np.ndarray:
    """``H[rx, k]`` of transmit channel *tx* on *subcarriers*, frequencies taken from the carrier's
    centre: ``sum over valid paths of a * exp(-j 2 pi f_k tau)``.  With *synchronize*, delays are taken
    from the first path's (the receiver's timing locked to it) and the response is scaled to unit
    average power (the user's power controlled): what a traced channel needs, its delays being absolute
    and its gains path loss."""
    f = (np.asarray(subcarriers) - N_SC // 2) * SCS_HZ
    v = ps.valid[:, tx, :]
    a = np.where(v, ps.a[:, tx, :], 0)
    tau = np.where(v, ps.tau[:, tx, :], 0.0)
    if synchronize:
        tau = np.where(v, tau - ps.tau[:, tx, :][v].min(), 0.0)
    h = np.einsum("rp,rpk->rk", a, np.exp(-2j * np.pi * tau[:, :, None] * f[None, None, :]))
    if synchronize:
        h = h / np.sqrt(np.mean(np.abs(freq_response(ps, tx=tx)) ** 2))
    return h


def rms_delay_spread(ps: PathSet, tx: int = 0) -> float:
    """The RMS delay spread of transmit channel *tx*, the powers summed over the receive antennas."""
    v = ps.valid[0, tx]
    p = np.sum(np.abs(ps.a[:, tx, v]) ** 2, axis=0)
    p = p / p.sum()
    t = ps.tau[0, tx, v]
    return float(np.sqrt(np.sum(p * t**2) - np.sum(p * t) ** 2))


@dataclass
class Scenario:
    """One run: what was sent, the channel, and what each antenna received, slot by slot."""

    seed: int
    delay_spread_s: float
    snr_db: float
    x: np.ndarray            #: sent, ``[slot, symbol, subcarrier]``; the DMRS symbol holds the pilots
    h: np.ndarray            #: the channel, ``[slot, rx, subcarrier]`` (constant over a slot)
    y: np.ndarray            #: received, ``[slot, rx, symbol, subcarrier]``
    noise_var: float         #: per resource element, the channel having unit average power
    channels: list[PathSet] = field(default_factory=list)   #: the channel file of each slot
    users: list[int] = field(default_factory=list)          #: each slot's column of its channel file

    def pdp(self, slot: int) -> tuple[np.ndarray, np.ndarray]:
        """The slot's power-delay profile ``(powers summing to 1, delays from the first path)``."""
        ps, u = self.channels[slot], self.users[slot]
        v = ps.valid[0, u]
        p = np.sum(np.abs(ps.a[:, u, v]) ** 2, axis=0)
        tau = ps.tau[0, u, v]
        return p / p.sum(), tau - tau.min()

    @property
    def n_slots(self) -> int:
        return self.x.shape[0]

    @property
    def n_rx(self) -> int:
        return self.h.shape[1]

    def pilots_rx(self) -> np.ndarray:
        """The received DMRS pilots, ``[slot, rx, pilot]``."""
        return self.y[:, :, DMRS_SYM, PILOTS]

    def pilots_tx(self) -> np.ndarray:
        """The pilots sent, ``[slot, pilot]``: unit modulus."""
        return self.x[:, DMRS_SYM, PILOTS]


def make_scenario(seed: int = 0, delay_spread_ns: float = 100, snr_db: float = 20, n_slots: int = 4, *,
                  env: str | None = None, n_rx: int = 4, bits_per_sym: int = 2) -> Scenario:
    """The scenario of *seed* at one SNR: *n_slots* slots, a fresh channel each slot.

    The channel is synthetic, at *delay_spread_ns*, unless *env* names a ray-traced environment
    (:data:`examples.chest_kr.rt_channels.ENVIRONMENTS`): then slot ``i`` is user ``i mod 8`` of its
    committed channel file, synchronized and power-controlled, and *delay_spread_ns* is not used."""
    ds = delay_spread_ns * 1e-9
    tag = round(delay_spread_ns * 1000) if env is None else sum(env.encode()) + 10**9
    rng_ch = np.random.default_rng([seed, tag, 1])
    rng_x = np.random.default_rng([seed, 2])
    rng_n = np.random.default_rng([seed, tag, round(snr_db * 100) + 100_000, 3])

    x = qam(bits_per_sym, rng_x.integers(0, 1 << bits_per_sym, (n_slots, N_SYM, N_SC)))
    # DMRS: QPSK of unit modulus on the pilots, nothing on the subcarriers between them (type 1, one port).
    x[:, DMRS_SYM, :] = 0
    x[:, DMRS_SYM, PILOTS] = qam(2, rng_x.integers(0, 4, (n_slots, PILOTS.size)))

    if env is None:
        channels = [synthetic_channel(ds, n_rx=n_rx, rng=rng_ch) for _ in range(n_slots)]
        h = np.stack([freq_response(c) for c in channels])                   # [slot, rx, k]
        users = [0] * n_slots
    else:
        from examples.chest_kr.rt_channels import channel

        ps = channel(env)
        if ps.n_rx_ch != n_rx:
            raise ValueError(f"{env} has {ps.n_rx_ch} receive antennas, not {n_rx}")
        users = [i % ps.n_tx_ch for i in range(n_slots)]
        channels = [ps] * n_slots
        h = np.stack([freq_response(ps, tx=u, synchronize=True) for u in users])
        ds = float(np.mean([rms_delay_spread(ps, u) for u in users]))
    noise_var = 10 ** (-snr_db / 10)
    noise = np.sqrt(noise_var / 2) * (rng_n.standard_normal((n_slots, n_rx, N_SYM, N_SC))
                                      + 1j * rng_n.standard_normal((n_slots, n_rx, N_SYM, N_SC)))
    y = h[:, :, None, :] * x[:, None, :, :] + noise
    return Scenario(seed=seed, delay_spread_s=ds, snr_db=snr_db, x=x, h=h, y=y, noise_var=noise_var,
                    channels=channels, users=users)


def cp_of(symbol: int) -> int:
    """The cyclic prefix of *symbol* in a slot (numerology 1: the long one opens each half-subframe,
    i.e. every other slot's first symbol; this model takes it on every slot's first symbol)."""
    return CP_LONG if symbol == 0 else CP


def to_time_domain(grid: np.ndarray) -> np.ndarray:
    """The samples of one slot's grid ``[..., symbol, subcarrier]``, with cyclic prefixes, at FS_HZ:
    subcarrier ``k`` on FFT bin ``(k - N_SC//2) mod N_FFT``.  What the ADC side of the design sees
    (before the timing model needs it, in C4)."""
    bins = (np.arange(N_SC) - N_SC // 2) % N_FFT
    out = []
    for s in range(grid.shape[-2]):
        full = np.zeros(grid.shape[:-2] + (N_FFT,), complex)
        full[..., bins] = grid[..., s, :]
        t = np.fft.ifft(full, axis=-1) * np.sqrt(N_FFT)
        out.append(np.concatenate([t[..., -cp_of(s):], t], axis=-1))
    return np.concatenate(out, axis=-1)
