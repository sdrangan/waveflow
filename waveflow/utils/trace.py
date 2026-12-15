"""Bind a trace manifest to a VCD and read per-channel bursts out of it.

The consuming half of :meth:`waveflow.build.composite_gen.TopSpec.trace_manifest`.  The manifest
says which RTL net carries each channel, port and task boundary; this module resolves those names
against an actual waveform and hands back :mod:`waveflow.utils.vcd` bursts.

Why the split matters.  The manifest is derived at elaborate time and knows nothing about any
particular run; the VCD is one run and knows nothing about intent.  Binding them is where drift
shows up -- a channel renamed by codegen, or a net renamed by a new Vitis release -- and the point
of doing it by exact name is that drift becomes a loud failure instead of an empty result.

This lives in ``utils`` and not ``build`` because it depends on :mod:`waveflow.utils.vcd`; the
dependency must point this way, so codegen never imports the waveform reader.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from vcdvcd import VCDVCD

from waveflow.utils.vcd import (
    VcdParser,
    clock_sample_times,
    extract_clock_times,
    resample_signal,
)

#: Signals that may legitimately be absent, so a missing one is a fact about the design rather than
#: a broken binding.  ``tlast``: a plain ``hls::stream<ap_uint<W> >`` boundary port has no TLAST
#: wire (mem_copy's ``s_cmd``).  The AXI burst signals: absent on an AXI4-Lite bundle.
_OPTIONAL = frozenset({"tlast", "AWLEN", "WLAST", "ARLEN", "RLAST", "BVALID", "BREADY",
                       "level", "cap",
                       # a stream_of_blocks channel's lock nets: block_events() refuses when absent
                       "blk_release", "blk_ce0", "blk_full_n", "blk_empty_n"})


@dataclass(frozen=True)
class ComponentView:
    """One component's observable surface, as seen from outside it.

    At the top scope a component is not itself traced -- its *channels* are.  So "trace this
    component" means: everything arriving on the channels it consumes, everything leaving on the
    channels it produces, plus the boundary entries it touches directly.  That set is exactly the
    port event trace a latency model is built from.

    ``inputs`` / ``outputs`` are channel ids; ``boundary`` are boundary-entry ids (an AXIS port
    name, or an ``m_axi`` BUNDLE -- note a task arg names the port, e.g. ``m_in``, while the entry
    is named after its bundle, e.g. ``gmem0``).
    """
    inst: str
    id: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    boundary: tuple[str, ...]


@dataclass(frozen=True)
class Firing:
    """One firing of a component: ``start`` = its first input handshake, ``end`` = its ``ap_done``.

    ``end`` is deliberately NOT the last output beat.  An ``m_axi`` store is POSTED -- it retires
    when the adapter accepts the word, not when the beat is on the bus -- so a component keeps
    working after its last stream output.  On mem_copy's writer, ``s_done`` fires 24 cycles before
    the final W beat and 25 before the B response; anchoring on it under-measures the firing by
    ~15% and made the writer look like the *slower* stage when it is the bottleneck.

    ``ap_done`` has none of that ambiguity: HLS holds it until the firing's outstanding writes have
    responded.  A free-running TOP has no control interface, but each ``hls::task`` instance inside
    it is an ordinary ``ap_ctrl_hs`` block with ``ap_start``/``ap_continue`` tied to ``1'b1``, so
    ``ap_done`` still pulses once per firing -- and Vitis lifts the pin into the top scope where a
    level-1 ``$dumpvars`` sees it.
    """
    index: int
    start: int
    end: int

    @property
    def span(self) -> int:
        """Cycles from first input to ``ap_done``, inclusive."""
        return self.end - self.start + 1


class TraceBindError(LookupError):
    """A manifest named a net the VCD does not contain.

    Loud on purpose.  The failure this prevents is a renamed net silently yielding zero bursts,
    which reads downstream as "this channel was idle all run" -- a plausible, wrong timing model.
    """


@dataclass
class BoundTrace:
    """A manifest resolved against one VCD.

    Attributes
    ----------
    manifest : dict
        The manifest as loaded.
    parser : VcdParser
        Parser with every resolved signal already added.
    clock : str
        Full VCD name of the clock.
    resolved : dict[str, str]
        Bare manifest name -> full VCD name (which carries the ``[hi:lo]`` suffix for vectors).
    missing : dict[str, list[str]]
        Optional signals that were absent, grouped by the entry that named them.  Not an error --
        but worth reporting, since an unexpected entry here usually means the design is not the
        shape the caller assumed.
    """
    manifest: dict
    parser: VcdParser
    clock: str
    resolved: dict[str, str] = field(default_factory=dict)
    missing: dict[str, list[str]] = field(default_factory=dict)
    #: Cached clock-sample grid (mid clock-low; see `waveflow.utils.vcd.clock_sample_times`).
    _sample_grid: np.ndarray | None = field(default=None, repr=False)

    # -- lookup helpers ----------------------------------------------------------------------
    def channel(self, name: str) -> dict:
        for c in self.manifest["channels"]:
            if c["id"] == name:
                return c
        raise KeyError(f"no channel {name!r} in manifest for {self.manifest['top']!r}; "
                       f"have {[c['id'] for c in self.manifest['channels']]}")

    def port(self, name: str) -> dict:
        for p in self.manifest["boundary"]:
            if p["id"] == name:
                return p
        raise KeyError(f"no boundary entry {name!r} in manifest for {self.manifest['top']!r}; "
                       f"have {[p['id'] for p in self.manifest['boundary']]}")

    def _sigs(self, entry_signals: dict) -> dict[str, str]:
        """Manifest signal dict -> full VCD names, dropping the ones that were absent."""
        return {k: self.resolved[v] for k, v in entry_signals.items() if v in self.resolved}

    # -- extraction --------------------------------------------------------------------------
    def channel_bursts(self, name: str, side: str = "write"):
        """Bursts on one end of an internal channel.

        A ``framed`` channel passes its payload width through, so ``last`` is unpacked from the bit
        above the payload; a plain ``stream`` channel has no framing and comes back as one burst.
        """
        ch = self.channel(name)
        if ch["kind"] == "sob":
            raise ValueError(
                f"channel {name!r} is a stream_of_blocks: a ping-pong block RAM with a lock "
                f"handshake, not a FIFO, so it has no burst view. Trace its lock signals directly.")
        return self.parser.extract_fifo_bursts(
            self.clock, self._sigs(ch[side]), side=side,
            data_width=ch["width"] if ch["kind"] == "framed" else None)

    def port_bursts(self, name: str):
        """Bursts on a boundary AXI-Stream port."""
        p = self.port(name)
        if p["kind"] not in ("axis_in", "axis_out"):
            raise ValueError(f"boundary entry {name!r} is {p['kind']!r}, not an AXI-Stream port; "
                             f"use aximm_bursts() for an m_axi bundle.")
        return self.parser.extract_axis_bursts(self.clock, self._sigs(p["signals"]))

    def aximm_bursts(self, bundle: str):
        """(write_bursts, read_bursts, clk_period) for one ``m_axi`` bundle."""
        p = self.port(bundle)
        if p["kind"] != "maxi":
            raise ValueError(f"boundary entry {bundle!r} is {p['kind']!r}, not an m_axi bundle.")
        return self.parser.extract_aximm_bursts(self.clock, self._sigs(p["signals"]))

    # -- per-component views -----------------------------------------------------------------
    def component(self, inst: str) -> ComponentView:
        """Which streams a component touches, and in which direction.

        Accepts either the RTL instance (``mem_r_stream_framed_task_64_U0``) or the task body name
        (``mem_r_stream_framed_task``)."""
        task = self._task(inst)
        args = set(task.get("args", ()))

        inputs = tuple(c["id"] for c in self.manifest["channels"]
                       if c["consumer"] == task["inst"] and c["id"] in args)
        outputs = tuple(c["id"] for c in self.manifest["channels"]
                        if c["producer"] == task["inst"] and c["id"] in args)
        boundary = tuple(p["id"] for p in self.manifest["boundary"]
                         if args & set(p.get("ports", [p["id"]])))
        return ComponentView(inst=task["inst"], id=task["id"],
                             inputs=inputs, outputs=outputs, boundary=boundary)

    def _sampled(self, bare: str) -> np.ndarray:
        """A resolved net sampled once a cycle on the clock grid."""
        n = self.resolved[bare]
        self.parser.sig_info[n].get_values()
        return np.asarray(resample_signal(self.parser.sig_info[n], self._grid()))

    def fifo_beats(self, name: str, side: str) -> np.ndarray:
        """Cycles at which one end of an internal FIFO channel moved a word: ``read`` with
        ``empty_n`` (the consumer took one), or ``write`` with ``full_n`` (the producer offered one
        and it was taken)."""
        ch = self.channel(name)
        if ch["kind"] == "sob":
            raise ValueError(f"channel {name!r} is a stream_of_blocks; use block_events()")
        sig = ch[side]
        return (self._handshakes(sig["empty_n"], sig["read"]) if side == "read"
                else self._handshakes(sig["full_n"], sig["write"]))

    def block_events(self, name: str, side: str) -> list[tuple[int, int, bool]]:
        """One end of a stream_of_blocks channel, a block at a time: ``(first access, release,
        held)`` in cycles -- the task's first ``ce0`` on its block after its previous release, the
        cycle of its release pulse (``write``: the writer commits the block; ``read``: the reader
        frees it), and whether the other side held the release.

        *held* is the writer's case: the buffer (Vitis 2025.1) drops ``i_full_n`` once one block is
        committed and not yet freed, and a commit waits for ``i_full_n`` -- so a writer may fill the
        next block while the reader holds the last, but releases it only after the reader's release.
        A commit with ``i_full_n`` low the cycle before it waited for the reader.  A block released
        with no access in between (an empty one) has ``first == release``."""
        ch = self.channel(name)
        if ch["kind"] != "sob":
            raise ValueError(f"channel {name!r} is a FIFO; use fifo_beats()")
        sig = ch.get(side, {})
        if sig.get("blk_release") not in self.resolved or sig.get("blk_ce0") not in self.resolved:
            raise TraceBindError(f"channel {name!r}: no {side}-side lock nets in this trace "
                                 f"(manifest {sig or '{}'}); block events need a level-1 dump of "
                                 f"the kernel's top")
        rel = np.nonzero(self._sampled(sig["blk_release"]) != 0)[0]
        ce = np.nonzero(self._sampled(sig["blk_ce0"]) != 0)[0]
        full = (self._sampled(sig["blk_full_n"]) if side == "write" and
                sig.get("blk_full_n") in self.resolved else None)
        out, prev = [], -1
        for r in rel:
            acc = ce[(ce > prev) & (ce <= r)]
            held = bool(full is not None and r > 0 and full[r - 1] == 0)
            out.append((int(acc[0]) if len(acc) else int(r), int(r), held))
            prev = int(r)
        return out

    def _handshakes(self, valid: str, ready: str) -> np.ndarray:
        """Cycle indices where a valid/ready pair fires."""
        def _s(bare):
            n = self.resolved[bare]
            self.parser.sig_info[n].get_values()
            return np.asarray(resample_signal(self.parser.sig_info[n], self._grid()))
        return np.nonzero((_s(valid) != 0) & (_s(ready) != 0))[0]

    def _grid(self) -> np.ndarray:
        if self._sample_grid is None:
            self._sample_grid = clock_sample_times(
                extract_clock_times(self.parser.sig_info[self.clock]))
        return self._sample_grid

    def component_firings(self, inst: str) -> tuple[Firing, ...]:
        """Per-firing windows for a component, anchored on ``ap_done``.

        This is the right window for measuring a component's occupancy, and the reason is in
        :class:`Firing`: a stream-beat-derived window is wrong whenever the component has posted
        ``m_axi`` writes.  Use this rather than inferring a window from
        :meth:`component_bursts`.

        A firing starts at its first input handshake -- on any channel it consumes -- after the
        previous firing completed.  That excludes time the component spent waiting to be *given*
        work, so a firing's span is its own cost plus whatever it stalled on mid-firing.

        If a firing has **no** fresh arrival (its input was already buffered when it began, which
        happens whenever an upstream driver runs ahead), the start falls back to the cycle after the
        previous ``ap_done``.  The firing is still returned: it happened, and dropping it would make
        the row count disagree with ``task_done_cycles`` and silently lose a sample.
        """
        view = self.component(inst)
        done = np.asarray(self.task_done_cycles(inst))

        ins: list[np.ndarray] = []
        for cid in view.inputs:
            ch = self.channel(cid)
            if ch["kind"] == "sob":
                continue
            ins.append(self._handshakes(ch["read"]["empty_n"], ch["read"]["read"]))
        for pid in view.boundary:
            p = self.port(pid)
            if p["kind"] == "axis_in":
                ins.append(self._handshakes(p["signals"]["tvalid"], p["signals"]["tready"]))
        if not ins:
            raise ValueError(f"{inst!r} consumes no observable input channel, so a firing has no "
                             f"start; use task_done_cycles() for completion events alone.")
        arrivals = np.unique(np.concatenate(ins))

        firings: list[Firing] = []
        prev = -1
        for j, end in enumerate(done):
            after = arrivals[(arrivals > prev) & (arrivals <= end)]
            start = int(after[0]) if len(after) else min(prev + 1, int(end))
            firings.append(Firing(index=j, start=start, end=int(end)))
            prev = int(end)
        return tuple(firings)

    def channel_blocked(self, name: str, lo: int, hi: int) -> int:
        """Cycles in ``[lo, hi]`` where channel *name* sat at capacity — i.e. its producer was
        blocked.

        Read from the FIFO's own occupancy counters, not from the write handshake.  HLS gates the
        write enable, so a producer stalled on a full channel never asserts ``write`` and a
        ``write & !full_n`` metric reports zero backpressure while the producer is stuck.  Returns
        ``0`` if the design exposes no counters for this channel.
        """
        ch = self.channel(name)
        d = ch.get("depth", {})
        lvl, cap = d.get("level"), d.get("cap")
        if not lvl or not cap or lvl not in self.resolved or cap not in self.resolved:
            return 0

        def _s(bare):
            n = self.resolved[bare]
            self.parser.sig_info[n].get_values()
            return np.asarray(resample_signal(self.parser.sig_info[n], self._grid()))

        level, capacity = _s(lvl), _s(cap)
        top = int(capacity.max()) if capacity.size else 0
        if top <= 0:
            return 0
        return int((level[lo:hi + 1] >= top).sum())

    def component_bursts(self, inst: str) -> dict[str, dict]:
        """Every channel beat arriving at and leaving one component.

        For a component's *occupancy* use :meth:`component_firings` instead -- the last beat here
        is not the end of its work when it has posted ``m_axi`` writes.

        Note which END of each channel is read, because it is easy to get backwards and the wrong
        one answers a different question: an INPUT channel is read from its ``read`` side (when this
        component *took* the word) and an OUTPUT from its ``write`` side (when it *offered* one).
        The other end belongs to the peer, and the gap between the two is the channel's occupancy.

        Returns ``{"in": {channel: bursts}, "out": {channel: bursts}}``.  ``sob`` channels are
        skipped -- they have no burst view.
        """
        view = self.component(inst)

        def _side(ids, side):
            out = {}
            for ch in ids:
                if self.channel(ch)["kind"] == "sob":
                    continue
                out[ch] = self.channel_bursts(ch, side=side)[0]
            return out

        return {"in": _side(view.inputs, "read"), "out": _side(view.outputs, "write")}

    def _task(self, inst: str) -> dict:
        """Resolve an RTL instance, a configuration-qualified id, or a bare task body to its entry.

        The bare body is matched only after both exact forms miss, and an **ambiguous** one raises:
        a top may hold the same body at two different template arg sets (a 32-bit and a 64-bit
        reader), and those are different hardware with different timing.  Silently returning the
        first would attribute one's measurements to the other.
        """
        for t in self.manifest["tasks"]:
            if t["inst"] == inst or t["id"] == inst:
                return t

        by_body = [t for t in self.manifest["tasks"] if t.get("body") == inst]
        if len(by_body) == 1:
            return by_body[0]
        if by_body:
            raise KeyError(
                f"task body {inst!r} is ambiguous in {self.manifest['top']!r}: it is instantiated at "
                f"{[t['id'] for t in by_body]}. Name the configuration you mean.")
        raise KeyError(
            f"no task {inst!r} in manifest for {self.manifest['top']!r}; have "
            f"{[t['id'] for t in self.manifest['tasks']]}")

    def task_done_cycles(self, task_inst: str):
        """Rising edges of a task's ``ap_done`` -- one per firing.

        In a free-running top this is the only non-degenerate ``ap_*`` pin: ``ap_start`` is tied
        high and ``ap_idle`` never asserts, so a task reads as busy for the entire run.  ``ap_done``
        still pulses once per job, which makes it a free per-job completion event -- but the
        matching START has to come from the job's first input handshake, not from ``ap_start``.
        """
        name = self.resolved[self._task(task_inst)["signals"]["ap_done"]]
        self.parser.sig_info[name].get_values()
        v = np.asarray(resample_signal(self.parser.sig_info[name], self._grid()))
        return np.nonzero((v[1:] != 0) & (v[:-1] == 0))[0] + 1


def load_trace(manifest: dict | str | Path, vcd_path: str | Path,
               scope: str | None = None) -> BoundTrace:
    """Resolve *manifest* against the VCD at *vcd_path*.

    Parameters
    ----------
    manifest : dict | str | Path
        A manifest dict, or a path to the JSON emitted at build time.
    vcd_path : str | Path
        The waveform, as written by a ``vcd_dumper`` top.
    scope : str, optional
        The dotted VCD scope of the top's own nets -- for a kernel inside a system top, the
        instance path (``systolic_unit_sys.u_systolic_unit_sub.u_systolic_unit``).  Default: the
        manifest's top.

    Raises
    ------
    TraceBindError
        If the top's scope is absent, or any required net is missing.
    """
    if not isinstance(manifest, dict):
        manifest = json.loads(Path(manifest).read_text(encoding="utf-8"))

    vcd = VCDVCD(str(vcd_path))
    top = scope or manifest["top"]

    # A VCD names a vector `<scope>.<net>[hi:lo]`; index by the bare name within the top scope.
    # The suffix is not cosmetic -- SigInfo infers the signal's WIDTH from it, and a name without
    # one silently infers width 1, so the full name is what has to be added to the parser.
    by_bare: dict[str, str] = {}
    head = top + "."
    for full in vcd.signals:
        if not full.startswith(head):
            continue
        rest = full[len(head):]
        if "." in rest.split("[")[0]:      # a net of a scope below this one
            continue
        by_bare.setdefault(rest.split("[")[0], full)

    if not by_bare:
        scopes = sorted({s.partition('.')[0] for s in vcd.signals})
        raise TraceBindError(
            f"no signals under scope {top!r} in {vcd_path}. Scopes present: {scopes}. "
            f"A $dumpvars naming a different top, or a dump that never ran?")

    # Vitis names a task instance `<body>_<template args>_U0` -- or `<body>_U0` (Vitis 2025.1 did so
    # for the systolic engine's loaders and store, whose full names run past ~64 characters).  The
    # manifest predicts the first; bind whichever the trace has, by the instance's own pins.
    renames: dict[str, str] = {}
    for t in manifest.get("tasks", ()):
        inst, short = t.get("inst"), f"{t.get('body')}_U0"
        if inst and inst != short and f"{inst}_ap_start" not in by_bare \
                and f"{short}_ap_start" in by_bare:
            renames[inst] = short
    # Vitis 2025.1 also spells a framed port's word type more than one way: ``framed_word_32`` (the
    # prediction, markov's chain core), ``framed_word`` (an arbiter-demux pair's tasks), and the width
    # on the last of several only (a dispatcher pool's arbiter).  The ``<body>_<template args>`` prefix
    # (the task's ``id``) is codegen's and holds; when neither name above has pins in the trace, bind
    # the ONE instance whose pins carry that prefix -- two would be ambiguous, and stay unbound.  And it
    # has named a task ``<body>_id_U0`` (a dispatcher pool's dispatcher and arbiter, built on 2026-12-15:
    # ``plans/ssr_fft_platform_ledger.md`` Stage 10): with no instance of that prefix either, the ONE
    # instance not already bound whose pins carry ``<body>_``.
    pins = [b[: -len("_ap_start")] for b in by_bare if b.endswith("_U0_ap_start")]
    claimed = {t.get("inst") for t in manifest.get("tasks", ()) if f"{t.get('inst')}_ap_start" in by_bare}
    for t in manifest.get("tasks", ()):
        inst, tid = t.get("inst"), t.get("id")
        if not inst or not tid or inst in renames or f"{inst}_ap_start" in by_bare:
            continue
        found = [p for p in pins if p.startswith(f"{tid}_")]
        if not found and t.get("body"):
            taken = claimed | set(renames.values())
            found = [p for p in pins if p.startswith(f"{t['body']}_") and p not in taken]
        if len(found) == 1:
            renames[inst] = found[0]
    if renames:
        text = json.dumps(manifest)
        for inst, short in renames.items():
            text = text.replace(inst, short)
        manifest = json.loads(text)

    parser = VcdParser(vcd)
    bound = BoundTrace(manifest=manifest, parser=parser, clock="")

    def _resolve(key: str, bare: str, owner: str) -> None:
        """Bind one manifest entry.  *key* is the ROLE (``tlast``, ``AWLEN``, ``din``) -- which is
        what decides whether absence is allowed -- and *bare* is the net name it points at."""
        full = by_bare.get(bare)
        if full is None:
            if key in _OPTIONAL:
                bound.missing.setdefault(owner, []).append(bare)
                return
            raise TraceBindError(
                f"{top}: manifest names {bare!r} (as {key!r} of {owner}) but the VCD has no such "
                f"net. Either codegen renamed it, or this VCD is from a different design/level -- "
                f"a level-1 $dumpvars of the top is what the manifest assumes.")
        bound.resolved[bare] = full
        if full not in parser.sig_info:
            parser.add_signal(full, numeric_type="uint")

    _resolve("clock", manifest["clock"], "clock")
    bound.clock = bound.resolved[manifest["clock"]]

    for t in manifest["tasks"]:
        for key, sig in t["signals"].items():
            _resolve(key, sig, f"task {t['inst']}")
    for p in manifest["boundary"]:
        for key, sig in p["signals"].items():
            _resolve(key, sig, f"boundary {p['id']}")
    for c in manifest["channels"]:
        for side in ("write", "read", "depth"):
            for key, sig in c.get(side, {}).items():
                _resolve(key, sig, f"channel {c['id']}.{side}")

    return bound
