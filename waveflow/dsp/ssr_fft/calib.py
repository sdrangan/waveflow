"""calib.py -- ``SsrFft``'s timing as measured on a platform: a record per configuration
(``plans/ssr_fft_platform_ledger.md`` Stage 2).

The analytic latencies (:func:`~waveflow.dsp.ssr_fft.hw.latency_cycles`) put a stage at a fixed 3 cycles,
where csynth's pipeline depth is 3 to 5 by stage, length, format and direction -- the FFT's first frame a
few cycles off at RTL (-3 at ``L = 1024``), and a runtime build's tasks differ again.  Those depths are
csynth's choices, so the exact numbers are measured, once per configuration, and filed in the platform's
module store (:mod:`waveflow.calib.record_store`) under the FFT's key -- its build parameters, not its pysim
choice (:func:`identity`).  A design looks them up by giving the FFT a ``platform_dir``; a configuration
the platform has not measured is refused, naming the command that measures it.

The record (``target="timing"``, ``source="xsi"``), its payload::

    {"kind": "ssr_fft_task_latency", "task_latency": {inst: cycles}, "hops": [[inst, kind, cycles]],
     "csynth": {"est_clock_ns": ..., "bram_18k": ..., ..., "tasks": {task: {...}}}}

``hops`` is the traced run as read (:func:`~waveflow.dsp.ssr_fft.calibrate.read_task_hops`): each
channel's first write less the one before it, and the two boundary hops (``s_in``'s first beat to the
first channel, the last channel to ``m_out``'s first beat).  ``task_latency`` is what pysim charges,
:func:`latency_from_hops`.

Measure a configuration with ``python -m examples.ssr_fft.ssr_fft_calibrate --length L [...]``, or the
build step :class:`~waveflow.dsp.ssr_fft.calibrate.SsrFftCalibStep` (:mod:`.calibrate`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

#: What a record's payload says it is.
KIND = "ssr_fft_task_latency"
TARGET = "timing"
SOURCE = "xsi"


def _params(fft: Any) -> dict:
    from waveflow.hw.hw_module import build_params

    return {k: (v.value if hasattr(v, "value") else v) for k, v in build_params(fft).items()}


def identity(fft: Any):
    """The FFT's :class:`~waveflow.calib.module_key.ModuleIdentity`: its class and build parameters (``L``,
    the formats, ``reorder``, ``lanes``, ``inverse``, ``direction``, ``commutator``) -- the RTL it builds.
    Not its ``pysim``, which changes no hardware: the copy it elaborates is told ``"tasks"``, since the
    default (``"auto"``) would look this record up again."""
    from waveflow.calib.module_key import identify

    from .hw import SsrFft

    return identify(SsrFft, {**_params(fft), "pysim": "tasks"})


def latency_from_hops(hops: list, fill: int = 0) -> dict[str, int]:
    """Each task's pysim latency from its RTL hop: a task's write starts ``lat`` after its frame's first
    word and the next task sees it a cycle later, so ``lat = hop - 1``; the input task's hop is counted
    from the boundary beat, which pysim's driver already places a cycle early, so ``lat = hop - 2``.  The
    output task is the one after the last channel (``"out"`` in *hops*).

    *fill*: the words the output hop spans before its task can start, which pysim already charges
    elsewhere -- the stream-of-blocks reorder's (``L/R``): no channel separates its writer from its reader,
    so the hop runs from the last FIFO's first word to the port, across the writer filling its block; the
    pysim writer collects the block word by word, and the reader's latency counts from the commit, so
    ``lat = hop - 1 - (fill - 1)`` -- also the reader's re-fire, each block ``L/R + lat`` cycles apart."""
    out: dict[str, int] = {}
    for inst, kind, cyc in hops:
        if kind == "in":
            out[inst] = int(cyc) - 2
        elif kind == "out":
            out[OUT] = int(cyc) - 1 - max(int(fill) - 1, 0)
        else:
            out[inst] = int(cyc) - 1
    return out


#: The output task's entry in ``task_latency``: the task after the last channel, whichever it is.
OUT = "@out"


def default_platform() -> Path:
    """The packaged platform the FFT's configurations are measured on (xczu48dr at 250 MHz, Vitis 2025.1)."""
    from waveflow.calib.platform import packaged_platforms_dir
    from waveflow.streams.timing import PLATFORM

    return packaged_platforms_dir() / PLATFORM


def store(platform_dir):
    """The module store of *platform_dir* (its ``modules/`` tier)."""
    from waveflow.calib.record_store import ModuleStore

    return ModuleStore(Path(platform_dir))


def task_latency(fft: Any, platform_dir) -> dict[str, int]:
    """The measured latency of each of *fft*'s tasks on *platform_dir*, keyed by task instance (the output
    task under its own name too).  Raises ``LookupError`` if the platform has no record for this
    configuration."""
    lat = dict(_record(fft, platform_dir).payload["task_latency"])
    insts = [t.task.inst for t in fft.tasks]
    if OUT in lat:
        lat[insts[-1]] = lat.pop(OUT)
    # A task the trace has no channel of keeps its analytic latency.
    return {i: lat[i] for i in insts if i in lat}


def _record(fft: Any, platform_dir):
    """*fft*'s timing record on *platform_dir*; ``LookupError`` naming the command that measures it."""
    ident = identity(fft)
    rec = store(platform_dir).best(ident.key, TARGET, identity=ident)
    if rec is None or rec.payload.get("kind") != KIND:
        raise LookupError(
            f"{getattr(fft, 'name', 'SsrFft')}: {platform_dir} has no measured timing for this FFT "
            f"({ident.key}: {_params(fft)}).  Measure it with python -m examples.ssr_fft.ssr_fft_calibrate "
            f"--length {_params(fft)['L']} ... (Vitis HLS / xsim), or leave platform_dir unset for the "
            f"analytic latencies.")
    return rec


def depths_from_hops(groups: dict[str, int], order: list[str], hops: list) -> dict[str, int]:
    """Each task's pipeline depth ``p`` in the word-level chain (:mod:`.chain`) from the traced hops: a
    task's first write comes ``p`` cycles after its input side has a word to give, which is its frame's
    first word for a pass-through (``group`` 0) and its group's last for a ping-pong, and the next channel
    sees it a cycle later -- so ``hop = group + p + 1``.  The input task's hop is counted from the boundary
    beat (the same rule), the output task's to ``m_out``'s first beat, a cycle more for the port's register
    slice.  *groups*: each task's input group (``0`` pass-through); *order*: the tasks in chain order (the
    output task last)."""
    out: dict[str, int] = {}
    for inst, kind, cyc in hops:
        name = order[-1] if kind == "out" else str(inst)
        g = groups[name]
        out[name] = int(cyc) - g - (2 if kind == "out" else 1)
    return out


def chain_depths(fft: Any, platform_dir) -> dict[str, int]:
    """The word-level chain's depth of each of *fft*'s tasks, from its timing record on *platform_dir* (the
    same traced hops its task latencies come from).  ``LookupError`` if the platform has not measured it."""
    from .chain import task_groups

    hops = _record(fft, platform_dir).payload["hops"]
    groups = task_groups(fft.geo, reorder=fft.reorder, commutator=fft.commutator, lanes=fft.lanes)
    return depths_from_hops(groups, list(groups), hops)


def csynth(fft: Any, platform_dir) -> dict | None:
    """The csynth estimate and resources filed with *fft*'s record on *platform_dir* (the top's
    ``est_clock_ns``, ``bram_18k``, ``uram``, ``dsp``, ``ff``, ``lut``, and per task the same with its loops'
    II and depth); ``None`` for a record filed without them.  ``LookupError`` if there is no record."""
    return _record(fft, platform_dir).payload.get("csynth")


def write_record(platform_dir, fft: Any, hops: list, *, part: str, period_ns: float, tool: str,
                 csynth: dict | None = None, cost_seconds: float = 0.0):
    """File *hops* (a traced run of *fft*'s configuration) as its timing record on *platform_dir*, with
    *csynth* (:func:`~waveflow.dsp.ssr_fft.calibrate.csynth_report`) when given."""
    from waveflow.calib.record_store import Provenance, Record, _now

    ident = identity(fft)
    fill = fft.geo.n_words if fft.reorder == "sob" else 0
    payload = {"kind": KIND, "task_latency": latency_from_hops(hops, fill),
               "hops": [[str(i), str(k), int(c)] for i, k, c in hops]}
    if csynth is not None:
        payload["csynth"] = csynth
    rec = Record(key=ident.key, target=TARGET, source=SOURCE, payload=payload,
                 provenance=Provenance(signature=ident.signature, part=part, period_ns=period_ns, tool=tool),
                 cost_seconds=cost_seconds, measured_at=_now())
    return store(platform_dir).append(rec, identity=ident)
