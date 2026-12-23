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

The jobs. Each aligned subband of sb_rbs RBs that our cell left wholly unused in a slot is a job: its
16 x 16 sample covariance R over sb_rbs x 12 subcarriers x 14 symbols, and the truth -- exact here, the
interference being synchronized -- Q = I + (1/L) sum over the subband's subcarriers f and the interferers
e active on them of u_e(f) u_e(f)^H (times the fraction of the slot's symbols e transmits on f: all of them).

    python -m examples.cov_nomp.workload [--slots=200] [--seed=1] [--scene=denver|munich]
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


@dataclass
class Ue:
    cell: int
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


_POOLS = {}


def load_pool(scene: str):
    """(pool, phi, eps): the scene's pool and every path's direction in each sector's frame."""
    if scene not in _POOLS:
        p = rp.load(str(POOLS[scene]))
        _POOLS[scene] = (p, *p.path_directions())
    return _POOLS[scene]


def front_deg(phi: float) -> float:
    """Azimuth as the planar array sees it: a path from behind appears at its mirror in the array's plane."""
    az = float(np.angle(np.exp(1j * phi)))
    if abs(az) > np.pi / 2:
        az = float(np.sign(az) * np.pi - az)
    return float(np.rad2deg(az))


def make_ues(cfg: NrConfig, rng) -> list:
    pool, PHI, EPS = load_pool(cfg.scene)
    s = cfg.sector
    idx = np.flatnonzero(pool.valid[:, s].any(axis=1))
    pw0 = np.where(pool.valid[idx, s], np.abs(pool.a[idx, s]) ** 2, -1)
    j = np.argmax(pw0, axis=1)
    az0 = np.array([front_deg(PHI[i, s][jj]) for i, jj in zip(idx, j)])
    idx = idx[np.abs(az0) <= cfg.az_max]
    ues = []
    for c in range(cfg.n_cells):
        for p in rng.choice(idx, cfg.ues_per_cell, replace=False):
            v = pool.valid[p, s]
            a = pool.a[p, s][v]
            inr_db = cfg.snr_target_db - rng.uniform(*cfg.delta_db)
            scale = 10 ** (inr_db / 10) / np.sum(np.abs(a) ** 2)
            ues.append(Ue(c, int(p), inr_db, PHI[p, s][v], EPS[p, s][v], pool.tau[p, s][v],
                          scale * np.abs(a) ** 2, a * np.sqrt(scale)))
    return ues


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
    by_cell = {c: [i for i, u in enumerate(ues) if u.cell == c] for c in range(cfg.n_cells)}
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
            for i, (a0, a1) in sl.alloc.items():
                lo, hi = max(a0 * SC, sc[0]), min(a1 * SC, sc[-1] + 1)
                if hi <= lo:
                    continue
                on = np.arange(lo, hi) - sc[0]
                x = (rng.standard_normal((SYM, len(on))) + 1j * rng.standard_normal((SYM, len(on)))) / np.sqrt(2)
                Ui = U[i][lo:hi]                                            # (n_on, 16)
                Y[:, on] += x[:, :, None] * Ui[None]
                Q += np.einsum("fi,fj->ij", Ui, Ui.conj()) * SYM / L
                act.append(i)
                frac.append(len(on) / len(sc))
            Yf = Y.reshape(-1, N)
            jobs.append(Job(sl.k, b, Yf.T @ Yf.conj() / L, Q, act, frac))
    return jobs


def generate(cfg: NrConfig = NrConfig(), n_slots: int = 200, seed: int = 1):
    rng = np.random.default_rng(seed)
    ues = make_ues(cfg, rng)
    slots = schedule(cfg, ues, n_slots, rng)
    return ues, slots, make_jobs(cfg, ues, slots, rng)


if __name__ == "__main__":
    import time
    args = sys.argv[1:]
    n_slots = int(next((a.split("=")[1] for a in args if a.startswith("--slots=")), 200))
    scene = next((a.split("=")[1] for a in args if a.startswith("--scene=")), "denver")
    seed = int(next((a.split("=")[1] for a in args if a.startswith("--seed=")), 1))
    t0 = time.time()
    cfg = NrConfig(scene=scene)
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
    print(f"{time.time() - t0:.0f} s")
