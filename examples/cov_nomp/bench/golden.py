"""Golden (floating-point) non-coherent Newtonized OMP: a few directions and powers from a spatial covariance.

The model. A 4 x 4 array (element (m, n) at half-wavelength spacing, m along the row) and the parametric
covariance Q(theta) = I + sum_k p_k a(u_k, v_k) a(u_k, v_k)^H, a(u, v)[n*4 + m] = exp(j pi (m u + n v)),
u = cos(el) sin(az), v = sin(el), the noise of unit power per element. The data: a sample covariance R
over L snapshots. The log-likelihood is -L [log det Q + tr(Q^-1 R)].

One more direction. With the model so far Q0, W = Q0^-1 and M = W R W, adding p a a^H changes the
log-likelihood by L [x - 1 - ln x] at the best power, x(a) = (a^H M a) / (a^H W a), p = (a^H M a - a^H W a)
/ (a^H W a)^2: the one-sided GLRT of Kim, Rasteh, Rangan and Choi, now in direction. So:

1. detect: x on a coarse grid of (u, v); stop if the largest J = L (x - 1 - ln x) is under a threshold
   (the Gamma(L) tail at a false-alarm budget per job, union-bounded over the grid);
2. refine: Newton steps on (u, v) maximizing x (Mamandipoor, Ramasamy and Madhow's Newtonized OMP, on
   the covariance), the steering vector and its derivatives in closed form;
3. feedback: cyclic refinement -- each earlier direction re-refined, and its power re-fitted, against the
   model of all the others;
4. repeat until K_max directions or the threshold stops it.

Work is counted per job (complex multiply-accumulates, Newton steps, grid evaluations) for the workload model.

    python -m examples.cov_nomp.bench.golden [--slots=100] [--seed=1] [--scene=denver|munich] [--kmax=3]
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.special import gammaincinv

NH = NV = 4
N = NH * NV
MI = np.tile(np.arange(NH), NV).astype(float)     # column index m of each element
NI = np.repeat(np.arange(NV), NH).astype(float)   # row index n


def steer(u, v):
    """a(u, v): (..., 16). In hardware: two CORDIC rotations exp(j pi u), exp(j pi v), then their powers and
    the 4 x 4 outer product (16 complex multiplies)."""
    u, v = np.asarray(u, float), np.asarray(v, float)
    return np.exp(1j * np.pi * (MI * u[..., None] + NI * v[..., None]))


def uv_to_azel(u, v):
    el = np.arcsin(np.clip(v, -1, 1))
    return np.arcsin(np.clip(u / np.cos(el), -1, 1)), el


@dataclass
class Params:
    k_max: int = 3
    grid_u: int = 16                 #: coarse grid points in u over u_range
    grid_v: int = 8                  #: and in v over v_range
    u_range: tuple = (-0.9, 0.9)     #: the sector's +-60 degrees and a margin
    v_range: tuple = (-0.42, 0.06)   #: elevations of about -25 to +3 degrees
    pfa: float = 1e-2                #: false-alarm budget per job (one spurious direction)
    newton_max: int = 6              #: Newton steps at most, a direction a refinement
    newton_tol: float = 1e-4         #: stop when the step in (u, v) is under this
    refine_rounds: int = 1           #: cyclic refinement rounds after each new direction
    refine_newton: int = 2           #: Newton steps per direction per round
    warm_newton: int = 3             #: Newton steps per direction of a warm start
    warm_swap: bool = True           #: a warm start at k_max searches once more and keeps the k_max strongest


@dataclass
class Work:
    cmac: int = 0                    #: complex multiply-accumulates
    grid_evals: int = 0
    newton_steps: int = 0
    steer_evals: int = 0             #: steering-vector evaluations (CORDIC pairs)
    inversions: int = 0              #: model updates (W, M)
    directions: int = 0
    warm: int = 0                    #: 1 if warm-started

    def ring_macs(self, grid: int = 128) -> float:
        """Approximate complex MACs of the ring's algebra (architecture.md, *The rate check*): ``R G`` once if
        the grid is searched at all, about 5,100 a grid pass and 930 a Newton step (a model of one other
        direction).  The golden's own ``cmac`` counts its dense algebra, several times more."""
        passes = self.grid_evals / grid
        return 32_768 * (passes > 0) + 5_100 * passes + 930 * self.newton_steps


@dataclass
class Result:
    u: np.ndarray
    v: np.ndarray
    p: np.ndarray
    work: Work = field(default_factory=Work)

    def Q(self) -> np.ndarray:
        A = steer(self.u, self.v)
        return np.eye(N, dtype=complex) + (A.T * self.p) @ A.conj()


class Nomp:
    def __init__(self, prm: Params = Params()):
        self.prm = prm
        gu = np.linspace(*prm.u_range, prm.grid_u)
        gv = np.linspace(*prm.v_range, prm.grid_v)
        GU, GV = np.meshgrid(gu, gv, indexing="ij")
        self.gu, self.gv = GU.ravel(), GV.ravel()
        self.G = steer(self.gu, self.gv)                         # (D, 16), computed once
        self._thr = {}

    def threshold(self, L: int) -> float:
        """J threshold: x under noise alone is the mean of L unit exponentials (Gamma(L)/L) for a fixed
        direction; union-bounded over the grid."""
        if L not in self._thr:
            D = len(self.gu)
            x = gammaincinv(L, 1 - self.prm.pfa / D) / L
            self._thr[L] = L * (x - 1 - np.log(x))
        return self._thr[L]

    # the model ------------------------------------------------------------------------------------
    @staticmethod
    def _model(R, A, p, w: Work):
        """W = Q0^-1 and M = W R W for the model I + A diag(p) A^H (A: (k, 16))."""
        w.inversions += 1
        if len(p) == 0:
            return np.eye(N, dtype=complex), R
        Q0 = np.eye(N, dtype=complex) + (A.T * p) @ A.conj()
        W = np.linalg.inv(Q0)
        # Woodbury would cost about 16*16*k for W; R W and W (R W): two 16 x 16 x 16 products
        w.cmac += N * N * len(p) + 2 * N ** 3
        return W, W @ R @ W

    @staticmethod
    def _x_and_power(a, W, M):
        num = np.real(a.conj() @ M @ a)
        den = np.real(a.conj() @ W @ a)
        return num / den, (num - den) / den ** 2

    def _others(self, R, us, vs, ps, q, w: Work):
        others = [t for t in range(len(us)) if t != q]
        A = steer(np.array(us)[others], np.array(vs)[others]).reshape(-1, N)
        return self._model(R, A, np.array(ps)[others], w)

    def _newton(self, u, v, W, M, steps, w: Work):
        """Maximize x(u, v) = n / d, n = a^H M a, d = a^H W a, by up to *steps* Newton steps
        (:meth:`_newton_step`), stopping once a step is under ``newton_tol``."""
        for _ in range(steps):
            u, v, done = self._newton_step(u, v, W, M, w)
            if done:
                break
        return u, v

    def _newton_step(self, u, v, W, M, w: Work):
        """One Newton step (gradient ascent where the Hessian is not negative definite): a and its first
        and second derivatives (elementwise products by the element indices), M a, M a_u, M a_v, W a, W a_u,
        W a_v -- six 16 x 16 matrix-vector products.  Returns ``(u, v, converged)``."""
        a = steer(u, v)
        au, av = 1j * np.pi * MI * a, 1j * np.pi * NI * a
        auu, avv, auv = -(np.pi * MI) ** 2 * a, -(np.pi * NI) ** 2 * a, -(np.pi ** 2) * MI * NI * a
        w.steer_evals += 1
        w.newton_steps += 1
        w.cmac += 6 * N * N + 12 * N
        out = []
        for B in (M, W):
            Ba, Bau, Bav = B @ a, B @ au, B @ av
            f = np.real(a.conj() @ Ba)
            g = np.array([2 * np.real(au.conj() @ Ba), 2 * np.real(av.conj() @ Ba)])
            H = np.array([[2 * np.real(auu.conj() @ Ba + au.conj() @ Bau), 2 * np.real(auv.conj() @ Ba + au.conj() @ Bav)],
                          [0.0, 2 * np.real(avv.conj() @ Ba + av.conj() @ Bav)]])
            H[1, 0] = H[0, 1]
            out.append((f, g, H))
        (n, gn, Hn), (d, gd, Hd) = out
        x = n / d
        g = (gn - x * gd) / d
        H = (Hn - x * Hd - np.outer(g, gd) - np.outer(gd, g)) / d
        if np.all(np.linalg.eigvalsh(H) < 0):
            step = -np.linalg.solve(H, g)
        else:
            step = 0.01 * g / max(np.linalg.norm(g), 1e-12)
        step = np.clip(step, -0.1, 0.1)
        u, v = float(np.clip(u + step[0], -1, 1)), float(np.clip(v + step[1], -1, 1))
        return u, v, bool(np.hypot(*step) < self.prm.newton_tol)

    # the estimator ------------------------------------------------------------------------------------
    def run(self, R: np.ndarray, L: int, k_max: int | None = None, thr: float | None = None,
            init=None, search: bool = True) -> Result:
        """The N-OMP on ``R`` (``L`` snapshots).  *init* ``(u, v, p)``: a warm start -- the given directions
        refined first (``warm_newton`` steps each against the others, their powers refitted), any whose
        likelihood gain against the others falls under the threshold dropped, weakest first; then, with
        *search*, the grid search for more as usual.  ``search=False`` only tracks the given directions."""
        prm = self.prm
        k_max = prm.k_max if k_max is None else k_max
        thr = self.threshold(L) if thr is None else thr
        w = Work()
        us, vs, ps = [], [], []
        if init is not None and len(np.atleast_1d(init[0])):
            us, vs, ps = (list(np.atleast_1d(np.asarray(x, float))[:k_max]) for x in init)
            for q in range(len(us)):
                Wq, Mq = self._others(R, us, vs, ps, q, w)
                us[q], vs[q] = self._newton(us[q], vs[q], Wq, Mq, prm.warm_newton, w)
                _, ps[q] = self._x_and_power(steer(us[q], vs[q]), Wq, Mq)
                ps[q] = max(ps[q], 0.0)
            while us:                                              # prune what no longer earns its place
                gains = []
                for q in range(len(us)):
                    Wq, Mq = self._others(R, us, vs, ps, q, w)
                    x, _ = self._x_and_power(steer(us[q], vs[q]), Wq, Mq)
                    gains.append(L * (max(x, 1) - 1 - np.log(max(x, 1))))
                q = int(np.argmin(gains))
                if gains[q] >= thr:
                    break
                del us[q], vs[q], ps[q]
            w.warm = 1
        W, M = self._model(R, steer(np.array(us), np.array(vs)).reshape(-1, N), np.array(ps), w)
        # a warm start full to k_max still searches once more: a new direction may outweigh an old one
        k_lim = k_max + 1 if (init is not None and len(us) >= k_max and prm.warm_swap) else k_max
        while search and len(us) < k_lim:
            # 1. detect on the coarse grid
            GW = self.G.conj()
            num = np.real(np.einsum("di,ij,dj->d", GW, M, self.G))
            den = np.real(np.einsum("di,ij,dj->d", GW, W, self.G))
            w.grid_evals += len(self.gu)
            w.cmac += len(self.gu) * 2 * (N * N + N)
            x = num / den
            J = L * (np.maximum(x, 1) - 1 - np.log(np.maximum(x, 1)))
            i = int(np.argmax(J))
            if J[i] < thr:
                break
            # 2. refine
            u, v = self._newton(self.gu[i], self.gv[i], W, M, prm.newton_max, w)
            us.append(u)
            vs.append(v)
            ps.append(0.0)
            # 3. powers of all, then cyclic refinement of each against the others
            for r in range(prm.refine_rounds + 1):
                for q in range(len(us)):
                    others = [t for t in range(len(us)) if t != q]
                    A = steer(np.array(us)[others], np.array(vs)[others])
                    Wq, Mq = self._model(R, A, np.array(ps)[others], w)
                    if r > 0 or q < len(us) - 1:
                        us[q], vs[q] = self._newton(us[q], vs[q], Wq, Mq, prm.refine_newton, w)
                    _, ps[q] = self._x_and_power(steer(us[q], vs[q]), Wq, Mq)
                    ps[q] = max(ps[q], 0.0)
                    w.cmac += 2 * (N * N + N)
            W, M = self._model(R, steer(np.array(us), np.array(vs)), np.array(ps), w)
        while len(us) > k_max:                                     # the swap: drop the weakest, refit
            gains = []
            for q in range(len(us)):
                Wq, Mq = self._others(R, us, vs, ps, q, w)
                x, _ = self._x_and_power(steer(us[q], vs[q]), Wq, Mq)
                gains.append(L * (max(x, 1) - 1 - np.log(max(x, 1))))
            q = int(np.argmin(gains))
            del us[q], vs[q], ps[q]
            for q in range(len(us)):
                Wq, Mq = self._others(R, us, vs, ps, q, w)
                _, ps[q] = self._x_and_power(steer(us[q], vs[q]), Wq, Mq)
                ps[q] = max(ps[q], 0.0)
        w.directions = len(us)
        return Result(np.array(us), np.array(vs), np.array(ps), w)


def log_eig_dist(Q, Qh):
    lam = np.clip(np.linalg.eigvals(np.linalg.solve(Q, Qh)).real, 1e-12, None)
    ll = np.log(lam)
    return np.abs(ll).sum(), (ll ** 2).sum()


if __name__ == "__main__":
    import time
    import pandas as pd
    from examples.cov_nomp.bench import workload as nj

    args = sys.argv[1:]
    n_slots = int(next((a.split("=")[1] for a in args if a.startswith("--slots=")), 100))
    seed = int(next((a.split("=")[1] for a in args if a.startswith("--seed=")), 1))
    scene = next((a.split("=")[1] for a in args if a.startswith("--scene=")), "denver")
    kmax = int(next((a.split("=")[1] for a in args if a.startswith("--kmax=")), 3))
    cfg = nj.NrConfig(scene=scene)
    ues, slots, jobs = nj.generate(cfg, n_slots, seed)
    L = cfg.sb_rbs * nj.SC * nj.SYM
    est = Nomp(Params(k_max=kmax))
    grid_only = Nomp(Params(k_max=kmax, newton_max=0, refine_rounds=0, refine_newton=0))
    rows = []
    t0 = time.time()
    for jb in jobs:
        rank = int((np.linalg.eigvalsh(jb.Q) - 1 > 0.1).sum())
        nil = log_eig_dist(jb.Q, np.eye(N))
        r = est.run(jb.R, L)
        g = grid_only.run(jb.R, L)
        # the best 3-path description of the truth itself: the same estimator on Q with a tiny threshold
        # and generous refinement (an approximation to the optimal K-path fit)
        best = Nomp(Params(newton_max=20, refine_rounds=3, refine_newton=5)).run(jb.Q, 10 ** 6, k_max=kmax, thr=1e-6)
        rows.append(dict(slot=jb.slot, rank=rank, n_int=len(jb.ues),
                         nil_d1=nil[0], nil_d2=nil[1],
                         nomp_d1=log_eig_dist(jb.Q, r.Q())[0], nomp_d2=log_eig_dist(jb.Q, r.Q())[1],
                         grid_d1=log_eig_dist(jb.Q, g.Q())[0], grid_d2=log_eig_dist(jb.Q, g.Q())[1],
                         bestK_d1=log_eig_dist(jb.Q, best.Q())[0], bestK_d2=log_eig_dist(jb.Q, best.Q())[1],
                         k=r.work.directions, newton=r.work.newton_steps, cmac=r.work.cmac,
                         grid=r.work.grid_evals, steer=r.work.steer_evals, inv=r.work.inversions))
    df = pd.DataFrame(rows)
    print(f"{len(jobs)} jobs over {n_slots} slots, L = {L}; {time.time() - t0:.0f} s")

    def norm(d):
        return pd.Series({c: d[f"{c}_d1"].sum() / d.nil_d1.sum() for c in ("nomp", "grid", "bestK")} |
                         {f"{c} (d2)": d[f"{c}_d2"].sum() / d.nil_d2.sum() for c in ("nomp", "grid", "bestK")} |
                         {"jobs": len(d)})
    print("\nnormalized distance to the truth (0 exact, 1 reporting nothing), d1 = sum|ln lambda|, d2 = sum ln^2:")
    cols = [norm(df).rename("all")] + [norm(d).rename(f"rank {k}") for k, d in df.groupby("rank") if k > 0]
    print(pd.concat(cols, axis=1).round(3).to_string())
    z = df[df["rank"] == 0]
    print(f"rank 0 (no interference): {len(z)} jobs, {int((z.k > 0).sum())} with a spurious direction")
    print("\ndirections found vs rank(Q - I):")
    print(pd.crosstab(df["rank"], df.k).to_string())
    print("\nwork per job:")
    print(df.groupby("k")[["newton", "steer", "grid", "inv", "cmac"]].describe().loc[:, (slice(None), ["mean", "max"])].round(0).to_string())
    ps = df.groupby("slot").cmac.sum()
    print(f"\nwork per slot (complex MACs): median {ps.median():.0f}, 90th {ps.quantile(0.9):.0f}, max {ps.max():.0f} "
          f"-> at 0.5 ms a slot, {ps.max() / 0.5e-3 / 250e6:.1f} complex MACs a cycle at 250 MHz for the worst slot")
