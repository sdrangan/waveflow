"""policy.py -- the replay's optimizer driven through the agents' service: the harness's gate.

The same TPE study as ``replay.run_study`` (``dse/replay_site.py``: the same space, sampler, seed,
constraints and objective), but every measurement is a call to ``examples/dse_cg/service.Service`` on the
replay backend (``table.py``'s tables), with one worker slot and each job waited for, so the service's tool
clock is the replay's serial clock. Agreement of the two -- the designs measured, the tool time before the
confirmation, the pick -- shows the service charges what the replay charges.
"""
from __future__ import annotations

import math
from pathlib import Path

from examples.aoa_detect.dse import replay, replay_site as rs
from examples.aoa_detect.dse.agent.adaptor import AoaSiteAdaptor
from examples.aoa_detect.dse.space import Design, resources
from examples.dse_cg.service import ReplayBackend, Service

G1 = Path(__file__).resolve().parent / "g1"


def service(arm: str, levels=rs.LEVELS_SITE, budget_s: float | None = None, k: int = 1,
            ledger: Path | None = None) -> Service:
    a = AoaSiteAdaptor()
    return Service(a, arm, {"levels": list(levels), "submit_rule": "synth", "max_error": 0.05,
                            "minimize": "t_delay_p99", "workload": None},
                   budget_s, k, ReplayBackend(a, G1), ledger)


def tpe_through_service(arm: str, level: float, seed: int, n_trials: int, blocks: int = 2000) -> dict:
    """*arm*: ``"rtl"`` (RTL on *blocks*) or ``"pysim"``. Returns the designs measured, the tool clock,
    the measured rows and the incumbent as ``replay.ranked`` orders them."""
    import warnings

    import optuna

    warnings.filterwarnings("ignore", category=FutureWarning, module="optuna")
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    svc = service("waveflow" if arm == "pysim" else "traditional")
    ad = svc.design
    measured: dict[str, dict] = {}

    def objective(trial) -> float:
        d = rs.canon(Design(**{k: trial.suggest_categorical(k, list(v)) for k, v in rs.SPACE_SITE.items()}))
        p = AoaSiteAdaptor.fill(ad, {"store": d.store, "n_banks": d.n_banks, "A": d.A, "n_search": d.n_search,
                                     "n_check": d.n_check, "R": d.R, "n_cred": d.n_cred,
                                     "catch_up": bool(d.catch_up)})
        if ad.legal(p) is not None:
            trial.set_user_attr("c", (9.0 - level, 0.0))
            return math.log(30_000.0)
        svc.wait(svc.synth([p]))
        util = resources(d)["util"]
        if util > level:
            trial.set_user_attr("c", (util - level, 0.0))
            return math.log(30_000.0)
        if d.key not in measured:
            if arm == "pysim":
                row = svc.pysim(p, {"name": "site", "blocks": blocks})
            else:
                row = svc.wait(svc.rtlsim([p], {"name": "site", "blocks": blocks}))[0]
            measured[d.key] = {"loss": row["block_error"], "p99": row["t_delay_p99"], "util": util}
        r = measured[d.key]
        trial.set_user_attr("c", (util - level, 0.0 if r["loss"] <= 0.05 else r["loss"] - 0.05))
        return math.log(max(r["p99"], 1.0))

    sampler = optuna.samplers.TPESampler(seed=seed, n_startup_trials=10, multivariate=True,
                                         constraints_func=lambda t: t.user_attrs["c"])
    optuna.create_study(sampler=sampler).optimize(objective, n_trials=n_trials)
    ok = sorted((r["p99"], r["util"], k) for k, r in measured.items() if r["loss"] <= 0.05)
    return {"designs": len(measured), "clock_s": svc.clock_s, "spent_s": svc.ledger.spent_s,
            "pick": ok[0][2] if ok else None, "measured": measured}


__all__ = ["service", "tpe_through_service"]
