"""sense_policy.py -- policies on the sensing workload (bench/sensing.py), untimed, scored on every cell.

Our reference design's side.  A symbol is 35.7 us; at 250 MHz and 16 complex MACs a cycle that is about 140k
MACs -- three or four full searches, or a few dozen tracks -- so a policy estimates only a few intervals each
symbol and holds the rest.

**Uniform, round robin.**  The 273 RBs in ``B`` equal intervals.  Every symbol each interval's running average is
updated, ``R = w Prev + (1 - w) C`` with ``C`` the mean of its RBs' raw covariances (12 snapshots an RB), and
``L_eff`` with it; ``E`` intervals a symbol, in turn, are estimated -- cold, or with ``warm`` from their last
model -- and published one symbol later.  Each interval is refreshed every ``B / E`` symbols.

    python -m examples.cov_nomp.sense_policy [--symbols=1200] [--scene=denver]
"""
from __future__ import annotations

import itertools
import sys
from multiprocessing import Pool

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import sensing as se
from examples.cov_nomp.bench.scorer import model_cov

N = g.N
EST = g.Nomp()
WARMUP = 200


def collect_best(cfg: se.SenseConfig, n_sym: int, seed: int = 1, processes: int = 2) -> dict:
    """The best fit's d1 for every distinct truth in the run (the scorer's cache, filled once)."""
    st = se.SenseStream(cfg, seed)
    todo = {}
    for s in range(n_sym):
        _R, Q, keys = st.step()
        if s < WARMUP:
            continue
        for rb, k in keys:
            if k and (rb, k) not in todo:
                todo[(rb, k)] = Q[rb]
    with Pool(processes) as pool:
        out = pool.map(_best_one, list(todo.values()), chunksize=32)
    return dict(zip([(rb, k) for rb, k in todo], out))


def _best_one(Q):
    r = g.Nomp(g.Params(newton_max=20, refine_rounds=3, refine_newton=5)).run(Q, 10 ** 6, thr=1e-6)
    return g.log_eig_dist(Q, r.Q())[0]


def run_uniform(args):
    cfg, n_sym, B, w, E, warm, d, best = args
    st = se.SenseStream(cfg, 1)
    edges = np.linspace(0, se.N_RB, B + 1).round().astype(int)
    width = np.diff(edges)
    Ravg = [None] * B
    Leff = [0.0] * B
    model = [None] * B                          # the interval's latest estimate
    pubs = [[] for _ in range(B)]               # (time published, model)
    scorer = se.SenseScorer()
    scorer._best = best
    work, nxt = 0.0, 0
    for s in range(n_sym):
        R, Q, keys = st.step()
        # 1. averages
        for b in range(B):
            C = R[edges[b]:edges[b + 1]].astype(complex).mean(0)
            Lc = se.SC * width[b]
            if Ravg[b] is None or w == 0:
                Ravg[b], Leff[b] = C, Lc
            else:
                Ravg[b] = w * Ravg[b] + (1 - w) * C
                Leff[b] = 1.0 / (w ** 2 / Leff[b] + (1 - w) ** 2 / Lc)
        # 2. E estimates, in turn
        for _ in range(E):
            b = nxt % B
            nxt += 1
            init = model[b] if warm and model[b] is not None else None
            r = EST.run(Ravg[b], max(1, int(round(Leff[b]))), init=init)
            model[b] = (r.u, r.v, r.p)
            pubs[b].append((s + 2, model[b]))   # data of symbol s lands at s + 1; published a symbol later
            if s >= WARMUP:
                work += r.work.ring_macs()
        # 3. score: the use of symbol s is at the end of symbol s - d, time s - d + 1
        if s < WARMUP:
            continue
        t_use = s - d + 1
        Qh = np.empty_like(Q)
        for b in range(B):
            m = None
            for t, mm in pubs[b]:
                if t <= t_use:
                    m = mm
            pubs[b] = [p for p in pubs[b] if p[0] > t_use or p[1] is m]
            Qh[edges[b]:edges[b + 1]] = model_cov(*m) if m is not None and len(m[0]) else np.eye(N)
        scorer.add(Q, [(rb, (rb, k)) for rb, k in keys], Qh)
    return dict(B=B, w=w, E=E, warm=warm, d=d, regret=scorer.regret, floor=scorer.floor / scorer.den,
                kmac=work / (n_sym - WARMUP) / 1e3, p90=float(np.quantile(scorer.tail, 0.9)))


def out_score(R, L, model) -> float:
    """The deviance of the power outside the model's directions against white noise of free level, per its one
    degree of freedom: large when a direction is missing."""
    u, v, _p = model
    k = len(u)
    tr = float(np.real(np.trace(R)))
    if k:
        A = g.steer(np.asarray(u), np.asarray(v)).reshape(-1, N)
        U, _ = np.linalg.qr(A.T)
        e = tr - float(np.real(np.trace(U.conj().T @ R @ U)))
    else:
        e = tr
    rho = max(e / (N - k), 1e-9)
    return L * (N - k) * (rho - 1 - np.log(rho))


def run_scored(args):
    """Scored: every symbol each interval's new data is scored against its model (the cheap two-block deviance
    of policy.score_rbs on the interval's mean covariance, ~1,000 MACs an interval); a score over ``t_reset``
    restarts its average (the old data no longer describes it).  The ``E`` estimates a symbol go to the
    intervals scoring highest, plus their age over ``age_scale`` -- so a change is re-estimated at once and a
    quiet interval still now and then."""
    from examples.cov_nomp.policy import score_macs, score_rbs
    cfg, n_sym, B, w, E, warm, t_reset, age_scale, d, best = args[:10]
    t_search = args[10] if len(args) > 10 else 4.0
    record = args[11] if len(args) > 11 else False
    jobs = []
    st = se.SenseStream(cfg, 1)
    edges = np.linspace(0, se.N_RB, B + 1).round().astype(int)
    width = np.diff(edges)
    Ravg, Leff = [None] * B, [0.0] * B
    model = [None] * B
    age = np.zeros(B)
    pubs = [[] for _ in range(B)]
    ds = list(d) if isinstance(d, (list, tuple)) else [d]
    scorers = {dd: se.SenseScorer() for dd in ds}
    for sc in scorers.values():
        sc._best = best
    work, resets = 0.0, 0
    for s in range(n_sym):
        R, Q, keys = st.step()
        z = np.zeros(B)
        for b in range(B):
            C = R[edges[b]:edges[b + 1]].astype(complex).mean(0)
            Lc = se.SC * width[b]
            m = model[b] if model[b] is not None else (np.zeros(0), np.zeros(0), np.zeros(0))
            z[b] = score_rbs(C[None], Lc, m)[0]
            if s >= WARMUP:
                work += score_macs(len(m[0]))
            if Ravg[b] is None or w == 0 or z[b] > t_reset:
                Ravg[b], Leff[b] = C, Lc
                resets += z[b] > t_reset and s >= WARMUP
            else:
                Ravg[b] = w * Ravg[b] + (1 - w) * C
                Leff[b] = 1.0 / (w ** 2 / Leff[b] + (1 - w) ** 2 / Lc)
        age += 1
        for b in np.argsort(-(z + age / age_scale))[:E]:
            init = model[b] if warm and model[b] is not None else None
            search = True
            if warm == "auto" and init is not None and len(init[0]):
                # search only if the power outside the model is more than noise: else track (no R G, no grid)
                search = out_score(Ravg[b], Leff[b], init) > t_search
            r = EST.run(Ravg[b], max(1, int(round(Leff[b]))), init=init, search=search)
            if record and s >= WARMUP:
                jobs.append((s, Ravg[b].copy(), max(1, int(round(Leff[b]))), r))
            model[b] = (r.u, r.v, r.p)
            age[b] = 0
            pubs[b].append((s + 2, model[b]))
            if s >= WARMUP:
                work += r.work.ring_macs()
        if s < WARMUP:
            continue
        for dd, scorer in scorers.items():
            t_use = s - dd + 1
            Qh = np.empty_like(Q)
            for b in range(B):
                m = None
                for t, mm in pubs[b]:
                    if t <= t_use:
                        m = mm
                Qh[edges[b]:edges[b + 1]] = model_cov(*m) if m is not None and len(m[0]) else np.eye(N)
            scorer.add(Q, [(rb, (rb, k)) for rb, k in keys], Qh)
        t_min = s - max(ds) + 1                                   # what no later use can need
        for b in range(B):
            keep = [p for p in pubs[b] if p[0] > t_min]
            older = [p for p in pubs[b] if p[0] <= t_min]
            pubs[b] = older[-1:] + keep

    n = n_sym - WARMUP
    sc0 = scorers[ds[0]]
    return dict(B=B, w=w, E=E, warm=warm, t_reset=t_reset, age_scale=age_scale, d=d, regret=sc0.regret,
                floor=sc0.floor / sc0.den, kmac=work / n / 1e3, p90=float(np.quantile(sc0.tail, 0.9)),
                resets=resets / n / B, by_d={dd: sc.regret for dd, sc in scorers.items()}, jobs=jobs)


def main():
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    n_sym = int(args.get("symbols", 1200))
    cfg = se.SenseConfig(scene=args.get("scene", "denver"))
    best = collect_best(cfg, n_sym)
    print(f"{cfg.scene}: {cfg.n_bursty} bursty emitters, {cfg.n_masts} masts; {n_sym} symbols, scored from {WARMUP}; "
          f"{len(best)} distinct truths; published a symbol after the data; deadline d=0")
    grid = [(B, w, E, warm) for B, E in ((16, 2), (16, 8), (64, 2), (64, 8)) for w in (0.0, 0.9, 0.97, 0.99)
            for warm in (False, True)]
    jobs = [(cfg, n_sym, B, w, E, warm, 0, best) for B, w, E, warm in grid]
    print(f"{'B':>3} {'E':>2} {'every':>5} {'w':>5} {'warm':>5} | {'kMAC/sym':>8} | {'regret':>6} {'p90':>6}")
    if args.get("policy", "uniform") == "scored":
        grid = [(B, w, E, warm, tr, ag) for B, E in ((64, 2), (64, 8), (128, 8)) for w in (0.0, 0.9, 0.97)
                for warm in (False, True) for tr, ag in ((4.0, 32.0), (10.0, 32.0))]
        jobs = [(cfg, n_sym, B, w, E, warm, tr, ag, 0, best) for B, w, E, warm, tr, ag in grid]
        print(f"{'B':>3} {'E':>2} {'w':>5} {'warm':>5} {'reset':>5} {'age':>4} | {'kMAC/sym':>8} | {'regret':>6} "
              f"{'p90':>6} | resets/ival/sym")
        with Pool(2) as pool:
            for r in pool.imap(run_scored, jobs):
                print(f"{r['B']:>3} {r['E']:>2} {r['w']:>5.2f} {str(r['warm']):>5} {r['t_reset']:>5.1f} "
                      f"{r['age_scale']:>4.0f} | {r['kmac']:8.0f} | {r['regret']:6.3f} {r['p90']:6.3f} | "
                      f"{r['resets']:.3f}", flush=True)
        return
    with Pool(2) as pool:
        for r in pool.imap(run_uniform, jobs):
            print(f"{r['B']:>3} {r['E']:>2} {r['B'] // r['E']:>5} {r['w']:>5.2f} {str(r['warm']):>5} | "
                  f"{r['kmac']:8.0f} | {r['regret']:6.3f} {r['p90']:6.3f}   (floor {r['floor']:.3f})", flush=True)


if __name__ == "__main__":
    main()
