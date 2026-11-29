"""replay.py -- the same black-box optimizer driven by RTL simulation or by pysim, on a simulated wall clock.

    python -m examples.aoa_detect.dse.replay [--seeds 30] [--trials 150] [--jobs 4]

Both arms start with nothing synthesized or calibrated, and run the same constrained optimizer (Optuna's
TPE, ``constraints_func``): **minimize p99 subject to a resource level ``util <= L`` and ``loss <= 1%``**,
one study per level and seed.  Each arm's optimizer sees its own measurements. Each trial is one design:

1. **Synthesis** of every block configuration the design needs that has not been built yet (csynth and
   implementation), which gives its resources. Both arms pay this.
2. **If the design does not fit under L**, it stops there. The optimizer is told the trial is infeasible,
   and nothing is simulated.
3. **Otherwise, the design is measured:**
   - the **RTL arms** pay the design's own system top, its DUT top's csynth, elaboration and an xsim of
     the trace;
   - the **pysim arm** pays the calibration of each new block configuration (once), then pysim's seconds.

**The arms** (``ARMS``):

- ``rtl500``: RTL of the full 500-block trace;
- ``rtl200``, ``rtl100``, ``rtl50``: RTL of a short trace (the first N blocks);
- ``pysim``: pysim of the full trace;
- ``random``: ``rtl500`` with a random sampler, as a reference;
- ``sweep``: no optimizer. It builds and calibrates every block configuration of the space, then
  pysims every design that fits (all at once, every level answered by the same sweep).

Every arm except ``rtl500`` (and ``random``) ends with **an RTL confirmation**: its best designs are run
in full at RTL -- its shortlist, the :data:`MAX_CONFIRMS` best, designs it measured alike counted once --
and the best of them that meets both constraints at RTL is its pick. Every confirmation is charged.

**The metrics are replayed, not simulated.**

- *RTL* is a stand-in, pysim with biases, chosen with ``--rtl``:
  - ``truth``: v2's hypotheses on every block (``oracle.TRUTH``);
  - ``truth_meas``: only the bias no RTL run has measured yet, the systolic unit's compute
    (``oracle.TRUTH_MEAS``).

  Its metrics come from the v2 caches, ``<model>.jsonl`` and ``<model>.b{50,100,200}.jsonl``.
- *pysim* is ``pysim.jsonl``.

**The clock** is the measured cost of every step (:data:`COST`), from the lab's ``calib_cost.json``, Part
E of ``plans/aoa_devices_rtl.md`` and ``docs/examples/aoa_detect/flow_cost.md`` (Vitis / Vivado / xsim
2025.1, on 8 cores). Steps run serially: one tool at a time.

**The score** is a design's **regret**: its true p99 over the best true p99 at that level, among the
designs that meet the constraints. It is reported against the clock (the incumbent's regret) and at the
end (the confirmed pick's).
"""
from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from examples.aoa_detect.dse.oracle import _load
from examples.aoa_detect.dse.space import SPACE, Design, designs, resources

OUT = Path(__file__).resolve().parent / "cache" / "replay"
IMAGES = Path(__file__).resolve().parents[3] / "docs" / "examples" / "aoa_detect" / "images"
MAX_LOSS = 0.01
#: The RTL stand-in: ``"truth"`` (v2's hypotheses, every block biased) or ``"truth_meas"`` (only the
#: deviations not yet measured at RTL: the systolic unit's compute; ``oracle.TRUTH_MEAS``).
RTL = {"model": "truth"}
#: The shortlist an arm confirms at RTL: its best designs, distinct in what it measured.
MAX_CONFIRMS = 5
#: The objective: ``"hard"`` (minimize p99 subject to loss <= MAX_LOSS) or ``"soft"`` (minimize
#: J = p99 (1 + loss / MAX_LOSS), every design acceptable: a design losing 1% counts its p99 twice).
#: The resource level is a hard constraint in both (synthesis measures it exactly).
OBJ = {"mode": "hard", "confirms": MAX_CONFIRMS, "metric": "p99"}
#: The soft objective's exchange rate: a loss of this much doubles a design's p99.
SOFT_LOSS = 0.01


def score(r: dict) -> float:
    """What the optimizer minimizes, on one design's results."""
    if OBJ["mode"] == "soft":
        return r[OBJ["metric"]] * (1.0 + r["loss"] / SOFT_LOSS)
    return r[OBJ["metric"]]


def acceptable(r: dict) -> bool:
    return OBJ["mode"] == "soft" or r["loss"] <= MAX_LOSS
LEVELS = (0.4, 0.5, 1.0)              # the levels with a design that meets the constraints

#: Seconds of each tool step (Vitis HLS / Vivado / xsim 2025.1, the lab machine).
COST = {
    # per block configuration, both arms: csynth + implementation (the resource numbers)
    "capture_csynth": 22.0,        # cap1b_* variants, 21.6 to 22.8 s (calib_cost.json)
    "engine_csynth": {8: 68.0, 16: 511.0},
    "check_csynth": 36.0,
    "controller_csynth": 18.0,
    "stream_csynth": 20.0,         # a dispatcher or arbiter at a pool size: 15 to 27 s
    "impl": 150.0,                 # a block out of context: 2 min 23 s to 2 min 32 s
    "search_impl": {8: 2233.0, 16: 7654.0},   # v3: the search unit implemented (search_impl.json)
    "xbar_impl": 180.0,            # the crossbar with the ring's adaptor: about 3 min
    # per block configuration, the pysim arm only: its calibration systems' system top and xsim
    "capture_calib": 40.0,         # 26.4 s system_rtl + 13 to 15 s xsim, one system
    "engine_calib": {8: 109.0, 16: 363.0},
    "check_calib": 160.0,
    "controller_calib": 9.0,
    # per design, the RTL arms (and every confirmation)
    "dut_csynth": 37.0,            # the DUT top, Part E (184 s for 5)
    "system_top": 27.0,            # Part E's system_rtl, 133 s for 5
    "elaborate": 16.0,
    "xsim_200": (44.0, 70.0),      # 200 blocks, the smallest to the largest design (Part E)
}

#: The trace: the full length every pick is scored on, and the short ones an RTL arm may explore with.
TRACE = {"full": 500, "short": (200, 100, 50)}
ARMS: dict = {}


def set_trace(full: int, short) -> None:
    """The arms for a trace of *full* blocks, with RTL arms exploring on each *short* prefix."""
    TRACE.update(full=full, short=tuple(short))
    ARMS.clear()
    ARMS[f"rtl{full}"] = {"model": "rtl", "blocks": full, "confirm": False, "sampler": "tpe"}
    for b in short:
        ARMS[f"rtl{b}"] = {"model": "rtl", "blocks": b, "confirm": True, "sampler": "tpe"}
    ARMS["pysim"] = {"model": "pysim", "blocks": full, "confirm": True, "sampler": "tpe"}
    ARMS["random"] = {"model": "rtl", "blocks": full, "confirm": False, "sampler": "random"}
    ARMS["sweep"] = {"model": "pysim", "blocks": full, "confirm": True, "sampler": "all"}


set_trace(500, (200, 100, 50))


def block_configs(d: Design) -> dict[str, tuple]:
    """The block configurations a design is made of: each built (and calibrated) once."""
    return {
        f"capture{(d.n_banks, d.R, d.n_cred, d.catch_up)}": ("capture",),
        f"engine{d.A}": ("engine", d.A),
        "check": ("check",),
        f"controller{(d.n_search, d.n_check)}": ("controller",),
        f"dispatch{d.n_search}": ("stream",),
        f"dispatch_c{d.n_check}": ("stream",),
        f"xbar{(d.bank_bits, d.n_search + d.n_check)}": ("xbar",),
    }


def synth_cost(kind: tuple) -> float:
    k = kind[0]
    if k == "capture":
        return COST["capture_csynth"] + COST["impl"]
    if k == "engine":
        from examples.aoa_detect.dse.space import RESOURCE_MODEL

        impl = COST["search_impl"][kind[1]] if RESOURCE_MODEL["version"] >= "v3" else COST["impl"]
        return COST["engine_csynth"][kind[1]] + impl
    if k == "check":
        return COST["check_csynth"] + COST["impl"]
    if k == "controller":
        return COST["controller_csynth"] + COST["impl"]
    if k == "stream":
        return COST["stream_csynth"]          # the platform's records: csynth's estimate
    return COST["xbar_impl"]


def calib_cost(kind: tuple) -> float:
    k = kind[0]
    if k == "capture":
        return COST["capture_calib"]
    if k == "engine":
        return COST["engine_calib"][kind[1]]
    if k == "check":
        return COST["check_calib"]
    if k == "controller":
        return COST["controller_calib"]
    return 0.0                                # stream blocks and the crossbar: calibrated in the platform


#: v3: xsim with the real search units (lab/engine-fed-8 014a95a7, ``examples/aoa_detect/xsim_cost.json``,
#: xsim 2025.1 on the idle lab machine): design 6 (two 16 x 16 units on the fed engine, one vector unit)
#: 537 cycles/s, elaboration 72.8 s, system top 30.2 s; design 1 with stand-in units 10,445 cycles/s and
#: 14.4 s.  A unit's share is the difference over two units; an 8 x 8 unit's a quarter of it (its PEs: an
#: estimate until timed).
XSIM_V3 = {
    "s_per_cycle": 1 / 10_445,
    "unit_s_per_cycle": {16: (1 / 537 - 1 / 10_445) / 2, 8: (1 / 537 - 1 / 10_445) / 8},
    "elaborate": 14.4,
    "unit_elaborate": {16: (72.8 - 14.4) / 2, 8: (72.8 - 14.4) / 8},
    "system_top": 30.2,
}


def rtl_cost(d: Design, blocks: int) -> float:
    from examples.aoa_detect.dse.space import RESOURCE_MODEL

    if RESOURCE_MODEL["version"] >= "v3":
        x = XSIM_V3
        cycles = blocks * 2083
        sim = cycles * (x["s_per_cycle"] + d.n_search * x["unit_s_per_cycle"][d.A])
        return COST["dut_csynth"] + x["system_top"] + x["elaborate"] + d.n_search * x["unit_elaborate"][d.A] + sim
    lo, hi = COST["xsim_200"]
    m = d.n_search + d.n_check                # 2 to 8 units
    xsim = (lo + (hi - lo) * (m - 2) / 6) * blocks / 200
    return COST["dut_csynth"] + COST["system_top"] + COST["elaborate"] + xsim


_TABLES: dict = {}


def table(model: str, blocks: int | None = None) -> dict:
    """A model's results on the first *blocks* of the trace (``"rtl"``: the RTL stand-in)."""
    model = RTL["model"] if model == "rtl" else model
    blocks = TRACE["full"] if blocks is None else blocks
    if (model, blocks) not in _TABLES:
        rows = {k[0]: r for k, r in _load(model, "timing", blocks).items()}
        for r in rows.values():                # the resource model in use, not the one at the sweep's time
            res = resources(Design(**r["design"]))
            if res["util"] > 1:
                r["fits"] = False
            r.update(res)
        _TABLES[(model, blocks)] = rows
    return _TABLES[(model, blocks)]


def ranked(measured: dict) -> list[str]:
    """The designs an arm measured that meet the loss constraint, best first: by p99, then by resources;
    designs it measured alike (the same p99 and loss) collapse to the cheapest."""
    order = sorted((score(r), r["util"], k) for k, r in measured.items() if acceptable(r))
    out, seen = [], set()
    for _j, _u, k in order:
        sig = (round(measured[k]["p99"], 1), round(measured[k]["loss"], 5))
        if sig not in seen:
            seen.add(sig)
            out.append(k)
    return out


def p99_band(r: dict, conf: float = 0.95, n_boot: int = 2000, seed: int = 0) -> tuple[float, float] | None:
    """A bootstrap interval on a run's p99 (its decision times resampled), from its largest times
    (``t_top``, the top 3%: p99 of a resample sits among them) and its count of jobs."""
    top, n = r.get("t_top"), r.get("n_jobs")
    if not top or not n:
        return None
    top = np.sort(np.asarray(top, dtype=float))[::-1]
    pos = (n - 1) * 0.01                       # p99 from the top, numpy's linear rule
    j, frac = int(pos), pos - int(pos)
    rng = np.random.default_rng(seed)
    counts = rng.multinomial(n, [1.0 / n] * len(top) + [1.0 - len(top) / n], size=n_boot)[:, :-1]
    cum = np.cumsum(counts, axis=1)
    idx = lambda k: np.minimum(np.argmax(cum > k, axis=1), len(top) - 1)        # noqa: E731
    v = (1 - frac) * top[idx(j)] + frac * top[idx(j + 1)]
    a = (1 - conf) / 2
    return float(np.quantile(v, a)), float(np.quantile(v, 1 - a))


def optimum_key(level: float) -> str | None:
    truth = table("rtl")
    ok = [(score(r), k) for k, r in truth.items() if r["fits"] and r["util"] <= level and acceptable(r)]
    return min(ok)[1] if ok else None


def optimum(level: float) -> float | None:
    truth = table("rtl")
    ok = [score(r) for r in truth.values() if r["fits"] and r["util"] <= level and acceptable(r)]
    return min(ok) if ok else None


def run_study(arm: str, level: float, seed: int, n_trials: int) -> dict:
    a = ARMS[arm]
    seen = table(a["model"], a["blocks"])
    truth = table("rtl")
    built: set[str] = set()
    calibrated: set[str] = set()
    measured: dict[str, dict] = {}
    clock = 0.0
    spent = {"synth": 0.0, "calib": 0.0, "sim": 0.0}
    trace = []                                 # (clock if it stopped here, regret of what it would pick)
    best = optimum(level)

    def incumbent() -> str | None:
        rk = ranked(measured)
        return rk[0] if rk else None

    def confirm() -> tuple[str | None, int, float]:
        """What the arm would pick if it stopped now: its incumbent, or for an arm that confirms, the best
        at RTL of its shortlist (its best designs, distinct in what it measured) -- with the confirmations
        it runs and their seconds."""
        if not a["confirm"]:
            return incumbent(), 0, 0.0
        short = ranked(measured)[:OBJ["confirms"]]
        secs = sum(rtl_cost(Design(**truth[k]["design"]), TRACE["full"]) for k in short)
        ok = [k for k in short if regret(k) < math.inf]
        return (min(ok, key=regret) if ok else None), len(short), secs

    def mark() -> None:
        pick, _n, secs = confirm()
        trace.append((clock + secs, regret(pick)))

    def regret(key: str | None) -> float:
        if key is None:
            return math.inf
        t = truth[key]
        if not acceptable(t) or t["util"] > level:
            return math.inf                    # the pick fails at RTL
        return score(t) / best

    def objective(trial) -> float:
        nonlocal clock
        d = Design(**{k: trial.suggest_categorical(k, list(v)) for k, v in SPACE.items()})
        res = resources(d)
        for key, kind in block_configs(d).items():
            if key not in built:
                built.add(key)
                clock += synth_cost(kind)
                spent["synth"] += synth_cost(kind)
        if res["util"] > level:
            trial.set_user_attr("c", (res["util"] - level, 0.0))
            mark()
            return math.log(30_000.0 if OBJ["mode"] == "hard" else 3e6)
        if d.key not in measured:
            if a["model"] == "pysim":
                for key, kind in block_configs(d).items():
                    if key not in calibrated:
                        calibrated.add(key)
                        clock += calib_cost(kind)
                        spent["calib"] += calib_cost(kind)
                sim = float(seen[d.key]["wall_s"])
            else:
                sim = rtl_cost(d, a["blocks"])
            clock += sim
            spent["sim"] += sim
            measured[d.key] = seen[d.key]
        r = measured[d.key]
        trial.set_user_attr("c", (res["util"] - level, 0.0 if acceptable(r) else r["loss"] - MAX_LOSS))
        mark()
        return math.log(max(score(r), 1.0))

    if a["sampler"] == "all":                  # the sweep: every design, in the space's order
        class _T:
            def __init__(self, d):
                self.d = d

            def suggest_categorical(self, k, _v):
                return getattr(self.d, k)

            def set_user_attr(self, *_a):
                pass

        for d in designs():
            objective(_T(d))
    else:
        import warnings

        import optuna                          # pip install -e ".[dse]"

        warnings.filterwarnings("ignore", category=FutureWarning, module="optuna")
        optuna.logging.set_verbosity(optuna.logging.WARNING)
    if a["sampler"] == "tpe":
        sampler = optuna.samplers.TPESampler(seed=seed, n_startup_trials=10, multivariate=True,
                                             constraints_func=lambda t: t.user_attrs["c"])
    elif a["sampler"] == "random":
        sampler = optuna.samplers.RandomSampler(seed=seed)
    if a["sampler"] != "all":
        study = optuna.create_study(sampler=sampler)
        study.optimize(objective, n_trials=n_trials)

    explore_clock = clock
    pick, confirms, secs = confirm()
    clock += secs
    tied = None                                # the pick within the optimum's p99 interval (ties counted)
    band = p99_band(truth[optimum_key(level)]) if best and OBJ["metric"] == "p99" else None
    if band and pick is not None and regret(pick) < math.inf:
        tied = bool(truth[pick]["p99"] <= band[1] and score(truth[pick]) <= best * band[1] / truth[optimum_key(level)]["p99"])
    return {"arm": arm, "level": level, "seed": seed, "designs": len(measured), "blocks_built": len(built),
            "explore_s": explore_clock, "total_s": clock, **{f"{k}_s": v for k, v in spent.items()},
            "confirm_s": secs, "confirms": confirms, "pick": pick,
            "regret": regret(pick), "tied": tied, "trace": trace}


def _init(rtl: str, mode: str = "hard", confirms: int = MAX_CONFIRMS, full: int | None = None,
          short=None, levels=None, version: str | None = None, max_loss: float | None = None,
          metric: str = "p99") -> None:
    global MAX_LOSS
    RTL["model"] = rtl
    if max_loss is not None:
        MAX_LOSS = max_loss
    OBJ.update(mode=mode, confirms=confirms, metric=metric)
    if version:
        import examples.aoa_detect.dse.oracle as oracle
        from examples.aoa_detect.dse.space import RESOURCE_MODEL

        oracle.MODEL_VERSION = version
        oracle.CACHE = oracle.CACHE.parent / version
        RESOURCE_MODEL["version"] = "v2" if version < "v3" else "v3"
        _TABLES.clear()
    if full is not None:
        set_trace(full, short)
    if levels:
        global LEVELS
        LEVELS = tuple(levels)


def _job(args):
    return run_study(*args)


def summarize(rows: list[dict]) -> dict:
    out = {}
    for arm in ARMS:
        for level in LEVELS:
            rs = [r for r in rows if r["arm"] == arm and r["level"] == level]
            if not rs:
                continue
            reg = np.array([r["regret"] for r in rs])

            def first(r, tol):
                hit = [t for t, g in r["trace"] if g <= 1 + tol]
                return hit[0] if hit else math.inf

            out[f"{arm}@{level}"] = {
                "runs": len(rs),
                "hours_total": round(float(np.median([r["total_s"] for r in rs])) / 3600, 2),
                "designs_measured": float(np.median([r["designs"] for r in rs])),
                **{f"hours_{k}": round(float(np.median([r[f"{k}_s"] for r in rs])) / 3600, 2)
                   for k in ("synth", "calib", "sim", "confirm")},
                "optimum_found": float(np.mean(reg <= 1.0 + 1e-9)),
                "within_5pct": float(np.mean(reg <= 1.05)),
                "tied_with_optimum": (float(np.mean([bool(r["tied"]) for r in rs]))
                                      if any(r.get("tied") is not None for r in rs) else None),
                "failed_pick": float(np.mean(~np.isfinite(reg))),
                "median_regret": float(np.median(reg)),
                "hours_to_5pct": round(float(np.median([first(r, 0.05) for r in rs])) / 3600, 2),
            }
    return out


#: The arms the plot shows, in the palette's first five slots (validated; labelled at each line's end).
def plot_arms() -> tuple:
    """The plotted arms: RTL on the full trace and on the middle short one, pysim, the sweep, random."""
    full, short = TRACE["full"], TRACE["short"]
    mid = short[len(short) // 2] if short else None
    out = [(f"rtl{full}", f"RTL, {full:,} blocks", "#257de0", "-")]
    if mid:
        out.append((f"rtl{mid}", f"RTL, {mid:,} blocks", "#f47230", "--"))
    return tuple(out + [("pysim", "pysim, TPE", "#00b894", "-"),
                        ("sweep", "pysim, the whole space", "#f2a600", "-."),
                        ("random", "RTL, random", "#ee7fac", ":")])


def plot(rows: list[dict], path: Path, hours: float | None = None, tol: float = 0.05) -> None:
    """The share of runs that, stopped at that time, would pick a design within *tol* of the optimum at
    RTL -- with an arm's confirmation runs counted in its time -- a panel per level; a dot at each arm's
    median total when it ends."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    text, text2, grid = "#191919", "#666666", "#e6e6e6"
    longest = max(r["total_s"] for r in rows) / 3600
    log = hours is None and longest > 30          # a long trace: RTL arms run for days, on a log axis
    if hours is None:
        hours = 10.0 if longest <= 10 else float(np.ceil(longest * 1.05))
    t = np.geomspace(1.0, hours, 401) if log else np.linspace(0, hours, 401)
    fig, axes = plt.subplots(1, len(LEVELS), figsize=(10.5, 3.9), dpi=160, sharey=True)
    for ax, level in zip(axes, LEVELS):
        for arm, label, color, ls in plot_arms():
            rs = [r for r in rows if r["arm"] == arm and r["level"] == level]
            if not rs:
                continue
            share = np.zeros_like(t)
            for r in rs:
                tr_ = sorted(r["trace"])
                tr = np.array([c for c, _g in tr_]) / 3600
                ok = np.array([g <= 1 + tol for _c, g in tr_])
                idx = np.searchsorted(tr, t, side="right") - 1
                share += np.where(idx >= 0, ok[np.clip(idx, 0, None)], False)
            share /= len(rs)
            ax.plot(t, 100 * share, color=color, linestyle=ls, linewidth=2, label=label)
            end = float(np.median([r["total_s"] for r in rs])) / 3600
            fin = 100 * float(np.mean([r["regret"] <= 1 + tol for r in rs]))
            ax.scatter([min(end, hours)], [fin], s=40, color=color, edgecolors="#ffffff", linewidths=2,
                       zorder=3)
        ax.set_title(f"resource level at most {level:.0%}", color=text, fontsize=10, loc="left")
        if log:
            from matplotlib.ticker import FuncFormatter

            ax.set_xscale("log")
            ax.set_xlim(1.0, hours)
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        else:
            ax.set_xlim(0, hours)
        ax.set_ylim(-3, 103)
        ax.grid(True, color=grid, linewidth=0.8)
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_color(grid)
        ax.tick_params(colors=text2, labelsize=8.5)
        ax.set_xlabel("tool time, hours (serial" + (", log)" if log else ")"), color=text2, fontsize=9)
    axes[0].set_ylabel(f"runs with a pick within {tol:.0%} of the best (%)", color=text2, fontsize=9)
    h, lab = axes[0].get_legend_handles_labels()
    fig.legend(h, lab, loc="lower center", ncol=len(plot_arms()), frameon=False, fontsize=8.5,
               labelcolor=text)
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor="#ffffff")
    plt.close(fig)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seeds", type=int, default=30)
    ap.add_argument("--trials", type=int, default=150)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--arms", nargs="*", default=None, help="default: every arm of the trace")
    ap.add_argument("--rtl", default="truth", choices=["truth", "truth_meas", "truth_fed", "pysim"],
                    help="the RTL stand-in (default: v2's truth; v3's is pysim)")
    ap.add_argument("--version", default=None, help="the model version of the caches (default: oracle's)")
    ap.add_argument("--blocks", type=int, default=500, help="the full trace")
    ap.add_argument("--short", type=int, nargs="*", default=[200, 100, 50], help="the short traces")
    ap.add_argument("--levels", type=float, nargs="*", default=None)
    ap.add_argument("--metric", default="p99", choices=["p99", "p90", "mean"],
                    help="the decision-time statistic scored (p99; p90 or mean for a short trace)")
    ap.add_argument("--max-loss", type=float, default=None, help="the hard objective's loss cap (0.01)")
    ap.add_argument("--objective", default="hard", choices=["hard", "soft"])
    ap.add_argument("--confirms", type=int, default=MAX_CONFIRMS, help="the shortlist confirmed at RTL")
    a = ap.parse_args(argv)
    init = (a.rtl, a.objective, a.confirms, a.blocks, a.short, a.levels, a.version, a.max_loss, a.metric)
    _init(*init)
    a.arms = a.arms or list(ARMS)
    tag = a.rtl if (a.objective, a.confirms) == ("hard", MAX_CONFIRMS) else f"{a.rtl}_{a.objective}_c{a.confirms}"
    if a.max_loss is not None:
        tag += f"_loss{a.max_loss:g}"
    if a.metric != "p99":
        tag += f"_{a.metric}"
    if a.version:
        tag = f"{a.version}_b{a.blocks}_{tag}"
    jobs = [(arm, lv, s, a.trials) for arm in a.arms for lv in LEVELS if optimum(lv)
            for s in range(1 if ARMS[arm]["sampler"] == "all" else a.seeds)]
    with ProcessPoolExecutor(a.jobs, initializer=_init, initargs=init) as ex:
        rows = list(ex.map(_job, jobs))
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "runs.jsonl").write_text("".join(json.dumps(r, default=float) + "\n" for r in rows))
    plot(rows, IMAGES / f"replay_{tag}.png")
    s = summarize(rows)
    (out / "summary.json").write_text(json.dumps(s, indent=1, default=float))
    print(json.dumps(s, indent=1, default=float))


if __name__ == "__main__":
    main()


__all__ = ["ARMS", "COST", "rtl_cost", "run_study", "summarize"]
