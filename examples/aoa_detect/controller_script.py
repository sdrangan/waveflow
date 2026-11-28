"""controller_script.py -- the capture gates' controller stand-in, in pysim and at RTL
(``plans/aoa_capture_rtl.md``, Stage 3).

The pysim ``CaptureBench``'s controller, as a testbench participant with an XSI twin
(``controller_script.h``, ``AoaControllerScript``): one notification at a time -- take the next one
(every one recorded, as a stream sink records), wait :attr:`ControllerScript.delay` cycles, then send
that notification's answer, a :class:`~examples.aoa_detect.schemas.StateMsg` from :attr:`in_bundle` by
:attr:`answer_index` (``-1``: no answer), held until the capture takes it; only then the next.

**Why not a scripted driver.**  The first form of these gates was a stream driver playing the answers
at the cycles the bench sent them.  A driver's gaps count from each word's taking, and the capture
takes an answer only at a block's end -- at RTL a testbench port has no FIFO, so every held answer
pushed the later ones back, and one landed a block late (41 notifications against pysim's 46).  The
answers' *order* is the script; *when* each is sent is the controller's, reacting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from waveflow.hw.hw_module import DynParam, HwModule
from waveflow.hw.interface import StreamIFMaster, StreamIFSlave
from waveflow.simulation.simobj import ProcessGen


@dataclass
class ControllerScript(HwModule):
    """A controller stand-in: each notification answered in turn, ``delay`` cycles after it is taken,
    from a table.  ``s_notif`` takes the notifications, ``m_state`` sends the answers."""

    #: The answers, one burst (one ``StateMsg``) each.
    in_bundle: DynParam[str] = ""
    #: Per notification, in arrival order: the burst of its answer, or -1 for none.
    answer_index: DynParam[list[int]] = field(default_factory=list)
    #: Cycles from taking a notification (after the previous answer was taken) to its answer.
    delay: DynParam[int] = 0
    #: The notifications, recorded as a stream sink records them.
    out_bundle: DynParam[str] = ""
    #: pysim's anchor for the bundles (set by whoever writes the scenario).
    root: Path | None = None
    bitwidth: int = 128

    def __post_init__(self) -> None:
        super().__post_init__()
        self.s_notif = StreamIFSlave(name=f"{self.name}_s_notif", sim=self.sim, bitwidth=self.bitwidth,
                                     has_tlast=True)
        self.m_state = StreamIFMaster(name=f"{self.name}_m_state", sim=self.sim,
                                      bitwidth=self.bitwidth, has_tlast=True)
        self.add_endpoint(self.s_notif)
        self.add_endpoint(self.m_state)
        self.words: list[np.ndarray] = []
        #: ``(seconds, words)`` per notification, as it was taken.
        self.arrivals: list[tuple[float, int]] = []
        self.answers = None

    def _path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() or self.root is None else Path(self.root) / p

    def pre_sim(self) -> None:
        from waveflow.utils.burst_io import read_burst_bundle

        super().pre_sim()
        self.answers = read_burst_bundle(self._path(self.in_bundle)) if self.in_bundle else []

    def run_proc(self) -> ProcessGen[None]:
        period = 1.0 / self.s_notif.interface.clk.freq
        k = 0
        while True:
            w = yield from self.s_notif.get()
            self.words.append(np.array(w, copy=True))
            self.arrivals.append((self.env.now, len(w)))
            if self.delay:
                yield self.timeout(int(self.delay) * period)
            a = self.answer_index[k] if k < len(self.answer_index) else -1
            k += 1
            if a >= 0:
                yield from self.m_state.write(np.asarray(self.answers[a]))

    def post_sim(self) -> None:
        super().post_sim()
        if not self.out_bundle or self.root is None:
            return
        from waveflow.utils.burst_io import write_burst_bundle

        write_burst_bundle(list(self.words), self._path(self.out_bundle),
                           word_chunks=-(-int(self.bitwidth) // 64))

    def bfm_model(self):
        """XSI twin: ``AoaControllerScript`` (``controller_script.h``, beside this file) on the two
        ports these endpoints face."""
        from waveflow.build.composite_gen import BfmModel

        k = str(-(-int(self.bitwidth) // 64))
        return BfmModel("AoaControllerScript", ports=("s_notif", "m_state"), extra_args=(k, k),
                        header="controller_script.h")


__all__ = ["ControllerScript"]
