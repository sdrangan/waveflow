"""rtl.py -- the NCO blocks in their own harnesses: everything before csynth, and the build DAG.

    python -m waveflow.dsp.nco.rtl <root> [--block sincos|nco|nco_src] [--s 1] [--impl cordic]
                                    [--datapath cordic] [--through compare]

Everything before csynth is Python (:func:`generate_for`): the stream helpers, the arithmetic toolkit,
the messages and the lane routines of each element, the framework bodies (``wf_nco.h`` and the task
bodies, :class:`~.hls.NcoBodyStep`), the block's configuration header (:class:`~.hls.NcoCfgStep`) and
the ``ap_ctrl_none`` top (``composite_top_spec``, each port at its own width).  After ``codegen`` the
steps are the system flow's on the block's harness: ``csynth``, ``system_rtl``, ``scenario``,
``pysim``, ``golden``, ``system_xsi``, ``compare`` -- Stage 6a's gates, for the lab.

One NCO configuration a top: the configuration struct's name is fixed by the block's class
(``nco_cfg``, ``nco_sincos_cfg``).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from waveflow.build.build import BuildConfig, BuildDag, BuildStep
from waveflow.build.composite_gen import (
    GEN_DIR,
    INCLUDE_DIR,
    RFSOC4X2_PART,
    RFSOC4X2_PERIOD_NS,
    composite_top_spec,
    render_tcl,
    render_top,
    tcl_path,
)
from waveflow.build.streamutils import ArithUtilsStep, MemMgrStep, StreamUtilsStep
from waveflow.build.system_dag import add_system_steps
from waveflow.hw.arrayutils import ArrayUtilsStep
from waveflow.hw.dataschema import DataSchemaStep
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation

from .hls import NcoBodyStep, NcoCfgStep
from .hw import CMD_W, SCHEMA_CLASSES, Nco, SinCos, angle_field, sample_field

__all__ = ["NCO_PART", "NCO_PERIOD_NS", "NcoCodegenStep", "build_dag", "generate_for", "make"]

#: The csynth target: the RFSoC the NCO sits beside (xczu48dr) at 4 ns, the clock of the calibration
#: platform ``xczu48dr_250mhz_vitis2025_1`` -- not the code generator's default (a Zynq-7020 at 10 ns).
NCO_PART = RFSOC4X2_PART
NCO_PERIOD_NS = RFSOC4X2_PERIOD_NS


def make(kind: str = "nco", **kw) -> tuple[SinCos | Nco, str]:
    """A block and its top's name: ``sincos``, ``nco`` (the mixer) or ``nco_src`` (the tone)."""
    sim = Simulation()
    if kind == "sincos":
        blk = SinCos(name=SinCos.cpp_kernel_name, sim=sim, **kw)
        return blk, f"sincos_{blk.impl}_s{int(blk.s)}"
    if kind in ("nco", "nco_src"):
        blk = Nco(name=Nco.cpp_kernel_name, sim=sim, source=int(kind == "nco_src"), **kw)
        tag = "src" if blk.is_source else f"mix_{blk.datapath}"
        return blk, f"nco_{tag}_{blk.impl}_s{int(blk.s)}"
    raise ValueError(f"unknown NCO block {kind!r}")


def generate_for(root: Path, blk, *, part: str = NCO_PART, period_ns: float = NCO_PERIOD_NS) -> str:
    """Everything before csynth at *root* for *blk*: headers, bodies, configuration, top and ``.tcl``."""
    root = Path(root).resolve()
    widths = blk.word_widths()
    cfg = blk.nco_config()
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir=INCLUDE_DIR))
    dag.add(MemMgrStep(output_dir=INCLUDE_DIR))
    dag.add(ArithUtilsStep(output_dir=INCLUDE_DIR))
    dag.add(NcoBodyStep(output_dir=INCLUDE_DIR))
    dag.add(NcoCfgStep(cfg, blk.cfg_struct, int(blk.s), output_dir=INCLUDE_DIR, data="s_data" in widths))
    if isinstance(blk, Nco):
        for cls in SCHEMA_CLASSES:
            dag.add(DataSchemaStep(cls, word_bw_supported=sorted({CMD_W, widths["m_out"]}),
                                   include_dir=INCLUDE_DIR, framed=True))
    elems = {angle_field(cfg.sincos.wa): {widths.get("s_in", 64)},
             sample_field(cfg.out_fmt): {widths["m_out"]}}
    if "s_data" in widths:
        elems.setdefault(sample_field(cfg.data_fmt), set()).add(widths["s_data"])
    for t, ws in elems.items():
        dag.add(ArrayUtilsStep(t, sorted(ws)))
    res = dag.run(BuildConfig(root_dir=root, params={}), force=True)
    bad = [k for k, r in res.items() if not r.success]
    if bad:
        raise RuntimeError(f"header generation failed: {bad}")
    spec = composite_top_spec(blk, width=max(widths.values()))
    gen = root / GEN_DIR
    gen.mkdir(parents=True, exist_ok=True)
    (gen / f"{spec.top_name}.cpp").write_text(render_top(spec), encoding="utf-8")
    tcl_path(root, spec.top_name).write_text(render_tcl(spec.top_name, part=part, period_ns=period_ns),
                                             encoding="utf-8")
    return spec.top_name


@dataclass(kw_only=True)
class NcoCodegenStep(BuildStep):
    """``codegen``: :func:`generate_for` the block :func:`make` builds.  Never fresh; csynth decides by
    content."""

    kind: str = "nco"
    block_kw: dict | None = None
    part: str | None = None
    period_ns: float | None = None
    description = "Generate the helpers, the NCO bodies and configuration, and the free-running top."
    params: ClassVar[dict] = {}
    produces: ClassVar[dict] = {"include": Path(INCLUDE_DIR), "gen": Path(GEN_DIR)}

    def is_fresh(self, config: BuildConfig, paths: dict[str, Path]) -> bool:
        return False

    def run(self, config: BuildConfig, **_: Any) -> dict[str, Any]:
        root = Path(config.root_dir)
        blk, _top = make(self.kind, **(self.block_kw or {}))
        generate_for(root, blk, part=self.part or NCO_PART, period_ns=self.period_ns or NCO_PERIOD_NS)
        return {"include": root / INCLUDE_DIR, "gen": root / GEN_DIR}


def build_dag(work_dir, kind: str = "nco", workload: str | dict = "test", n_cycles: int = 20000,
              trace: bool = False, calibrate: bool = False, store_dir=None,
              **block_kw) -> tuple[BuildDag, str]:
    """``codegen``, then the system steps of the block's harness; the DAG and the top's name.

    *calibrate* adds the timed phases' calibration (``calib_*``, ``--through calib_phases``: the
    block's ``workload("calib")`` traced at RTL, sharing ``codegen`` and ``csynth``), its record filed
    in the :class:`~waveflow.calib.record_store.ModuleStore` at *store_dir* -- by default the packaged
    platform's (:func:`waveflow.linalg.cost.platform_dir`), where the blocks' phases load it from."""
    blk, top = make(kind, **block_kw)
    dag = BuildDag()
    dag.add(NcoCodegenStep(name="codegen", kind=kind, block_kw=block_kw))
    add_system_steps(dag, harness(blk, workload=workload, n_cycles=n_cycles), work_dir=work_dir, top=top,
                     trace=trace)
    if calibrate:
        from waveflow.build.phase_calib import add_calib_steps
        from waveflow.calib.record_store import ModuleStore
        from waveflow.linalg.cost import platform_dir

        cal, _top = make(kind, **block_kw)
        add_calib_steps(dag, harness(cal, workload=workload, n_cycles=n_cycles), work_dir=work_dir,
                        top=top, store=ModuleStore(store_dir if store_dir is not None else platform_dir()))
    return dag, top


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", type=Path)
    ap.add_argument("--block", default="nco", choices=("sincos", "nco", "nco_src"))
    ap.add_argument("--s", type=int, default=1)
    ap.add_argument("--impl", default="cordic", choices=("cordic", "lut"))
    ap.add_argument("--datapath", default="cordic", choices=("cordic", "multiply"))
    ap.add_argument("--through", default="compare")
    args = ap.parse_args()
    kw: dict = {"s": args.s, "impl": args.impl}
    if args.block == "nco":
        kw["datapath"] = args.datapath
    dag, top = build_dag("work", args.block, **kw)
    res = dag.run(BuildConfig(root_dir=args.root), through=args.through)
    for k, r in res.items():
        print(f"{k:14s} {'ok' if r.success else 'FAILED'}")
