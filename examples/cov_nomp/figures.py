"""The figures of the cov_nomp pages, and the numbers they quote.

    python -m examples.cov_nomp.figures          # writes docs/examples/cov_nomp/images/*.png, prints the numbers

- workload_grid.png: 40 slots of the schedulers -- the neighbouring cells' allocations, our cell's used RBs
  and the jobs (its unused subbands);
- workload_stats.png: jobs per slot, and the rank of each job's interference covariance, per scene;
- regret_budget.png: the golden's regret (its distance to the truth less the best K-path fit's) against its
  iteration budget, per scene.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import workload as wl

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "examples" / "cov_nomp" / "images"
SCENES = ("denver", "munich")
BUDGETS = [("grid only", dict(newton_max=0, refine_rounds=0, refine_newton=0)),
           ("1 Newton step", dict(newton_max=1, refine_rounds=0, refine_newton=0)),
           ("2 Newton steps", dict(newton_max=2, refine_rounds=0, refine_newton=0)),
           ("6 steps + 1 refinement round", {}),
           ("6 steps + 3 refinement rounds", dict(refine_rounds=3, refine_newton=3))]


def grid_figure(seed=1, n_slots=40):
    import matplotlib.pyplot as plt
    cfg = wl.NrConfig()
    rng = np.random.default_rng(seed)
    ues = wl.make_ues(cfg, rng)
    slots = wl.schedule(cfg, ues, n_slots, rng)
    nb = np.full((n_slots, wl.N_RB), np.nan)
    own = np.zeros((n_slots, wl.N_RB))
    for sl in slots:
        for i, (r0, r1) in sl.alloc.items():
            nb[sl.k, r0:r1] = ues[i].cell
        own[sl.k] = sl.own_used
        for b in range(wl.N_RB // cfg.sb_rbs):
            r0, r1 = b * cfg.sb_rbs, (b + 1) * cfg.sb_rbs
            if not sl.own_used[r0:r1].any():
                own[sl.k, r0:r1] = 2
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.2), sharey=True, constrained_layout=True)
    ext = [0, wl.N_RB, n_slots, 0]
    ax[0].imshow(nb, aspect="auto", extent=ext, cmap="Set1", vmin=0, vmax=8, interpolation="nearest")
    ax[0].set_title("Neighbouring cells' allocations (a colour per cell)")
    from matplotlib.colors import ListedColormap
    ax[1].imshow(own, aspect="auto", extent=ext, cmap=ListedColormap(["#f4f4f4", "#9a9a9a", "#2b7bba"]),
                 vmin=0, vmax=2, interpolation="nearest")
    ax[1].set_title("Our cell: used RBs (grey), jobs = unused 4-RB subbands (blue)")
    for a in ax:
        a.set_xlabel("resource block")
    ax[0].set_ylabel("slot (0.5 ms)")
    fig.savefig(OUT / "workload_grid.png", dpi=120)


def stats(n_slots=200, seed=1):
    out = {}
    for sc in SCENES:
        cfg = wl.NrConfig(scene=sc)
        ues, slots, jobs = wl.generate(cfg, n_slots, seed)
        per_slot = np.bincount([j.slot for j in jobs], minlength=n_slots)
        rank = np.array([(np.linalg.eigvalsh(j.Q) - 1 > 0.1).sum() for j in jobs])
        n_int = np.array([len(j.ues) for j in jobs])
        out[sc] = dict(per_slot=per_slot, rank=rank, n_int=n_int, jobs=len(jobs),
                       paths=np.bincount([len(u.pw) for u in ues]))
    return out


def stats_figure(st):
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(12, 3.8), constrained_layout=True)
    for sc, c in zip(SCENES, ("C0", "C3")):
        ax[0].hist(st[sc]["per_slot"], bins=np.arange(0, 50, 2), alpha=0.5, color=c, label=sc.capitalize())
        h = np.bincount(st[sc]["rank"], minlength=7)[:7] / st[sc]["jobs"]
        ax[1].bar(np.arange(7) + (-0.2 if sc == "denver" else 0.2), h * 100, width=0.4, color=c, label=sc.capitalize())
    ax[0].set_xlabel("jobs in a slot")
    ax[0].set_ylabel("slots")
    ax[0].set_title("Jobs per slot (200 slots)")
    ax[1].set_xlabel("rank of Q - I (eigenvalues above 0.1)")
    ax[1].set_ylabel("% of jobs")
    ax[1].set_title("Directions a job holds")
    for a in ax:
        a.legend()
    fig.savefig(OUT / "workload_stats.png", dpi=120)


def regret(n_slots=40, seed=1):
    """Per scene and budget: mean regret per job (d1 less the best 3-path fit's, normalized by the empty
    report's total) and mean complex MACs per job."""
    res = {}
    for sc in SCENES:
        cfg = wl.NrConfig(scene=sc)
        _, _, jobs = wl.generate(cfg, n_slots, seed)
        L = cfg.sb_rbs * wl.SC * wl.SYM
        nil = sum(g.log_eig_dist(j.Q, np.eye(g.N))[0] for j in jobs)
        best = g.Nomp(g.Params(newton_max=20, refine_rounds=3, refine_newton=5))
        opt = [g.log_eig_dist(j.Q, best.run(j.Q, 10 ** 6, thr=1e-6).Q())[0] for j in jobs]
        res[sc] = {"opt": sum(opt) / nil, "nil_jobs": len(jobs)}
        for name, kw in BUDGETS:
            e = g.Nomp(g.Params(**kw))
            d = mac = 0.0
            for j, o in zip(jobs, opt):
                r = e.run(j.R, L)
                d += g.log_eig_dist(j.Q, r.Q())[0] - o
                mac += r.work.cmac
            res[sc][name] = (d / nil, mac / len(jobs))
    return res


def regret_figure(res):
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.5, 4.2), constrained_layout=True)
    for sc, c in zip(SCENES, ("C0", "C3")):
        x = [res[sc][n][1] / 1e3 for n, _ in BUDGETS]
        y = [res[sc][n][0] for n, _ in BUDGETS]
        ax.plot(x, y, "o-", color=c, label=f"{sc.capitalize()} (best 3-path fit: {res[sc]['opt']:.3f})")
        for (n, _), xi, yi in zip(BUDGETS, x, y):
            ax.annotate(n, (xi, yi), fontsize=7, xytext=(4, 4), textcoords="offset points")
    ax.set_xlabel("work per job (thousand complex MACs)")
    ax.set_ylabel("regret (normalized d1 above the best 3-path fit)")
    ax.set_yscale("log")
    ax.set_title("The golden's regret against its iteration budget, K_max = 3")
    ax.legend()
    fig.savefig(OUT / "regret_budget.png", dpi=120)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    grid_figure()
    st = stats()
    stats_figure(st)
    for sc in SCENES:
        s = st[sc]
        ps = s["per_slot"]
        print(f"{sc}: {s['jobs']} jobs; per slot median {np.median(ps):.0f}, 10-90th {np.percentile(ps, 10):.0f}-"
              f"{np.percentile(ps, 90):.0f}, max {ps.max()}; interferers 0..4 "
              f"{np.round(np.bincount(s['n_int'], minlength=5)[:5] / s['jobs'] * 100, 1)}; rank 0..5 "
              f"{np.round(np.bincount(s['rank'], minlength=6)[:6] / s['jobs'] * 100, 1)}; UEs by paths {s['paths'][1:]}")
    res = regret()
    regret_figure(res)
    for sc in SCENES:
        print(sc, f"best 3-path fit {res[sc]['opt']:.3f};",
              {n: (round(v[0], 3), round(v[1] / 1e3)) for n, v in res[sc].items() if n not in ("opt", "nil_jobs")})
