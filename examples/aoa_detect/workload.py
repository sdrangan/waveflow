"""workload.py -- the synthetic workload: emitters, their on/off process, and the receiver's samples.

``docs/examples/aoa_detect/workload.md``.  A :class:`Workload` generates every channel's samples block
by block from a seed, quantized to the input format, with a **truth log** of every emitter (its
channel, first and last block, direction and SNR) for scoring.

**Emitters** are placed on the ground uniformly over one sector's area, their direction from the
geometry and their per-element SNR from free-space path loss (Friis), the transmit power, the 3GPP
sector element and the receiver's noise (``mode="geometric"``); or, as a check, with the SNR uniform in
dB and the direction uniform over the sector (``mode="statistical"``); or from the **ray-traced pool**
(``mode="rt"``, :mod:`.rt_pool`): a position in one sector of the Denver scene, its multipath traced by
Sionna RT, its direction the line of sight (the strongest path's with none) and its SNR from its paths.  Each channel's emitter switches
on and off as a Gilbert-Elliott process stepped once per block, with a burst trigger that turns
``k_burst`` idle channels on together.  A **script** of emitters replaces the random process for
deterministic scenarios.

**The samples.**  For channel ``j``, ``x = sqrt(g_el) a(theta) s + w`` with ``s ~ CN(0, 1)``,
``w ~ CN(0, I)`` and ``a`` the unit-modulus steering vector (:mod:`.array`).  The **input gain** scales
them so that the noise has complex standard deviation ``noise_lsb`` LSBs, then they are rounded and
saturated to ``in_bits`` bits per real and imaginary part.  See :func:`input_gain_tradeoff` for what
``noise_lsb`` trades.

**Timing of the process.**  At block ``n``, each channel moves from its state at ``n - 1``: an emitter on
at ``n - 1`` ends with probability ``p_off`` (its last block is ``n - 1``); a channel idle at ``n - 1``
starts one with probability ``p_on``, and with probability ``p_burst`` up to ``k_burst`` channels idle at
``n - 1`` start together.  A channel whose emitter ends at ``n`` stays idle at ``n``, so a channel is busy
``p_on / (p_on + p_off)`` of the time.  Then block ``n``'s samples.  An emitter is on for blocks
``[start, end)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from examples.aoa_detect.array import element_gain_db, steering

C_LIGHT = 299_792_458.0


@dataclass
class WorkloadConfig:
    """Every parameter of the workload (``docs/examples/aoa_detect/param.md``, *Workload*)."""

    # the receiver and the stream
    n_h: int = 4
    n_v: int = 4
    C: int = 8
    B: int = 256
    fs: float = 30.72e6
    fc: float = 3.5e9
    nf_db: float = 7.0
    in_bits: int = 16
    noise_lsb: float = 4.0          # the input gain: the noise's complex std, in LSBs
    # the geometry
    mode: str = "geometric"         # "geometric", "statistical" or "rt"
    # rt mode: the pool file (relative to this directory), and what is drawn: "pt" (the transmit power,
    # uniform in pt_dbm) or "snr" (the per-element SNR, uniform in snr_db_range; the accuracy twin)
    pool: str = "data/denver_pool.npz"
    rt_power: str = "pt"
    # the sectors (rt mode): the C streams are n_sect sectors of C / n_sect frequency channels, stream
    # j = s * n_freq + f.  The on/off process runs per frequency channel: one emitter on a frequency at a
    # time, heard in every sector it has a path to.  n_sect = 1: one sector (sector 0's positions only).
    n_sect: int = 1
    h_rx: float = 25.0
    tilt_deg: float = 6.0
    r_min: float = 100.0
    r_max: float = 5000.0
    phi_max_deg: float = 60.0
    h_e: float = 1.5
    pt_dbm: tuple[float, float] = (5.0, 30.0)
    snr_db_range: tuple[float, float] = (-20.0, 30.0)  # statistical mode: per-element SNR
    eps_range_deg: tuple[float, float] = (-13.0, -0.5)  # statistical mode: elevation
    # the on/off process
    # about 1.5 activations a block over C = 8 channels: emitters of about 5 blocks, half the time on
    p_on: float = 3 / 16
    p_off: float = 3 / 16
    p_burst: float = 1 / 50
    k_burst: int = 4
    # pulsing episodes (off unless p_pulse_enter > 0): with p_pulse_enter a block, k_pulse channels not
    # already pulsing start pulsing together; each leaves with p_pulse_leave a block.  While pulsing, a
    # channel's one source (placed when it starts) switches on and off nearly every block (pulse_on,
    # pulse_off), each pulse an emitter of its own in the truth log.  The mean load rises a little; the
    # jobs come in clusters (workload.md, *Pulsing sources*).
    p_pulse_enter: float = 0.0
    k_pulse: int = 4
    p_pulse_leave: float = 1 / 20
    pulse_on: float = 0.9
    pulse_off: float = 0.9
    seed: int = 0

    @property
    def n_rx(self) -> int:
        return self.n_h * self.n_v

    @property
    def n_freq(self) -> int:
        """Frequency channels: one emitter process each (``C`` with one sector)."""
        return self.C // self.n_sect

    def stream(self, sector: int, freq: int) -> int:
        """The stream (the DUT's channel) of a sector and a frequency channel."""
        return int(sector) * self.n_freq + int(freq)

    @property
    def noise_dbm(self) -> float:
        return -174.0 + 10.0 * np.log10(self.fs) + self.nf_db


@dataclass
class Emitter:
    """One emitter of the truth log.  On for blocks ``[start, end)``; ``end`` is ``None`` while on."""

    channel: int
    start: int
    end: int | None
    phi: float          # azimuth, rad
    eps: float          # elevation, rad (negative below the horizon)
    snr_db: float       # per-element SNR, dB
    range_m: float = float("nan")
    pt_dbm: float = float("nan")
    # rt mode: the pool position, and whether it has a line of sight (else the truth is its strongest
    # path's direction).  ``channel`` is then the emitter's frequency channel; ``phi``, ``eps`` and
    # ``los`` are its home sector's, ``snr_db`` its best sector's, and the sector_* tuples every
    # sector's (NaN, and -inf dB, where it has no path).
    pool_index: int = -1
    los: bool | None = None
    home: int = 0
    sector_phi: tuple | None = None
    sector_eps: tuple | None = None
    sector_snr_db: tuple | None = None
    sector_los: tuple | None = None

    def on_at(self, block: int) -> bool:
        return self.start <= block and (self.end is None or block < self.end)


def accuracy_workload(**kw) -> WorkloadConfig:
    """Phase 1, untimed: the statistical mode, SNR uniform in dB over [-20, 30] per element, so every
    1 dB of the detection curve gets the same number of emitters (``workload.md``).  With
    ``mode="rt"``, the ray-traced twin: positions and multipath from the pool, the SNR still uniform."""
    if kw.get("mode") == "rt":
        kw = {"rt_power": "snr", **kw}
    return WorkloadConfig(**{"mode": "statistical", **kw})


def timing_workload(**kw) -> WorkloadConfig:
    """Phase 2, timed: the geometric mode, emitters out to 5 km, so the realistic mix of SNRs and
    directions includes emitters near the detection limit; and the pulsing regime, so the jobs come in
    clusters a per-block average does not show.  ``mode="rt"`` is the ray-traced twin."""
    return WorkloadConfig(**{"mode": "geometric", "p_pulse_enter": 1 / 200, **kw})


def place_emitter(rng: np.random.Generator, cfg: WorkloadConfig) -> dict:
    """Draw one emitter's direction and per-element SNR (``workload.md``, *The geometry*)."""
    phi_max = np.radians(cfg.phi_max_deg)
    if cfg.mode == "statistical":
        return {"phi": rng.uniform(-phi_max, phi_max),
                    "eps": np.radians(rng.uniform(*cfg.eps_range_deg)),
                    "snr_db": rng.uniform(*cfg.snr_db_range)}
    if cfg.mode == "rt":
        return place_rt(rng, cfg)
    if cfg.mode != "geometric":
        raise ValueError(f"mode must be 'geometric', 'statistical' or 'rt', got {cfg.mode!r}")
    r = np.sqrt(rng.uniform(cfg.r_min ** 2, cfg.r_max ** 2))     # uniform over the area
    phi = rng.uniform(-phi_max, phi_max)
    pt = rng.uniform(*cfg.pt_dbm)
    dz = cfg.h_rx - cfg.h_e
    d = np.hypot(r, dz)
    eps = -np.arctan2(dz, r)
    lam = C_LIGHT / cfg.fc
    fspl = 20.0 * np.log10(4.0 * np.pi * d / lam)
    g = element_gain_db(phi, eps, np.radians(cfg.tilt_deg))
    return {"phi": phi, "eps": eps, "snr_db": pt - fspl + g - cfg.noise_dbm, "range_m": r, "pt_dbm": pt}


def pool_of(cfg: WorkloadConfig):
    """The ray-traced pool ``cfg.pool`` names (:func:`examples.aoa_detect.rt_pool.load`, cached)."""
    from pathlib import Path

    from examples.aoa_detect import rt_pool

    p = Path(cfg.pool)
    return rt_pool.load(str(p if p.is_absolute() else Path(__file__).resolve().parent / p))


@lru_cache(maxsize=4)
def _pool_truth(pool) -> dict:
    return pool.truth()


@lru_cache(maxsize=8)
def _pool_index(pool, n_sect: int) -> np.ndarray:
    return np.flatnonzero(pool.home < n_sect)


def place_rt(rng: np.random.Generator, cfg: WorkloadConfig) -> dict:
    """Draw one emitter from the ray-traced pool: a position uniformly among those whose home is one of
    the ``n_sect`` sectors, then its transmit power (or, with ``rt_power="snr"``, its per-element SNR in
    its best sector, where it is heard strongest).  The per-element SNR in a sector is the transmit
    power plus the position's mean gain per element there
    (:meth:`~examples.aoa_detect.rt_pool.Pool.element_gain_db`) less the noise; ``snr_db`` is the best
    sector's (the home sector for all but 2 of the 6,422 positions, which reach only another sector)."""
    pool = pool_of(cfg)
    if not 1 <= cfg.n_sect <= pool.n_sect or cfg.C % cfg.n_sect:
        raise ValueError(f"n_sect = {cfg.n_sect} must be 1 to {pool.n_sect} and divide C = {cfg.C}")
    truth = _pool_truth(pool)
    gain = pool.element_gain_db(cfg.n_h, cfg.n_v, cfg.fs)
    idx = _pool_index(pool, cfg.n_sect)
    i = int(idx[rng.integers(idx.size)])
    h = int(pool.home[i])
    best = int(np.argmax(gain[i, : cfg.n_sect]))
    if cfg.rt_power == "snr":
        pt = rng.uniform(*cfg.snr_db_range) - gain[i, best] + cfg.noise_dbm
    elif cfg.rt_power == "pt":
        pt = rng.uniform(*cfg.pt_dbm)
    else:
        raise ValueError(f"rt_power must be 'pt' or 'snr', got {cfg.rt_power!r}")
    secs = range(cfg.n_sect)
    snr = tuple(float(pt + gain[i, s] - cfg.noise_dbm) for s in secs)
    return {"phi": float(truth["phi"][i, h]), "eps": float(truth["eps"][i, h]), "snr_db": snr[best],
            "range_m": float(pool.range_m[i]), "pt_dbm": float(pt), "pool_index": i,
            "los": bool(truth["los"][i, h]), "home": h,
            "sector_phi": tuple(float(truth["phi"][i, s]) for s in secs),
            "sector_eps": tuple(float(truth["eps"][i, s]) for s in secs), "sector_snr_db": snr,
            "sector_los": tuple(bool(truth["los"][i, s]) for s in secs)}


def input_gain_tradeoff(in_bits: int, noise_lsb: float) -> dict:
    """What the input gain trades, for noise of complex std ``noise_lsb`` LSBs at ``in_bits`` bits.

    * ``quant_db``: the rounding noise (``1/6`` LSB² per complex sample) against the thermal noise.
    * ``headroom_db``: the largest per-element SNR whose per-real-part std stays within a quarter of
      full scale (clipping beyond four standard deviations, about one sample in 16,000).
    * ``noise_dbfs``: the thermal noise's power against a full-scale complex sine.
    """
    fs = 2.0 ** (in_bits - 1)
    s2 = float(noise_lsb) ** 2
    g = 2.0 * (fs / 4.0) ** 2 / s2 - 1.0
    return {"quant_db": 10.0 * np.log10((1.0 / 6.0) / s2),
                "headroom_db": 10.0 * np.log10(g),
                "noise_dbfs": 10.0 * np.log10(s2 / (2.0 * fs ** 2))}


@dataclass
class Workload:
    """The block-by-block source.  ``script`` (a list of :class:`Emitter`) replaces the random process."""

    cfg: WorkloadConfig = field(default_factory=WorkloadConfig)
    script: list[Emitter] | None = None

    def __post_init__(self) -> None:
        self.rng = np.random.default_rng(self.cfg.seed)
        self.block = 0
        self.truth: list[Emitter] = []
        if self.cfg.mode != "rt" and self.cfg.n_sect != 1:
            raise ValueError("sectors (n_sect > 1) are the rt mode's")
        self.n_freq = self.cfg.n_freq
        self._active: list[Emitter | None] = [None] * self.n_freq
        #: Each channel's pulsing source while in the pulsing regime (its placement), else None.
        self._pulsing: list[dict | None] = [None] * self.n_freq
        self.clipped = np.zeros(self.cfg.C, dtype=np.int64)   # clipped real or imaginary parts
        #: rt mode: each active emitter's signal through its paths, by ``id`` of its truth entry.
        self._signals: dict = {}
        if self.script is not None:
            self.truth = [Emitter(**vars(e)) for e in self.script]

    # -- the on/off process ------------------------------------------------------------------------
    def _new(self, j: int, n: int) -> Emitter:
        where = self._pulsing[j] or place_emitter(self.rng, self.cfg)
        e = Emitter(channel=j, start=n, end=None, **where)
        self.truth.append(e)
        return e

    def _rt_signals(self, e: Emitter) -> list:
        """The rt emitter's :class:`~examples.aoa_detect.rt_pool.EmitterSignal` per sector (``None``
        with no path there), made and primed with one signal before its first block when first
        needed: the same waveform reaches every sector."""
        sigs = self._signals.get(id(e))
        if sigs is None:
            from examples.aoa_detect.rt_pool import emitter_signal

            cfg = self.cfg
            amp = np.sqrt(10.0 ** ((e.pt_dbm - cfg.noise_dbm) / 10.0))
            pool = pool_of(cfg)
            sigs = [emitter_signal(pool, e.pool_index, s, amp, cfg.n_h, cfg.n_v, cfg.fs)
                    for s in range(cfg.n_sect)]
            m = max(sg.history_len for sg in sigs if sg is not None)
            pre = (self.rng.standard_normal(m) + 1j * self.rng.standard_normal(m)) / np.sqrt(2.0)
            for sg in sigs:
                if sg is not None:
                    sg.prime(pre[m - sg.history_len:])
            self._signals[id(e)] = sigs
        return sigs

    def _step(self, n: int) -> list[Emitter | None]:
        cfg = self.cfg
        if self.script is not None:
            on = [None] * self.n_freq
            for e in self.truth:
                if e.on_at(n):
                    if on[e.channel] is not None:
                        raise ValueError(f"script: two emitters in frequency channel {e.channel} at block {n}")
                    on[e.channel] = e
            return on
        if cfg.p_pulse_enter > 0:                     # pulsing episodes, from block n - 1's state
            for j in range(self.n_freq):
                if self._pulsing[j] is not None and self.rng.random() < cfg.p_pulse_leave:
                    self._pulsing[j] = None
            if self.rng.random() < cfg.p_pulse_enter:
                calm = [j for j in range(self.n_freq) if self._pulsing[j] is None]
                for j in self.rng.permutation(calm)[: cfg.k_pulse]:
                    self._pulsing[int(j)] = place_emitter(self.rng, cfg)
        was_off = [e is None for e in self._active]   # each transition from block n - 1's state
        for j, e in enumerate(self._active):          # off-transitions
            p = cfg.pulse_off if self._pulsing[j] is not None else cfg.p_off
            if e is not None and self.rng.random() < p:
                e.end = n
                self._active[j] = None
        for j in range(self.n_freq):                        # on-transitions
            p = cfg.pulse_on if self._pulsing[j] is not None else cfg.p_on
            if was_off[j] and self.rng.random() < p:
                self._active[j] = self._new(j, n)
        if self.rng.random() < cfg.p_burst:           # the burst trigger
            idle = [j for j in range(self.n_freq) if was_off[j] and self._active[j] is None]
            for j in self.rng.permutation(idle)[: cfg.k_burst]:
                self._active[int(j)] = self._new(int(j), n)
        return list(self._active)

    # -- the samples -------------------------------------------------------------------------------
    def next_block(self) -> tuple[np.ndarray, np.ndarray]:
        """Block ``self.block``'s samples, as integer ``(re, im)`` arrays of shape ``(C, B, n_rx)``."""
        cfg = self.cfg
        n = self.block
        on = self._step(n)
        shape = (cfg.C, cfg.B, cfg.n_rx)
        x = (self.rng.standard_normal(shape) + 1j * self.rng.standard_normal(shape)) / np.sqrt(2.0)
        for j, e in enumerate(on):
            if e is None:
                continue
            if cfg.mode == "rt":
                sigs = self._rt_signals(e)
                s = (self.rng.standard_normal(cfg.B) + 1j * self.rng.standard_normal(cfg.B)) / np.sqrt(2.0)
                for sec, sg in enumerate(sigs):
                    if sg is not None:
                        x[cfg.stream(sec, j)] += sg.block(s)
                continue
            a = steering(e.phi, e.eps, cfg.n_h, cfg.n_v)
            s = (self.rng.standard_normal(cfg.B) + 1j * self.rng.standard_normal(cfg.B)) / np.sqrt(2.0)
            x[j] += np.sqrt(10.0 ** (e.snr_db / 10.0)) * s[:, None] * a[None, :]
        if cfg.mode == "rt":                          # forget the signals of emitters that ended
            live = {id(e) for e in on if e is not None}
            self._signals = {k: v for k, v in self._signals.items() if k in live}
        re, im = self._quantize(x * cfg.noise_lsb)
        self.block += 1
        return re, im

    def _quantize(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        hi = 2 ** (self.cfg.in_bits - 1) - 1
        lo = -(2 ** (self.cfg.in_bits - 1))
        out = []
        for part in (x.real, x.imag):
            q = np.rint(part).astype(np.int64)
            self.clipped += ((q > hi) | (q < lo)).sum(axis=(1, 2))
            out.append(np.clip(q, lo, hi))
        return out[0], out[1]

    def blocks(self, n_blocks: int):
        """Yield ``(block_index, re, im)`` for the next ``n_blocks`` blocks."""
        for _ in range(int(n_blocks)):
            n = self.block
            re, im = self.next_block()
            yield n, re, im

    def finish(self) -> list[Emitter]:
        """The truth log so far; emitters still on keep ``end = None``."""
        return self.truth
