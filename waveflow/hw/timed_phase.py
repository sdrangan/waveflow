"""timed_phase.py — timing a module's body between events at its ports (``plans/pipelined_ops.md``).

A module **declares** its timed phases once, beside its endpoints; its body reads and writes as it
always has and, between them, lets the phase wait its predicted duration::

    # __post_init__
    self.compute_phase = TimedPhase(
        "compute", spans={"compute_time": (self.s_in.last, self.m_out.first)}, features=("n",))
    self.add_timing_phase(self.compute_phase)

    # the body, per message (Pattern 1: sequential load, compute, store)
    x = yield from self.s_in.get_array(Float32, n)        # returns at s_in.last
    y = compute(x)
    yield self.compute_phase.timeout(n=n)                 # waits compute_time; opens the record
    yield from self.m_out.write(y)                        # its first beat closes the record

The two rules (the plan's): a **span** is the time between two endpoint events -- a transfer's first or
last beat (:class:`TimingEvent`, ``ep.first`` / ``ep.last``) -- whose duration is a deterministic
function of **features** known before the first event; its **model** learns that function.  Every event
is mechanically measurable at RTL (the endpoint's handshake) and logged by pysim's own transfer
primitive (``Xfer`` records on each endpoint that carries a declared event).  A phase and its model are
one object: the spans are the model's named targets.  Durations are in **cycles** of the owner's clock,
so a fit is clock-independent.

The pieces: :class:`TimingEvent`, :class:`TimedPhase`, :class:`LinearTiming` (the default model
family), :class:`PhaseRecord` (one occurrence, pysim's half of the calibration corpus), and
:func:`note_transfer` -- the hook the endpoints call when a logged transfer ends.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

EDGES = ("first", "last")


@dataclass(frozen=True, eq=False)
class TimingEvent:
    """A marker on one endpoint: the ``first`` or ``last`` beat of each of its transfers.

    Names an **operation on an endpoint**, never a role ("load", "store") and never a message: which
    transfer an occurrence refers to is bound at run time.  Build it from the endpoint --
    ``self.s_in.first`` -- rather than directly."""

    ep: Any
    edge: str
    #: An ``m_axi`` endpoint's AXI channel ("R" / "W"); a stream has none.  (``m_axi`` events are
    #: deferred in the plan; the field keeps the door open.)
    channel: str | None = None

    def __post_init__(self) -> None:
        if self.edge not in EDGES:
            raise ValueError(f"a timing event is an endpoint's 'first' or 'last' beat, not {self.edge!r}")

    def __repr__(self) -> str:
        return f"{getattr(self.ep, 'name', '?')}.{self.edge}"


@dataclass
class LinearTiming:
    """The default model family: each span's duration is ``intercept + sum(coef_f * feature_f)``
    cycles -- one :class:`~waveflow.calib.calib.LinCalibModel` per span (``CalibModel``'s rule: one
    model per target), over the phase's features.

    A family states the law's **shape**, never its numbers: the numbers are fitted, or loaded from the
    calibration store, or -- before either -- the phase's ``seed``."""

    def build(self, phase: "TimedPhase") -> dict:
        from waveflow.calib.calib import LinCalibModel

        feats = list(phase.features)
        out = {}
        for span in phase.spans:
            seed = {f: 0.0 for f in feats}
            seed["intercept"] = 0.0
            seed.update((phase.seed or {}).get(span, {}))
            out[span] = LinCalibModel(basis=feats, target=span, name=f"{phase.name}.{span}",
                                      fit_intercept=True, coeff_names=feats, seed=seed)
        return out


@dataclass
class PhaseRecord:
    """One occurrence of a phase, per span: where it started and ended (``(endpoint name, transfer
    index, edge, time)``), the features, the predicted and the actual duration (cycles), and whether
    the environment held it (the actual is later than predicted, or a transfer it rests on stalled).
    pysim's half of the calibration corpus: the RTL half is the same events, measured at the ports,
    joined on ``(endpoint, index)``."""

    phase: str
    span: str
    occurrence: int
    start: tuple
    features: dict
    predicted: float
    end: tuple | None = None
    actual: float | None = None
    stalled: bool = False
    #: The shortest duration pysim can realize for this span, in cycles: a write's first beat is a
    #: cycle after it starts, so a span ending at one is at least 1.  Not exceeding it is not a stall.
    floor: float = 0.0
    #: The load delivered fewer words than it requested (a burst that ended early, at TLAST): the
    #: declared features describe the request, not what moved.  A legitimate run, but not a sample
    #: of the law the features state -- left out of a fit.
    short: bool = False


@dataclass
class PipelineResult:
    """What :meth:`TimedPhase.pipeline` did: ``y``, the compute's result (what was written), and the
    two transfers -- ``load`` (how many words arrived, when, whether it stalled) and ``store``."""

    y: Any
    load: Any
    store: Any


class TimedPhase:
    """A declared timed phase: named **spans** (each a pair of :class:`TimingEvent`\\ s), the
    **features** its durations depend on, and its model.

    Registered like an endpoint -- construct, assign, then ``self.add_timing_phase(phase)`` -- which
    binds it to its **owner**, the module: through the owner it reaches the clock and checks that every
    event is on one of the module's own endpoints.

    * :meth:`timeout` -- Pattern 1, a sequential body: wait one span, measured from its start event,
      and arrange for the next transfer on its end endpoint to close the record.
    * :meth:`pipeline` -- Pattern 2, a pipelined load, compute, store.
    * :meth:`produce` -- Pattern 3, a write paced by its producer (a loop that makes the words).
    * :attr:`tm` -- the learned functions, one per span (:class:`LinearTiming` by default), usable with
      no simulator: :meth:`predict` is plain arithmetic.
    * :attr:`records` -- every occurrence (:class:`PhaseRecord`), the pysim half of a calibration.
    """

    #: Context, never structure: a phase predicts something *about* a module (``CalibModel``'s rule),
    #: so a module's content-addressed identity must not move when its phases or their numbers do.
    __wf_structure_context__: ClassVar[bool] = True

    def __init__(self, name: str, spans: dict, features=(), tm=None, seed: dict | None = None,
                 calib_dir: str | Path | None = None, fixed=()):
        if not spans:
            raise ValueError(f"phase {name!r}: a phase has at least one span")
        for span, ends in spans.items():
            if (not isinstance(ends, tuple) or len(ends) != 2
                    or not all(isinstance(e, TimingEvent) for e in ends)):
                raise TypeError(f"phase {name!r}, span {span!r}: a span is (start event, end event), "
                                f"each an endpoint's .first or .last -- got {ends!r}")
        bad = [f for f in fixed if f not in spans or not (seed and f in seed)]
        if bad:
            raise ValueError(f"phase {name!r}: a fixed span needs a span and a seed of that name: {bad}")
        self.name = name
        self.spans: dict[str, tuple[TimingEvent, TimingEvent]] = dict(spans)
        #: Spans whose value is a fact of the body's structure, not a measurement to fit: a calibration
        #: measures and reports them, and files the seed (``fit_phase``).  A free-running element loop's
        #: fill is one: its input paces its output (the tail, the last input plus the latency, ends the
        #: burst), so the fill bound beside it is 0, while the measured fill is the burst's length.
        self.fixed: frozenset[str] = frozenset(fixed)
        self.features: tuple[str, ...] = tuple(features)
        #: Seed numbers per span, ``{span: {"intercept": c, feature: coef}}``: what the model predicts
        #: before any fit.  A starting point, replaced by fitted parameters when the store has them.
        self.seed = seed
        #: Where fitted parameters live (``<calib_dir>/<span>.json``); ``None``: the seed only.
        self.calib_dir = Path(calib_dir) if calib_dir is not None else None
        self.family = tm if tm is not None else LinearTiming()
        #: Spans that share their end event with another: each a LOWER BOUND on that event (it comes
        #: when every one of them allows), fitted to the lower envelope of its rows (``fit_phase``).
        ends: dict = {}
        for s, (_a, b) in self.spans.items():
            ends.setdefault((id(b.ep), b.edge), []).append(s)
        self.lower_bounds: frozenset[str] = frozenset(s for g in ends.values() if len(g) > 1 for s in g)
        self.owner = None
        self.records: list[PhaseRecord] = []
        self._models: dict | None = None
        self._used: dict[str, int] = {}          # start endpoint name -> last transfer index used
        self._occurrences = 0

    def __repr__(self) -> str:
        return f"TimedPhase({self.name!r}, spans={self.spans!r}, features={self.features!r})"

    # -- the model -------------------------------------------------------------------------------
    @property
    def tm(self) -> dict:
        """``{span: model}`` -- loaded from :attr:`calib_dir` when it holds fitted parameters, else
        from the seed."""
        if self._models is None:
            models = self.family.build(self)
            stored = self._stored_params()
            for span, m in models.items():
                if stored is not None and span in stored:
                    m.load_params(stored[span])
                    continue
                path = self.calib_dir / f"{span}.json" if self.calib_dir is not None else None
                m.load_or_default(path)
            self._models = models
        return self._models

    def _stored_params(self) -> dict | None:
        """``{span: params}`` from a record store, when :attr:`calib_dir` is one (it holds a
        ``modules/`` directory, ``plans/unit_harness.md`` D7): the newest timed-phase record filed
        under the owner's identity -- found from the identity alone, verified against it, and measured
        in the owner's context if there is one (:func:`~waveflow.calib.phases.phase_context`) -- else
        ``None`` (the per-span files, or the seed)."""
        if self.calib_dir is None or self.owner is None or not (self.calib_dir / "modules").is_dir():
            return None
        from waveflow.calib.phases import phase_context, stored_phases
        from waveflow.calib.record_store import ModuleStore

        # The record measured on the ports the module has where it sits (inside a composite: internal
        # FIFOs; alone: a top's ports), else the newest of either -- a module calibrated only one way.
        store = ModuleStore(self.calib_dir)
        rec = (stored_phases(store, self.owner, context=phase_context(self.owner))
               or stored_phases(store, self.owner))
        return None if rec is None else rec.payload["phases"].get(self.name)

    def predict(self, **feats) -> dict[str, float]:
        """The predicted duration of every span, in cycles (never negative), for *feats* -- which must
        be exactly the declared features."""
        self._check_features(feats)
        return {span: max(0.0, float(m.predict_feat(feats))) for span, m in self.tm.items()}

    def _check_features(self, feats: dict) -> None:
        missing = [f for f in self.features if f not in feats]
        extra = [f for f in feats if f not in self.features]
        if missing or extra:
            raise TypeError(f"phase {self.name!r} declares features {list(self.features)}; "
                            f"got {sorted(feats)} (missing {missing}, unexpected {extra})")

    # -- binding ---------------------------------------------------------------------------------
    def events(self) -> list[TimingEvent]:
        out: list[TimingEvent] = []
        for s, e in self.spans.values():
            out += [x for x in (s, e) if all(x is not y for y in out)]
        return out

    def _bind(self, owner) -> None:
        if self.owner is not None and self.owner is not owner:
            raise RuntimeError(f"phase {self.name!r} is already registered on "
                               f"'{getattr(self.owner, 'name', '?')}'")
        own = list(getattr(owner, "endpoints", {}).values())
        # A composite endpoint's halves (a credit stream's forward and credit streams) are the
        # module's own too: at RTL each is a port of its own.
        own += [p for e in list(own) if hasattr(e, "physical_endpoints")
                for p in e.physical_endpoints() if p is not e]
        for ev in self.events():
            if all(ev.ep is not e for e in own) and getattr(ev.ep, "comp", None) is not owner:
                raise ValueError(
                    f"phase {self.name!r} on '{owner.name}': event {ev!r} is on an endpoint that is not "
                    f"the module's own.  A span uses only the module's own boundary endpoints; a span "
                    f"between two modules belongs to the composite that holds both.")
        self.owner = owner

    def _period(self, ep) -> float:
        clk = getattr(self.owner, "clk", None) or getattr(getattr(ep, "interface", None), "clk", None)
        if clk is None:
            raise RuntimeError(f"phase {self.name!r}: no clock -- the owner has no clk and the endpoint's "
                               f"interface none either")
        return float(clk.period)

    # -- Pattern 1 -------------------------------------------------------------------------------
    def timeout(self, **feats):
        """Pattern 1: wait this phase's one span, measured from its start event, and open its record;
        the next transfer on the span's end endpoint closes it.  Returns one SimPy event -- ``yield`` it.

        Raises if the start endpoint has no transfer this phase has not already used (the body did
        not do the transfer the declaration names), or if the features are not the declared ones."""
        if self.owner is None:
            raise RuntimeError(f"phase {self.name!r} is not registered: call the module's "
                               f"add_timing_phase(phase) in __post_init__")
        ends = {(id(b.ep), b.edge) for _a, b in self.spans.values()}
        if len(self.spans) != 1 and len(ends) != 1:
            raise RuntimeError(f"phase {self.name!r} has {len(self.spans)} spans; timeout() waits one, or "
                               f"several that end at one event -- a pipelined phase runs through "
                               f"pipeline()")
        self._check_features(feats)
        if len(self.spans) > 1:
            return self._timeout_leads(feats)
        (span, (start, end)), = self.spans.items()
        ep = start.ep
        log = ep.xfer_log
        used = self._used.get(ep.name, -1)
        held = _held_first(ep, start, used)
        if held is not None:
            index, first, last, _n, stalled = held
        elif not log or log[-1][0] <= used:
            raise RuntimeError(
                f"phase {self.name!r}: span {span!r} starts at {start!r}, but '{ep.name}' has no "
                f"transfer since this phase last ran -- the body must complete a transfer on "
                f"'{ep.name}' before timeout()")
        else:
            index, first, last, _n, stalled = log[-1]
        self._used[ep.name] = index
        t_start = first if start.edge == "first" else last
        per = self._period(ep)
        dur = self.predict(**feats)[span]
        env = self.owner.env
        # A write's first beat follows its start by a cycle: a span ending at one starts the write a
        # cycle before the deadline, so the beat lands on it -- and cannot be shorter than that cycle.
        lead = per if end.edge == "first" and _is_writer(end.ep) else 0.0
        rec = PhaseRecord(self.name, span, self._occurrences, (ep.name, index, start.edge, t_start),
                          dict(feats), dur, stalled=bool(stalled), floor=1.0 if lead else 0.0)
        self._occurrences += 1
        self.records.append(rec)
        _open(self.owner).append((rec, end, per))
        return env.timeout(max(0.0, t_start + dur * per - lead - env.now))

    def _timeout_leads(self, feats: dict):
        """:meth:`timeout` for a phase of several spans ending at one event -- **leads**, each a lower
        bound: the end event comes when every lead allows (a command's first answer waits for its
        command *and* for the previous command to finish).  A lead whose start endpoint has had no
        transfer since this phase last ran is absent this time (the first command has no previous
        one); at least one must be there.  Each present lead opens a record, closed by the next
        transfer on the end endpoint."""
        pred = self.predict(**feats)
        env = self.owner.env
        starts = []
        for span, (start, end) in self.spans.items():
            ep = start.ep
            log = ep.xfer_log
            used = self._used.get(ep.name, -1)
            held = _held_first(ep, start, used)
            if held is not None:
                index, first, last, _n, stalled = held
            elif log and log[-1][0] > used:
                index, first, last, _n, stalled = log[-1]
            else:
                continue
            starts.append((span, start, end, index, first if start.edge == "first" else last, stalled))
        if not starts:
            raise RuntimeError(f"phase {self.name!r}: none of its leads {list(self.spans)} has a transfer "
                               f"at its start since this phase last ran")
        due = 0.0
        occ = self._occurrences
        self._occurrences += 1
        for span, start, end, index, t_start, stalled in starts:
            self._used[start.ep.name] = index
            per = self._period(start.ep)
            lead = per if end.edge == "first" and _is_writer(end.ep) else 0.0
            due = max(due, t_start + pred[span] * per - lead)
            rec = PhaseRecord(self.name, span, occ, (start.ep.name, index, start.edge, t_start),
                              dict(feats), pred[span], stalled=bool(stalled),
                              floor=1.0 if lead else 0.0)
            self.records.append(rec)
            _open(self.owner).append((rec, end, per))
        return env.timeout(max(0.0, due - env.now))


    # -- Pattern 2 -------------------------------------------------------------------------------
    def pipeline(self, compute, load, store, overlap: int = 0, **feats):
        """Pattern 2: a pipelined load, compute, store -- the HLS loop that reads a word, computes,
        writes a word.  ``r = yield from phase.pipeline(compute, load=self.s_in.get_array(T, n),
        store=self.m_out.write_array(T, n), nwords=...)`` -- the load and the store are the same reads and
        writes a sequential body makes, **deferred** (a read not run, a write given no data), ``compute``
        the pure function between
        them, given what the load's read returns and checked against what the store writes.  Returns a
        :class:`PipelineResult`: ``r.y`` is ``compute``'s result (what was written), ``r.load`` and
        ``r.store`` the two transfers -- a body that decides from its input (a burst that ended early)
        reads ``len(r.y.val)`` or ``r.load.nwords``, so ``compute`` stays a pure function.

        The phase must declare two spans: one from the load endpoint's ``first`` to the store
        endpoint's ``first`` (the latency), one from the store's ``first`` to its ``last`` (the fill);
        and may declare **leads**, spans from another endpoint's event to the store's ``first`` -- a
        command the body read before the load (the store then starts when the latency and every lead
        allow; each is a lower bound, fitted to the rows where it held the store back);
        ``load`` and ``store`` must be on those endpoints -- the declaration and the call are checked
        against each other.  The waits (the plan's Pattern 2): every time is a real event plus a
        prediction, never backdated::

            L.first                -> the words are in hand; y = compute(decoded words)
            L.first + latency      -> the store begins (S.first), when its bus allows
            S.first + fill         -> then the load ends: L.last >= L.first + (n - 1) beats
            L.last  + latency      -> the tail: the last output needs the last input
            S.last                 -> the store ends: delivered, waiting for room

        **Several loads** (``load=(ep_a.get(...), ep_b.get(...))``): a word of each in, a word out -- an
        element stage on inputs that arrive aligned.  ``compute`` takes one argument a load; the phase
        declares a latency span from each load's ``first`` to the store's ``first`` (each a lower
        bound: the store starts when every input allows) and the fill.  ``r.load`` is then the tuple
        of the loads' transfers.

        **overlap** = *k* > 0: a **free-running** stage (the HLS ``while (1)`` element loop, no message
        between frames), whose next frame is read while this one's store is still leaving -- the
        latency is a latency, not a cost a frame.  The body returns once its loads are read; the store
        finishes in the background, up to *k* in flight and in order (*k* = 2: a frame written while
        the next is read).  ``r.store`` is then ``None``: the store has not happened yet."""
        if self.owner is None:
            raise RuntimeError(f"phase {self.name!r} is not registered: call the module's "
                               f"add_timing_phase(phase) in __post_init__")
        self._check_features(feats)
        loads = tuple(load) if isinstance(load, (tuple, list)) else (load,)
        if not all(hasattr(ld, "decode") for ld in loads) or not hasattr(store, "check"):
            raise TypeError(f"phase {self.name!r}: pipeline() takes deferred transfers -- "
                            f"load=ep.get_array(T, n) / get_schema(T) / get(), "
                            f"store=ep.write_array(T, n) / write_schema(T)")
        if len(loads) > 1 or overlap:
            return (yield from self._pipeline_many(compute, loads, store, int(overlap), feats))
        lat, fill, leads = self._pipeline_spans(load.ep, store.ep)
        env, per = self.owner.env, self._period(store.ep)
        pred = self.predict(**feats)
        t_lat, t_fill = pred[lat] * per, pred[fill] * per
        starts = self._lead_starts(leads)
        due_leads = max((t + pred[ld] * per for ld, (_s, _i, t) in starts.items()), default=0.0)

        lx = yield from load.ep.begin_read(pending_ok=True)
        y = store.check(compute(load.decode(lx.data)))
        # The store's first beat a cycle after begin: when the load's latency and every lead allow.
        yield _until(env, max(lx.first + t_lat, due_leads) - per)
        sx = yield from store.ep.begin(y)
        # The load ends when its last word is read -- delivered, and a word a cycle after the first --
        # which frees its words' room then, not when the store is done.
        yield from load.ep.end_read(lx, charge_beats=True)
        # A load that came short (TLAST before the words asked for): the fill was fitted on the words
        # the features ask for, so it is not this occurrence's. The store's own beats, a word a cycle
        # on its wire, and the tail rule price it instead (the RTL's loop exits at the TLAST).
        asked = load.nwords()
        if asked is not None and lx.nwords < asked:
            t_fill = 0.0
        yield _until(env, max(sx.first + t_fill, lx.last + t_lat))
        yield from store.ep.end(sx)

        occ = self._occurrences
        self._occurrences += 1
        stalled = bool(lx.stalled or sx.stalled)
        asked = load.nwords()
        short = asked is not None and lx.nwords < asked
        self.records.append(PhaseRecord(
            self.name, lat, occ, (load.ep.name, lx.index, "first", lx.first), dict(feats), pred[lat],
            end=(store.ep.name, sx.index, "first", sx.first), actual=(sx.first - lx.first) / per,
            stalled=stalled or (sx.first - lx.first) / per > pred[lat] + 1e-6, short=short))
        self.records.append(PhaseRecord(
            self.name, fill, occ, (store.ep.name, sx.index, "first", sx.first), dict(feats), pred[fill],
            end=(store.ep.name, sx.index, "last", sx.last), actual=(sx.last - sx.first) / per,
            stalled=stalled or (sx.last - sx.first) / per > pred[fill] + 1e-6, short=short))
        for ld, (start, index, t0) in starts.items():
            self.records.append(PhaseRecord(
                self.name, ld, occ, (start.ep.name, index, start.edge, t0), dict(feats), pred[ld],
                end=(store.ep.name, sx.index, "first", sx.first), actual=(sx.first - t0) / per,
                stalled=stalled or (sx.first - t0) / per > pred[ld] + 1e-6, short=short))
        return PipelineResult(y, lx, sx)

    def _lead_starts(self, leads) -> dict:
        """``{lead: (start event, transfer index, time)}``: each lead span's start, the latest transfer
        on its endpoint since this phase last ran (:meth:`produce`'s rule), marked used."""
        starts = {}
        for lead in leads:
            start = self.spans[lead][0]
            log = start.ep.xfer_log
            used = self._used.get(start.ep.name, -1)
            if not log or log[-1][0] <= used:
                raise RuntimeError(
                    f"phase {self.name!r}: span {lead!r} starts at {start!r}, but '{start.ep.name}' "
                    f"has no transfer since this phase last ran")
            index, first, last, _n, _st = log[-1]
            starts[lead] = (start, index, first if start.edge == "first" else last)
        for start, index, _t in starts.values():
            self._used[start.ep.name] = index
        return starts

    def _pipeline_many(self, compute, loads, store, overlap: int, feats: dict):
        """:meth:`pipeline` with several loads, or overlapped (*overlap* stores in flight)."""
        lats, fill = self._pipeline_spans_many([ld.ep for ld in loads], store.ep)
        env, per = self.owner.env, self._period(store.ep)
        pred = self.predict(**feats)
        slots = lock = None
        if overlap:
            slots, lock = self._overlap(overlap)
            yield slots.get(1)                       # where intake blocks stays in the body
        lxs = []
        for ld in loads:
            lxs.append((yield from ld.ep.begin_read(pending_ok=True)))
        y = store.check(compute(*[ld.decode(lx.data) for ld, lx in zip(loads, lxs)]))
        due = max(lx.first + pred[s] * per for lx, s in zip(lxs, lats))
        occ = self._occurrences
        self._occurrences += 1
        read = env.event()
        if overlap:
            self.owner.call_after(0, self._store_many, store, y, loads, lxs, lats, fill, pred, per,
                                  due, read, occ, feats, lock, slot=slots)
            for ld, lx in zip(loads, lxs):
                yield from ld.ep.end_read(lx, charge_beats=True)
            read.succeed()
            return PipelineResult(y, tuple(lxs), None)
        store_proc = env.process(self._store_many(store, y, loads, lxs, lats, fill, pred, per, due,
                                                  read, occ, feats, None))
        for ld, lx in zip(loads, lxs):
            yield from ld.ep.end_read(lx, charge_beats=True)
        read.succeed()
        sx = yield store_proc
        return PipelineResult(y, tuple(lxs) if len(lxs) > 1 else lxs[0], sx)

    def _store_many(self, store, y, loads, lxs, lats, fill, pred, per, due, read, occ, feats, lock):
        """The store of :meth:`_pipeline_many`: begun a cycle before *due* (its first beat on it), in
        order behind the stores before it (*lock*), ended once the loads are read (*read*) and the
        fill and the tail allow; then the occurrence's records."""
        env = self.owner.env
        req = lock.request() if lock is not None else None
        if req is not None:
            yield req
        try:
            yield _until(env, due - per)
            sx = yield from store.ep.begin(y)
            yield read
            # A load that came short: the fill is the store's own beats (as in pipeline()).
            came_short = any(ld.nwords() is not None and lx.nwords < ld.nwords()
                             for ld, lx in zip(loads, lxs))
            t_fill = 0.0 if came_short else pred[fill] * per
            yield _until(env, max(sx.first + t_fill,
                                  max(lx.last + pred[s] * per for lx, s in zip(lxs, lats))))
            yield from store.ep.end(sx)
        finally:
            if req is not None:
                lock.release(req)
        stalled = bool(sx.stalled or any(lx.stalled for lx in lxs))
        short = any(ld.nwords() is not None and lx.nwords < ld.nwords() for ld, lx in zip(loads, lxs))
        for ld, lx, s in zip(loads, lxs, lats):
            self.records.append(PhaseRecord(
                self.name, s, occ, (ld.ep.name, lx.index, "first", lx.first), dict(feats), pred[s],
                end=(store.ep.name, sx.index, "first", sx.first), actual=(sx.first - lx.first) / per,
                stalled=stalled or (sx.first - lx.first) / per > pred[s] + 1e-6, short=short))
        self.records.append(PhaseRecord(
            self.name, fill, occ, (store.ep.name, sx.index, "first", sx.first), dict(feats), pred[fill],
            end=(store.ep.name, sx.index, "last", sx.last), actual=(sx.last - sx.first) / per,
            stalled=stalled or (sx.last - sx.first) / per > pred[fill] + 1e-6, short=short))
        return sx

    def _overlap(self, k: int):
        """The slots (*k* stores in flight) and the order lock of an overlapped :meth:`pipeline`, made
        on first use."""
        res = getattr(self, "_overlap_res", None)
        if res is None:
            import simpy

            env = self.owner.env
            res = self._overlap_res = (simpy.Container(env, init=k, capacity=k),
                                       simpy.Resource(env, capacity=1))
        elif res[0].capacity != k:
            raise RuntimeError(f"phase {self.name!r}: overlap={k}, but it ran with "
                               f"overlap={res[0].capacity} before")
        return res

    def _pipeline_spans_many(self, load_eps, store_ep) -> tuple[list[str], str]:
        """The latency span of each load (in *load_eps*' order) and the fill's; refuses a declaration
        that is not one latency a load, ending at the store's ``first``, and the fill."""
        lats = []
        for lep in load_eps:
            got = [s for s, (a, b) in self.spans.items()
                   if a.ep is lep and a.edge == "first" and b.ep is store_ep and b.edge == "first"]
            if len(got) != 1:
                raise RuntimeError(
                    f"phase {self.name!r}: pipeline() needs one span ({lep.name}.first, "
                    f"{store_ep.name}.first); it declares {self.spans!r}")
            lats.append(got[0])
        fill = [s for s, (a, b) in self.spans.items()
                if a.ep is store_ep and a.edge == "first" and b.ep is store_ep and b.edge == "last"]
        if len(fill) != 1 or len(self.spans) != len(lats) + 1:
            raise RuntimeError(
                f"phase {self.name!r}: pipeline() with {len(load_eps)} loads needs a latency a load "
                f"and one fill ({store_ep.name}.first, {store_ep.name}.last); it declares "
                f"{self.spans!r}")
        return lats, fill[0]

    # -- Pattern 3 -------------------------------------------------------------------------------
    def produce(self, ep, data, **feats):
        """Pattern 3: a write **paced by its producer** -- the HLS loop that makes the words and writes
        each as it is made (a generator's draws, a chain's states).  ``sx = yield from
        phase.produce(self.m_u, chunk, c=c)``: the write's first beat comes the declared *lead* after
        the lead's start event, and its last the declared *fill* after its first.

        The phase declares a fill, from the write's ``first`` to its ``last``, and one or more leads,
        each from an event of the module's (the latest transfer there) to the write's ``first``.  With
        several, the write starts when **every** lead allows -- the latest of them: a chain's states
        need both their turn and their draws.  Each such lead is a lower bound
        (:attr:`lower_bounds`).  On a credit
        stream (*ep* a :class:`~waveflow.hw.reverse_stream.CreditStreamMasterIF`) the events are its
        forward half's, and the write waits for room before it begins.  An occurrence the environment
        delayed -- the start late for want of room or input, the end for want of a reader -- is marked
        stalled: it is not a sample of the module's own timing.  Returns the write's transfer."""
        if self.owner is None:
            raise RuntimeError(f"phase {self.name!r} is not registered: call the module's "
                               f"add_timing_phase(phase) in __post_init__")
        self._check_features(feats)
        phys = getattr(ep, "fwd_ep", ep)
        leads, fill = self._produce_spans(phys)
        env, per = self.owner.env, self._period(phys)
        pred = self.predict(**feats)
        starts = self._lead_starts(leads)
        due = max(t + pred[lead] * per for lead, (_s, _i, t) in starts.items())

        yield _until(env, due - per)                         # the first beat a cycle after begin
        sx = yield from ep.begin(data)
        late = sx.first > due + 1e-6 * per
        yield _until(env, sx.first + pred[fill] * per)
        t_ready = env.now
        yield from ep.end(sx)
        # Held: delivered later than the fill and the transfer's own nominal end allow (a reader
        # not ready).
        held = sx.last > max(t_ready, sx.stamp.nominal) + 1e-6 * per

        occ = self._occurrences
        self._occurrences += 1
        for lead, (start, index, t0) in starts.items():
            self.records.append(PhaseRecord(
                self.name, lead, occ, (start.ep.name, index, start.edge, t0), dict(feats), pred[lead],
                end=(phys.name, sx.index, "first", sx.first), actual=(sx.first - t0) / per,
                stalled=late))
        self.records.append(PhaseRecord(
            self.name, fill, occ, (phys.name, sx.index, "first", sx.first), dict(feats), pred[fill],
            end=(phys.name, sx.index, "last", sx.last), actual=(sx.last - sx.first) / per,
            stalled=held))
        return sx

    def _produce_spans(self, ep) -> tuple[list[str], str]:
        """The lead span names (each ending at *ep*'s ``first``) and the fill's (from its ``first`` to
        its ``last``)."""
        lead = [s for s, (a, b) in self.spans.items() if b.ep is ep and b.edge == "first"]
        fill = [s for s, (a, b) in self.spans.items()
                if a.ep is ep and a.edge == "first" and b.ep is ep and b.edge == "last"]
        if len(lead) < 1 or len(fill) != 1 or len(lead) + 1 != len(self.spans):
            raise RuntimeError(
                f"phase {self.name!r}: produce() on '{ep.name}' needs one or more leads (any event, "
                f"{ep.name}.first) and one fill ({ep.name}.first, {ep.name}.last); it declares "
                f"{self.spans!r}")
        return lead, fill[0]

    def _pipeline_spans(self, load_ep, store_ep) -> tuple[str, str, list[str]]:
        """The (latency, fill, leads) span names, found by their events; refuses a call whose endpoints
        are not the declaration's.  The latency runs from the load's ``first`` to the store's ``first``,
        the fill from the store's ``first`` to its ``last``; a **lead** is any other span ending at the
        store's ``first``, from an event on another endpoint (a command read before the load: the
        store waits for it too, each a lower bound, as :meth:`produce`'s leads)."""
        lat = [s for s, (a, b) in self.spans.items()
               if a.ep is load_ep and a.edge == "first" and b.ep is store_ep and b.edge == "first"]
        fill = [s for s, (a, b) in self.spans.items()
                if a.ep is store_ep and a.edge == "first" and b.ep is store_ep and b.edge == "last"]
        leads = [s for s, (a, b) in self.spans.items()
                 if b.ep is store_ep and b.edge == "first" and a.ep is not load_ep and a.ep is not store_ep]
        if len(lat) != 1 or len(fill) != 1 or len(self.spans) != 2 + len(leads):
            raise RuntimeError(
                f"phase {self.name!r}: pipeline(load on '{load_ep.name}', store on '{store_ep.name}') "
                f"does not match its declared spans {self.spans!r}: it needs two spans -- "
                f"(load.first, store.first) and (store.first, store.last) -- and optional leads "
                f"(another endpoint's event, store.first)")
        return lat[0], fill[0], leads


def _is_writer(ep) -> bool:
    from waveflow.hw.interface import QueuedTransferIFMaster

    return isinstance(ep, QueuedTransferIFMaster)


def _held_first(ep, start, used: int):
    """A span's start on a transfer the body is **in** -- begun, not yet ended, so not in the endpoint's
    log -- as a log row ``(index, first, None, 1, False)``, or ``None``.  Only a ``first`` edge has one:
    a transfer's last beat is not known until it ends.  Two kinds: a stream-of-blocks block the body
    holds (acquired, not released: the work on a block cannot start before it is there), and a read
    begun with ``begin_read`` (a pipelined body times its work from the first word while the rest
    arrive).  Without this, the span would start at the previous transfer's first word -- the last
    one logged -- which pairs it with the wrong transfer at RTL too."""
    if start.edge != "first":
        return None
    held = getattr(ep, "open_block", None)
    if held is not None and held[0] > used:
        return (held[0], held[1], None, 1, False)
    x = getattr(ep, "_reading", None)
    if x is not None and x.index > used:
        return (x.index, x.first, None, 1, False)
    return None


def _until(env, t: float):
    """An event at absolute time *t*, or now if *t* has passed: a wait that takes the max for free."""
    return env.timeout(max(0.0, t - env.now))


def _open(owner) -> list:
    """The owner's open phase records: ``(record, end event, clock period)``, oldest first."""
    lst = getattr(owner, "_open_phase_records", None)
    if lst is None:
        lst = []
        owner._open_phase_records = lst
    return lst


def note_transfer(ep, rec: tuple) -> None:
    """Called by an endpoint that carries a declared event when one of its transfers ends, with its
    log row ``(index, first, last, nwords, stalled)``: close every open record whose span ends here.

    A transfer on another of the owner's timed endpoints while a record is open is refused -- the span
    would then include waiting on that transfer, which the environment, not the module, decides
    (Rule 1)."""
    owner = getattr(ep, "_timing_owner", None)
    if owner is None:
        return
    still = []
    for item in _open(owner):
        r, end, per = item
        if end.ep is ep:
            index, first, last, _n, stalled = rec
            t_end = first if end.edge == "first" else last
            r.end = (ep.name, index, end.edge, t_end)
            r.actual = (t_end - r.start[3]) / per
            r.stalled = r.stalled or bool(stalled) or r.actual > max(r.predicted, r.floor) + 1e-6
        elif r.start[0] != ep.name:
            raise RuntimeError(
                f"phase {r.phase!r} on '{owner.name}': a transfer on '{ep.name}' ended while span "
                f"{r.span!r} was open -- it ends at {end!r}.  A span's duration must be the module's "
                f"own, not include waiting on another transfer")
        else:
            still.append(item)
    owner._open_phase_records = still


__all__ = ["EDGES", "LinearTiming", "PhaseRecord", "PipelineResult", "TimedPhase", "TimingEvent",
           "note_transfer"]
