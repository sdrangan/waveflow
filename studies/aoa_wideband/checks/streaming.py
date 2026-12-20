"""Floating-point check of the streaming detector on time-frequency scenes (tfscene.py).

The algorithm (2026-12-20 discussion):

1. Per frame, per bin, the snapshot projected off the directions already tracked in that bin; its power
   on a grid of coarse beams, normalized so the noise has mean 1.
2. A dyadic pyramid in time: level j is the mean over the last 2^j frames, evaluated every 2^j frames
   (aligned), and over aligned blocks of F bins in frequency. Each cell is tested by the one-sided GLRT of
   Rasteh et al. (the mean of n unit exponentials against a Gamma(n) tail, union-bounded over the cells).
3. On a detection (the strongest cell first): pull the complex samples of its bins over its 2^j frames
   from a ring buffer, projected as in 1; fine grid then Newton on the direction (u, v); the power from the
   projected covariance; the band's edges refined by the interval GLRT on the per-bin power at that
   direction. Start a track; project its direction out of those bins from now on, and recompute the
   pyramid's history over them.
4. Each frame, per track, an end test: the mean power at its direction over its band and the last W
   frames, against a quarter of what it was found at.

The report at frame k is the tracks alive at k. Score: d1 = sum |ln lambda(Q^-1 Qhat)| per bin and frame
against the large-scale Q, normalized by the empty report; and the delay from each emitter's start to its
first track within 10 degrees and overlapping its band.

    python studies/aoa_wideband/checks/streaming.py [seed ...]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy.special import gammaincinv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tfscene as ts  # noqa: E402

NH = NV = 4
N = NH * NV
M_IDX = np.tile(np.arange(NH), NV)
N_IDX = np.repeat(np.arange(NV), NH)


def steer_uv(u, v):
    u, v = np.asarray(u, float), np.asarray(v, float)
    return np.exp(1j * np.pi * (M_IDX * u[..., None] + N_IDX * v[..., None]))


def uv_to_azel(u, v):
    el = np.arcsin(np.clip(v, -1, 1))
    az = np.arcsin(np.clip(u / max(np.cos(el), 1e-6), -1, 1))
    return az, el


def azel_to_uv(az, el):
    return np.cos(el) * np.sin(az), np.sin(el)


# coarse beams in (u, v)
BU, BV = np.meshgrid(np.linspace(-0.94, 0.94, 16), np.linspace(-0.4, 0.0, 5), indexing="ij")
BU, BV = BU.ravel(), BV.ravel()
B = steer_uv(BU, BV) / np.sqrt(N)  # (nb, N), unit norm


class Params:
    levels = 7            # j = 0..6: 1 to 64 frames
    fblocks = (4, 16)     # frequency block sizes (bins)
    pfa_frame = 1e-3      # false-alarm budget per frame, union-bounded over cells
    newton_steps = 5
    end_window = 8        # frames for the end test
    max_tracks_bin = 6
    max_det_frame = 8


def newton_refine(R, Pi, u, v, steps):
    """Maximize f(u, v) = a^H R a / a^H Pi a over (u, v) by Newton steps (gradient ascent fallback)."""
    def f_and_derivs(u, v):
        a = steer_uv(u, v)
        du, dv = 1j * np.pi * M_IDX * a, 1j * np.pi * N_IDX * a
        duu, dvv, duv = -(np.pi * M_IDX) ** 2 * a, -(np.pi * N_IDX) ** 2 * a, -(np.pi ** 2) * M_IDX * N_IDX * a
        Ra = R @ a
        val = np.real(a.conj() @ Ra)
        g = np.array([2 * np.real(du.conj() @ Ra), 2 * np.real(dv.conj() @ Ra)])
        H = np.array([[2 * np.real(duu.conj() @ Ra + du.conj() @ R @ du),
                       2 * np.real(duv.conj() @ Ra + du.conj() @ R @ dv)],
                      [0.0, 2 * np.real(dvv.conj() @ Ra + dv.conj() @ R @ dv)]])
        H[1, 0] = H[0, 1]
        return val, g, H
    for _ in range(steps):
        val, g, H = f_and_derivs(u, v)
        if np.all(np.linalg.eigvalsh(H) < 0):
            step = -np.linalg.solve(H, g)
        else:
            step = 1e-3 * g / max(np.linalg.norm(g), 1e-12)
        step = np.clip(step, -0.05, 0.05)
        u, v = float(np.clip(u + step[0], -1, 1)), float(np.clip(v + step[1], -0.6, 0.2))
    return u, v


def glrt_j(xbar, n):
    x = np.maximum(xbar, 1.0)
    return n * (x - 1 - np.log(x))


class Detector:
    def __init__(self, n_fft, prm=Params()):
        self.n_fft, self.prm = n_fft, prm
        self.depth = 2 ** (prm.levels - 1)
        self.ring = np.zeros((self.depth, n_fft, N), complex)  # complex snapshots, newest at k % depth
        self.p0 = np.zeros((self.depth, n_fft, len(BU)))        # projected, normalized beam power
        self.nulls = [[] for _ in range(n_fft)]                  # per bin: list of track ids
        self.tracks = []                                         # dicts
        n_cells = sum(len(BU) * (n_fft // F) for F in prm.fblocks) * prm.levels
        self.thr = {}
        for j in range(prm.levels):
            for F in prm.fblocks:
                n = (2 ** j) * F
                # mean of n unit exponentials exceeds t with prob pfa_frame / n_cells
                self.thr[(j, F)] = gammaincinv(n, 1 - prm.pfa_frame / n_cells) / n
        self.Pi = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N)).copy()
        self.nrm = np.ones((n_fft, len(BU)))
        self.k = -1

    # projections -------------------------------------------------------------------------
    def _rebuild_pi(self, f):
        A = [self.tracks[t]["a"] for t in self.nulls[f] if self.tracks[t]["alive"]]
        if not A:
            self.Pi[f] = np.eye(N)
        else:
            A = np.stack(A, 1)
            self.Pi[f] = np.eye(N) - A @ np.linalg.pinv(A)
        self.nrm[f] = np.maximum(np.real(np.einsum("bi,ij,bj->b", B.conj(), self.Pi[f], B)), 1e-3)

    def _beam_power(self, X, fs):
        Y = np.einsum("fij,fj->fi", self.Pi[fs], X)            # projected snapshot
        return np.abs(Y @ B.conj().T) ** 2 / self.nrm[fs]       # (len(fs), nb)

    def _recompute_history(self, fs):
        for d in range(min(self.depth, self.k + 1)):
            self.p0[d, fs] = self._beam_power(self.ring[d, fs], fs)

    # per frame ----------------------------------------------------------------------------
    def step(self, X):
        self.k += 1
        k, prm = self.k, self.prm
        slot = k % self.depth
        self.ring[slot] = X
        allf = np.arange(self.n_fft)
        self.p0[slot] = self._beam_power(X, allf)
        self._end_tests()
        for _ in range(prm.max_det_frame):
            cell = self._best_cell()
            if cell is None:
                break
            self._detect(*cell)
        return [t for t in self.tracks if t["alive"]]

    def _window(self, j):
        n = 2 ** j
        return [(self.k - i) % self.depth for i in range(n)]

    def _best_cell(self):
        best, bestJ = None, 0.0
        for j in range(self.prm.levels):
            n_fr = 2 ** j
            if (self.k + 1) % n_fr or self.k + 1 < n_fr:
                continue
            P = self.p0[self._window(j)].mean(0)  # (n_fft, nb)
            for F in self.prm.fblocks:
                Pb = P.reshape(self.n_fft // F, F, -1).mean(1)
                thr = self.thr[(j, F)]
                over = Pb > thr
                if not over.any():
                    continue
                J = np.where(over, glrt_j(Pb, n_fr * F), 0.0)
                i = np.unravel_index(np.argmax(J), J.shape)
                if J[i] > bestJ:
                    bestJ, best = J[i], (j, F, i[0], i[1])
        return best

    def _detect(self, j, F, blk, b):
        f0, f1 = blk * F, (blk + 1) * F
        fs = np.arange(f0, f1)
        fs = np.array([f for f in fs if len(self.nulls[f]) < self.prm.max_tracks_bin])
        if len(fs) == 0:
            self.p0[:, f0:f1, b] = 0.0
            return
        win = self._window(j)
        Xs = self.ring[win][:, fs]                                  # (n, nf, N)
        Y = np.einsum("fij,tfj->tfi", self.Pi[fs], Xs).reshape(-1, N)
        R = Y.T @ Y.conj() / len(Y)
        Pi = self.Pi[fs].mean(0)
        # fine grid around the beam, then Newton
        uu, vv = np.meshgrid(BU[b] + np.linspace(-0.15, 0.15, 13), BV[b] + np.linspace(-0.12, 0.12, 9), indexing="ij")
        A = steer_uv(uu.ravel(), vv.ravel())
        val = np.real(np.einsum("di,ij,dj->d", A.conj(), R, A)) / np.maximum(
            np.real(np.einsum("di,ij,dj->d", A.conj(), Pi, A)), 1e-3)
        i = int(np.argmax(val))
        u, v = newton_refine(R, Pi, uu.ravel()[i], vv.ravel()[i], self.prm.newton_steps)
        a = steer_uv(u, v)
        # band edges: per-bin power at a over the window, interval GLRT around the block
        lo, hi = max(0, f0 - F), min(self.n_fft, f1 + F)
        Xw = self.ring[win][:, lo:hi]                               # (n, nb, N)
        Yw = np.einsum("fij,tfj->tfi", self.Pi[lo:hi], Xw)
        an = a / np.sqrt(N)
        g = np.maximum(np.real(np.einsum("i,fij,j->f", an.conj(), self.Pi[lo:hi], an)), 1e-3)
        pb = (np.abs(Yw @ an.conj()) ** 2).mean(0) / g             # per bin, noise mean 1
        cs = np.concatenate([[0], np.cumsum(pb)])
        n = len(win)
        bestJ, e0, e1 = -1, f0, f1
        for s in range(lo, f1):
            for e in range(s + 1, hi + 1):
                m = (cs[e - lo] - cs[s - lo]) / (e - s)
                Jv = glrt_j(m, n * (e - s))
                if Jv > bestJ:
                    bestJ, e0, e1 = Jv, s, e
        # power per element: a^H R a = p |a^H Pi a|^2 + a^H Pi a
        apa = np.real(a.conj() @ Pi @ a)
        p = max((np.real(a.conj() @ R @ a) - apa) / max(apa, 1e-3) ** 2, 0.0)
        az, el = uv_to_azel(u, v)
        # the same direction already tracked next to this band: extend that track instead of a new one
        for t in self.tracks:
            if t["alive"] and np.hypot(t["u"] - u, t["v"] - v) < 0.1 and t["f0"] <= e1 and t["f1"] >= e0:
                old = range(t["f0"], t["f1"])
                t["f0"], t["f1"] = min(t["f0"], e0), max(t["f1"], e1)
                for f in range(t["f0"], t["f1"]):
                    if f not in old and len(self.nulls[f]) < self.prm.max_tracks_bin:
                        self.nulls[f].append(t["id"])
                        self._rebuild_pi(f)
                self._recompute_history(np.arange(t["f0"], t["f1"]))
                self.p0[:, f0:f1, b] = np.minimum(self.p0[:, f0:f1, b], 1.0)
                return
        tid = len(self.tracks)
        self.tracks.append(dict(id=tid, u=u, v=v, az=az, el=el, a=a, p=p, f0=e0, f1=e1,
                                k_start=self.k - n + 1, k_found=self.k, alive=True, level=j))
        for f in range(e0, e1):
            if len(self.nulls[f]) < self.prm.max_tracks_bin:
                self.nulls[f].append(tid)
                self._rebuild_pi(f)
        self._recompute_history(np.arange(e0, e1))
        self.p0[:, f0:f1, b] = np.minimum(self.p0[:, f0:f1, b], 1.0)  # do not re-trigger the same cell now

    def _end_tests(self):
        for t in self.tracks:
            W = max(self.prm.end_window, 2 ** t["level"])   # as long as it took to find it
            if not t["alive"] or self.k - t["k_found"] < W:
                continue
            win = [(self.k - i) % self.depth for i in range(W)]
            fs = np.arange(t["f0"], t["f1"])
            an = t["a"] / np.sqrt(N)
            # power at its direction with the OTHER tracks projected out, normalized so noise has mean 1
            Xw = self.ring[win][:, fs]                                  # (W, nf, N)
            pw, gs = [], []
            for i, f in enumerate(fs):
                A = [self.tracks[o]["a"] for o in self.nulls[f] if o != t["id"] and self.tracks[o]["alive"]]
                Po = np.eye(N) - (np.stack(A, 1) @ np.linalg.pinv(np.stack(A, 1)) if A else 0)
                w = Po @ an
                g = max(np.real(an.conj() @ w), 1e-3)
                pw.append(np.abs(Xw[:, i] @ w.conj()) ** 2 / g)
                gs.append(g)
            pw, g = np.mean(pw), np.mean(gs)
            if pw < 1 + N * t["p"] * g / 4:
                t["alive"] = False
                t["k_end"] = self.k
                for f in fs:
                    if t["id"] in self.nulls[f]:
                        self.nulls[f].remove(t["id"])
                        self._rebuild_pi(f)


# ------------------------------------------------------------------------------------------
def b1_stream(hist, k, T, w, thr):
    """B1 over time: the sample covariance pooled over the last T frames and +-w bins, then grid deflation
    with NNLS powers (largescale.deflate_cov), per bin, at frame k. Returns Qhat (n_fft, N, N)."""
    import largescale as ls
    Xs = np.stack([hist[(k - i) % len(hist)] for i in range(min(T, k + 1))])   # (T, n_fft, N)
    R = np.einsum("tfi,tfj->fij", Xs, Xs.conj()) / len(Xs)
    n = R.shape[0]
    c = np.cumsum(np.concatenate([np.zeros((1, N, N)), R]), axis=0)
    lo, hi = np.clip(np.arange(n) - w, 0, n), np.clip(np.arange(n) + w + 1, 0, n)
    Rp = (c[hi] - c[lo]) / (hi - lo)[:, None, None]
    Qh = np.broadcast_to(np.eye(N, dtype=complex), (n, N, N)).copy()
    for f in range(n):
        for az, el, p in ls.deflate_cov(Rp[f], thr, 4):
            a = ts.steering(az, el, NH, NV)
            Qh[f] += p * np.outer(a, a.conj())
    return Qh


def run_scene(seed, tmax=20e-3, score_every=8, prm=Params(), b1=((8, 2, 4.0), (32, 2, 4.0)), b1_every=32,
              data="flat"):
    """data: "flat" -- each emitter's energy put straight into its bins (scaled by the fraction of each bin
    and frame its nominal band and interval cover), as in check 5; "rect" or "hann" -- the time-domain
    waveforms of tfscene.render through the receiver's FFT with that window. The truth is nominal either way."""
    if "--no-b1" in sys.argv:
        b1 = ()
    cfg = ts.SceneConfig(tmax=tmax, window="rect" if data == "flat" else data)
    rng = np.random.default_rng(seed)
    sc = ts.gen_scene(cfg, rng)
    n_fft, K = cfg.n_fft, cfg.n_frames
    fr = (np.arange(n_fft) - n_fft // 2) * cfg.fs / n_fft
    U, Ql = [], []
    for e, p in zip(sc.emitters.itertuples(), sc.paths):
        bins = np.arange(e.f0, e.f1)
        A = ts.steering(p["phi"], p["eps"], NH, NV)
        U.append((np.exp(-2j * np.pi * fr[bins, None] * p["tau"][None, :]) * p["alpha"][None, :]) @ A)
        Ql.append(np.einsum("p,pi,pj->ij", p["pw"], A, A.conj()))
    K0, K1 = sc.emitters.k0.to_numpy(int), sc.emitters.k1.to_numpy(int)
    F0, F1 = sc.emitters.f0.to_numpy(int), sc.emitters.f1.to_numpy(int)
    AZ, EL = sc.emitters.az.to_numpy(float), sc.emitters.el.to_numpy(float)
    TC, FC = [], []                      # nominal coverage of each emitter's frames and bins
    for j in range(len(sc.emitters)):
        k, tc, f, fcv = ts.coverage(sc, j)
        TC.append(dict(zip(k, tc)))
        FC.append(fcv)
    frames = ts.render(sc, np.random.default_rng(seed + 1000)) if data != "flat" else None
    det = Detector(n_fft, prm)
    hist = np.zeros((32, n_fft, N), complex)
    s_b1 = {c: 0.0 for c in b1}
    s_alg_b, s_nil_b = 0.0, 0.0
    eye = np.broadcast_to(np.eye(N, dtype=complex), (n_fft, N, N))
    s_alg = s_nil = 0.0
    first_hit = {}
    for k in range(K):
        act = np.flatnonzero((K0 <= k) & (K1 > k))
        if frames is None:
            X = (rng.standard_normal((n_fft, N)) + 1j * rng.standard_normal((n_fft, N))) / np.sqrt(2)
            for j in act:
                nb = F1[j] - F0[j]
                s = (rng.standard_normal(nb) + 1j * rng.standard_normal(nb)) / np.sqrt(2)
                X[F0[j]:F1[j]] += (s * np.sqrt(TC[j][k] * FC[j]))[:, None] * U[j]
        else:
            _, X = next(frames)
        tracks = det.step(X)
        hist[k % len(hist)] = X
        # delay: first track within 10 deg of the strongest path and overlapping the band
        for j in act:
            if j in first_hit:
                continue
            ue, ve = azel_to_uv(np.deg2rad(AZ[j]), np.deg2rad(EL[j]))
            for t in tracks:
                if t["f0"] < F1[j] and t["f1"] > F0[j] and np.hypot(t["u"] - ue, t["v"] - ve) < 0.17:
                    first_hit[j] = k
                    break
        if k % score_every == 0:
            Q = eye.copy()
            for j in act:
                Q[F0[j]:F1[j]] += (TC[j][k] * FC[j])[:, None, None] * Ql[j]
            Qh = eye.copy()
            for t in tracks:
                Qh[t["f0"]:t["f1"]] += t["p"] * np.outer(t["a"], t["a"].conj())
            def d1(Qx):
                lam = np.clip(np.linalg.eigvals(np.linalg.solve(Q, Qx)).real, 1e-12, None)
                return np.abs(np.log(lam)).sum()
            va, vn = d1(Qh), d1(eye)
            s_alg += va
            s_nil += vn
            if b1 and k % b1_every == 0:     # B1 is slow in Python: scored on a subset of the frames
                s_alg_b += va
                s_nil_b += vn
                for c in b1:
                    s_b1[c] += d1(b1_stream(hist, k, *c))
    em = sc.emitters.copy()
    em["delay_frames"] = [first_hit[j] - K0[j] if j in first_hit else np.nan for j in range(len(em))]
    return dict(d1=s_alg / s_nil, d1_sub=s_alg_b / max(s_nil_b, 1e-12),
                b1={c: v / max(s_nil_b, 1e-12) for c, v in s_b1.items()}, n_tracks=len(det.tracks), emitters=em, n_frames=K)


if __name__ == "__main__":
    import time
    import pandas as pd
    args = sys.argv[1:]
    seeds = [int(s) for s in args if not s.startswith("--")] or [1, 2, 3]
    modes = next((a.split("=")[1] for a in args if a.startswith("--data=")), "flat").split(",")
    for data in modes:
        allem, rows = [], []
        for sd in seeds:
            t0 = time.time()
            r = run_scene(sd, data=data)
            em = r["emitters"]
            allem.append(em)
            rows.append(dict(data=data, seed=sd, d1=r["d1"], d1_on_B1_frames=r["d1_sub"],
                             **{f"B1_T{c[0]}": v for c, v in r["b1"].items()}, emitters=len(em),
                             tracks=r["n_tracks"], found=np.isfinite(em.delay_frames).mean(),
                             secs=round(time.time() - t0)))
        df = pd.DataFrame(rows)
        print(df.round(3).to_string(index=False))
        print(f"{data}: mean d1 {df.d1.mean():.3f}" + "".join(
            f", mean {c} {df[c].mean():.3f}" for c in df.columns if c.startswith("B1_")))
        em = pd.concat(allem)
        em["band_snr_db"] = em.inr_db + 10 * np.log10(N * (em.f1 - em.f0))
        em["snr_bin"] = pd.cut(em.band_snr_db, [-40, 10, 20, 30, 70])
        g = em.groupby("snr_bin", observed=True).agg(
            n=("delay_frames", "size"), found=("delay_frames", lambda x: np.isfinite(x).mean()),
            delay_p50=("delay_frames", "median"),
            delay_p90=("delay_frames", lambda x: np.nanpercentile(x, 90) if np.isfinite(x).any() else np.nan))
        print(g.round(2).to_string())
