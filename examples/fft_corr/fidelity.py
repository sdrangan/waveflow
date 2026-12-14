"""fidelity.py -- does ``fft_corr`` compose?  Its pysim against its RTL, cycle for cycle
(``plans/ssr_fft_platform_ledger.md`` Stage 1).

The RTL side is the XSI gate's recordings (``tests/examples/test_fft_corr.py``, run with ``-m xsi``):
``tests/build/_xsi_work/<prefix>fft_corr_top/traces/<port>/cycles.bin``, a cycle per beat.  The pysim side is
the correlator in its harness, every link's transfers observed: a burst delivered at ``td`` has its beats at
``t0 .. td - 1`` (``examples/os_filterbank/fidelity.py``'s convention).

    python -m examples.fft_corr.fidelity [--fft-pysim flat|tasks|words] [--kind test ...]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

import examples.fft_corr.fft_corr as fc
from examples.fft_corr.fft_corr_build import SCENARIOS

REPO = Path(__file__).resolve().parents[2]
RTL_WORK = REPO / "tests" / "build" / "_xsi_work"
PREFIX = {k: p for p, k in SCENARIOS.items()}
KINDS = list(PREFIX)
TOP = "fft_corr_top"


#: The traced runs (every internal channel's handshake in a VCD), their own work directory.
TRACE_WORK = REPO / "work" / "fft_corr_fidelity"
TRACE_PREFIX = "trace_"
#: The VCD's clock runs this many cycles ahead of the recordings' (its last status against cycles.bin).
VCD_OFFSET = 15


def rtl_dag():
    """``codegen`` and the correlator's system flow on every scenario, traced, in :data:`TRACE_WORK`."""
    from examples.fft_corr.fft_corr_build import N_CYCLES, CorrCodegenStep, corr
    from waveflow.build.build import BuildDag
    from waveflow.build.system_dag import add_system_steps
    from waveflow.hw.harness import harness

    dag = BuildDag()
    dag.add(CorrCodegenStep(name="codegen"))
    for kind in KINDS:
        add_system_steps(dag, harness(corr(), workload=kind, n_cycles=N_CYCLES[kind]),
                         work_dir=TRACE_WORK, top=TOP, prefix=f"{TRACE_PREFIX}{PREFIX[kind]}", trace=True)
    return dag


def run_rtl(kinds=KINDS) -> None:
    """The traced XSI run of each of *kinds* (csynth only if the example's is stale)."""
    from examples.fft_corr.fft_corr_build import HERE
    from waveflow.build.build import BuildConfig

    dag = rtl_dag()
    cfg = BuildConfig(root_dir=HERE, params={"synth": "build"})
    for kind in kinds:
        res = dag.run(cfg, through=f"{TRACE_PREFIX}{PREFIX[kind]}system_xsi")
        bad = {k: r.message for k, r in res.items() if not r.success}
        if bad:
            raise RuntimeError(f"{kind}: {bad}")


def rtl_lanes(kind: str) -> dict[str, np.ndarray]:
    """Every channel's handshake cycles in the traced run of *kind*, on the recordings' clock."""
    from examples.fft_corr.fft_corr_figures import LANES
    from waveflow.utils.vcd import handshake_cycles

    (vcd,) = sorted((TRACE_WORK / f"{TRACE_PREFIX}{PREFIX[kind]}{TOP}").glob("*_trace.vcd"))
    hs = handshake_cycles(vcd, {name: pair for name, pair, _ in LANES})
    return {k: np.asarray(v, dtype=np.int64) - VCD_OFFSET for k, v in hs.items()}


def rtl_beats(kind: str, port: str) -> np.ndarray:
    """The cycle of every beat on boundary *port* at RTL."""
    path = RTL_WORK / f"{PREFIX[kind]}{TOP}" / "traces" / port / "cycles.bin"
    if not path.exists():
        raise FileNotFoundError(f"{path}: run pytest -m xsi tests/examples/test_fft_corr.py first")
    return np.fromfile(path, dtype="<u8").astype(np.int64)


def pysim_run(kind: str, fft_pysim: str = "flat") -> dict[str, list[tuple[int, int, int]]]:
    """The correlator in pysim on *kind*: every link's transfers ``{link: [(first beat, last beat, nwords)]}``
    in cycles, the boundary's included (``s_in``, ``m_out``, ``m_status``)."""
    import dataclasses

    from waveflow.hw.harness import harness

    # The harness rebuilds the module from its build fields, and the FFTs' pysim is not one (it changes no
    # RTL): a subclass carries it as the default.
    cls = dataclasses.make_dataclass("FftCorr", [("fft_pysim", str, dataclasses.field(default=fft_pysim))],
                                     bases=(fc.FftCorr,))
    sysm = harness(cls, workload=kind)
    dut = sysm.dut()
    per = dut.clk.period
    xfers: dict[str, list] = {}

    def observe(iface, link):
        orig = iface._transfer
        rows = xfers.setdefault(link, [])

        def _transfer(ep, words, cycles, tstart):
            stamp = yield from orig(ep, words, cycles, tstart)
            n = np.asarray(words).reshape(len(words), -1).shape[0] if len(words) else 0
            rows.append((round(stamp[0] / per) - 1, round(stamp[2] / per) - 1, n))
            return stamp
        iface._transfer = _transfer

    pre = f"{dut.name}_"
    for name, iface in dut.interfaces.items():
        observe(iface, name[len(pre):-len("_if")] if name.startswith(pre) else name)
    observe(dut.s_in.interface, "s_in")
    observe(dut.m_out.interface, "m_out")
    observe(dut.m_status.interface, "m_status")
    sysm.run()
    return xfers


def status_table(kinds=KINDS, fft_pysim: str = "flat") -> dict[str, tuple[list[int], list[int]]]:
    """Per scenario, every status's cycle: ``(rtl, pysim)``."""
    out = {}
    for kind in kinds:
        rtl = rtl_beats(kind, "m_status").tolist()
        ps = [last for _, last, _ in pysim_run(kind, fft_pysim)["m_status"]]
        out[kind] = (rtl, ps)
    return out


def print_status_table(rows: dict) -> None:
    for kind, (rtl, ps) in rows.items():
        print(f"{kind}:")
        for i, (r, p) in enumerate(zip(rtl, ps)):
            print(f"  status {i}: rtl {r:6d}  pysim {p:6d}  {p - r:+6d}  {(p - r) / r:+.2%}")
        if len(rtl) != len(ps):
            print(f"  COUNT MISMATCH: rtl {len(rtl)} pysim {len(ps)}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fft-pysim", default="flat", choices=["flat", "tasks", "words"])
    ap.add_argument("--kind", nargs="*", default=KINDS, choices=KINDS)
    args = ap.parse_args(argv)
    print_status_table(status_table(args.kind, args.fft_pysim))


if __name__ == "__main__":
    main()
