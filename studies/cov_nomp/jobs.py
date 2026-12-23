"""Covariance jobs for a non-coherent Newtonized OMP: fixed time-frequency blocks of a monitored band.

A scene of the wideband AoA study's generator (studies/aoa_wideband/tfscene.py: TRACER's time-frequency
model, emitters at ray-traced Denver positions, time-domain waveforms through the receiver's FFT) is cut
into a fixed grid of blocks, T frames by F bins. Each block is one job:

- the input: the block's 16 x 16 sample covariance R = (1/L) sum y y^H over its L = T F snapshots, from the
  rendered data (noise and every emitter);
- the truth: the block's expected covariance Q = E[R] with the emitters and paths fixed,
  Q = I + (1/L) sum over emitters e, frames and bins (k, f) of the block of E|S_e[k, f]|^2 u_e(f) u_e(f)^H,
  with E|S_e|^2 averaged over independent renderings of e's waveform (tfscene.expected_power), so roll-off,
  filter skirts, window spill, partial frames and multipath are all in it, exactly.

    python studies/cov_nomp/jobs.py [--rates=50,100,200] [--tmax_ms=10]   # block statistics per rate
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studies" / "aoa_wideband"))
import tfscene as ts  # noqa: E402

N = 16


def config(rate: float = 100.0, tmax: float = 10e-3, window: str = "hann") -> ts.SceneConfig:
    """122.88 Msps (4x the 30.72 MHz of the AoA study), 1,024 bins of 120 kHz (frames of 8.3 us, as before),
    bandwidth from one bin to half the band."""
    return ts.SceneConfig(fs=122.88e6, n_fft=1024, tmax=tmax, rate=rate, bw_range=(1 / 1024, 0.5), window=window)


@dataclass
class Blocks:
    T: int = 8      #: frames a block
    F: int = 16     #: bins a block

    @property
    def L(self):
        return self.T * self.F


def truth(scene: ts.Scene, blk: Blocks, n_real: int = 16, seed: int = 0):
    """Q per block (n_tb, n_fb, N, N), and each emitter's share of it: P_block[e] (n_tb, n_fb), its average
    per-element power over the block (trace of its contribution / N)."""
    cfg = scene.cfg
    n_tb, n_fb = cfg.n_frames // blk.T, cfg.n_fft // blk.F
    Q = np.broadcast_to(np.eye(N, dtype=complex), (n_tb, n_fb, N, N)).copy()
    U = ts.signatures(scene)
    rng = np.random.default_rng(seed)
    shares = []
    for j in range(len(scene.emitters)):
        k_lo, P = ts.expected_power(scene, j, n_real, rng)
        # sum the frames of each time block
        k = np.arange(k_lo, k_lo + len(P))
        tb = k // blk.T
        ok = tb < n_tb
        Pt = np.zeros((n_tb, cfg.n_fft))
        np.add.at(Pt, tb[ok], P[ok])
        UU = np.einsum("fi,fj->fij", U[j], U[j].conj())                       # (n_fft, N, N)
        rows = np.flatnonzero(Pt.any(axis=1))
        contrib = np.einsum("tf,fij->tfij", Pt[rows], UU).reshape(len(rows), n_fb, blk.F, N, N).sum(2) / blk.L
        Q[rows] += contrib
        sh = np.zeros((n_tb, n_fb))
        sh[rows] = np.real(np.trace(contrib, axis1=2, axis2=3)) / N
        shares.append(sh)
    return Q, np.stack(shares) if shares else np.zeros((0, n_tb, n_fb))


def sample_cov(scene: ts.Scene, blk: Blocks, seed: int = 1):
    """R per block from the rendered data (noise and every emitter)."""
    cfg = scene.cfg
    n_tb, n_fb = cfg.n_frames // blk.T, cfg.n_fft // blk.F
    R = np.zeros((n_tb, n_fb, N, N), complex)
    for k, X in ts.render(scene, np.random.default_rng(seed)):
        t = k // blk.T
        if t >= n_tb:
            break
        Xb = X.reshape(n_fb, blk.F, N)
        R[t] += np.einsum("bfi,bfj->bij", Xb, Xb.conj())
    return R / blk.L


def block_stats(Q, shares, thr_db=-10.0):
    """Per block: emitters above thr_db per element (of the noise), and the effective rank of Q - I (its
    eigenvalues above the same threshold)."""
    n_em = (shares > 10 ** (thr_db / 10)).sum(0)
    lam = np.linalg.eigvalsh(Q)[..., ::-1] - 1
    rank = (lam > 10 ** (thr_db / 10)).sum(-1)
    return n_em, rank, lam


if __name__ == "__main__":
    import time
    args = sys.argv[1:]
    rates = [float(r) for r in next((a.split("=")[1] for a in args if a.startswith("--rates=")), "50,100,200").split(",")]
    tmax = float(next((a.split("=")[1] for a in args if a.startswith("--tmax_ms=")), "10")) * 1e-3
    blk = Blocks()
    for rate in rates:
        t0 = time.time()
        sc = ts.gen_scene(config(rate, tmax), np.random.default_rng(1))
        Q, sh = truth(sc, blk)
        n_em, rank, lam = block_stats(Q, sh)
        e = sc.emitters
        occ = (n_em > 0).mean()
        hist = np.bincount(n_em.ravel(), minlength=6)[:6] / n_em.size
        rh = np.bincount(rank.ravel(), minlength=6)[:6] / rank.size
        print(f"rate {rate:.0f}/s: {len(e)} emitters, {occ * 100:.0f}% of blocks hold one above -10 dB; "
              f"emitters per block 0..5: {np.round(hist * 100, 1)}%; rank(Q - I) 0..5: {np.round(rh * 100, 1)}%; "
              f"median bandwidth {e.bw.median() / 1e6:.1f} MHz, duration {(e.t1 - e.t0).median() * 1e3:.1f} ms; "
              f"{time.time() - t0:.0f} s")
