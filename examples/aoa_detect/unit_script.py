"""unit_script.py -- a unit's stand-in, in pysim and at RTL (``plans/aoa_devices_rtl.md``, Part C).

A testbench participant on a pool's unit port, with an XSI twin (``unit_script.h``, ``AoaUnitScript``):
its jobs taken as they come, each answered in turn, ``delays[k]`` cycles after both its taking and the
previous result's sending -- a unit busy with one job at a time, which the pool's one credit a unit
also ensures -- with the script's result.  The script is made in pysim (:attr:`UnitScript.rule`: a
function of the job, the dry run) and played from bundles in both backends (:attr:`in_bundle`), each
job checked against the one the dry run saw (:attr:`expect_bundle`): the pool must dispatch at RTL as
it did in pysim, or the run stops.

(The controller's stand-in of ``plans/aoa_capture_rtl.md`` is the same shape, one message at a time
from a table; a framework responder could serve both.)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from waveflow.hw.hw_module import DynParam, HwModule
from waveflow.hw.interface import StreamIFMaster, StreamIFSlave
from waveflow.simulation.simobj import ProcessGen


@dataclass
class UnitScript(HwModule):
    """A unit's stand-in: ``s_job`` takes its jobs, ``m_res`` sends their results."""

    #: The results, one burst each, in the order the jobs come.
    in_bundle: DynParam[str] = ""
    #: The jobs expected, one burst each, in order (``""``: not checked).
    expect_bundle: DynParam[str] = ""
    #: Per job: cycles from its taking (and the previous result's sending) to its result.
    delays: DynParam[list[int]] = field(default_factory=list)
    #: The jobs taken, recorded as a stream sink records them.
    out_bundle: DynParam[str] = ""
    #: The results as the DUT took them, with their cycles (RTL only: pysim's are :attr:`sent`).
    sent_bundle: DynParam[str] = ""
    root: Path | None = None
    bitwidth: int = 128
    #: The dry run (pysim only): ``rule(job words, k) -> (result words, delay)`` instead of the bundles.
    rule: object = None

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_job = StreamIFSlave(name=f"{self.name}_s_job", sim=self.sim, bitwidth=self.bitwidth,
                                   has_tlast=True)
        self.m_res = StreamIFMaster(name=f"{self.name}_m_res", sim=self.sim, bitwidth=self.bitwidth,
                                    has_tlast=True)
        self.add_endpoint(self.s_job)
        self.add_endpoint(self.m_res)
        self.jobs: list[np.ndarray] = []
        self.results: list[np.ndarray] = []
        self.used_delays: list[int] = []
        self.arrivals: list[float] = []
        #: Each result's write done, in seconds.
        self.sent: list[float] = []

    def _path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() or self.root is None else Path(self.root) / p

    def pre_sim(self) -> None:
        from waveflow.utils.burst_io import read_burst_bundle

        super().pre_sim()
        self._table = read_burst_bundle(self._path(self.in_bundle)) if self.in_bundle else []
        self._expect = read_burst_bundle(self._path(self.expect_bundle)) if self.expect_bundle else []

    def run_proc(self) -> ProcessGen[None]:
        period = 1.0 / self.s_job.interface.clk.freq
        k = 0
        while True:
            w = np.asarray((yield from self.s_job.get()), dtype=np.uint64)
            self.jobs.append(w.copy())
            self.arrivals.append(self.env.now)
            if self._expect:
                if k >= len(self._expect) or not np.array_equal(w.reshape(-1),
                                                                np.asarray(self._expect[k]).reshape(-1)):
                    raise RuntimeError(f"{self.name}: job {k} is not the script's")
            if self.rule is not None:
                res, dl = self.rule(w, k)
            else:
                res, dl = self._table[k], (self.delays[k] if k < len(self.delays) else 0)
            kc = -(-int(self.bitwidth) // 64)
            res = np.asarray(res, dtype=np.uint64).reshape(-1, kc)       # a word a row, as links carry
            self.results.append(res)
            self.used_delays.append(int(dl))
            if dl:
                yield self.timeout(int(dl) * period)
            k += 1
            yield from self.m_res.write(res)
            self.sent.append(self.env.now)

    def post_sim(self) -> None:
        super().post_sim()
        if not self.out_bundle or self.root is None:
            return
        from waveflow.utils.burst_io import write_burst_bundle

        write_burst_bundle(list(self.jobs), self._path(self.out_bundle),
                           word_chunks=-(-int(self.bitwidth) // 64))

    def bfm_model(self):
        """XSI twin: ``AoaUnitScript`` (``unit_script.h``, beside this file) on its two ports."""
        from waveflow.build.composite_gen import BfmModel

        return BfmModel("AoaUnitScript", ports=("s_job", "m_res"),
                        extra_args=(str(-(-int(self.bitwidth) // 64)),), header="unit_script.h")


__all__ = ["UnitScript"]
