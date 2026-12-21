"""phases.py — calibrating declared timed phases from RTL (``plans/pipelined_ops.md`` Stage 5).

Everything here is **generated from a module's declarations** (its :class:`~waveflow.hw.timed_phase.TimedPhase`
s): which ports to observe, how to read their transfers off a waveform, how to pair them, what to fit.
The one hand-written piece of a calibration is the scenario that produces the features.

* :func:`timed_ports` -- every endpoint a declared phase names, with its RTL port name: the attribute
  the module holds it under, which is the port's name in the generated kernel.
* :func:`rtl_xfers` -- each such port's transfers from a VCD of the kernel's ports, as the rows pysim
  logs: ``(index, first, last, nwords, stalled)`` in cycles.  Framed by TLAST; a transfer's
  ``stalled`` is the other side holding it (an input not valid, an output not ready) between its
  first and last beats.
* :func:`phase_corpus` -- the join: **pysim supplies the pairing and the features** (its phase records
  name each span's start and end as ``(endpoint, transfer index, edge)``), **the RTL supplies the
  times**.  It is legal because a phase's features are known before its first event, and it needs
  both sides to carry the same transfers on every port: functional equivalence is a precondition of
  timing calibration.
* :func:`fit_phase` -- fit each span's model on the clean rows (neither side stalled), hold out the
  rows the caller names, and file the parameters where the phase loads them from.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np


def _port_names(module) -> dict[int, str]:
    """``{id(endpoint): RTL port name}``: the attribute the module holds each endpoint under."""
    by_id = {id(v): k for k, v in vars(module).items() if hasattr(v, "xfer_log")}
    # A composite endpoint's halves are ports of their own: ``m_u`` -> ``m_u_fwd``, ``m_u_crd``.
    for k, v in list(vars(module).items()):
        if hasattr(v, "physical_endpoints") and not hasattr(v, "xfer_log"):
            for p in v.physical_endpoints():
                if p is not v and p.name.startswith(v.name):
                    by_id.setdefault(id(p), k + p.name[len(v.name):])
    return by_id


def timed_ports(module) -> dict[str, tuple]:
    """``{pysim endpoint name: (endpoint, RTL port name)}`` for every endpoint a declared phase of
    *module* names.  The RTL port is the attribute the module holds the endpoint under."""
    by_id = _port_names(module)
    out: dict[str, tuple] = {}
    for phase in getattr(module, "timing_phases", {}).values():
        for ev in phase.events():
            attr = by_id.get(id(ev.ep))
            if attr is None:
                raise ValueError(f"'{module.name}': endpoint '{ev.ep.name}' is not an attribute of the "
                                 f"module, so its RTL port name is unknown")
            out[ev.ep.name] = (ev.ep, attr)
    return out


def stream_ports(module) -> dict[str, tuple]:
    """``{pysim endpoint name: (endpoint, RTL port name)}`` for every AXI-Stream port of *module*, named
    by a phase or not: what an activity trace reads (``plans/activity_trace.md``)."""
    by_id = _port_names(module)
    out: dict[str, tuple] = {}
    for ep in getattr(module, "endpoints", {}).values():
        if getattr(type(ep), "boundary_kind", None) in ("axis_in", "axis_out") and id(ep) in by_id:
            out[ep.name] = (ep, by_id[id(ep)])
    return out


def _is_output(ep) -> bool:
    from waveflow.hw.interface import QueuedTransferIFMaster

    return isinstance(ep, QueuedTransferIFMaster)


def rtl_xfers(vcd_path, module, scope: str, ports: dict | None = None,
              beats: dict | None = None) -> dict[str, list[tuple]]:
    """Each timed port's transfers in the VCD at *vcd_path*, the kernel instance at *scope* (a Vitis
    cosim trace: ``AESL_inst_<top>``): ``{pysim endpoint name: [(index, first, last, nwords,
    stalled), ...]}``, times in cycles from the trace's first clock edge.  *ports*: which to read, as
    :func:`timed_ports` gives them (the default) or :func:`stream_ports`.  *beats*, a dict, is filled
    with each port's data-beat cycles (an activity lane draws a stalled transfer's gaps from them)."""
    from vcdvcd import VCDVCD

    from waveflow.utils.vcd import VcdParser

    vp = VcdParser(VCDVCD(str(vcd_path), signals=None, store_tvs=True))
    clk = vp.add_clock_signal()
    out: dict[str, list[tuple]] = {}
    for ep_name, (ep, port) in (timed_ports(module) if ports is None else ports).items():
        sigs, _ = vp.add_axiss_signals(name=f"{scope}.{port}_", short_name_prefix=port,
                                       ignore_multiple=True)
        hold = 2 if _is_output(ep) else 1          # stall: not ready (output); idle: not valid (input)
        if "tlast" not in sigs or sigs.get("tlast") is None:
            # No TLAST pin (a plain ap_uint stream: a credit stream's data half, say): the wire has
            # no packet boundary, so frame its beats by the word counts pysim logged on the same
            # endpoint -- legal for the reason the whole join is (both sides carry the same words).
            bursts, _period = vp.extract_axis_bursts(clk, {**sigs, "tlast": None})
            if beats is not None:
                beats[ep_name] = _data_beats(bursts)
            out[ep_name] = _frame_by_counts(bursts, [r[3] for r in ep.xfer_log or []], hold,
                                            f"{vcd_path}: port '{port}'")
            continue
        bursts, _period = vp.extract_axis_bursts(clk, sigs)
        if beats is not None:
            beats[ep_name] = _data_beats(bursts)
        rows = []
        for k, b in enumerate(bursts):
            if not b.get("complete", True):
                continue
            first = int(b["start_idx"])
            last = first + len(b["beat_type"]) - 1
            rows.append((k, float(first), float(last), int(np.asarray(b["data"]).shape[0]),
                         hold in b["beat_type"]))
        out[ep_name] = rows
    return out


def _data_beats(bursts) -> list[int]:
    """The cycles of every data beat (``beat_type`` 0) in *bursts*."""
    return [int(b["start_idx"]) + i for b in bursts for i, k in enumerate(b["beat_type"]) if k == 0]


def internal_xfers(bound, module, kernel) -> dict[str, list[tuple]]:
    """Each timed endpoint's transfers for *module*, a task **inside** the csynth'd *kernel* (its
    endpoints are the kernel's internal channels, not ports), from *bound* -- the kernel top's trace
    manifest bound to the run's VCD at the kernel's scope (:func:`~waveflow.utils.trace.load_trace`).
    Rows as :func:`rtl_xfers`'s: ``(index, first, last, nwords, stalled)`` in cycles.

    A FIFO end is framed by the word counts pysim logged on the same endpoint (an internal FIFO has no
    TLAST net of its own); a stream-of-blocks end is a transfer per block: its first access and its
    release.  ``stalled``: a block commit the reader held (:meth:`~waveflow.utils.trace.BoundTrace.block_events`);
    a FIFO end is never marked here -- pysim's flag (a span longer than its prediction) covers it."""
    from waveflow.build.composite_gen import _edge_name

    where: dict[int, tuple[str, str]] = {}
    for iface in [p for i in kernel.interfaces.values() for p in i.physical_interfaces()]:
        for role, side in (("master", "write"), ("slave", "read")):
            ep = iface.endpoints.get(role)
            if ep is not None:
                where[id(ep)] = (_edge_name(kernel, iface), side)
    out: dict[str, list[tuple]] = {}
    for ep_name, (ep, _attr) in timed_ports(module).items():
        if id(ep) not in where:
            raise ValueError(f"'{module.name}': endpoint '{ep_name}' is on no internal channel of "
                             f"'{kernel.name}', so it has no RTL nets to read")
        ch, side = where[id(ep)]
        if bound.channel(ch)["kind"] == "sob":
            out[ep_name] = [(k, float(a), float(r), 1, held)
                            for k, (a, r, held) in enumerate(bound.block_events(ch, side))]
            continue
        beats = [int(b) for b in bound.fifo_beats(ch, side)]
        counts = [r[3] for r in ep.xfer_log or []]
        if sum(counts) != len(beats):
            raise ValueError(f"'{module.name}': pysim logged {sum(counts)} words on '{ep_name}', the "
                             f"trace has {len(beats)} on channel '{ch}' -- the runs differ")
        rows, i = [], 0
        for k, n in enumerate(counts):
            rows.append((k, float(beats[i]), float(beats[i + n - 1]), int(n), False))
            i += n
        out[ep_name] = rows
    return out


def _frame_by_counts(bursts, counts: list[int], hold: int, what: str) -> list[tuple]:
    """The rows of an unframed channel (one burst of every accepted beat, ``walk_handshake_bursts``)
    split into transfers of *counts* words, in order: ``(index, first, last, nwords, stalled)``, the
    beat cycles of each transfer's first and last word, and whether a *hold* cycle (the other side's)
    fell between them.  Refuses a count total the wire does not have: then the two runs did not carry
    the same words, and no timing can be read from them."""
    if not bursts:
        beats, kinds, start = [], [], 0
    else:
        (b,) = bursts
        kinds, start = list(b["beat_type"]), int(b["start_idx"])
        beats = [start + i for i, k in enumerate(kinds) if k == 0]
    if sum(counts) != len(beats):
        raise ValueError(f"{what}: pysim logged {sum(counts)} words in {len(counts)} transfers, the "
                         f"trace has {len(beats)} beats -- the runs differ, nothing to frame")
    rows, i = [], 0
    for k, n in enumerate(counts):
        first, last = beats[i], beats[i + n - 1]
        stalled = hold in kinds[first - start:last - start + 1]
        rows.append((k, float(first), float(last), int(n), stalled))
        i += n
    return rows


def phase_corpus(phase, rtl: dict[str, list[tuple]]) -> list[dict]:
    """One row per span occurrence of *phase* (its pysim :attr:`~TimedPhase.records`): the features,
    the RTL duration (from *rtl*, :func:`rtl_xfers`), pysim's duration and prediction, and whether
    either side was stalled.  A record whose transfers the RTL does not have is skipped -- reported
    by the caller as missing, never silently fitted around."""
    index = {name: {r[0]: r for r in rows} for name, rows in rtl.items()}
    out = []
    for r in phase.records:
        if r.end is None:
            continue
        (sp, si, se, _st), (ep_, ei, ee, _et) = r.start, r.end
        a, b = index.get(sp, {}).get(si), index.get(ep_, {}).get(ei)
        if a is None or b is None:
            continue
        t0 = a[1] if se == "first" else a[2]
        t1 = b[1] if ee == "first" else b[2]
        # Whether a row is training data is the RTL's question: the target is the RTL duration, and
        # pysim's own environment (its testbench's queues) is not the one measured.  pysim's flag is
        # kept beside it, for the report.
        out.append({**r.features, "span": r.span, "occurrence": r.occurrence,
                    "rtl": t1 - t0, "pysim": r.actual, "predicted": r.predicted,
                    "stalled": bool(a[4] or b[4]), "pysim_stalled": bool(r.stalled),
                    "short": bool(r.short)})
    return out


def fit_phase(phase, rows: list[dict], holdout=None, save: bool = True) -> dict:
    """Fit each span of *phase* on the clean *rows* (not stalled, not short) whose features are not
    held out,
    then report every row's residual (a span the phase declares ``fixed`` keeps its seed: reported, not
    fitted).  *holdout*: a predicate on a row's features -- those rows test
    the fit and are not used by it.  With *save*, the parameters go to the phase's ``calib_dir``
    (``<span>.json``), where the phase loads them from.  Returns ``{span: {"params", "train",
    "holdout"}}``, each row as ``(features, rtl, predicted)``."""
    import pandas as pd

    held = holdout or (lambda feats: False)
    report = {}
    for span, model in phase.tm.items():
        # Training rows: the RTL did not stall them, and their load delivered what the features say.
        mine = [r for r in rows if r["span"] == span and not r["stalled"] and not r.get("short")]
        train = [r for r in mine if not held({f: r[f] for f in phase.features})]
        test = [r for r in mine if held({f: r[f] for f in phase.features})]
        if not train:
            raise RuntimeError(f"phase {phase.name!r}, span {span!r}: no clean training row")
        bound = span in getattr(phase, "lower_bounds", ())
        if span in getattr(phase, "fixed", ()):
            # A fact of the body's structure (TimedPhase.fixed): reported against its rows, not fitted.
            model.load_params(phase.seed[span])
        elif bound:
            # A lower bound (one of several leads to one event): only the rows where it was the one
            # that held the event back sit on it; the rest are above.  Fit the lower envelope -- refit
            # on the rows at or below the fit until they stop changing.
            train = _lower_envelope(phase, span, model, train)
        elif phase.features:
            df = pd.DataFrame([{**{f: r[f] for f in phase.features}, span: r["rtl"]} for r in train])
            model.fit(df)
        else:
            # No feature: the duration is a constant, and its least-squares fit is the mean.
            model.load_params({"intercept": float(np.mean([r["rtl"] for r in train]))})
        if save and phase.calib_dir is not None:
            model.save_model(Path(phase.calib_dir) / f"{span}.json")

        def rows_of(rs):
            return [({f: r[f] for f in phase.features}, r["rtl"],
                     float(model.predict_feat({f: r[f] for f in phase.features}))) for r in rs]

        entry = {"params": model.to_params(), "train": rows_of(train), "holdout": rows_of(test)}
        if span in getattr(phase, "fixed", ()):
            # A floor (the body's structure): a row above it is another bound's doing, not a miss.
            entry["floor"] = True
        elif bound:
            # The held-out rows where this bound held test it; those where another held (above the
            # fit) are kept apart, as are the clean training rows the envelope set aside -- there the
            # bound is wrong only if it predicts later than the RTL.
            def held_row(r):
                return r["rtl"] <= float(model.predict_feat({f: r[f] for f in phase.features})) + 0.5

            kept = {id(r) for r in train}
            tested = {id(r) for r in test if held_row(r)}
            above = [r for r in mine if id(r) not in kept and id(r) not in tested]
            entry["holdout"] = rows_of([r for r in test if held_row(r)])
            entry["above"] = rows_of(above)
        report[span] = entry
    return report


def max_abs_residual(entry: dict) -> float:
    """A span's worst residual, in cycles, from its :func:`fit_phase` report entry: over its training
    and held-out rows; for a floor (a fixed span) or the rows where another bound held (``above``),
    only by how much the RTL was **shorter** than predicted -- a bound is wrong only when it is late."""
    one_sided = entry.get("above", [])
    two_sided = entry["train"] + entry["holdout"]
    if entry.get("floor"):
        one_sided, two_sided = one_sided + two_sided, []
    return max([abs(rtl - pred) for _f, rtl, pred in two_sided]
               + [max(0.0, pred - rtl) for _f, rtl, pred in one_sided] or [0.0])


# ---------------------------------------------------------------------------
# Records under identity (plans/unit_harness.md D7, Stage 3)
# ---------------------------------------------------------------------------

#: The payload kind of a timed-phase calibration record in a :class:`~waveflow.calib.record_store.
#: ModuleStore` (``target="timing"``).
PHASE_RECORD_KIND = "timed_phases"


def _lower_envelope(phase, span, model, rows, tol: float = 0.5, rounds: int = 20) -> list[dict]:
    """Fit *model* (span *span* of *phase*) to the lower envelope of *rows*: start from all of them,
    then keep refitting on those at or below the fit (within *tol* cycles).  Returns the rows it ended
    on -- the ones the bound held."""
    import pandas as pd

    def fit(rs):
        if phase.features:
            model.fit(pd.DataFrame([{**{f: r[f] for f in phase.features}, span: r["rtl"]} for r in rs]))
        else:
            model.load_params({"intercept": float(min(r["rtl"] for r in rs))})

    keep = list(rows)
    fit(keep)
    for _ in range(rounds):
        below = [r for r in rows
                 if r["rtl"] <= float(model.predict_feat({f: r[f] for f in phase.features})) + tol]
        if not below or len(below) == len(keep):
            break
        keep = below
        fit(keep)
    return keep


def module_identity(module):
    """*module*'s content-addressed identity **free of its context**: the key its phases are filed under
    -- the same wherever the module sits (its harness, behind AXI-MM), since what its ports are bound
    to is context, not structure.

    ``identify_instance`` alone is not that: it exempts the boundary from the bound check but still
    hashes each boundary port's ``queue_size`` -- the depth of whatever channel it is bound to, the
    harness's 2 or a queue view's 256 -- so one kernel got two keys (measured on stream_kernel,
    2026-10-15).  Here the module's own ports' depths -- and their halves', for a composite port such
    as a credit stream -- are blanked for the hash: a module's own ports are its boundary wherever it
    sits (markov's generator: its harness's 2 against the system's 16); likewise a slave port's
    place in the address map.  Fixing that in the identity
    itself would move every existing key with a boundary (``plans/unit_harness.md``, Stage 3 record);
    timed-phase records are new, so they start context-free.

    A class may name further attributes that are run-time state, not structure
    (``__wf_identity_exclude__``): a memory's backing store holds its contents and allocations (the
    harness allocates one region, the system several), so it is blanked too (Stage 4c)."""
    from waveflow.calib.module_key import boundary_endpoint_ids, identify_instance

    exempt = boundary_endpoint_ids(module)
    own = list((getattr(module, "endpoints", {}) or {}).values())
    own += [p for e in list(own) for p in e.physical_endpoints() if p is not e]
    eps = [ep for ep in own if hasattr(ep, "queue_size")]
    saved = [ep.queue_size for ep in eps]
    # Where a slave port sits in the address map is the system's choice too.
    placed = [ep for ep in own if getattr(ep, "addr_range", None) is not None]
    ranges = [ep.addr_range for ep in placed]
    state = [a for a in getattr(type(module), "__wf_identity_exclude__", ()) if hasattr(module, a)]
    held = {a: getattr(module, a) for a in state}
    try:
        for ep in eps:
            ep.queue_size = None
        for a in state:
            setattr(module, a, None)
        for ep in placed:
            ep.addr_range = None
        return identify_instance(module, exempt=exempt)
    finally:
        for ep, q in zip(eps, saved):
            ep.queue_size = q
        for ep, r in zip(placed, ranges):
            ep.addr_range = r
        for a, v in held.items():
            setattr(module, a, v)


def phase_declaration(module) -> dict:
    """What *module*'s timed phases are, as a record states it: per phase, its features and each
    span's two events (``"<port>.<edge>"``, by RTL port name).  A record fitted to other spans or
    features is not this module's calibration, whatever its identity says -- phases are context, so
    the identity does not move when they do."""
    ports = {ep_name: port for ep_name, (_ep, port) in timed_ports(module).items()}
    out = {}
    for ph in getattr(module, "timing_phases", {}).values():
        out[ph.name] = {
            "features": list(ph.features),
            "spans": {s: [f"{ports[a.ep.name]}.{a.edge}", f"{ports[b.ep.name]}.{b.edge}"]
                      for s, (a, b) in ph.spans.items()}}
    return out


#: The ports a module's phases were measured on, as a record states it: the top-level ports of a build of
#: its own, or internal FIFOs (a task inside a composite -- its calibration shell, or its parent).
PHASE_CONTEXTS = ("ports", "internal")


def phase_context(module) -> str:
    """Which ports *module* has where it sits: ``"internal"`` when its parent is synthesized as one
    kernel with it inside (a composite, or a calibration shell -- ``waveflow.hw.shell``), else
    ``"ports"`` (a kernel of its own: a harness's DUT, a system's device).  A record measured in the one
    does not describe the other: the same body, compiled against other port types and interfaces, runs
    its loops about a cycle apart (``plans/ssr_fft_platform_ledger.md``, Stage 4)."""
    from waveflow.hw.hw_module import kernel_name

    parent = getattr(module, "parent", None)
    return "internal" if parent is not None and kernel_name(parent) else "ports"


def phase_record(module, fits: dict, *, workload: str, part: str = "", period_ns: float = 0.0,
                 tool: str = "", cost_seconds: float = 0.0, source: str = "xsi", context: str = "ports"):
    """One timing :class:`~waveflow.calib.record_store.Record` for *module*'s fitted phases: *fits* is
    ``{phase: fit_phase report}``; the payload keeps each span's parameters, its residuals, the
    workload's digest (what a repeat compares against) and the *context* the module was measured in
    (:func:`phase_context`)."""
    if context not in PHASE_CONTEXTS:
        raise ValueError(f"phase_record: context must be one of {PHASE_CONTEXTS}, got {context!r}")
    from waveflow.calib.record_store import Provenance, Record

    ident = module_identity(module)
    phases, resid = {}, {}
    for pname, rep in fits.items():
        phases[pname] = {span: r["params"] for span, r in rep.items()}
        resid[pname] = {span: max_abs_residual(r) for span, r in rep.items()}
    rec = Record(key=ident.key, target="timing", source=source, cost_seconds=float(cost_seconds),
                 payload={"kind": PHASE_RECORD_KIND, "workload": workload, "context": context,
                          "phases": phases,
                          "declared": phase_declaration(module), "max_abs_residual": resid},
                 provenance=Provenance(signature=ident.signature, part=part,
                                       period_ns=float(period_ns), tool=tool))
    return rec, ident


def stored_phases(store, module, *, workload: str | None = None, context: str | None = None):
    """The newest timed-phase record for *module* in *store* -- verified against its identity, so a
    record of different hardware raises rather than loads -- or ``None``.  Only a record of the phases
    as declared now counts (:func:`phase_declaration`): one fitted to other spans would load the wrong
    numbers, and a repeat would mistake it for this calibration.  With *workload*, only a record
    measured on that workload counts; with *context*, only one measured in that context (a record that
    names none was measured at a top's ports)."""
    ident = module_identity(module)
    declared = phase_declaration(module)
    recs = [r for r in store.read(ident.key, "timing", identity=ident)
            if r.payload.get("kind") == PHASE_RECORD_KIND
            and r.payload.get("declared") == declared
            and (workload is None or r.payload.get("workload") == workload)
            and (context is None or r.payload.get("context", "ports") == context)]
    return recs[-1] if recs else None


def scenario_digest(sysm) -> str:
    """A digest of the scenario *sysm* writes -- every byte its testbench plays -- written to a
    scratch directory and hashed, so it is known without simulating.  Written by a fresh copy: writing
    a scenario anchors the participants to where it was written, and the scratch is deleted.

    The spacing is part of the scenario too: each stand-in's gaps and stall pattern
    (:data:`_PACING`) are driver settings, not files, and a calibration whose inputs arrive at other
    times measures other spans -- so they are hashed beside the bytes."""
    import hashlib
    import tempfile

    sysm = sysm.fresh()
    h = hashlib.sha256()
    with tempfile.TemporaryDirectory() as tmp:
        sysm.write_scenario(tmp)
        for f in sorted(Path(tmp).rglob("*")):
            if f.is_file():
                h.update(f.relative_to(tmp).as_posix().encode())
                h.update(f.read_bytes())
    for name, si in sorted((getattr(sysm, "stand_ins", None) or {}).items()):
        pacing = {a: getattr(si, a) for a in _PACING if getattr(si, a, None) not in (None, 0, [], "")}
        if pacing:
            h.update(f"{name}:{sorted((k, list(v) if isinstance(v, (list, tuple)) else v) for k, v in pacing.items())}".encode())
    return h.hexdigest()[:16]


#: A stand-in's settings that change when its words arrive (``StreamDriver``): hashed by
#: :func:`scenario_digest` when set.  Left at their defaults they add nothing, so a scenario played
#: back to back keeps the digest it had before they were hashed.
_PACING = ("burst_gap_cycles", "burst_gaps", "start_gap_cycles", "stall_pct", "stall_seed")


__all__ = ["PHASE_CONTEXTS", "PHASE_RECORD_KIND", "fit_phase", "phase_context", "module_identity", "phase_corpus", "phase_record",
           "phase_declaration", "rtl_xfers", "scenario_digest", "stored_phases", "timed_ports"]
