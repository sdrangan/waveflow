"""Interference-covariance jobs on the 5G NR uplink grid: our cell's unused subbands, slot by slot.

The setting. A gNB sector (sector 0 of the Denver site, a 4 x 4 array) measures the interference on the
uplink resources its own scheduler left unused in each slot, to estimate the spatial covariance of the
interference there -- a few directions and powers -- for interference-rejection combining and
interference-aware scheduling in the following slots. The interference is the ordinary kind: uplink
transmissions of UEs in neighbouring cells, on the same carrier, switching on and off with those cells'
schedulers.

The carrier: 122.88 Msps, 30 kHz subcarriers, 273 resource blocks (RBs) of 12 subcarriers, slots of 14
symbols (0.5 ms). Neighbouring cells are synchronized (as TDD networks are) and their UEs arrive within the
cyclic prefix, so each subcarrier and symbol is y = sum_e x_e u_e(f) + n: no leakage between subcarriers.

The interferers. n_cells neighbouring cells, each with a population of UEs at ray-traced positions in our
sector's view (strongest path within +-60 degrees). Uplink power control sets a UE's power for its own cell,
which is nearer to it than we are: at our array its per-element INR per subcarrier is snr_target - delta
dB, delta uniform over delta_db (a fixed draw per UE). Its paths, delays and directions are the trace's.

The schedulers. Each slot, each neighbouring cell and our own cell draw a load and fill it with contiguous
RB allocations (lengths log-uniform over alloc_rbs) to randomly chosen UEs; an allocation is kept into the
next slot with probability persist, so interference lasts several slots.

The persistent interferers (n_persist of them, none by default). Base-station-like sources -- another gNB's
downlink in our uplink (dynamic TDD, a misaligned operator, atmospheric ducting), or another system on a
mast -- at masts traced to our site (tower_pool.py: 25 m up, farther than the UEs). Each occupies a fixed
contiguous band of RBs (length uniform over persist_band_rbs), switches on and off as a two-state Markov chain
(mean dwell persist_on_slots on, persist_off_slots off), and while on its per-element INR per subcarrier is
its nominal draw over persist_inr_db plus a slow drift (an AR(1) in dB, persist_drift_db standard deviation,
persist_drift_slots correlation time). Drawn from their own random stream, so adding them leaves the
neighbour UEs, the schedules and the noise as they were.

The jobs. Each aligned subband of sb_rbs RBs that our cell left wholly unused in a slot is a job: its
16 x 16 sample covariance R over sb_rbs x 12 subcarriers x 14 symbols, and the truth -- exact here, the
interference being synchronized -- Q = I + (1/L) sum over the subband's subcarriers f and the interferers
e active on them of u_e(f) u_e(f)^H (times the fraction of the slot's symbols e transmits on f: all of them).

    python -m examples.cov_nomp.bench.workload [--slots=200] [--seed=1] [--scene=denver|munich] [--persist=3]
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from examples.aoa_detect import rt_pool as rp
from examples.aoa_detect.array import steering

HERE = Path(__file__).resolve().parent
#: The scenes: their ray-traced pools (rt_pool's format).
POOLS = {"denver": rp.POOL_FILE, "munich": HERE / "data" / "munich_pool.npz"}
#: Their masts (tower_pool.py).
TOWERS = {s: HERE / "data" / f"{s}_towers.npz" for s in POOLS}

N = 16
N_RB = 273
SC = 12
SYM = 14
SCS = 30e3


@dataclass
class NrConfig:
    n_cells: int = 3                 #: neighbouring cells
    ues_per_cell: int = 10
    snr_target_db: float = 10.0      #: per-element SNR per subcarrier a UE's power control aims at, at its cell
    delta_db: tuple = (0.0, 20.0)    #: how much farther from us than from its own cell (path loss, dB)
    load: tuple = (0.3, 0.9)         #: a cell's load per slot (fraction of RBs), uniform
    own_load: tuple = (0.3, 0.9)     #: our own cell's
    alloc_rbs: tuple = (4, 64)       #: allocation length, log-uniform (RBs)
    persist: float = 0.7             #: probability an allocation is kept into the next slot
    sb_rbs: int = 1                  #: RBs a job (subband)
    az_max: float = 60.0
    sector: int = 0
    scene: str = "denver"            #: the ray-traced pool: "denver" or "munich" (POOLS)
    snap_symbols: int = 2            #: symbols a slot whose REs give an RB's raw covariance (rb_frames): the
                                     #: DMRS, where our own UEs' signal is known and removed -- 12 x this
                                     #: snapshots an RB a slot (24 by default); 14 is every RE
    n_persist: int = 0               #: persistent (mast) interferers
    persist_inr_db: tuple = (-5.0, 15.0)   #: their nominal per-element INR per subcarrier, uniform
    persist_band_rbs: tuple = (48, 273)    #: the band each occupies (RBs), its length uniform
    persist_on_slots: float = 400.0  #: mean dwell on (slots)
    persist_off_slots: float = 200.0 #: mean dwell off (slots)
    persist_drift_db: float = 2.0    #: power drift while on, standard deviation (dB)
    persist_drift_slots: float = 200.0     #: and its correlation time (slots)


@dataclass
class Ue:
    cell: int                        #: its neighbouring cell; -1 for a persistent (mast) interferer
    pos: int
    inr_db: float
    phi: np.ndarray
    eps: np.ndarray
    tau: np.ndarray
    pw: np.ndarray                   #: per path, per-element INR per subcarrier (linear)
    alpha: np.ndarray                #: complex path amplitudes, |alpha|^2 = pw


@dataclass
class Job:
    slot: int
    sb: int                          #: subband index: RBs sb*sb_rbs .. +sb_rbs-1
    R: np.ndarray                    #: sample covariance (16, 16)
    Q: np.ndarray                    #: truth (16, 16)
    ues: list                        #: interfering UEs active on any of its subcarriers
    frac: list                       #: the fraction of its subcarriers each is on


@dataclass
class Slot:
    k: int
    own_used: np.ndarray             #: (N_RB,) bool
    alloc: dict = field(default_factory=dict)   #: ue index -> (rb0, rb1)
    pers: dict = field(default_factory=dict)    #: persistent interferer index -> (rb0, rb1, power factor)


_POOLS = {}


def load_pool(scene: str, towers: bool = False):
    """(pool, phi, eps): the scene's pool (or its masts) and every path's direction in each sector's frame."""
    path = (TOWERS if towers else POOLS)[scene]
    if path not in _POOLS:
        p = rp.load(str(path))
        _POOLS[path] = (p, *p.path_directions())
    return _POOLS[path]


def front_deg(phi: float) -> float:
    """Azimuth as the planar array sees it: a path from behind appears at its mirror in the array's plane."""
    az = float(np.angle(np.exp(1j * phi)))
    if abs(az) > np.pi / 2:
        az = float(np.sign(az) * np.pi - az)
    return float(np.rad2deg(az))


def _in_view(cfg: NrConfig, pool, PHI) -> np.ndarray:
    """The positions whose strongest path into our sector is within +-az_max."""
    s = cfg.sector
    idx = np.flatnonzero(pool.valid[:, s].any(axis=1))
    pw0 = np.where(pool.valid[idx, s], np.abs(pool.a[idx, s]) ** 2, -1)
    j = np.argmax(pw0, axis=1)
    az0 = np.array([front_deg(PHI[i, s][jj]) for i, jj in zip(idx, j)])
    return idx[np.abs(az0) <= cfg.az_max]


def _source(cell, p, inr_db, pool, PHI, EPS, s) -> Ue:
    v = pool.valid[p, s]
    a = pool.a[p, s][v]
    scale = 10 ** (inr_db / 10) / np.sum(np.abs(a) ** 2)
    return Ue(cell, int(p), inr_db, PHI[p, s][v], EPS[p, s][v], pool.tau[p, s][v],
              scale * np.abs(a) ** 2, a * np.sqrt(scale))


def make_ues(cfg: NrConfig, rng) -> list:
    pool, PHI, EPS = load_pool(cfg.scene)
    idx = _in_view(cfg, pool, PHI)
    ues = []
    for c in range(cfg.n_cells):
        for p in rng.choice(idx, cfg.ues_per_cell, replace=False):
            ues.append(_source(c, p, cfg.snr_target_db - rng.uniform(*cfg.delta_db), pool, PHI, EPS, cfg.sector))
    return ues


def make_persistent(cfg: NrConfig, rng) -> list:
    """The persistent interferers: masts in our sector's view, each with its nominal INR."""
    if cfg.n_persist == 0:
        return []
    pool, PHI, EPS = load_pool(cfg.scene, towers=True)
    idx = _in_view(cfg, pool, PHI)
    return [_source(-1, p, rng.uniform(*cfg.persist_inr_db), pool, PHI, EPS, cfg.sector)
            for p in rng.choice(idx, cfg.n_persist, replace=False)]


def persistent_schedule(cfg: NrConfig, ues: list, slots: list, rng) -> None:
    """Fill each slot's `pers`: the persistent interferers on, their band and power factor."""
    srcs = [i for i, u in enumerate(ues) if u.cell == -1]
    rho = np.exp(-1.0 / cfg.persist_drift_slots)
    p_on = cfg.persist_on_slots / (cfg.persist_on_slots + cfg.persist_off_slots)
    for i in srcs:
        n = int(rng.integers(cfg.persist_band_rbs[0], cfg.persist_band_rbs[1] + 1))
        r0 = int(rng.integers(0, N_RB - n + 1))
        on = rng.random() < p_on
        drift = rng.normal(0, cfg.persist_drift_db)
        for sl in slots:
            if on:
                sl.pers[i] = (r0, r0 + n, 10 ** (drift / 10))
            drift = rho * drift + np.sqrt(1 - rho ** 2) * rng.normal(0, cfg.persist_drift_db)
            if rng.random() < 1.0 / (cfg.persist_on_slots if on else cfg.persist_off_slots):
                on = not on


def _fill(load, rng, alloc_rbs, keep=()):
    """Contiguous allocations filling a fraction `load` of the RBs, around those in `keep` (rb0, rb1)."""
    used = np.zeros(N_RB, bool)
    for r0, r1 in keep:
        used[r0:r1] = True
    out = []
    target = int(round(load * N_RB))
    tries = 0
    while used.sum() < target and tries < 200:
        tries += 1
        n = int(np.clip(round(np.exp(rng.uniform(*np.log(alloc_rbs)))), 1, N_RB))
        r0 = int(rng.integers(0, N_RB - n + 1))
        if used[r0:r0 + n].any():
            continue
        used[r0:r0 + n] = True
        out.append((r0, r0 + n))
    return used, out


def schedule(cfg: NrConfig, ues: list, n_slots: int, rng) -> list:
    """Per slot: our cell's used RBs, and the neighbouring cells' allocations (UE -> RB range)."""
    by_cell = {c: [i for i, u in enumerate(ues) if u.cell == c] for c in range(cfg.n_cells)}   # masts: cell -1
    prev = {}
    slots = []
    for k in range(n_slots):
        alloc = {}
        for c, members in by_cell.items():
            kept = {i: r for i, r in prev.items() if ues[i].cell == c and rng.random() < cfg.persist}
            _, new = _fill(rng.uniform(*cfg.load), rng, cfg.alloc_rbs, keep=kept.values())
            free = [i for i in members if i not in kept]
            rng.shuffle(free)
            alloc.update(kept)
            for r, i in zip(new, free):        # one allocation per UE a slot
                alloc[i] = r
        own, _ = _fill(rng.uniform(*cfg.own_load), rng, cfg.alloc_rbs)
        slots.append(Slot(k, own, alloc))
        prev = alloc
    return slots


def signatures(ues: list, f_hz: np.ndarray) -> list:
    """u_e(f) for each UE over the given subcarrier frequencies: (len(f), 16)."""
    out = []
    for u in ues:
        A = steering(u.phi, u.eps, 4, 4)
        out.append((np.exp(-2j * np.pi * f_hz[:, None] * u.tau[None, :]) * u.alpha[None, :]) @ A)
    return out


def make_jobs(cfg: NrConfig, ues: list, slots: list, rng) -> list:
    n_sc = N_RB * SC
    f_hz = (np.arange(n_sc) - n_sc / 2) * SCS
    U = signatures(ues, f_hz)
    jobs = []
    n_sb = N_RB // cfg.sb_rbs
    L = cfg.sb_rbs * SC * SYM
    for sl in slots:
        for b in range(n_sb):
            r0, r1 = b * cfg.sb_rbs, (b + 1) * cfg.sb_rbs
            if sl.own_used[r0:r1].any():
                continue
            sc = np.arange(r0 * SC, r1 * SC)
            Y = (rng.standard_normal((SYM, len(sc), N)) + 1j * rng.standard_normal((SYM, len(sc), N))) / np.sqrt(2)
            Q = np.eye(N, dtype=complex)
            act, frac = [], []
            srcs = [(i, a0, a1, 1.0) for i, (a0, a1) in sl.alloc.items()] + \
                   [(i, a0, a1, gn) for i, (a0, a1, gn) in sl.pers.items()]
            for i, a0, a1, gn in srcs:
                lo, hi = max(a0 * SC, sc[0]), min(a1 * SC, sc[-1] + 1)
                if hi <= lo:
                    continue
                on = np.arange(lo, hi) - sc[0]
                x = (rng.standard_normal((SYM, len(on))) + 1j * rng.standard_normal((SYM, len(on)))) / np.sqrt(2)
                Ui = U[i][lo:hi] * np.sqrt(gn)                              # (n_on, 16)
                Y[:, on] += x[:, :, None] * Ui[None]
                Q += np.einsum("fi,fj->ij", Ui, Ui.conj()) * SYM / L
                act.append(i)
                frac.append(len(on) / len(sc))
            Yf = Y.reshape(-1, N)
            jobs.append(Job(sl.k, b, Yf.T @ Yf.conj() / L, Q, act, frac))
    return jobs


@dataclass
class Frames:
    """Every RB, every slot: what the device is given and what it is judged against.

    ``R[s, rb]`` is the raw covariance the receiver writes for RB ``rb`` in slot ``s``: interference and noise
    on 12 subcarriers x ``snap_symbols`` symbols (the DMRS, where our own UEs' signal is known and removed),
    ``L = 12 snap_symbols`` snapshots -- 24 by default.  ``Q[s, rb]`` is its truth, ``I + (1/L) sum u u^H`` over the neighbours on it.
    ``used[s, rb]``: our cell uses the RB in slot ``s`` (where the downstream task scores)."""
    R: np.ndarray                    #: (n_slots, 273, 16, 16) complex64
    Q: np.ndarray                    #: (n_slots, 273, 16, 16) complex128
    used: np.ndarray                 #: (n_slots, 273) bool
    L: int = SC * SYM


def rb_frames(cfg: NrConfig, ues: list, slots: list, seed: int = 1) -> Frames:
    """Every RB's raw covariance and truth, every slot (:class:`Frames`).  Its own random stream (from
    *seed*), so the jobs of :func:`generate` are unchanged."""
    rng = np.random.default_rng([seed, 11])
    n_sc = N_RB * SC
    f_hz = (np.arange(n_sc) - n_sc / 2) * SCS
    U = signatures(ues, f_hz)
    n_sym = cfg.snap_symbols
    L = SC * n_sym
    S = len(slots)
    R = np.empty((S, N_RB, N, N), np.complex64)
    Q = np.empty((S, N_RB, N, N), complex)
    used = np.array([sl.own_used for sl in slots])
    for k, sl in enumerate(slots):
        Y = (rng.standard_normal((n_sym, n_sc, N)) + 1j * rng.standard_normal((n_sym, n_sc, N))) / np.sqrt(2)
        G = np.zeros((n_sc, N, N), complex)                       # per subcarrier: sum u u^H
        srcs = [(i, a0, a1, 1.0) for i, (a0, a1) in sl.alloc.items()] + \
               [(i, a0, a1, gn) for i, (a0, a1, gn) in sl.pers.items()]
        for i, a0, a1, gn in srcs:
            lo, hi = a0 * SC, a1 * SC
            x = (rng.standard_normal((n_sym, hi - lo)) + 1j * rng.standard_normal((n_sym, hi - lo))) / np.sqrt(2)
            Ui = U[i][lo:hi] * np.sqrt(gn)
            Y[:, lo:hi] += x[:, :, None] * Ui[None]
            G[lo:hi] += np.einsum("fi,fj->fij", Ui, Ui.conj())
        Yr = Y.reshape(n_sym, N_RB, SC, N).transpose(1, 0, 2, 3).reshape(N_RB, n_sym * SC, N)
        R[k] = np.einsum("rli,rlj->rij", Yr, Yr.conj()) / L
        Q[k] = np.eye(N) + G.reshape(N_RB, SC, N, N).sum(axis=1) / SC
    return Frames(R, Q, used, L)


def generate(cfg: NrConfig = NrConfig(), n_slots: int = 200, seed: int = 1):
    rng = np.random.default_rng(seed)
    ues = make_ues(cfg, rng)
    slots = schedule(cfg, ues, n_slots, rng)
    if cfg.n_persist:                 # their own stream: the rest of the workload is unchanged
        prng = np.random.default_rng([seed, 7])
        ues = ues + make_persistent(cfg, prng)
        persistent_schedule(cfg, ues, slots, prng)
    return ues, slots, make_jobs(cfg, ues, slots, rng)


if __name__ == "__main__":
    import time
    args = sys.argv[1:]
    n_slots = int(next((a.split("=")[1] for a in args if a.startswith("--slots=")), 200))
    scene = next((a.split("=")[1] for a in args if a.startswith("--scene=")), "denver")
    seed = int(next((a.split("=")[1] for a in args if a.startswith("--seed=")), 1))
    t0 = time.time()
    n_persist = int(next((a.split("=")[1] for a in args if a.startswith("--persist=")), 0))
    cfg = NrConfig(scene=scene, n_persist=n_persist)
    ues, slots, jobs = generate(cfg, n_slots, seed)
    per_slot = np.bincount([j.slot for j in jobs], minlength=n_slots)
    n_int = np.array([len(j.ues) for j in jobs])
    lam = np.array([np.linalg.eigvalsh(j.Q)[::-1] - 1 for j in jobs])
    rank = (lam > 0.1).sum(1)
    print(f"{len(ues)} interfering UEs in {cfg.n_cells} cells, per-element INR per subcarrier "
          f"{min(u.inr_db for u in ues):.0f} to {max(u.inr_db for u in ues):.0f} dB; "
          f"paths per UE: {np.bincount([len(u.pw) for u in ues])[1:]} (1, 2, ...)")
    print(f"{n_slots} slots, {len(jobs)} jobs ({cfg.sb_rbs} RBs x 14 symbols, L = {cfg.sb_rbs * SC * SYM}); "
          f"jobs per slot: median {np.median(per_slot):.0f}, 10th-90th {np.percentile(per_slot, 10):.0f}-"
          f"{np.percentile(per_slot, 90):.0f}, max {per_slot.max()}")
    print("interferers per job 0..6:", np.round(np.bincount(n_int, minlength=7)[:7] / len(jobs) * 100, 1), "%")
    print("rank(Q - I) above 0.1, 0..6:", np.round(np.bincount(rank, minlength=7)[:7] / len(jobs) * 100, 1), "%")
    print(f"strongest eigenvalue of Q - I (dB): 10/50/90th {np.round(10 * np.log10(np.percentile(lam[lam[:, 0] > 0.1, 0], [10, 50, 90])), 1)}")
    if n_persist:
        pers = [i for i, u in enumerate(ues) if u.cell == -1]
        on = np.array([[i in sl.pers for i in pers] for sl in slots])
        print("persistent:", ", ".join(f"INR {ues[i].inr_db:.0f} dB, {len(ues[i].pw)} paths, on {on[:, k].mean():.0%}"
                                       f" ({np.sum(np.diff(on[:, k].astype(int)) != 0)} switches)" for k, i in enumerate(pers)))
        print(f"jobs with a persistent interferer: {np.mean([any(ues[i].cell == -1 for i in j.ues) for j in jobs]):.0%}")
    print(f"{time.time() - t0:.0f} s")
