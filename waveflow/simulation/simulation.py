from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator

import simpy


#: The ambient (current) :class:`Simulation`.  A ``SimObj`` constructed with no explicit
#: ``sim=`` picks this up (see :meth:`Simulation.as_current` and ``SimObj.__post_init__``),
#: so code that builds a component inside a running sim — e.g. a single-process ``SeqTB.main()``
#: doing ``dut = SimpFun()`` — need not thread ``sim=`` through.  ``None`` when no
#: simulation has entered :meth:`Simulation.as_current`, in which case a sim-less construction
#: still raises (behaviour is unchanged for explicit-``sim=`` callers and outside ``as_current``).
_current_simulation: contextvars.ContextVar["Simulation | None"] = contextvars.ContextVar(
    "waveflow_current_simulation", default=None,
)


def current_simulation() -> "Simulation | None":
    """Return the ambient :class:`Simulation` set by :meth:`Simulation.as_current`, or ``None``."""
    return _current_simulation.get()


class Simulation:
    """
    Runtime coordination object for a SimPy-based simulation.

    ``Simulation`` owns the ``simpy`` environment and the list of registered
    ``SimObj`` instances.  It orchestrates the standard three-phase lifecycle:

    1. ``pre_sim()``  — called on every registered object before the run.
    2. ``run_proc()`` — optional generator process; scheduled via
       ``env.process()`` when not ``None``.
    3. ``post_sim()`` — called on every registered object after the run.
    """

    def __init__(self) -> None:
        self.env: simpy.Environment = simpy.Environment()
        self._sim_objs: list = []
        self._activity_on = False

    @contextmanager
    def as_current(self) -> Iterator["Simulation"]:
        """Make this the ambient :class:`Simulation` for the duration of the ``with`` block.

        Inside the block, a ``SimObj`` (e.g. a :class:`~waveflow.hw.hw_module.HwModule`)
        constructed with no explicit ``sim=`` binds to *this* simulation instead of raising.
        Outside the block — and for any construction that still passes ``sim=`` — behaviour is
        unchanged.  Used by the runnable single-process ``SeqTB`` harness so ``main()`` can do a
        bare ``dut = SimpFun()`` that is identical to the codegen (no-sim) form::

            with sim.as_current():
                env.process(tb.main())
                sim.env.run()
        """
        token = _current_simulation.set(self)
        try:
            yield self
        finally:
            _current_simulation.reset(token)

    def add_obj(self, obj: object) -> None:
        """Register a ``SimObj`` with this simulation.

        Called automatically from ``SimObj.__init__`` so callers rarely need
        to invoke this directly.
        """
        self._sim_objs.append(obj)
        if getattr(self, "_activity_on", False):      # a stand-in context may skip __init__
            _record(obj)

    def record_activity(self) -> None:
        """Record what every endpoint and leaf kernel does in this run, for
        :meth:`~waveflow.utils.activity.ActivityTrace.from_sim` (``plans/activity_trace.md``).

        Call it before the run.  It turns on each endpoint's transfer log and each leaf kernel's
        firing ends -- on the objects built so far and on any built later -- and nothing else: the
        model is not annotated, and recording does not move a single event of the run.  The lanes
        are the ones RTL has too, so a pysim trace and an RTL trace compare lane for lane."""
        self._activity_on = True
        for obj in self._sim_objs:
            _record(obj)

    def run_sim(self, until=None) -> None:
        """Execute the full simulation lifecycle.

        Steps
        -----
        1. Call ``pre_sim()`` on all registered objects in registration order.
        2. Schedule each object's ``run_proc()`` generator as a SimPy process
           (objects whose ``run_proc()`` returns ``None`` are skipped).
        3. Advance the simulation via ``env.run(until)``.
        4. Call ``post_sim()`` on all registered objects in registration order.

        Parameters
        ----------
        until : simpy.Event | float | None
            ``None`` (the default) runs until no event is left -- right whenever every process
            eventually blocks for good.  A kernel that **polls** (an HLS free-running loop over
            ``read_nb`` on two streams, modelled as a check every cycle) never runs out of events, so
            its testbench passes the event that means "done" (or an end time) instead.
        """
        # Each declared timed phase loads its model before anything runs: a store lookup is by the
        # module's identity, which must be computed on the module as built, not on whatever state its
        # run has reached by its first prediction (plans/unit_harness.md Stage 4).
        for obj in self._sim_objs:
            for phase in (getattr(obj, "timing_phases", None) or {}).values():
                phase.tm
        for obj in self._sim_objs:
            obj.pre_sim()

        for obj in self._sim_objs:
            proc = obj.run_proc()
            if proc is not None:
                self.env.process(proc)

        try:
            self.env.run(until=until)
        except Exception:
            for obj in self._sim_objs:
                obj.error_cleanup()
            raise

        for obj in self._sim_objs:
            obj.post_sim()


def _record(obj) -> None:
    """Turn activity recording on for one object (see :meth:`Simulation.record_activity`)."""
    if "xfer_log" in dir(type(obj)) and getattr(obj, "xfer_log", None) is None:
        obj.xfer_log = []
    if "_firing_ends" in dir(type(obj)) and getattr(obj, "_firing_ends", None) is None:
        obj._firing_ends = []
