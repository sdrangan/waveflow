"""aoa_points.py -- the systolic engine at the emitter example's search sizes, timing only
(``plans/aoa_devices_rtl.md``, Part D).

The systolic unit's search is two engine commands (``examples/aoa_detect/units.py``,
``systolic_cycles``): the Gram matrix ``Q = X^H X`` of a channel's block -- ``MUL_AH``, ``m = n = 16``
(``n_rx``), ``k = B = 256`` as ``npanels`` panels of ``Kmax`` -- and the scan ``W = Q U`` -- ``MUL``,
``m = 16``, ``kp = 16``, ``n = 256`` directions.  For each configuration of :data:`POINTS` this builds
the engine's own harness (``engine_harness``'s steps) on three workloads -- ``aoa_gram`` and
``aoa_scan`` each alone, ``aoa_pair`` the two back to back, twice -- runs csynth (Vitis HLS 2025.1,
``xczu48dr`` at 4 ns), pysim and XSI through ``compare`` (every output against the model, the formats
the engine's default tests use), and reads each command's end from the status port's arrival cycles,
against the engine's period model (``period``, ``panel_gap``).  The workloads are a subclass's
(:func:`search_engine`): the engine's body and top are the framework's, unchanged.

    python -m examples.systolic.aoa_points --root /path/to/short/root [--points r8c8l8 ...]
       -> examples/systolic/aoa_points.json
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np

from examples.systolic import engine_harness as EH
from examples.systolic.systolic_measure import _cycles, _job_ends, _resources

HERE = Path(__file__).resolve().parent
OUT = HERE / "aoa_points.json"
#: The maxima the search needs: ``Mmax`` 16, ``Kmax`` 16, ``Nmax`` 256 directions, ``Pmax`` 16 panels of
#: 16 for ``k = 256``.
SEARCH = dict(Mmax=16, Kmax=16, Nmax=256, Pmax=16)
#: The configurations: the array, its lanes, the word.
#: (The engine refuses ``R > L`` -- its drain schedule -- so a 16 x 16 array takes 16 lanes.)  The first
#: two are the engine as built (Part D): 128-bit words, both operands of the Gram matrix streamed, 16-row
#: panels.  ``r16c16l16_fed`` is the fed engine (``plans/systolic_engine_fed.md``): 512-bit words, the
#: block read once (``GRAM``: ``A`` and ``B`` in one format, so ``a = b``) and the whole ``k = 256`` in one
#: panel (``Kmax`` 256, ``Pmax`` 1).
FED = dict(R=16, C=16, L=16, word_bits=512, Kmax=256, Pmax=1, a=EH.reg(12, 4), b=EH.reg(12, 4))
#: The 8 x 8 array fed: 256-bit words (8 values a word, as ``C``), the same block read once in one panel.
FED8 = dict(R=8, C=8, L=8, word_bits=256, Kmax=256, Pmax=1, a=EH.reg(12, 4), b=EH.reg(12, 4))
POINTS = {
    "r8c8l8": dict(R=8, C=8, L=8, word_bits=128),
    "r16c16l16": dict(R=16, C=16, L=16, word_bits=128),
    "r16c16l16_fed": FED,
    "r8c8l8_fed": FED8,
}
WORKLOADS = ("aoa_gram", "aoa_scan", "aoa_pair")
#: The search's sizes (``GoldenConfig``: ``n_rx``, ``B``, the directions).
N_RX, B, DIRS = 16, 256, 256


def search_engine():
    """``SystolicEngine`` with the search's two commands as workloads."""
    from waveflow.linalg.systolic_engine import MatmulOp, SystolicEngine

    class SearchEngine(SystolicEngine):
        def jobs(self, kind: str = "test") -> list[dict]:
            if kind not in WORKLOADS:
                return super().jobs(kind)
            K = int(self.Kmax)
            # the fed engine (a == b) reads the block once: GRAM, MUL_AH with B = A
            op = MatmulOp.GRAM if self.a == self.b else MatmulOp.MUL_AH
            gram = dict(op=op, m=N_RX, kp=K, n=N_RX, npanels=B // K)
            scan = dict(op=MatmulOp.MUL, m=N_RX, kp=N_RX, n=DIRS)
            return {"aoa_gram": [gram], "aoa_scan": [scan], "aoa_pair": [gram, scan, gram, scan]}[kind]

    return SearchEngine


def top(kind: str) -> str:
    return f"eng_{kind}"


def build_dag(cfg: dict, workloads=WORKLOADS, n_cycles: int = 400_000):
    """``engine_harness.build_dag``'s steps, a system a workload (one csynth of the engine shared):
    ``(dag, module)``."""
    from waveflow.build.build import BuildDag
    from waveflow.build.system_dag import add_system_steps
    from waveflow.hw.harness import harness
    from waveflow.simulation.simulation import Simulation

    mod = search_engine()(name=EH.KERNEL, sim=Simulation(), **{**EH.CENTRE, **cfg})
    dag = BuildDag()
    dag.add(EH.EngineCodegenStep(name="codegen", cfg=cfg))
    for kind in workloads:
        m = search_engine()(name=EH.KERNEL, sim=Simulation(), **{**EH.CENTRE, **cfg})
        add_system_steps(dag, harness(m, workload=kind, n_cycles=n_cycles), work_dir=EH.WORK_DIR,
                         top=top(kind), prefix=f"{kind}_")
    return dag, mod


def model_cycles(c: dict, *, L: int, R: int, C: int) -> int:
    """The period model's cycles of command *c*'s tiles: each panel ``T`` tiles of ``period``, and
    ``panel_gap`` after every panel but the last (``T`` the output's tiles)."""
    from waveflow.linalg.systolic_engine import panel_gap, period

    m, kp, n, p = int(c["m"]), int(c["kp"]), int(c["n"]), int(c.get("npanels", 1))
    T = (m // R) * (n // C)
    return p * T * period(kp, L=L, R=R, C=C) + (p - 1) * panel_gap(m, kp, n, L=L, R=R, C=C)


def measure(name: str, root: Path, workloads=WORKLOADS) -> dict:
    cfg = {**SEARCH, **POINTS[name]}
    run_root = root / name
    run_root.mkdir(parents=True, exist_ok=True)
    conf = EH.build_config(run_root)
    params = {k: [v.W, v.int_bits] if hasattr(v, "int_bits") else v for k, v in cfg.items()}   # a format: (W, I)
    out = {"params": params, "tool": conf.vitis_version, "date": date.today().isoformat(), "runs": {}}
    dag, mod = build_dag(cfg, workloads)
    for kind in workloads:
        res = dag.run(conf, through=f"{kind}_compare")
        bad = {k: r.message[-800:] for k, r in res.items() if not r.success}
        rec = {"ok": not bad, "failed": bad or None}
        proj = run_root / f"{EH.KERNEL}_proj"
        if (proj / "solution1" / "syn" / "report" / "csynth.xml").exists():
            out["resources"] = _resources(proj)
            if mod.array_kind == "rtl":      # Pmax 1: the array is RTL beside the kernel, not in csynth
                out["resources_scope"] = ("csynth of the HLS part only: the RTL array (plans/systolic_core_v2.md) "
                                          "is implemented, examples/systolic/core_v2.json")
        if not bad:
            work = run_root / EH.WORK_DIR / f"{kind}_{top(kind)}"
            vec = work / "xsi_run" / "vectors"
            m = search_engine()(name=EH.KERNEL, sim=None or __import__(
                "waveflow.simulation.simulation", fromlist=["Simulation"]).Simulation(), **{**EH.CENTRE, **cfg})
            g = m.golden(kind)["s_out"]
            # a Resp, then C, per output (systolic_measure); the end of each command its C's last beat
            rec["ends"] = _job_ends(g, _cycles(vec, "s_out"), 2)
            rec["pysim_cycles"] = json.loads((work / "pysim.json").read_text(encoding="utf-8"))["cycles"]
            rec["commands"] = [{**{k: int(v) for k, v in j.items()},
                                "model_tiles": model_cycles(j, L=cfg["L"], R=cfg["R"], C=cfg["C"])}
                               for j in mod.jobs(kind)]
        out["runs"][kind] = rec
        print(name, kind, "ok" if not bad else bad, rec.get("ends"), flush=True)
    return out


def main(argv=None) -> None:     # pragma: no cover - long runs, by hand
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--points", nargs="*", default=list(POINTS))
    ap.add_argument("--workloads", nargs="*", default=list(WORKLOADS))
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    data = json.loads(OUT.read_text()) if OUT.exists() else {}
    for name in a.points:
        data[name] = measure(name, root, a.workloads)
        OUT.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":     # pragma: no cover
    main()
