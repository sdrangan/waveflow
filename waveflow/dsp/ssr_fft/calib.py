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

    {"kind": "ssr_fft_task_latency", "task_latency": {inst: cycles}, "hops": [[inst, kind, cycles]]}

``hops`` is the traced run as read (``examples/ssr_fft/ssr_fft_gaps.py``'s ``read_task_hops``): each
channel's first write less the one before it, and the two boundary hops (``s_in``'s first beat to the
first channel, the last channel to ``m_out``'s first beat).  ``task_latency`` is what pysim charges,
:func:`latency_from_hops`.

Measure a configuration with ``python -m examples.ssr_fft.ssr_fft_calibrate --length L [...]``.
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
    Not its ``pysim``, which changes no hardware."""
    from waveflow.calib.module_key import identify

    from .hw import SsrFft

    return identify(SsrFft, _params(fft))


def latency_from_hops(hops: list) -> dict[str, int]:
    """Each task's pysim latency from its RTL hop: a task's write starts ``lat`` after its frame's first
    word and the next task sees it a cycle later, so ``lat = hop - 1``; the input task's hop is counted
    from the boundary beat, which pysim's driver already places a cycle early, so ``lat = hop - 2``.  The
    output task is the one after the last channel (``"out"`` in *hops*)."""
    out: dict[str, int] = {}
    for inst, kind, cyc in hops:
        if kind == "in":
            out[inst] = int(cyc) - 2
        elif kind == "out":
            out[OUT] = int(cyc) - 1
        else:
            out[inst] = int(cyc) - 1
    return out


#: The output task's entry in ``task_latency``: the task after the last channel, whichever it is.
OUT = "@out"


def store(platform_dir):
    """The module store of *platform_dir* (its ``modules/`` tier)."""
    from waveflow.calib.record_store import ModuleStore

    return ModuleStore(Path(platform_dir))


def task_latency(fft: Any, platform_dir) -> dict[str, int]:
    """The measured latency of each of *fft*'s tasks on *platform_dir*, keyed by task instance (the output
    task under its own name too).  Raises ``LookupError`` if the platform has no record for this
    configuration."""
    ident = identity(fft)
    rec = store(platform_dir).best(ident.key, TARGET, identity=ident)
    if rec is None or rec.payload.get("kind") != KIND:
        raise LookupError(
            f"{getattr(fft, 'name', 'SsrFft')}: {platform_dir} has no measured timing for this FFT "
            f"({ident.key}: {_params(fft)}).  Measure it with python -m examples.ssr_fft.ssr_fft_calibrate "
            f"--length {_params(fft)['L']} ... (Vitis HLS / xsim), or leave platform_dir unset for the "
            f"analytic latencies.")
    lat = dict(rec.payload["task_latency"])
    insts = [t.task.inst for t in fft.tasks]
    if OUT in lat:
        lat[insts[-1]] = lat.pop(OUT)
    # A task the trace has no channel of keeps its analytic latency.
    return {i: lat[i] for i in insts if i in lat}


def write_record(platform_dir, fft: Any, hops: list, *, part: str, period_ns: float, tool: str,
                 cost_seconds: float = 0.0):
    """File *hops* (a traced run of *fft*'s configuration) as its timing record on *platform_dir*."""
    from waveflow.calib.record_store import Provenance, Record, _now

    ident = identity(fft)
    payload = {"kind": KIND, "task_latency": latency_from_hops(hops),
               "hops": [[str(i), str(k), int(c)] for i, k, c in hops]}
    rec = Record(key=ident.key, target=TARGET, source=SOURCE, payload=payload,
                 provenance=Provenance(signature=ident.signature, part=part, period_ns=period_ns, tool=tool),
                 cost_seconds=cost_seconds, measured_at=_now())
    return store(platform_dir).append(rec, identity=ident)
