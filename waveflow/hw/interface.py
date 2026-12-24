"""
interface.py: Hardware interfaces and endpoints (graph + simulation hooks).

Type aliases
-----------

Words
    Type alias for representing a burst/block of words over a fixed-bitwidth
    stream interface.

    - If bitwidth <= 32, words should be an (n,) array of uint32.
    - If bitwidth <= 64, words should be an (n,) array of uint64.
    - If bitwidth > 64, words should be an (n, k) array of uint64 where
      k = ceil(bitwidth / 64) and each word is represented in little-endian
      order.

RxProc
    Type alias for a SimPy process function that receives a block of words.
    The callable returns a ``ProcessGen`` (generator yielding SimPy events)
    and is typically started using ``env.process(rx_proc(words))``.

Example
-------
```python
class Adder(SimObj):
    ...
    def proc(self, words: Words) -> ProcessGen:
        n = words.shape[0]
        total = np.sum(words)
        proc_time = 0.1 * n
        yield self.timeout(proc_time)

adder = Adder(...)
adder_proc: RxProc = adder.proc

words = np.array([1, 2, 3], dtype=np.uint32)
env.process(adder_proc(words))
```
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, ClassVar, Generator, NamedTuple
import math
import simpy

import numpy as np

from waveflow.hw.dataschema import Words
from waveflow.named import NamedObject
from waveflow.hw.clock import Clock
from waveflow.simulation.simobj import SimObj, ProcessGen
from waveflow.hw.synth import synthesizable
from waveflow.hw.hwstmt import SynthCallStmt

if TYPE_CHECKING:
    from waveflow.hw.hw_module import HwModule


def _not_implemented_synth(ctx, inputs, outputs):
    raise NotImplementedError(
        "HLS codegen for this stream method is not yet implemented (Phase 4)"
    )

RxProc = TypeAlias = Callable[[Words], ProcessGen[None]]


# ---------------------------------------------------------------------------
# Endpoint direction-as-capability (roadmap Phase 1)
# ---------------------------------------------------------------------------
#
# A transaction endpoint (a memory master, a stream side) physically carries a
# read channel, a write channel, or both.  ``@port_read`` / ``@port_write`` tag
# the concrete transaction methods with the channel they exercise, and
# :meth:`InterfaceEndpoint.as_dir` hands out a *capability view* — a proxy that
# exposes only the matching-direction subset.  Binding a read-only endpoint
# (``ep.as_dir('R')``) then makes a stray write a loud ``AttributeError`` at
# wire-up, and (later) lets codegen emit a ``const`` pointer for that binding.
#
# The tags are purely additive: every existing call site keeps calling the
# endpoint directly, so poly/histogram are untouched.

def port_read(fn):
    """Tag a transaction method as exercising the **read** channel (``'R'``).

    Read by :meth:`InterfaceEndpoint.as_dir`'s capability view; additive, so an
    already-``@synthesizable`` method keeps all its other markers."""
    fn.__port_dir__ = 'R'
    return fn


def port_write(fn):
    """Tag a transaction method as exercising the **write** channel (``'W'``)."""
    fn.__port_dir__ = 'W'
    return fn


#: Substrings that classify an *untagged* method by name when no explicit
#: ``__port_dir__`` is present (the heuristic fallback).
_PORT_DIR_READ_HINTS = ('read', 'get', 'peek', 'poll')
_PORT_DIR_WRITE_HINTS = ('write', 'put')

#: Default FIFO depth of a :class:`StreamIF` channel — the HLS default (``#pragma HLS STREAM`` uses
#: 2 when unspecified).  Both backends read it, so pysim backpressures at the same depth the RTL
#: FIFO has.  See :attr:`StreamIF.depth`.
DEFAULT_STREAM_DEPTH = 2


def _classify_port_dir(name, attr):
    """Classify endpoint attribute *name* as ``'R'`` / ``'W'`` / ``None``.

    An explicit ``@port_read`` / ``@port_write`` tag wins.  Otherwise a callable
    is classified by a name heuristic (read/get/peek/poll → read;
    write/put → write); anything unmatched — and every non-callable — is
    ``None`` (untyped, allowed on any direction)."""
    explicit = getattr(attr, '__port_dir__', None)
    if explicit in ('R', 'W'):
        return explicit
    if not callable(attr):
        return None
    lname = name.lower()
    if any(h in lname for h in _PORT_DIR_READ_HINTS):
        return 'R'
    if any(h in lname for h in _PORT_DIR_WRITE_HINTS):
        return 'W'
    return None


class CapabilityView:
    """A direction-restricted proxy over an :class:`InterfaceEndpoint`.

    Built by :meth:`InterfaceEndpoint.as_dir` for a ``'R'`` or ``'W'`` binding.
    Attribute access delegates to the wrapped endpoint, but a method whose
    classified direction (see :func:`_classify_port_dir`) conflicts with the
    bound direction raises :class:`AttributeError` — so a read-only binding
    cannot write, and vice versa.  Untyped members (fields, helpers) pass
    through unrestricted."""

    __slots__ = ('_endpoint', '_direction')

    def __init__(self, endpoint: "InterfaceEndpoint", direction: str) -> None:
        object.__setattr__(self, '_endpoint', endpoint)
        object.__setattr__(self, '_direction', direction)

    def __getattr__(self, name: str):
        endpoint = object.__getattribute__(self, '_endpoint')
        direction = object.__getattribute__(self, '_direction')
        attr = getattr(endpoint, name)
        d = _classify_port_dir(name, attr)
        if d is not None and d != direction:
            want = 'read' if d == 'R' else 'write'
            raise AttributeError(
                f"{type(endpoint).__name__}.{name} is a {want}-direction "
                f"operation and is not accessible on a '{direction}' capability "
                f"view of this endpoint"
            )
        return attr

    @property
    def endpoint(self) -> "InterfaceEndpoint":
        """The underlying (unrestricted) endpoint this view wraps."""
        return object.__getattribute__(self, '_endpoint')

    @property
    def direction(self) -> str:
        """The bound direction of this view (``'R'`` or ``'W'``)."""
        return object.__getattribute__(self, '_direction')

    def __repr__(self) -> str:
        endpoint = object.__getattribute__(self, '_endpoint')
        direction = object.__getattribute__(self, '_direction')
        return f"<CapabilityView {direction} of {endpoint!r}>"

@dataclass
class InterfaceEndpoint(SimObj):
    """
    Base class for a concrete endpoint owned by a component.

    **The boundary-kind contract.**  An endpoint that becomes a port on the generated kernel
    declares which kind of port, as a class attribute::

        class StreamIFSlave(...):
            boundary_kind: ClassVar[str] = "axis_in"

    ``waveflow.build.composite_gen.kind_of_endpoint`` is a *lookup* of that attribute, so the
    endpoint owns what it IS and ``build/`` owns what is DONE with it — which C++ class drives the
    port from outside stays a fact about the testbench library (``BFM_DUALS``), not about the
    endpoint.

    Three states, and they mean different things:

    * **a kind string** — this endpoint is a boundary port of that kind;
    * **``None``** — declared, and the type UNDER-SPECIFIES the port.  A bare
      :class:`~waveflow.hw.memif.MMIFMaster` is legal hardware but does not say whether its pointer
      is ``const``, so lowering refuses rather than guessing;
    * **not declared at all** (the default, which is why this base sets nothing) — the endpoint is
      not a kernel boundary port.  A ``BramIFSlave`` is the far end of a wrapper wire, a
      ``SobIFMaster`` is internal to a kernel; neither has a boundary kind to give.

    **Why an attribute and not an ``isinstance`` chain.**  The chain this replaced had a silent
    ordering dependency: ``RegMapMMIFSlave`` had to be tested before ``MMIFSlave`` and
    ``MMIFReadMaster`` before ``MMIFMaster``, subclass before base.  Reorder two lines and an
    ``axilite_slave`` lowers as ``mm_slave`` with **no error at all**.  Inheritance resolves that by
    construction: a subclass's own declaration wins, and a subclass that declares nothing inherits
    the right answer.  The same call the codebase already makes for execution models and for
    ``_DirectionalMMIFMaster.port_dir``.

    **``boundary_kind``, not ``kind``.**  The same endpoint lowers differently by POSITION: a
    ``StreamIFSlave`` is an ``axis_in`` port at a boundary and an ``hls::stream`` FIFO on an internal
    edge.  Internal lowering is derived from the *interface* type in ``derive_internal_edges``, a
    separate walk, and a bare ``kind`` would be read as covering both.
    """

    comp : HwModule | None = field(init=False)
    """The component that owns this endpoint.
    Set when the endpoint is added to a component.
    """

    interface : Interface | None = field(init=False)
    """
    The interface this endpoint is bound to, if any.
    Set when the endpoint is bound to an interface.
    """
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.comp = None
        self.interface = None


    def bind(self, interface: Interface, ep_name: str) -> None:
        """
        Bind this endpoint to a side of an interface.
        Parameters:
        -----------
        interface : Interface
            The interface to bind to.
        ep_name : str
            The name of the interface side to bind to.
        """
        interface.bind(ep_name, self)

    def physical_endpoints(self) -> "list[InterfaceEndpoint]":
        """The endpoints this one **is, in hardware** — ``[self]`` for all but a composite.

        A composite endpoint bundles several physical channels behind one name: an
        :class:`~waveflow.hw.reverse_stream.AckedStreamMasterIF` is a forward stream *and* an ack
        stream, and in C++ there is no acked-stream object at all — there are two ``hls::stream``
        arguments.  So every walker that turns endpoints into ports, task arguments or edges asks for
        this expansion instead of assuming one endpoint is one channel.

        **The default is ``[self]``, which is the point.**  Nothing that is not a composite changes,
        so the expansion surfaces only on the paths that actually need it rather than through a sweep
        of every call site.

        Order is the C++ argument order, and it is therefore part of the endpoint's contract: a
        composite endpoint's channels appear **adjacent** in a
        :class:`~waveflow.hw.mem_stream.KernelTask` signature, spliced in at the position its
        attribute name occupies.  A hand-written body whose two channels are not adjacent should be
        reordered rather than described with a second naming scheme.
        """
        return [self]

    def as_dir(self, direction: str) -> "InterfaceEndpoint | CapabilityView":
        """Return a capability view of this endpoint restricted to *direction*.

        ``'RW'`` returns the endpoint itself (full, unrestricted access).
        ``'R'`` / ``'W'`` return a :class:`CapabilityView` proxy that exposes
        only the matching-direction transaction methods — a read view raises
        :class:`AttributeError` on a write call and vice versa (see
        :func:`_classify_port_dir` for how methods are classified).  This is the
        direction-as-capability contract: a component binds an endpoint under the
        one direction it actually uses, so the wrong-direction call fails at
        wire-up rather than silently in simulation."""
        if direction not in ('R', 'W', 'RW'):
            raise ValueError(
                f"as_dir: direction must be 'R', 'W', or 'RW', got {direction!r}"
            )
        if direction == 'RW':
            return self
        return CapabilityView(self, direction)


@dataclass
class Interface(SimObj):
    """
    Base class for an interface with a set of named sides.
    """

    endpoint_names: tuple[str, ...] = field(init=False)
    endpoints: dict[str, InterfaceEndpoint | None] = field(init=False)
    """
    Dictionary mapping valid endpoint names to the currently
    bound endpoint (or None if unbound)."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        """
        Initialize the endpoints dictionary from the instance endpoint names.
        """
        super().__post_init__()
        self.endpoints = {}
        if not hasattr(self, "endpoint_names") or not self.endpoint_names:
            raise ValueError("endpoint_names must be defined before Interface.__post_init__")
        for ep_name in self.endpoint_names:
            self.endpoints[ep_name] = None

    def bind(self, ep_name: str, endpoint: InterfaceEndpoint) -> None:
        """
        Binds an endpoint to a side of this interface.
        """
        if ep_name not in self.endpoints:
            raise KeyError(f"Interface side '{ep_name}' is not valid for interface '{self.name}'")
        if self.endpoints[ep_name] is not None:
            raise ValueError(f"Interface side '{ep_name}' is already bound on interface '{self.name}'")

        self.endpoints[ep_name] = endpoint
        endpoint.interface = self

    def physical_interfaces(self) -> "list[Interface]":
        """The interfaces this one **is, in hardware** — ``[self]`` for all but a composite.

        The edge-side twin of :meth:`InterfaceEndpoint.physical_endpoints`, and it exists for the
        same reason: an :class:`~waveflow.hw.reverse_stream.AckedStreamIF` is not a new kind of FIFO,
        it is **two** FIFOs that a module wants to talk about as one thing.  So
        :func:`~waveflow.build.composite_gen.derive_internal_edges` expands before it dispatches, and
        gains no case for the composite — there is nothing to lower, only two ordinary streams.

        Keeping the composite *registered* is deliberate even though it lowers to nothing: it holds
        the pending FIFO and the bind-time depth check, and a module's structure should say that
        those two streams belong together.
        """
        return [self]

    def rtl_interfaces(self) -> "list[Interface]":
        """The **wrapper wires** this interface also carries — empty for all but a seam-spanning one.

        :meth:`physical_interfaces` answers *what does this lower to inside the kernel*; this answers
        *what does it lower to outside it*.  Almost every interface lives entirely on one side of
        that seam and returns nothing here.  :class:`~waveflow.hw.locked_mem.LockedT2pMemIF` does
        not: it is two ``hls::stream`` FIFOs **and** two ``mode=bram`` port pairs leaving the kernel
        for a memory beside it, and the two halves go in different registries because an ``add_if``
        edge makes both its endpoints stop being boundary ports — which is precisely what a memory
        port must not do.

        :meth:`~waveflow.hw.hw_module.HwModule.add_if` sweeps whatever this returns into the
        ``add_rtl_if`` registry, so a composite registers the interface once and both halves land
        where they belong.
        """
        return []

    # -- realization hook ---------------------------------------------------------------------
    #
    # The **edge-side twin** of a module's ``bfm_model()`` (``plans/behavioral_edges.md`` S1).  An
    # interface is not only a wiring record — it may carry *behaviour and state*.  ``StreamIF.depth``
    # is already an edge owning a physical property read by both backends; an edge with a ``run_proc``
    # goes further, and this hook is how that behaviour reaches the XSI backend.
    #
    #   |        | module (node)                       | interface (edge)                          |
    #   |--------|-------------------------------------|-------------------------------------------|
    #   | pysim  | ``run_proc`` on a ``HwModule``       | ``run_proc`` on an ``Interface``          |
    #   | XSI    | ``bfm_model()`` -> an ``XsiSimObj``  | ``xsi_model()`` -> an ``XsiSimObj``       |
    #   |        | bound to RTL pins                    | bound to **two peer models**              |
    #
    # An edge that declares it is a **behavioral edge**: both its endpoints lie outside the cut, so it
    # needs no BFM dual (a dual answers a DUT port, and there is no DUT port here) but its peers must
    # still exist as nodes — the endpoint set is invariant across backends.

    def xsi_model(self) -> "object":
        """The pre-written XSI **channel model** this interface is realized as when *both* of its
        endpoints lie outside the cut — the edge-side peer of
        :meth:`~waveflow.hw.hw_module.HwModule.bfm_model`.

        Returns a :class:`~waveflow.build.composite_gen.ChannelModel`: the C++ class name, this
        interface's two endpoint *side* names in constructor order (producer first), and any literal
        extra ctor args.

        **Declared, never derived** — the same anti-goal as ``bfm_model()``.  Nothing extracts a
        cycle model from a SimPy ``run_proc``, and the C++ half is hand-written, so the bar for what
        an edge may own is *"obviously the same in ten lines"*: rate, buffering, ordering and loss
        accounting clear it; signal processing does not.

        The base raises: overriding **is** the declaration, detected by identity via
        :func:`~waveflow.hw.hw_module.declares_hook` — ``hasattr`` answers ``True`` for every
        interface once this method exists here, which is the trap that predicate exists to close.
        """
        raise NotImplementedError(
            f"{type(self).__name__} declares no xsi_model() hook, so it has no pre-written channel "
            f"model to place between two peer models. An edge whose endpoints both lie OUTSIDE the "
            f"cut overrides xsi_model() to name one (see docs/guide/custom_hooks/behavioral.md); an "
            f"edge that crosses the cut is a boundary port and takes a BFM dual instead."
        )

# ---------------------------------------------------------------------------
# Shared base classes
# ---------------------------------------------------------------------------

class BurstStamp(NamedTuple):
    """When one burst's words moved (``plans/pipelined_ops.md``): what the writer knew when it
    started the transfer, and when admission let the burst in.  Simulated times.  An endpoint keeps
    its stamps as plain ``(first, nominal, delivered)`` tuples -- this names them where one is read."""

    first: float
    """The first word's arrival at the reader: ``start + (latency_init + 1)`` cycles."""
    nominal: float
    """The last word's arrival had nothing stalled it: ``start + (latency_init + n)`` cycles."""
    delivered: float
    """When the burst entered the reader's buffer -- later than ``nominal`` when admission had to
    wait for room (back-pressure)."""


def _held(stamp, clk) -> bool:
    """Whether a burst was delivered after its nominal last word (back-pressure), to within a
    millionth of a cycle: the two times are sums of periods, equal up to rounding when nothing held it."""
    return stamp[2] > stamp[1] + 1e-6 / clk.freq


@dataclass(eq=False)
class Xfer:
    """One transfer on one endpoint -- one message -- with its two events (``plans/pipelined_ops.md``).

    Returned by a transfer's ``begin`` and completed by its ``end``.  ``first`` is the transfer's first
    beat at this endpoint (a writer: its start; a reader: ``max(the first word's arrival, when the
    reader asked)``); ``last`` its last beat, set by ``end`` -- reading it before then raises, so a body
    that orders its waits wrongly fails loudly instead of computing with nothing."""

    ep: "InterfaceEndpoint"
    index: int
    """The k-th transfer in this direction on this endpoint, from 0."""
    data: Any
    nwords: int
    first: float
    stamp: BurstStamp | None = None
    """The burst's stamp; known at once for a delivered burst, at ``end`` for one taken begun."""
    stalled: bool = False
    """Held up by the other side between ``first`` and ``last``: a writer whose burst waited for room,
    a reader whose burst was delivered later than its nominal last word.  Not a clean timing sample."""
    _last: float | None = field(default=None, repr=False)
    _pending: Any = field(default=None, repr=False)
    _ticket: Any = field(default=None, repr=False)

    @property
    def last(self) -> float:
        if self._last is None:
            raise RuntimeError(f"transfer {self.index} on '{self.ep.name}' is still in flight: its last "
                               f"beat is known only after its end()")
        return self._last


@dataclass(eq=False)
class LoadRequest:
    """A read of a stream slave -- what :meth:`StreamIFSlave.get_array`, :meth:`~StreamIFSlave.
    get_schema` and :meth:`~StreamIFSlave.get` return.  **One name, two uses**: ``yield from`` it and
    the read runs now (``x = yield from s_in.get_array(T, n)``); hand it to a pipelined phase
    (``phase.pipeline(compute, load=s_in.get_array(T, n), ...)``) and the phase drives the transfer's
    two halves itself, ``decode`` turning its words into what the read returns.

    It is a generator to everything that runs one -- ``yield from``, ``env.process``, ``next`` --
    by delegating to the read's body, made on first use."""

    ep: "QueuedTransferIFSlave"
    kind: str = "words"                       # "words" | "array" | "schema"
    element_type: Any = None
    count: int | None = None
    nwords_max: int | None = None
    _gen: Any = field(default=None, repr=False)

    # -- running it now: the generator protocol, delegated --------------------------------------
    def _body(self):
        ep = self.ep
        # The primitive pull, resolved past StreamIFSlave in the endpoint's own MRO -- what the typed
        # reads' ``super().get`` reached: the base class's buffer read, or an override placed between
        # them (mm_host's ``_InterfacePull`` routes it to the bus).
        pull = super(StreamIFSlave, ep).get
        if self.kind == "words":
            if not ep.has_tlast and self.nwords_max is None:
                raise ValueError(f"StreamIFSlave '{ep.name}' has has_tlast=False: "
                                 "nwords_max must be provided to specify the transfer length")
            return (yield from pull(nwords_max=self.nwords_max))
        raw = yield from pull(nwords_max=self.nwords())
        # The same decoding as a pipelined phase's: a burst that ended early (TLAST) gives the elements
        # whose words arrived -- not `count` of them padded out -- and a short schema raises.  Run now
        # or deferred, one read returns one thing.
        return self.decode(raw)

    def _g(self):
        if self._gen is None:
            self._gen = self._body()
        return self._gen

    def __iter__(self):
        return self._g()

    def __next__(self):
        return next(self._g())

    def send(self, value):
        return self._g().send(value)

    def throw(self, *exc):
        return self._g().throw(*exc)

    def close(self):
        return self._g().close()

    @property
    def __name__(self) -> str:                # simpy names a process after its generator
        return f"{self.ep.name}.get_{self.kind}"

    @property
    def gi_frame(self):
        return self._g().gi_frame

    # -- deferred: what a pipelined phase needs --------------------------------------------------
    def nwords(self) -> int | None:
        """The words this request asks for -- the typed read's words, or the cap -- or ``None`` (the
        next burst, whatever its length)."""
        if self.kind == "array":
            return int(self.ep._typed_nwords(self.element_type, self.count))
        if self.kind == "schema":
            return int(self.ep._typed_nwords(self.element_type))
        return None if self.nwords_max is None else int(self.nwords_max)

    def decode(self, words):
        """The burst's words as the deferred read returns them: raw words (capped), a ``DataArray``
        of the element type, or one schema instance.

        A burst that ended early (TLAST) is shorter than asked: an array request then returns the
        elements whose words arrived -- fewer than ``count`` (at several elements a word, every lane
        of the last word counts) -- and the body reads how many from the array.  A schema cannot
        arrive in part: a short one raises."""
        if self.kind == "words":
            return words if self.nwords_max is None else words[:self.nwords_max]
        full = self.nwords()
        if self.kind == "schema":
            if len(words) < full:
                raise ValueError(f"'{self.ep.name}': a {self.element_type.__name__} is {full} words, "
                                 f"the burst ended after {len(words)}")
            return self.ep._unpack(words[:full], self.element_type)
        count = int(self.count)
        if len(words) < full:                 # the most elements whose words all arrived
            lo, hi = 0, count
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.ep._typed_nwords(self.element_type, mid) <= len(words):
                    lo = mid
                else:
                    hi = mid - 1
            count = lo
            if count == 0:
                raise ValueError(f"'{self.ep.name}': the burst ended before one "
                                 f"{self.element_type.__name__}")
        n = self.ep._typed_nwords(self.element_type, count)
        return self.ep._unpack(words[:n], self.element_type, count)


@dataclass(frozen=True, eq=False)
class StoreRequest:
    """A typed write of a stream master -- what :meth:`StreamIFMaster.write_array` and
    :meth:`~StreamIFMaster.write_schema` return when given no data: the write **deferred**, for a
    pipelined phase's ``store``.  ``check`` holds the phase's compute to it: the declared type, and
    for an array at most ``count`` elements (fewer is a burst that ended early upstream); ``put``
    is the write now."""

    ep: "StreamIFMaster"
    kind: str = "words"                       # "words" | "array" | "schema"
    element_type: Any = None
    count: int | None = None

    def check(self, y):
        """*y* -- what the compute returned -- if it is what this store writes; raises otherwise."""
        from waveflow.hw.dataschema import DataArray

        where = f"'{self.ep.name}'.write_{self.kind}"
        if self.kind == "schema":
            if not isinstance(y, self.element_type):
                raise TypeError(f"{where}({self.element_type.__name__}): the compute returned "
                                f"{type(y).__name__}")
        elif self.kind == "array":
            et = getattr(type(y), "element_type", None)
            if not isinstance(y, DataArray) or et is not self.element_type:
                raise TypeError(f"{where}({self.element_type.__name__}, {self.count}): the compute "
                                f"returned {type(y).__name__}"
                                + (f" of {et.__name__}" if et is not None else ""))
            n = len(y.val)
            if n > self.count:
                raise ValueError(f"{where}({self.element_type.__name__}, {self.count}): the compute "
                                 f"returned {n} elements")
        return y

    def put(self, y):
        """The write, now: ``check(y)``, then the endpoint's :meth:`~StreamIFMaster.write`."""
        return (yield from self.ep.write(self.check(y)))


@dataclass
class QueuedTransferIFSlave(InterfaceEndpoint):
    """
    Base class for slave/output endpoints that buffer incoming word bursts.

    Provides the SimPy resources (``data_buffer``, ``bus``, ``nrx``, ``ntx``)
    and the ``run_proc`` loop shared by :class:`StreamIFSlave` and
    :class:`CrossBarIFOutput`.  Protocol-specific fields (stream type, notify
    type, etc.) are added in subclasses.
    """

    bitwidth: int = 32
    """Bitwidth of the data words."""

    rx_proc: RxProc | None = None
    """Optional process called with each received burst of words."""

    queue_size: int | None = None
    """RX queue depth in words.  ``None`` means unbounded."""

    data_buffer: simpy.Store = field(init=False)
    """Buffer holding incoming bursts; each entry is one full burst."""

    bus: simpy.Resource = field(init=False)
    """Serialises concurrent writes to this endpoint."""

    nrx: simpy.Container = field(init=False)
    """Number of words pending in the RX queue."""

    ntx: simpy.Container = field(init=False)
    """Number of words pending in the TX (overflow) queue."""

    burst_stamps: deque = field(init=False, repr=False)
    """One ``(first, nominal, delivered)`` stamp (:class:`BurstStamp`) per burst in ``data_buffer``, in
    the same order.  Kept beside the buffer, not on its items, because a queue view sums the items'
    lengths; appended just before each put, under the bus hold that already serializes this
    endpoint's producers, so it cannot fall out of step."""

    pending_burst: tuple | None = field(init=False, default=None, repr=False)
    """The burst whose transfer has begun and not ended, as ``(words, first, nominal)`` -- at most one:
    a writer holds this endpoint's bus from its transfer's start to its delivery.  Visible to a reader
    taking begun bursts; it holds no room."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    # -- declared timing (plans/pipelined_ops.md) --------------------------------------------------
    #: This endpoint's transfer log -- ``(index, first, last, nwords, stalled)`` per transfer -- kept only
    #: once a declared phase names one of its events (``HwModule.add_timing_phase``); ``None``: nothing
    #: is logged and nothing is paid.
    xfer_log = None
    _timing_owner = None
    #: Set when a declared span starts at this reader's ``last``: a sequential body (Pattern 1), whose
    #: plain read of a burst that sat in the buffer costs its beats, as the RTL reads it.
    _charge_beats = False

    @property
    def first(self):
        """The first beat of each transfer on this endpoint: a :class:`~waveflow.hw.timed_phase.TimingEvent`."""
        ev = self.__dict__.get("_ev_first")
        if ev is None:
            from waveflow.hw.timed_phase import TimingEvent
            ev = self.__dict__["_ev_first"] = TimingEvent(self, "first")
        return ev

    @property
    def last(self):
        """The last beat of each transfer on this endpoint: a :class:`~waveflow.hw.timed_phase.TimingEvent`."""
        ev = self.__dict__.get("_ev_last")
        if ev is None:
            from waveflow.hw.timed_phase import TimingEvent
            ev = self.__dict__["_ev_last"] = TimingEvent(self, "last")
        return ev

    def _log_xfer(self, rec: tuple) -> None:
        """Log one ended transfer and close any declared span that ends here."""
        self.xfer_log.append(rec)
        from waveflow.hw.timed_phase import note_transfer
        note_transfer(self, rec)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.data_buffer = simpy.Store(self.env)
        self.bus = simpy.Resource(self.env, capacity=1)
        capacity = self.queue_size if self.queue_size is not None else float('inf')
        self.nrx = simpy.Container(self.env, init=0, capacity=capacity)
        self.ntx = simpy.Container(self.env, init=0)
        self.burst_stamps = deque()
        self.pending_burst = None
        #: Transfers into this endpoint (``nwritten``) and out of it (``nread``): the next index.
        self.nwritten = 0
        self.nread = 0
        self._last_stamp: tuple | None = None
        #: A reader waiting for a burst to be posted or delivered (``begin_read(pending_ok=True)``).
        self._arrival: simpy.Event | None = None
        self._reading: Xfer | None = None
        #: The last beat of the previous read this endpoint logged or ended (a timed endpoint): a port
        #: takes one beat a cycle, so the next transfer's first beat is at least a cycle later.
        self._last_beat = float("-inf")

    @property
    def last_stamp(self) -> BurstStamp | None:
        """The stamp of the burst the last plain read (``get``) took."""
        s = self._last_stamp
        return None if s is None else BurstStamp(*s)

    def _note_arrival(self) -> None:
        """A burst was posted or delivered: wake a reader waiting for one.  No event unless one waits."""
        a = self._arrival
        if a is not None and not a.triggered:
            a.succeed()

    def run_proc(self) -> ProcessGen[None]:
        """Continually processes incoming data bursts and invokes :attr:`rx_proc`.

        When ``rx_proc`` is ``None`` the endpoint is in pull mode: this coroutine
        exits immediately so the buffer remains available for :meth:`get`.
        """
        if self.rx_proc is None:
            yield self.env.timeout(0)
            return
        while True:
            words = yield from self._take_burst()
            yield from self.rx_proc(words)

    def _take_burst(self) -> ProcessGen[Words]:
        """The next burst off the buffer, its words retired from ``ntx`` then ``nrx`` -- without an
        event for any step that need not wait (see ``_bus_take`` in this module).  The plain read:
        :meth:`begin_read` then :meth:`end_read` at once, inline (it is every read's cost)."""
        asked = self.env.now
        ok, words = _store_get(self.data_buffer)
        if not ok:
            words = yield self.data_buffer.get()
        self._last_stamp = self.burst_stamps.popleft()
        self.nread += 1
        nwords = words.shape[0]

        btx = min(nwords, self.ntx.level)
        if btx > 0 and not _level_get(self.ntx, btx):
            yield self.ntx.get(btx)

        brx = nwords - btx
        if brx > 0:
            if self.nrx.level < brx:
                raise RuntimeError(
                    f"Not enough words in RX queue to read {nwords} words. "
                    f"RX queue level: {self.nrx.level}, TX queue level: {self.ntx.level}"
                )
            if not _level_get(self.nrx, brx):
                yield self.nrx.get(brx)
        if self.xfer_log is not None:
            yield from self._log_read(int(nwords), asked)
        return words

    def _log_read(self, nwords: int, asked: float) -> ProcessGen[None]:
        """A declared endpoint's plain read: ``first = max(first word's arrival, when asked)``.  On a
        Pattern 1 start (``_charge_beats``) a burst that sat in the buffer is read at a word a cycle:
        the read ends no earlier than ``first + (n - 1)`` cycles.  Then the transfer is logged."""
        s = self._last_stamp
        per = 1.0 / self.interface.clk.freq
        first = max(s[0], asked, self._last_beat + per)    # one beat a cycle on the port
        if self._charge_beats:
            target = first + (nwords - 1) * per
            if target > self.env.now:
                yield self.env.timeout(target - self.env.now)
        last = max(self.env.now, first)
        self._last_beat = last
        self._log_xfer((self.nread - 1, first, last, nwords, _held(s, self.interface.clk)))

    def begin_read(self, pending_ok: bool = False) -> ProcessGen[Xfer]:
        """The first half of a read (``plans/pipelined_ops.md``): the next burst, its words in hand, at
        its **first** word.

        Takes the oldest delivered burst; with *pending_ok*, a burst whose transfer has only begun is
        taken too (a pipelined body reads while the words arrive) -- otherwise it waits for a
        delivery, as ``get`` does.  Never waits for room: a begun burst holds none.  ``first`` is
        ``max(the first word's arrival, when this was called)``, so a burst that sat in the buffer is
        first read when asked.  Finish with :meth:`end_read`."""
        if self._reading is not None:
            raise RuntimeError(f"'{self.name}': begin_read while transfer {self._reading.index} is "
                               f"still being read; end_read it first")
        # A port takes one beat a cycle: this transfer's first beat is at least a cycle after the
        # previous one's last.
        asked = max(self.env.now, self._last_beat + 1.0 / self.interface.clk.freq)
        if pending_ok:
            while not self.data_buffer.items and self.pending_burst is None:
                self._arrival = self.env.event()
                yield self._arrival
                self._arrival = None
        if self.data_buffer.items or not pending_ok:
            ok, words = _store_get(self.data_buffer)
            if not ok:
                words = yield self.data_buffer.get()
            stamp = BurstStamp(*self.burst_stamps.popleft())
            first = max(stamp.first, asked)
            if first > self.env.now:
                yield self.env.timeout(first - self.env.now)
            x = Xfer(self, self.nread, words, int(words.shape[0]), first, stamp,
                     stalled=_held(stamp, self.interface.clk))
        else:
            p = self.pending_burst
            first = max(p[1], asked)
            if first > self.env.now:
                yield self.env.timeout(first - self.env.now)
            x = Xfer(self, self.nread, p[0], int(p[0].shape[0]), first, _pending=p)
        self.nread += 1
        self._reading = x
        return x

    def end_read(self, x: Xfer, charge_beats: bool = False) -> ProcessGen[None]:
        """The second half of a read: for a burst taken begun, wait for its delivery; then retire its
        words, freeing their room.  Sets ``x.last``.  With *charge_beats* (a pipelined load) the read
        ends no earlier than ``x.first + (n - 1)`` cycles: a burst that sat in the buffer is read at a
        word a cycle, as the RTL reads it."""
        if x is not self._reading:
            raise RuntimeError(f"'{self.name}': end_read of a transfer that is not the one being read")
        if x._pending is not None:
            ok, words = _store_get(self.data_buffer)
            if not ok:
                words = yield self.data_buffer.get()
            if words is not x._pending[0]:
                raise RuntimeError(f"'{self.name}': the burst delivered is not the one taken begun -- "
                                   f"the stream's transfers are out of order")
            x.stamp = BurstStamp(*self.burst_stamps.popleft())
            x.stalled = _held(x.stamp, self.interface.clk)
        # The last word's read: when the burst was delivered -- or, with *charge_beats*, no earlier than
        # a word a cycle after the first.  A time, possibly past: the body may end the read later than
        # it happened, and the event is when it happened.
        last = max(x.stamp.delivered, x.first)
        if charge_beats:
            last = max(last, x.first + (x.nwords - 1) / self.interface.clk.freq)
        if last > self.env.now:
            yield self.env.timeout(last - self.env.now)
        # Retire the words: the same accounting as the plain read's (_take_burst).
        nwords = x.nwords
        btx = min(nwords, self.ntx.level)
        if btx > 0 and not _level_get(self.ntx, btx):
            yield self.ntx.get(btx)
        brx = nwords - btx
        if brx > 0:
            if self.nrx.level < brx:
                raise RuntimeError(
                    f"Not enough words in RX queue to read {nwords} words. "
                    f"RX queue level: {self.nrx.level}, TX queue level: {self.ntx.level}"
                )
            if not _level_get(self.nrx, brx):
                yield self.nrx.get(brx)
        x._last = last
        self._last_beat = last
        self._reading = None
        if self.xfer_log is not None:
            self._log_xfer((x.index, x.first, x._last, x.nwords, x.stalled))

    def get(self, nwords_max: int | None = None) -> ProcessGen[Words]:
        """Pull the next word burst from the buffer (pull model).

        The caller drives data flow by yielding from this generator rather than
        having bursts pushed via :attr:`rx_proc`.  Do not start :meth:`run_proc`
        when using this method.

        Parameters
        ----------
        nwords_max : int | None
            If given, the returned array is truncated to at most *nwords_max*
            words.  Queue accounting always uses the actual burst size so that
            capacity tracking remains correct.  A returned length shorter than
            *nwords_max* indicates an early TLAST; a burst that was truncated
            (original length > *nwords_max*) indicates a late/missing TLAST.
        """
        words = yield from self._take_burst()

        if nwords_max is not None:
            words = words[:nwords_max]
        return words


def _begun_here(ep: QueuedTransferIFSlave, now: float) -> bool:
    """Whether *ep*'s begun burst has its first word here by *now* (to a millionth of a cycle: the
    wait for it is a timeout to that time, which floating point may land a hair short of)."""
    p = ep.pending_burst
    return p is not None and p[1] - now <= 1e-6 / ep.interface.clk.freq


def wait_any(*eps: QueuedTransferIFSlave, begun: bool = False, timeout: float | None = None) -> ProcessGen[int]:
    """Block until one of *eps* holds a delivered burst; return the index of the first that does, in
    the order given.  Takes nothing: the caller reads what it chooses, typically with ``get_nb`` in its
    priority order.

    The pysim form of a polling HLS body -- one that tests several inputs with ``empty()`` each firing
    and acts on the first it can.  The HLS task spins; the model cannot (a harness runs until no event
    is left), so it waits here instead, and one ``run_iter`` reads in the order the HLS checks::

        yield from wait_any(self.s_fb, self.s_in)
        tag = yield from self.s_fb.get_schema_nb(Tag)      # feedback first
        if tag is None:
            job = yield from self.s_in.get_schema(Job)

    **Wait only on inputs the firing can act on.**  It returns at once while any of *eps* holds a burst,
    so an input the body would then decline to read (a new job with no credit) makes a zero-time loop.
    Leave such an input out of the call until the body can take it.

    By default a burst whose transfer has only begun does not count: the caller then reads it whole,
    once delivered, with ``get``.  **With** ``begun=True`` it counts from its first word's arrival --
    as an HLS ``empty()`` turns false on a word -- for a body that commits on a frame's first word and
    copies its words as they arrive: it reads with :meth:`~QueuedTransferIFSlave.begin_read`
    ``(pending_ok=True)``, then :meth:`~QueuedTransferIFSlave.end_read` (``plans/stream_dispatch.md``
    Stage 8: ``StreamArbiter`` and ``StreamDispatch``).  Each endpoint's arrival slot (``begin_read(
    pending_ok=True)``'s) is borrowed for the wait, so no other reader may be waiting on one of *eps*
    meanwhile.

    *timeout* (seconds of simulated time): return ``-1`` if no input is ready by then -- for a model
    with work of its own in flight (a pipelined stage whose next result is due) that must also take
    new input the moment it arrives.  ``0`` polls: an index, or ``-1`` at once."""
    if not eps:
        raise ValueError("wait_any needs at least one endpoint")
    env = eps[0].env
    deadline = None if timeout is None else env.now + max(0.0, float(timeout))
    while True:
        now = env.now
        for i, ep in enumerate(eps):
            if ep.data_buffer.items or (begun and _begun_here(ep, now)):
                return i
        if deadline is not None and now >= deadline:
            return -1
        for ep in eps:
            if ep._arrival is not None:
                raise RuntimeError(f"wait_any: another reader is already waiting on '{ep.name}'")
            ep._arrival = env.event()
        waits = [ep._arrival for ep in eps]
        if deadline is not None:
            waits.append(env.timeout(deadline - now))
        if begun:
            # A burst begun but whose first word is still on its way: wake when it lands, as well as
            # on any burst posted or delivered meanwhile.
            due = [ep.pending_burst[1] for ep in eps if ep.pending_burst is not None]
            if due:
                waits.append(env.timeout(max(0.0, min(due) - now)))
        try:
            yield env.any_of(waits)
        finally:
            for ep in eps:
                ep._arrival = None


@dataclass
class QueuedTransferIFMaster(InterfaceEndpoint):
    """
    Base class for master/input endpoints that push word bursts into an interface.

    Provides a ``write`` method that dispatches to the bound interface.
    Subclasses override :meth:`_make_write_call` when the interface's
    ``write`` signature differs (e.g. :class:`CrossBarIFInput` passes
    ``port_in``).
    """

    bitwidth: int = 32
    """Bitwidth of the data words."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    # -- declared timing (plans/pipelined_ops.md) --------------------------------------------------
    #: This endpoint's transfer log -- ``(index, first, last, nwords, stalled)`` per transfer -- kept only
    #: once a declared phase names one of its events (``HwModule.add_timing_phase``); ``None``: nothing
    #: is logged and nothing is paid.
    xfer_log = None
    _timing_owner = None
    #: Set when a declared span starts at this reader's ``last``: a sequential body (Pattern 1), whose
    #: plain read of a burst that sat in the buffer costs its beats, as the RTL reads it.
    _charge_beats = False

    @property
    def first(self):
        """The first beat of each transfer on this endpoint: a :class:`~waveflow.hw.timed_phase.TimingEvent`."""
        ev = self.__dict__.get("_ev_first")
        if ev is None:
            from waveflow.hw.timed_phase import TimingEvent
            ev = self.__dict__["_ev_first"] = TimingEvent(self, "first")
        return ev

    @property
    def last(self):
        """The last beat of each transfer on this endpoint: a :class:`~waveflow.hw.timed_phase.TimingEvent`."""
        ev = self.__dict__.get("_ev_last")
        if ev is None:
            from waveflow.hw.timed_phase import TimingEvent
            ev = self.__dict__["_ev_last"] = TimingEvent(self, "last")
        return ev

    def _log_xfer(self, rec: tuple) -> None:
        """Log one ended transfer and close any declared span that ends here."""
        self.xfer_log.append(rec)
        from waveflow.hw.timed_phase import note_transfer
        note_transfer(self, rec)

    def _make_write_call(self, words: Words) -> ProcessGen[None]:
        """Return the generator that writes *words* to the bound interface."""
        return self.interface.write(words)

    def write(self, words: Words) -> ProcessGen[None]:
        """
        Write a burst of words through the bound interface.

        Parameters
        ----------
        words : Words
            The block of words to write.

        Example
        -------
        ```
        words = np.array([1, 2, 3], dtype=np.uint32)
        yield env.process( master_ep.write(words) )
        ```
        """
        if self.interface is None:
            raise RuntimeError(
                f"Cannot write: {type(self).__name__} is not bound to an interface"
            )
        yield from self._make_write_call(words)


@dataclass
class QueuedTransferIF(Interface):
    """
    Base class for interfaces that transfer queued word bursts with optional latency.

    Provides shared ``bitwidth``, ``clk``, and ``latency_init`` fields, a
    ``_push_to_endpoint`` generator for the common write path, and
    ``_validate_and_set_bitwidth`` for bind-time checking.  Protocol-specific
    routing and endpoint-type validation are implemented in subclasses.
    """

    bitwidth: int | None = None
    """
    Data bitwidth.  Inferred from the first bound endpoint when ``None``.
    """

    clk: Clock | None = None
    """Clock signal for this interface."""

    latency_init: float = 0.
    """
    Fixed latency in cycles added to every transfer.  Total transfer time is
    ``(latency_init + nwords) / clk.freq`` seconds.
    """

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        # endpoint_names must be set by the concrete subclass before calling super()
        super().__post_init__()
        if self.bitwidth is not None and self.bitwidth <= 0:
            raise ValueError("bitwidth must be positive")
        if self.clk is None:
            raise ValueError(f"clock must be provided for {type(self).__name__}")

    def _validate_and_set_bitwidth(self, endpoint: InterfaceEndpoint) -> None:
        """Infer or check that *endpoint* bitwidth matches the interface bitwidth."""
        if self.bitwidth is None:
            self.bitwidth = endpoint.bitwidth
        if self.bitwidth != endpoint.bitwidth:
            raise ValueError(
                f"Endpoint bitwidth {endpoint.bitwidth} does not match "
                f"interface bitwidth {self.bitwidth}"
            )

    def _push_to_endpoint(
        self, ep: QueuedTransferIFSlave, words: Words, tstart: float | None = None
    ) -> ProcessGen[None]:
        """
        Model transfer latency then push *words* into *ep*'s buffer.

        This is the shared write path used by all ``QueuedTransferIF`` subclasses.

        If *tstart* is given, the delay is reduced to account for time already
        elapsed since the transfer logically started (pipeline overlap).  The
        transfer completes at ``tstart + cycles * clk.period``, clamped so that
        the remaining delay is never negative.
        """
        cycles = self.latency_init + words.shape[0]
        # The largest burst this link has carried: a burst above the link's depth is admitted whole
        # once the queue is empty (_admit_blocking), where RTL would stall its writer word by word --
        # harmless in a pipeline, a hidden deadlock on a cycle (waveflow.hw.loop_check).
        n = int(words.shape[0])
        if n > getattr(self, "max_burst", 0):
            self.max_burst = n

        bus = ep.bus
        hold = _bus_take(bus)                   # a free bus: taken now, no request event
        if hold is None:
            with bus.request() as req:
                yield req
                t0 = self._post(ep, words, tstart)
                stamp = yield from self._transfer(ep, words, cycles, tstart)
            return t0, stamp
        try:
            t0 = self._post(ep, words, tstart)
            stamp = yield from self._transfer(ep, words, cycles, tstart)
        except GeneratorExit:                   # as a request's __exit__: no release at cleanup
            raise
        except BaseException:
            _bus_drop(bus, hold)
            raise
        _bus_drop(bus, hold)
        return t0, stamp

    def _post(self, ep: QueuedTransferIFSlave, words: Words, tstart: float | None) -> float:
        """With the bus just taken: the transfer starts now (or at *tstart*, backdated); post the burst
        as begun -- ``(words, first word's arrival, nominal last)`` -- so a reader taking begun bursts
        can.  Plain arithmetic, no event.  Returns the start."""
        t0 = self.env.now if tstart is None else tstart
        per = 1.0 / self.clk.freq
        ep.pending_burst = (words, t0 + (self.latency_init + 1) * per,
                            t0 + (self.latency_init + words.shape[0]) * per)
        ep.nwritten += 1
        if ep._arrival is not None:
            ep._note_arrival()
        return t0

    def _transfer(self, ep: QueuedTransferIFSlave, words: Words, cycles,
                  tstart: float | None) -> ProcessGen[tuple]:
        """The hop with the bus held: the transfer time, room in the queue, the burst handed over with
        its stamp.  Returns the stamp ``(first, nominal, delivered)``."""
        dly = cycles / self.clk.freq
        if tstart is not None:
            dly = max(0.0, dly + (tstart - self.env.now))
        if dly > 0:
            yield self.timeout(dly)

        yield from _admit_blocking(ep, int(words.shape[0]))
        _w, first, nominal = ep.pending_burst
        ep.pending_burst = None
        stamp = (first, nominal, self.env.now)
        ep.burst_stamps.append(stamp)           # before the put: a reader it wakes finds the stamp
        if not _store_put(ep.data_buffer, words):
            yield ep.data_buffer.put(words)
        if ep._arrival is not None:
            ep._note_arrival()
        return stamp

    def _begin_write(self, ep: QueuedTransferIFSlave, words: Words) -> ProcessGen[tuple]:
        """The first half of a write (``plans/pipelined_ops.md``): take *ep*'s bus -- no event when it
        is free -- and post the burst as begun.  Holds no room: admission is the second half's.
        Returns the ticket :meth:`_end_write` takes: ``(ep, words, start, hold, request, index)``."""
        bus = ep.bus
        hold = _bus_take(bus)
        req = None
        if hold is None:
            req = bus.request()
            try:
                yield req
            except GeneratorExit:               # as a request's __exit__: no release at cleanup
                raise
            except BaseException:
                bus.release(req)
                raise
        index = ep.nwritten
        t0 = self._post(ep, words, None)
        return (ep, words, t0, hold, req, index)

    def _end_write(self, ticket: tuple) -> ProcessGen[tuple]:
        """The second half of a write, with the bus held: the rest of the transfer time from its start,
        room in the queue (waiting for it: back-pressure), the burst delivered; then the bus released.
        :meth:`_transfer` with the start as a backdated ``tstart`` -- the same terms the single write
        computes, so the two halves at once wait exactly what it does.  Returns the stamp."""
        ep, words, t0, hold, req, _index = ticket
        bus = ep.bus
        try:
            stamp = yield from self._transfer(ep, words, self.latency_init + words.shape[0], t0)
        except GeneratorExit:
            raise
        except BaseException:
            _bus_drop(bus, hold) if hold is not None else bus.release(req)
            raise
        if hold is not None:
            _bus_drop(bus, hold)
        else:
            bus.release(req)
        return stamp


# -- the stream hop without events where none is needed ---------------------------------------------
#
# A SimPy resource decides a request when it is MADE: one that can be satisfied is granted on the
# spot, and its event only makes the requester resume at a later step of the SAME instant.  A
# stream hop made five such requests -- the bus, room in `nrx`, the burst into `data_buffer`, and
# on the read side the burst and its words back out -- each an event with nothing to wait for.
# These helpers do what the grant does, and wake whoever was waiting exactly as the grant's callback
# would; a request that would have to wait still takes the event.  Simulated times and the order
# of grants are unchanged.  Only the order of steps within one instant can differ.

class _BusHold:
    """Stands in ``bus.users`` for a writer that took a free bus without a request event."""

    __slots__ = ()


def _bus_take(bus: simpy.Resource) -> "_BusHold | None":
    """Take *bus* now if it is free and nobody is queued for it; ``None`` if the caller must wait."""
    if bus.users or bus.put_queue:
        return None
    hold = _BusHold()
    bus.users.append(hold)
    return hold


def _bus_drop(bus: simpy.Resource, hold: "_BusHold") -> None:
    """Release a :func:`_bus_take`, granting the next queued request as a release event would."""
    bus.users.remove(hold)
    if bus.put_queue:
        bus._trigger_put(None)


def _level_put(c: simpy.Container, amount) -> bool:
    """Add *amount* to *c* now if it fits and no put is queued ahead; wakes queued gets."""
    if c.put_queue or c._capacity - c._level < amount:
        return False
    c._level += amount
    if c.get_queue:
        c._trigger_get(None)
    return True


def _level_get(c: simpy.Container, amount) -> bool:
    """Take *amount* from *c* now if it is there and no get is queued ahead; wakes queued puts."""
    if c.get_queue or c._level < amount:
        return False
    c._level -= amount
    if c.put_queue:
        c._trigger_put(None)
    return True


def _store_put(s: simpy.Store, item) -> bool:
    """Put *item* into a plain ``simpy.Store`` now if there is room; wakes a queued get.  A
    subclass (``mm_queue``'s notifying store) keeps its events -- it acts on them."""
    if type(s) is not simpy.Store or s.put_queue or len(s.items) >= s._capacity:
        return False
    s.items.append(item)
    if s.get_queue:
        s._trigger_get(None)
    return True


def _store_get(s: simpy.Store):
    """``(True, item)`` from a plain ``simpy.Store`` now if one is there; ``(False, None)`` if the
    caller must wait."""
    if type(s) is not simpy.Store or s.get_queue or not s.items:
        return False, None
    item = s.items.pop(0)
    if s.put_queue:
        s._trigger_put(None)
    return True, item


def _admit_blocking(ep: "QueuedTransferIFSlave", nwords: int) -> "ProcessGen[None]":
    """Reserve room in *ep*'s RX queue for the burst, **waiting as long as it takes**.

    This is what makes a pysim producer feel its consumer.  Before
    PR #185 the write path blocked for exactly **one** word
    (``nrx.put(1)``), filled whatever ``nrx`` happened to have free, and dumped the remainder into
    the unbounded ``ntx`` — so a 512-word burst into a 2-deep queue completed immediately and
    ``write()`` behaved almost exactly like ``offer()``.  The two are meant to be the answers to
    *who may wait*.  Now it waits for room for ``min(nwords, capacity)``.

    **Why ``min`` and not the whole burst, and why not a chunk loop.**

    ``simpy.Container.put(n)`` blocks until the whole amount fits, so a bare ``put(N)`` with
    ``N > capacity`` can never complete.  The obvious repair — chunk at ``capacity`` so the producer
    stalls once per queue-full's worth — **deadlocks against this consumer protocol**, and that is a
    property of the model rather than a bug in the loop:

    * the words travel as **one whole burst** through ``data_buffer``;
    * the consumer (:meth:`QueuedTransferIFSlave.run_proc`, :meth:`~QueuedTransferIFSlave.get`)
      takes that burst **first** and only then retires the burst's words from ``ntx``/``nrx``.

    So a producer that chunks never reaches ``data_buffer.put``, the consumer never receives, and
    nothing is ever retired.  Measured: a 3-word burst into a 2-deep queue parks 2 words in ``nrx``
    and stops there forever.

    **``ceil(N / capacity)`` stalls is therefore unreachable**, and claiming it would be modelling a
    word-by-word handshake this simulator does not have.  What is reachable, and what this does:

    ======================================  ===============================================
    ``N <= capacity``                       block until the **whole burst** fits — one event,
                                            which is exactly the intended semantics
    ``N > capacity``                        block until the queue is **empty**, then hand the
                                            whole burst over — one stall per burst
    ======================================  ===============================================

    The second row is why ``ntx`` survives: the overflow still has to be accounted somewhere the
    consumer can retire it from, and the read side takes ``min(nwords, ntx.level)`` before touching
    ``nrx``.  A burst larger than its queue is therefore modelled as *one burst in flight at a time*
    rather than as a word-granular FIFO — the honest reading of a model whose data moves in bursts.

    **``capacity`` may be infinite.**  A `CrossBarIF` endpoint declares no ``queue_size``
    (``examples/snippets/interface/crossbar_demo.py``), and an unbounded container can never block.
    ``min(nwords, inf)`` is ``nwords``, so that case needs no branch — but it does need ``int()``,
    because ``put()`` on a float amount is not the same object and the guard below keeps it honest.
    """
    if nwords <= 0:
        return
    cap = ep.nrx.capacity
    want = nwords if cap == math.inf else min(int(nwords), int(cap))
    if not _level_put(ep.nrx, int(want)):      # room now: no event (see _bus_take's note)
        yield ep.nrx.put(int(want))
    rem = int(nwords) - int(want)
    if rem > 0:
        # Only reachable when the burst is larger than the whole queue.  See the table above.
        if not _level_put(ep.ntx, rem):
            yield ep.ntx.put(rem)


# ---------------------------------------------------------------------------
# The typed-transfer codec — one adapter, every transport
# ---------------------------------------------------------------------------


class TypedCodecMixin:
    """The schema<->words adapter every transport endpoint needs, written once.

    A typed transfer is always the same three steps: ask the schema how many words it costs,
    move those words — **the only step that differs between transports** — and hand the words
    back to the schema.  Written out per transport that arithmetic drifts:
    :meth:`StreamIFSlave.get` and :meth:`~StreamIFSlave.get_pipelined` should differ in exactly
    the one thing that actually differs between them (a back-calculated ``tstart``), not in four
    lines of layout arithmetic apiece.

    So an endpoint supplies only the fetch and mixes this in for the rest.  The layout itself is
    never re-implemented here — these delegate to the canonical
    :meth:`~waveflow.hw.dataschema.DataSchema.serialize` / ``deserialize`` and to
    :mod:`waveflow.hw.arrayutils`, which have one author.

    **None of these is a generator.**  No simulated time passes in any of them — the transfer
    has already happened, or has not started — and the absence of a ``yield`` is the statement
    that says so.  *word_bw* defaults to the endpoint's own ``bitwidth``; the m_axi side passes
    it explicitly because there the packed width is a per-call argument, not a port property.

    See ``plans/typed_transfer_codec.md``.
    """

    def _codec_word_bw(self, word_bw: int | None = None) -> int:
        """The width these helpers pack at: *word_bw* if given, else this endpoint's."""
        return int(self.bitwidth if word_bw is None else word_bw)

    def _typed_nwords(self, schema_type, count=None, *, word_bw=None) -> int:
        """Words one transfer of *schema_type* costs — *count* instances if given.

        *count* instances are an **array**, which the serializer packs densely (eight ``U8`` to a
        64-bit word), so the count comes from the array layout, never ``count * words-per-instance``
        -- that charged one word per element, which is right only at one lane per word."""
        bw = self._codec_word_bw(word_bw)
        if count is None:
            return schema_type.nwords_per_inst(bw)
        from waveflow.hw.arrayutils import get_nwords
        return int(get_nwords(schema_type, word_bw=bw, shape=int(count)))

    def _unpack(self, raw_words, schema_type, count=None, *, word_bw=None):
        """Words -> a *schema_type* instance, or a ``DataArray`` of *count* of them.

        The canonical deserializers, never a hand-rolled field walk: the layout has one author
        (the Python schema) and this is the same code the m_axi side reaches through.
        """
        bw = self._codec_word_bw(word_bw)
        if count is not None:
            from waveflow.hw.arrayutils import read_array
            return read_array(raw_words, elem_type=schema_type, word_bw=bw, shape=int(count))
        return schema_type().deserialize(raw_words, word_bw=bw)

    def _unpack_elems(self, raw_words, element_type, count, *, word_bw=None):
        """Words -> *count* element **values** as a plain array — the element-valued twin of
        :meth:`_unpack`.

        A second name rather than a flag on :meth:`_unpack`, because the two genuinely return
        different things and always have: a stream ``get`` hands back a
        :class:`~waveflow.hw.dataschema.DataArray`, an ``m_axi`` ``read_array`` hands back the
        bare ``np.ndarray`` its callers index.  Takes the element type's vectorized
        :meth:`~waveflow.hw.dataschema.DataSchema.from_words_numpy` when it has one.
        """
        bw = self._codec_word_bw(word_bw)
        out = element_type.from_words_numpy(raw_words, int(count), bw)   # vectorized fast path
        if out is None:                                                  # canonical recursive
            out = self._unpack(raw_words, element_type, int(count), word_bw=bw).val
        return out

    def _pack(self, elements, element_type, count=None, *, word_bw=None) -> Words:
        """Elements -> hardware words, by one rule: ``DataArray.specialize(element_type, n)(elements)
        .serialize()``, whatever *elements* is.  The element type's vectorized
        :meth:`~waveflow.hw.dataschema.DataSchema.to_words_numpy` is an optimization that must give
        the same words; otherwise the canonical serializer.  *count* — when given — selects the first
        *count* elements first."""
        bw = self._codec_word_bw(word_bw)
        if count is not None:
            elements = elements[:int(count)]
        words = element_type.to_words_numpy(elements, bw)        # vectorized fast path
        if words is None:                                        # canonical recursive pack
            from waveflow.hw.arrayutils import write_array as _pack_array
            words = _pack_array(elements, elem_type=element_type, word_bw=bw)
        return words


# ---------------------------------------------------------------------------
# Stream HwStmt subclasses (endpoint-owned; live alongside the endpoint)
# ---------------------------------------------------------------------------

class StreamGetStmt(SynthCallStmt):
    """IR node produced by ``StreamIFSlave.get()`` — the raw-word read.

    Also the base of :class:`StreamGetSchemaStmt`, so a walker that wants *any* stream read still
    writes one ``isinstance`` and the emitter keeps one branch.
    """

    def __repr__(self) -> str:
        outs = ', '.join(v.name for v in self.outputs)
        return f"{type(self).__name__}(outputs=[{outs}])"


class StreamGetSchemaStmt(StreamGetStmt):
    """IR node produced by ``StreamIFSlave.get_schema(T)`` — one instance of *T*.

    **A subclass on purpose.**  This is the read the emitter has always lowered (``T out;
    out.read_axi4_stream<W>(s)``), so subclassing keeps every existing ``isinstance(stmt,
    StreamGetStmt)`` — in ``hwgen.to_cpp`` and in ``hwresolve._populate_output_types`` — matching
    exactly the statements it matched before.  The generated C++ therefore cannot move, which is
    what makes this rename a refactor rather than a change.
    """


class StreamGetArrayStmt(SynthCallStmt):
    """IR node produced by ``StreamIFSlave.get_array(T, count=N)`` — *N* elements of *T*.

    **NOT a** :class:`StreamGetStmt`, and that is the point of giving it a name.  Before the split,
    ``get(T, count=N)`` produced a plain ``StreamGetStmt`` carrying ``count`` in ``kwargs`` — and
    ``hwgen._emit_stream_get`` reads only ``inputs[0]``, so the count was **silently discarded** and
    an eight-element read lowered to the same single-element C++ as ``get(T)``.  The two forms were
    indistinguishable after lowering.

    Latent rather than live: no shipped artifact reaches it (``vecmult``, now archived, was the
    only design that wrote the array form in an extracted body, and its task body was hand-written).  A distinct
    class is what lets ``to_cpp`` refuse it by name instead of emitting a wrong answer.
    """

    def __repr__(self) -> str:
        outs = ', '.join(v.name for v in self.outputs)
        return f"StreamGetArrayStmt(outputs=[{outs}])"


class StreamWriteStmt(SynthCallStmt):
    """IR node produced by ``StreamIFMaster.write(...)`` calls."""

    def __repr__(self) -> str:
        ins = ', '.join(
            getattr(v, 'name', repr(v)) for v in self.inputs
        )
        return f"StreamWriteStmt(inputs=[{ins}])"


class StreamDrainStmt(SynthCallStmt):
    """IR node produced by ``StreamIFSlave.drain()`` calls."""

    def __repr__(self) -> str:
        return "StreamDrainStmt()"


# ---------------------------------------------------------------------------
# Stream interface
# ---------------------------------------------------------------------------

@dataclass
class StreamIF(QueuedTransferIF):
    """
    A stream interface with 'master' (TX) and 'slave' (RX) sides.
    """

    has_tlast: bool | None = None
    """
    Whether this stream carries a TLAST (end-of-burst) signal.
    ``None`` means inferred from the first bound endpoint.
    ``True`` — AXI-Stream style: the burst boundary is carried on the wire.
    ``False`` — HLS-stream style: burst length is encoded in the protocol;
    callers of ``get()`` must always supply ``nwords_max``.
    """

    framed: bool = False
    """Whether this stream is a **framed** internal channel (plans/memstream_inband.md).

    ``False`` (default) — the stream lowers to a plain word channel (``hls::stream<ap_uint<W>>``
    internally, or the ``axi4s`` boundary flavour at a top-level port); nothing about existing
    codegen changes.
    ``True`` — an internal edge that carries a per-beat packet boundary, lowering to
    ``hls::stream<streamutils::framed_word<W>>`` (a :class:`~waveflow.build.composite_gen.FramedEdge`).
    The boundary bit is required for a consumer that relays an opaque packet it refuses to parse — a
    countless read needs a boundary, not a count.  ``ap_axis`` cannot be used on an internal FIFO
    (Vitis HLS 214-208), hence the ``framed_word`` struct.  Implies packet framing, so a framed stream
    is also ``has_tlast`` in pysim (burst boundaries)."""

    depth: int | None = DEFAULT_STREAM_DEPTH
    """The channel's FIFO **depth** — a *physical* property, single-source for both backends.

    A FIFO has a depth; an unbounded queue is not synthesizable.  So this one number feeds pysim (the
    slave's ``queue_size``, applied at :meth:`bind` when the endpoint did not set its own) and codegen
    (``#pragma HLS STREAM depth=N``).  The default is :data:`DEFAULT_STREAM_DEPTH` — the HLS default —
    so pysim is *faithful by default* (it backpressures at the real depth, catching deadlocks that an
    unbounded queue would hide) and the RTL is unchanged (the default depth is what HLS already used).

    ``None`` is **explicit unbounded** — a legitimate exploration mode in pysim, but
    :func:`~waveflow.build.composite_gen.derive_internal_edges` rejects it for a synthesizable edge:
    a FIFO going to hardware must have a depth."""

    type_name = 'stream_if'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        self.endpoint_names = ('master', 'slave')
        super().__post_init__()
        #: Words a non-blocking :meth:`offer` could not fit and therefore **discarded**.
        #:
        #: The contract clause a design can actually be held to.  A producer that can wait cannot
        #: lose anything, so this stays zero for every ``write()``-based graph; a converter that
        #: cannot wait makes it the one mechanically checkable half of the block-LT fidelity
        #: contract (``docs/guide/rf/fidelity.md``).
        self.dropped = 0
        #: When the most recent drop happened.  A count alone cannot separate a startup transient
        #: from a steady-state fault, which is the same reason ``RFSampIF`` keeps its index.
        self.last_drop_time = 0.0

    def rtl_fifo_depth(self, *, between_kernels: bool) -> int:
        """The RTL realization of this link inside a DUT (``plans/system_model.md`` D3): the depth of
        the ``mm_sync_fifo`` it becomes, or 0 for plain nets.  Between two kernels, a depth above the
        default is a real FIFO, as it is in pysim; a link with a view at one end is that view's FIFO
        already, so it is nets."""
        depth = int(self.depth or DEFAULT_STREAM_DEPTH)
        return depth if between_kernels and depth > DEFAULT_STREAM_DEPTH else 0

    def write(self, words: Words, tstart: float | None = None) -> ProcessGen[None]:
        """
        Write a burst of words to the master (TX) side of this interface.
        This will trigger the RX process on the slave side to process the
        incoming data.

        Parameters
        ----------
        words : Words
            The block of words to write.
        tstart : float | None
            If provided, model the transfer as having started at *tstart*
            (pipeline overlap).  See :meth:`_push_to_endpoint`.
        """
        if self.endpoints['slave'] is None:
            raise RuntimeError(
                f"Cannot write to StreamIF '{self.name}' because the slave side is not bound"
            )
        slave = self.endpoints['slave']
        t0, stamp = yield from self._push_to_endpoint(slave, words, tstart=tstart)
        m = self.endpoints['master']
        if m is not None and m.xfer_log is not None:
            # A writer's first beat is one cycle after its transfer starts (as the reader's first word
            # is, with no wire latency): the handshake an RTL trace shows.
            m._log_xfer((slave.nwritten - 1, t0 + 1.0 / self.clk.freq, stamp[2], int(words.shape[0]),
                         _held(stamp, self.clk)))

    # -- the non-blocking write ------------------------------------------------------------------
    #
    # ``write()`` waits for room.  That is right for a module: a kernel with nowhere to put its
    # output stalls, and modelling the stall is the whole point of a bounded queue.  It is WRONG for
    # a producer that physically cannot wait — a data converter presents a beat whether or not the
    # fabric is ready, and what the fabric does not take is gone.
    #
    # So the difference is a property of the PRODUCER, not of the wire: the same AXI-Stream carries
    # both, and an ordinary module keeps calling ``write()`` while a converter calls ``offer()``.
    # Making it an interface flag (or a new interface type) would put a producer's property on the
    # edge — the category error already caught twice on this arc, in per-channel skew on ``t0`` and
    # in gain on ``RFSampIF``.
    #
    # The counter lives HERE because the interface already owns the queue and its depth, which are
    # what decide a drop.  Same split as ``RFSampIF``: the producer's ``put()`` yields, the
    # receiver's ``deliver()`` does not, and the EDGE counts.

    def offer(self, words: Words, word_rate: float | None = None) -> ProcessGen[int]:
        """Offer a burst **without waiting**; return how many words were accepted.

        Whatever does not fit is dropped and counted in :attr:`dropped`.

        *word_rate* is the producer's own rate in words per second.  ``None`` means the fabric clock,
        which is what a module inside the fabric runs at.  A converter passes its own — see
        :meth:`_offer_to_endpoint` for why that changes the answer and not merely the timing.
        """
        if self.endpoints['slave'] is None:
            raise RuntimeError(
                f"Cannot offer to StreamIF '{self.name}' because the slave side is not bound")
        return (yield from self._offer_to_endpoint(self.endpoints['slave'], words, word_rate))

    def _offer_to_endpoint(self, ep: "StreamIFSlave", words: Words,
                           word_rate: float | None) -> ProcessGen[int]:
        """Charge the transfer, take what fits, drop and count the rest.

        **The transfer is paced by the PRODUCER's rate, not the fabric's.**  Charging a converter's
        burst at ``f_axis`` says 64 words cross in 213 ns when the converter physically takes
        1000 ns to produce them — and that 787 ns hole is time the consumer gets for free to drain a
        queue it would not have drained in hardware.  Getting the *occupancy* right is what makes the
        drop appear at all; it is not a cosmetic timing correction.

        Still **one event per block**.  A per-word trickle would cost 64x the events and buy nothing:
        the quantity that matters is how long the producer occupies the wire, not the shape of the
        beats within it.

        **A burst is dropped exactly where ``write()`` would have blocked** — when the RX queue is
        *already full* at the start of the window, i.e. the consumer has not kept up since the last
        one.  It is not clipped to the free space, and that is not a shortcut:

        ``offer()`` keeps the old split — what fits goes in ``nrx``, the remainder in the
        **unbounded** ``ntx`` — and that is now the *difference* between the two paths rather than a
        shared implementation detail.  ``write()`` blocks on the whole burst
        (PR #185); ``offer()`` cannot, because the thing calling it
        physically cannot wait.  So for a converter ``depth`` remains tolerance for a consumer
        *hiccup between bursts* rather than intra-burst capacity — a 64-word burst through a depth-2
        stream is legal here and always was.  A rule that clipped to the free space would therefore
        report drops for a consumer that never stalls at all (measured: 504 of 512 words), which
        makes ``dropped == 0`` unreachable and the contract clause worthless.

        **Still conservative, and in the safe direction.**  Occupancy is judged once, at the start of
        the window, and a whole burst is lost when a real converter would have lost only the words
        arriving during the consumer's stall.  Getting that exact needs the consumer's availability
        *across* the window — sub-block information block-LT does not have.  It does not need it:
        the contract's clause is ``dropped == 0``, a zero-versus-nonzero question, so the two
        backends' drop counts are not expected to agree and must not be "fixed" until they do.
        """
        n = int(np.asarray(words).shape[0])
        rate = float(word_rate) if word_rate else float(self.clk.freq)

        with ep.bus.request() as req:
            yield req
            # Let the current instant settle before asking.  Without this the queue is read before a
            # consumer scheduled at the same timestamp has resumed, so a consumer that never stalls
            # reports drops purely because the producer re-armed first (measured: 256 of 512) --
            # the same same-instant hazard BlockChannel solves by staging.
            yield self.timeout(0)
            # THE QUESTION, asked where a converter asks it: **at the moment I start producing this
            # block, is the consumer ready for it?**  A consumer still busy with the previous block
            # is not, and the words produced meanwhile have nowhere to go past the FIFO depth.  That
            # is exactly the difference between a DUT that never stalls its input and one that does,
            # and it is why the answer is taken here rather than at the end of the window -- by then
            # a store-and-forward consumer has finished and looks, wrongly, like it kept up.
            blocked = ep.nrx.level >= ep.nrx.capacity
            t0 = self.env.now
            dly = (self.latency_init + n) / rate
            if dly > 0:
                yield self.timeout(dly)
            if blocked:
                self.dropped += n
                self.last_drop_time = float(self.env.now)
                return 0
            ep.nwritten += 1
            yield from self._admit(ep, np.asarray(words),
                                   (t0 + (self.latency_init + 1) / rate, t0 + dly))
        return n

    def _admit(self, ep: "StreamIFSlave", words: Words,
               stamp: tuple[float, float] | None = None) -> ProcessGen[None]:
        """Queue accounting for an accepted burst — **the split that only ``offer()`` still uses.**

        It used to be shared with :meth:`_push_to_endpoint`, "factored out so the blocking and
        non-blocking paths cannot drift".  PR #185 made them differ
        **on purpose**, so the sharing is gone and this is now the whole of the non-blocking policy:
        put what fits in ``nrx``, dump the remainder in the unbounded ``ntx``, and never wait.

        That is right for the caller it has. ``offer()`` is what a **converter** uses, and a
        converter presents a beat whether or not the fabric is ready — it has no way to stall a
        physical sample grid. What the fabric does not take is *gone*, and is counted in ``dropped``
        by the caller. A producer that *can* wait calls ``write()`` instead, which now does.

        ``ntx`` is what keeps the consumer's accounting balanced across the two: the read side takes
        ``min(nwords, ntx.level)`` from it before touching ``nrx``, so the words this method parked
        there are retired by whichever reader eventually drains the burst.
        """
        rem = int(words.shape[0])
        if rem > 0:
            yield ep.nrx.put(1)
            rem -= 1
        nrx = int(min(rem, ep.nrx.capacity - ep.nrx.level))
        if nrx > 0:
            yield ep.nrx.put(nrx)
            rem -= nrx
        if rem > 0:
            yield ep.ntx.put(rem)
        # Stamped before the put (the bus hold keeps this endpoint's producers in order), so a reader
        # woken by the put always finds the burst's stamp.  ``stamp`` is (first, nominal).
        now = self.env.now
        first, nominal = stamp if stamp is not None else (now, now)
        ep.burst_stamps.append((first, nominal, now))
        yield ep.data_buffer.put(words)
        if ep._arrival is not None:
            ep._note_arrival()

    def bind(self, ep_name: str, endpoint: InterfaceEndpoint) -> None:
        if ep_name not in ('master', 'slave'):
            raise KeyError(
                f"Stream interface only has 'master' and 'slave' sides, but got '{ep_name}'"
            )
        if ep_name == "slave" and not isinstance(endpoint, StreamIFSlave):
            raise TypeError("slave side of StreamIF must bind to StreamIFSlave")
        if ep_name == "master" and not isinstance(endpoint, StreamIFMaster):
            raise TypeError("master side of StreamIF must bind to StreamIFMaster")
        if self.has_tlast is None:
            self.has_tlast = endpoint.has_tlast
        if endpoint.has_tlast != self.has_tlast:
            raise ValueError(
                f"Endpoint has_tlast={endpoint.has_tlast} does not match "
                f"interface has_tlast={self.has_tlast}"
            )
        self._validate_and_set_bitwidth(endpoint)
        # Apply the channel's physical depth to the slave's RX queue, unless the endpoint declared
        # its own (a testbench sink that wants deep buffering keeps it; an internal-edge slave, made
        # without a queue_size, gets the channel depth).  The queue container is built at
        # construction, but nothing has transferred yet at bind, so rebuilding it at level 0 is safe.
        if (ep_name == "slave" and self.depth is not None
                and getattr(endpoint, "queue_size", None) is None):
            endpoint.queue_size = self.depth
            endpoint.nrx = simpy.Container(endpoint.env, init=0, capacity=self.depth)
        super().bind(ep_name, endpoint)


@dataclass
class StreamIFSlave(TypedCodecMixin, QueuedTransferIFSlave):
    """
    A stream slave (RX) endpoint that is realized as a function call.
    """

    #: An AXI4-Stream input port on the generated kernel.  See
    #: :class:`InterfaceEndpoint` for the contract.
    boundary_kind: ClassVar[str] = "axis_in"

    #: Whether a **boundary** port made from this endpoint carries TLAST *at RTL*.  See
    #: :class:`FramedStreamIFSlave`, which is how a design says yes.
    boundary_tlast: ClassVar[bool] = False

    has_tlast: bool = True
    """Whether this stream carries a TLAST signal (True) or not (False)."""

    type_name = 'stream_if_slave'

    # The typed adapter — `_typed_nwords` / `_unpack` — lives on TypedCodecMixin, shared with the
    # m_axi master.  So `get` and `get_pipelined` below differ in exactly one thing: the pipelined
    # one also back-calculates a start time.

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    # ----------------------------------------------------------------
    # Reading: the VERB says what happens, the SUFFIX says what is moved
    # ----------------------------------------------------------------
    #
    # `get` stays `get` and does NOT become `read`: a stream read is a destructive DEQUEUE and an
    # addressed read is not.  That distinction is real and deliberate -- see the access vocabulary
    # in `docs/guide/interface/overview.md`.
    #
    # What changed is the other dimension.  One method used to return three different types
    # depending on its arguments -- `Words`, a schema instance, or a `DataArray` -- which is why
    # `TypedCodecMixin` needed `_unpack` and `_unpack_elems` as separate methods in the first place.
    # An `m_axi` port has always spelled these three as `read` / `read_schema` / `read_array`, and
    # the stream already splits the *timing* dimension by name (`get` vs `get_pipelined`).
    # Splitting one dimension by name and the other by argument was the actual inconsistency.
    #
    # It also cost the extractor a distinction it could not make.  It matches methods STRUCTURALLY,
    # by name; it can see `get_array`, but telling `get(T)` from `get(T, count=N)` means reasoning
    # about keyword arguments that the emitter then has to agree about -- and it did not.

    @port_read
    @synthesizable(synth_fn=_not_implemented_synth, stmt_class=StreamGetStmt)
    def get(self, *, nwords_max=None):
        """Pull the next burst as raw :class:`~waveflow.hw.dataschema.Words`.

        ::

            words = yield from self.s_in.get()
            words = yield from self.s_in.get(nwords_max=N)

        The burst boundary is ``TLAST``.  On a stream declared ``has_tlast=False`` there is no
        boundary to find, so *nwords_max* is required rather than guessed.

        For a typed read use :meth:`get_schema` (one instance) or :meth:`get_array` (*count* of
        them).  Those were once this method's extra arguments; see the note above.

        Returns a :class:`LoadRequest`: ``yield from`` it to read now, or hand it to a pipelined
        phase as its ``load``.
        """
        return LoadRequest(self, "words", nwords_max=nwords_max)

    @port_read
    @synthesizable(synth_fn=_not_implemented_synth, stmt_class=StreamGetSchemaStmt)
    def get_schema(self, schema_type):
        """Pull **one instance** of *schema_type*::

            cmd_hdr: PolyCmdHdr = yield from self.s_in.get_schema(PolyCmdHdr)

        The word count comes from ``schema_type.nwords_per_inst(bitwidth)`` — never from the
        caller — and the schema's own deserializer unpacks them.  The ``m_axi`` twin is
        :meth:`~waveflow.hw.memif.MMIFMaster.read_schema`.

        Returns a :class:`LoadRequest`: ``yield from`` it, or hand it to a pipelined phase.  A
        schema cannot arrive in part: a burst that ended early fails the pipelined decode.
        """
        return LoadRequest(self, "schema", schema_type)

    @port_read
    @synthesizable(synth_fn=_not_implemented_synth, stmt_class=StreamGetArrayStmt)
    def get_array(self, element_type, count):
        """Pull *count* elements of *element_type* as a
        :class:`~waveflow.hw.dataschema.DataArray`::

            samp_in = yield from self.s_in.get_array(Float32, count=N)

        The ``m_axi`` twin is :meth:`~waveflow.hw.memif.MMIFMaster.read_array`.

        *count* is required.  A zero-element read is not a shorter transfer, it is a different
        question — and one this method has no answer for, since the burst it would consume has no
        words in it.

        Returns a :class:`LoadRequest`: ``yield from`` it to read now, or hand it to a pipelined
        phase as its ``load`` (``phase.pipeline(compute, load=s_in.get_array(T, n), ...)``), where the
        compute receives this ``DataArray`` -- shorter if the burst ended early
        (:meth:`LoadRequest.decode`).
        """
        return LoadRequest(self, "array", element_type, int(count))

    @port_read
    def get_nb(self, *, nwords_max=None):
        """Take a burst **if one is already buffered**, else return ``None`` — the non-blocking read.

        The read-side twin of :meth:`StreamIFMaster.offer`, and the pysim expression of HLS's
        ``hls::stream::read_nb``.  The two exist for opposite reasons and both are about *who may
        wait*: ``offer`` is for a producer that physically cannot wait (a converter), ``get_nb`` for a
        consumer that **must not** wait — one polling a progress channel, say, where an empty channel
        means "no news", not "stop".

        No simulated time passes when the buffer is empty, so a caller **must** yield something of
        its own before polling again; a bare ``while True: get_nb()`` is a zero-time infinite loop.
        The natural pattern is poll-then-block::

            w = yield from ch.get_nb()      # take the latest if there is one
            if w is None:
                w = yield from ch.get()     # nothing to do until it advances

        Implemented by delegating to :meth:`get` once the buffer is known to be non-empty, so the
        accounting (``ntx``/``nrx``, the queue bookkeeping) is the *same code* rather than a second
        copy of it that could drift.

        **Two suffixes, two dimensions.**  The payload suffix comes first and the semantics suffix
        last: :meth:`get_schema_nb` and :meth:`get_array_nb` are the typed twins, exactly as
        :meth:`get_schema` and :meth:`get_array` are of :meth:`get`.  The non-blocking family splits
        with the blocking one because leaving half of it dispatching on arguments would have kept
        the inconsistency while claiming to have removed it.
        """
        if not self.data_buffer.items:
            return None
            yield  # unreachable: marks this a generator so `yield from` works on the empty path
        return (yield from self.get(nwords_max=nwords_max))

    @port_read
    def get_schema_nb(self, schema_type):
        """One instance of *schema_type* if a burst is buffered, else ``None``.  Never blocks."""
        if not self.data_buffer.items:
            return None
            yield  # unreachable: marks this a generator so `yield from` works on the empty path
        return (yield from self.get_schema(schema_type))

    @port_read
    def get_array_nb(self, element_type, count):
        """*count* elements of *element_type* if a burst is buffered, else ``None``.  Never blocks."""
        if not self.data_buffer.items:
            return None
            yield  # unreachable: marks this a generator so `yield from` works on the empty path
        return (yield from self.get_array(element_type, count))

    @port_read
    def get_pipelined(self, element_type, count):
        """Pull *count* elements and return ``(data, tstart)`` — *tstart* being the SimPy time the
        **first** word of the burst arrived.

        *tstart* is back-calculated from the completion time, assuming a back-pressure-free II=1
        input stream::

            tstart = env.now - (nwords_transferred - 1) * clk.period

        It is the anchor a downstream :meth:`StreamIFMaster.write_pipelined` passes on so the two
        phases overlap and cost ``max(a, b)`` rather than ``a + b``.

        **Both arguments are required, and the signature used to say otherwise.**  It was
        ``get_pipelined(schema_type=None, count=None)``, which advertised two modes that did not
        exist: ``get_pipelined()`` and ``get_pipelined(count=4)`` both died on
        ``AttributeError: 'NoneType' object has no attribute 'nwords_per_inst'`` — a crash from
        inside the codec, not a refusal, and one that names nothing a caller can act on.

        **NO payload suffix here, deliberately.**  Every other typed read carries one
        (:meth:`get_schema`, :meth:`get_array`) and this one does not, because a pipelined transfer
        is *always* an array transfer: the saving is proportional to the words moved, so a
        schema-only form would buy nothing and there is nothing for a suffix to distinguish it
        from.  ``MMIFMaster.read_pipelined`` takes its count positionally for the same reason, and
        R1 removed the ``_array_`` infix from its old name on exactly this argument.  Re-adding a
        suffix here would undo that.
        """
        raw_words = yield from super().get(
            nwords_max=self._typed_nwords(element_type, count))
        tstart = self.env.now - (raw_words.shape[0] - 1) * self.interface.clk.period
        return self._unpack(raw_words, element_type, count), tstart

    @synthesizable(synth_fn=_not_implemented_synth, stmt_class=StreamDrainStmt)
    def drain(self):
        """Consume and discard the current word burst from the buffer."""
        yield from super().get()

    # ----------------------------------------------------------------
    # The sequential-testbench vocabulary — SOURCE, not a simulation API
    # ----------------------------------------------------------------
    #
    # ``pop`` / ``pop_array`` (and ``push`` / ``push_array`` on the master) are the four verbs a
    # ``SeqTB.main()`` body is WRITTEN IN.  That body is never executed in Python: it is parsed,
    # and ``waveflow/build/hwcodegen.py`` matches these names structurally
    # (``_TB_STREAM_POP_METHODS``) and lowers each call to ``streamutils::*`` /
    # ``<elem>_array_utils::*`` C++.  ``examples/stream_inband/poly.py`` is the worked example.
    #
    # So the ``NotImplementedError`` is not a stub for missing work — it is the whole contract, and
    # it fires only if someone calls one of these from a *running* SimPy process, where the answer
    # is ``get`` / ``write``.  They are declared here rather than living only in a ``frozenset`` in
    # ``build/`` because the endpoint is where the vocabulary its own testbenches speak belongs;
    # deleting them would leave every ``SeqTB.main()`` naming attributes no class declares.

    def pop(self, value):
        """Sequential-TB source: dequeue one structured-schema instance from the stream.

        Lowered to C++ by the TB extractor.  Not callable from a SimPy process — see the note
        above; a running consumer uses :meth:`get`.
        """
        raise NotImplementedError(
            "StreamIFSlave.pop is sequential-TB source, lowered to C++ by build/hwcodegen.py — it "
            "has no SimPy implementation. Use get() from a running process."
        )

    def pop_array(self, value, *, count):
        """Sequential-TB source: dequeue ``count`` elements into the raw-storage array.

        Lowered to C++ by the TB extractor.  Not callable from a SimPy process — see the note
        above; a running consumer uses :meth:`get`.
        """
        raise NotImplementedError(
            "StreamIFSlave.pop_array is sequential-TB source, lowered to C++ by "
            "build/hwcodegen.py — it has no SimPy implementation. Use get() from a running process."
        )


@dataclass
class StreamIFMaster(TypedCodecMixin, QueuedTransferIFMaster):
    """
    A stream master (TX) endpoint that provides a write function.
    """

    #: An AXI4-Stream output port on the generated kernel.  See
    #: :class:`InterfaceEndpoint` for the contract.
    boundary_kind: ClassVar[str] = "axis_out"

    #: See :class:`FramedStreamIFMaster`.
    boundary_tlast: ClassVar[bool] = False

    has_tlast: bool = True
    """Whether this stream carries a TLAST signal (True) or not (False)."""

    type_name = 'stream_if_master'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    @port_write
    @synthesizable(synth_fn=_not_implemented_synth, stmt_class=StreamWriteStmt)
    def write(self, data=None):
        """Write a burst to the bound interface, serializing typed data.

        Accepts two forms:

        * **Raw words** (``numpy.ndarray`` of uint32/uint64) — unchanged
          behaviour, forwarded directly to the interface.  Used by non-
          HwModule callers such as PolyTB.
        * **DataSchema instance** — serialized via
          ``instance.serialize(word_bw=self.bitwidth)`` before writing.
          :class:`~waveflow.hw.dataschema.DataArray` instances are handled
          this way (they are a :class:`~waveflow.hw.dataschema.DataSchema`
          subclass).

        With no *data*, the write **deferred** (a :class:`StoreRequest`) for a pipelined phase's
        ``store``: the compute's result goes out as written.  The typed deferred writes are
        :meth:`write_array` and :meth:`write_schema`.
        """
        if data is None:
            return StoreRequest(self, "words")
        return self._write_now(data)

    def _write_now(self, data) -> ProcessGen[None]:
        if type(data) is np.ndarray:      # raw words, the common case: no schema check, no import
            raw_words = data
        else:
            from waveflow.hw.dataschema import DataSchema

            raw_words = data.serialize(word_bw=self.bitwidth) if isinstance(data, DataSchema) \
                else data

        if self.interface is None:
            raise RuntimeError(
                f"Cannot write: {type(self).__name__} '{self.name}' "
                "is not bound to an interface"
            )
        yield from self._make_write_call(raw_words)

    @port_write
    def write_array(self, element_type, count, data=None):
        """Write a ``DataArray`` of *element_type*, at most *count* elements.  With *data*, now
        (``yield from m_out.write_array(T, n, y)``: type and count checked, then :meth:`write`);
        without, the write **deferred** for a pipelined phase's ``store``
        (``phase.pipeline(compute, load=..., store=m_out.write_array(T, n))``), the compute's result
        checked the same way."""
        req = StoreRequest(self, "array", element_type, int(count))
        return req if data is None else req.put(data)

    def write_schema(self, schema):
        """Write one schema instance.  Given an instance, now (``yield from m_out.write_schema(hdr)``,
        then :meth:`write`); given a schema **class**, the write deferred for a pipelined phase's
        ``store`` -- the compute must return an instance of it."""
        if isinstance(schema, type):
            return StoreRequest(self, "schema", schema)
        return StoreRequest(self, "schema", type(schema)).put(schema)

    def begin(self, data) -> ProcessGen[Xfer]:
        """The first half of a write (``plans/pipelined_ops.md``): take the wire and start the transfer
        now, without delivering.  The burst is visible to a reader taking begun bursts at its first
        word; it holds no room yet.  ``x.first`` is the transfer's start.  Finish with :meth:`end`;
        :meth:`write` is the two at once.  *data* as for :meth:`write`."""
        from waveflow.hw.dataschema import DataSchema

        raw = data.serialize(word_bw=self.bitwidth) if isinstance(data, DataSchema) else data
        iface = self.interface
        if not isinstance(iface, StreamIF):
            raise RuntimeError(f"'{self.name}': begin() needs a StreamIF, not "
                               f"{type(iface).__name__}")
        ticket = yield from iface._begin_write(iface.endpoints["slave"], raw)
        # x.first is the first beat: one cycle after the transfer starts.
        return Xfer(self, ticket[5], raw, int(raw.shape[0]), ticket[2] + 1.0 / iface.clk.freq,
                    _ticket=ticket)

    @port_write
    def end(self, x: Xfer) -> ProcessGen[None]:
        """The second half of a write: the rest of the transfer, room in the reader's queue (waiting
        for it), the burst delivered.  Sets ``x.last`` (the delivery) and ``x.stalled`` (admission had
        to wait)."""
        if x._ticket is None or x.ep is not self:
            raise RuntimeError(f"'{self.name}': end() of a transfer this endpoint did not begin")
        ticket, x._ticket = x._ticket, None
        x.stamp = BurstStamp(*(yield from self.interface._end_write(ticket)))
        x.stalled = _held(x.stamp, self.interface.clk)
        x._last = x.stamp.delivered
        if self.xfer_log is not None:
            self._log_xfer((x.index, x.first, x._last, x.nwords, x.stalled))

    @port_write
    def offer(self, data, word_rate: float | None = None) -> ProcessGen[int]:
        """Write a burst **without waiting for room**; return how many words were accepted.

        For a producer that physically cannot be back-pressured — a data converter presents a beat
        whether or not the fabric is ready, and what is not taken is gone. Ordinary modules keep
        calling :meth:`write`, which stalls; that difference is a property of the producer, and this
        is where it is stated.

        **Why this is not ``write_nb``.**  Every other non-blocking transfer in the repo carries the
        ``_nb`` suffix — :meth:`StreamIFSlave.get_nb`, ``read_nb``, ``write_nb``,
        ``read_frame_nb`` — and ``offer`` deliberately does not.  ``_nb`` says *the caller chose not
        to wait*, so a ``None`` or a short count is that caller's business to retry.  ``offer`` says
        *the producer cannot wait*: there is no retry, the words that did not fit are GONE, and
        :attr:`StreamIF.dropped` counts them because losing them is a fact about the run rather than
        a return value.  A shared suffix would file two different obligations under one word.  The
        read-side asymmetry is real too and stated on :meth:`StreamIFSlave.get_nb`: ``offer`` is for
        a producer that *cannot* wait, ``get_nb`` for a consumer that *must not*.

        *word_rate* is this producer's own rate in words per second, which paces the transfer. Pass
        it whenever the producer is not clocked by the fabric.

        Accepts the same two forms as :meth:`write` (raw ``Words`` or a ``DataSchema``).
        """
        from waveflow.hw.dataschema import DataSchema

        raw_words = data.serialize(word_bw=self.bitwidth) if isinstance(data, DataSchema) else data
        if self.interface is None:
            raise RuntimeError(
                f"Cannot offer: {type(self).__name__} '{self.name}' is not bound to an interface")
        return (yield from self.interface.offer(raw_words, word_rate))

    @port_write
    def write_pipelined(self, data, t_out_start: float):
        """Write a burst modelling pipeline overlap via ``t_out_start``.

        The transfer is treated as having started at ``t_out_start``.  If
        ``t_out_start`` is in the past (because the read phase already consumed
        that time), the remaining delay is shortened so the transfer still
        completes at ``t_out_start + nwords * clk.period``.

        Output pacing (e.g. multiple words per cycle for an unrolled loop)
        should be computed by the caller as ``cycles_per_word`` and folded into
        ``t_out_start`` or a future ``cycles_per_word`` parameter — it is
        architecturally distinct from the compute ``proc_ii``.
        """
        from waveflow.hw.dataschema import DataSchema

        if isinstance(data, DataSchema):
            raw_words = data.serialize(word_bw=self.bitwidth)
        else:
            raw_words = data

        if self.interface is None:
            raise RuntimeError(
                f"Cannot write: {type(self).__name__} '{self.name}' "
                "is not bound to an interface"
            )
        yield from self.interface.write(raw_words, tstart=t_out_start)

    # ----------------------------------------------------------------
    # The sequential-testbench vocabulary — SOURCE, not a simulation API.
    # See StreamIFSlave for the pop counterparts and the full rationale.
    # ----------------------------------------------------------------

    def push(self, value):
        """Sequential-TB source: enqueue one structured-schema instance into the stream.

        Lowered to C++ by the TB extractor.  Not callable from a SimPy process; a running producer
        uses :meth:`write`.
        """
        raise NotImplementedError(
            "StreamIFMaster.push is sequential-TB source, lowered to C++ by build/hwcodegen.py — "
            "it has no SimPy implementation. Use write() from a running process."
        )

    def push_array(self, value, *, count):
        """Sequential-TB source: enqueue ``count`` elements from the raw-storage array.

        Lowered to C++ by the TB extractor.  Not callable from a SimPy process; a running producer
        uses :meth:`write`.
        """
        raise NotImplementedError(
            "StreamIFMaster.push_array is sequential-TB source, lowered to C++ by "
            "build/hwcodegen.py — it has no SimPy implementation. Use write() from a running "
            "process."
        )


# ---------------------------------------------------------------------------
# SOBIF — the block interface (resident random-access double-buffer)
# ---------------------------------------------------------------------------
#
# A distinct interface KIND (not a flag on StreamIF): a stream hands over one
# element/word at a time (sequential FIFO dequeue); a SOBIF hands over a whole
# *block* (elem_type = DataArray[T, N]) with acquire/release (write_lock /
# read_lock) semantics and a RANDOM-ACCESS consumer.  It lowers to
# ``hls::stream_of_blocks<T[N], 2>`` (the depth-2 ping-pong); the producer is the
# ``write_lock`` side (Fill), the consumer the ``read_lock`` side (Gather).  Fill
# and Gather MUST be separate components — the overlap requires filling block j+1
# while gathering block j (plans/component.md, memory
# reference-hls-stream-of-blocks-pingpong).
#
# ---------------------------------------------------------------------------
# The framed pair: an AXI-Stream boundary port that HAS a TLAST pin
# ---------------------------------------------------------------------------

@dataclass
class FramedStreamIFSlave(StreamIFSlave):
    """A stream slave whose **boundary** port carries TLAST at RTL.

    Two different claims live near each other here, and only one of them is this class's:

    * :attr:`~StreamIFSlave.has_tlast` is about **pysim**.  A burst boundary exists, so ``get()``
      with no count is defined.  Every RF and mem-stream endpoint in the repo already sets it.
    * :attr:`boundary_tlast` is about the **generated C++**, and it decides the port's *type*:
      ``hls::stream<ap_uint<W> >&`` has no TLAST wire on the kernel at all, while
      ``hls::stream<streamutils::framed_word<W> >&`` makes Vitis emit ``<port>_TLAST``.

    So a stream can be framed in pysim and unframed at RTL, and until this class existed *every*
    free-running composite in the repo was exactly that: nine designs declaring ``has_tlast=True``
    against kernels with no TLAST pin.  That is why the RTL framing is a **subclass** rather than a
    field — a per-instance flag would have moved every calibration key in the repo (an endpoint's
    attribute set is part of :func:`~waveflow.build.elaborate.structure_signature`, and
    ``tests/calib/test_key_stability.py`` is there to notice), while a subclass changes the signature
    of exactly the designs that use one.  Which is correct: a port with a TLAST pin **is** different
    hardware.

    **Ask for it when the frame boundary is data the design must act on.**  The case it was built for
    is :class:`waveflow.hw.rf_shot_tx.ShotTxLoader`: a host may send fewer payload words than its
    header declared, and without the pin that short frame is a *hang* rather than a verdict — there
    is no other in-band way to say "that is the end", because a payload word and a header word are
    the same 64 bits.  A stream whose frames are only a pysim convenience must NOT ask: an unused
    TLAST pin is still a wire someone has to connect in a block diagram.

    Internal channels are unaffected either way — a composite's internal edges lower to plain
    ``ap_uint`` FIFOs (or to a ``framed_word`` one, via ``StreamIF.framed``), which is a separate
    decision made on the channel rather than on the endpoint.
    """

    boundary_tlast: ClassVar[bool] = True

    type_name = 'framed_stream_if_slave'


@dataclass
class FramedStreamIFMaster(StreamIFMaster):
    """A stream master whose boundary port carries TLAST at RTL.

    The contract is :class:`FramedStreamIFSlave`'s, asked of the other end.  A response stream read
    by a host through an AXI DMA S2MM channel wants the pin for the same reason the command stream
    does: the DMA's ``recvchannel`` needs a packet boundary to know one transfer has finished, and
    the alternative is a host that must already know how many words to expect.
    """

    boundary_tlast: ClassVar[bool] = True

    type_name = 'framed_stream_if_master'


# The pysim models the depth-2 ping-pong with a free-buffer counter + a ready
# queue, so the sim exhibits the overlap: the producer can acquire and fill the
# second buffer while the consumer still holds (random-reads) the first.


class _BlockEvents:
    """Declared timing on one end of a :class:`StreamOfBlocksIF` (``plans/systolic_characterization.md``,
    Stage 3): a **transfer is one block**, held from its acquire (``first``) to its release
    (``last``).  At RTL those are the end's first access to the block (``ce0``) and its lock release
    pulse; :meth:`~waveflow.utils.trace.BoundTrace.block_events` reads them.  The log, like a stream
    endpoint's, is kept only once a declared phase names one of the events."""

    xfer_log = None
    _timing_owner = None

    @property
    def first(self):
        """The acquire of each block: a :class:`~waveflow.hw.timed_phase.TimingEvent`."""
        ev = self.__dict__.get("_ev_first")
        if ev is None:
            from waveflow.hw.timed_phase import TimingEvent
            ev = self.__dict__["_ev_first"] = TimingEvent(self, "first")
        return ev

    @property
    def last(self):
        """The release of each block: a :class:`~waveflow.hw.timed_phase.TimingEvent`."""
        ev = self.__dict__.get("_ev_last")
        if ev is None:
            from waveflow.hw.timed_phase import TimingEvent
            ev = self.__dict__["_ev_last"] = TimingEvent(self, "last")
        return ev

    @property
    def open_block(self) -> tuple[int, float] | None:
        """``(index, acquire time)`` of the block this end holds now, acquired and not yet released,
        or ``None``: what a span that starts at :attr:`first` is measured from while the body works
        on the block (``TimedPhase.timeout``)."""
        t = self.__dict__.get("_t_acq")
        return None if t is None or self.xfer_log is None else (len(self.xfer_log), t)

    def _acquired(self) -> None:
        if self.xfer_log is not None:
            self.__dict__["_t_acq"] = self.env.now

    def _released(self) -> None:
        if self.xfer_log is None:
            return
        rec = (len(self.xfer_log), self.__dict__.pop("_t_acq", self.env.now), self.env.now, 1, False)
        self.xfer_log.append(rec)
        from waveflow.hw.timed_phase import note_transfer
        note_transfer(self, rec)


def _block_dtype(bitwidth: int) -> np.dtype:
    """The numpy word dtype for a SOBIF block element (uint32 for <=32-bit, else uint64)."""
    return np.dtype(np.uint32) if int(bitwidth) <= 32 else np.dtype(np.uint64)


@dataclass
class SobIFMaster(_BlockEvents, InterfaceEndpoint):
    """Producer (``write_lock``) side of a :class:`StreamOfBlocksIF`.

    Acquires a free block buffer, fills it (whole-block), then commits it to the
    consumer.  In codegen this is the ``hls::write_lock<T>`` scope inside the
    producer task (e.g. ``Fill``)."""

    element_type: type["DataSchema"] | None = None
    type_name = 'sob_if_master'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    @property
    def bitwidth(self) -> int:
        """Compute bitwidth from element_type (for compatibility)."""
        if self.element_type is None:
            return 32
        return self.element_type().get_bitwidth()

    def acquire_write(self) -> ProcessGen["DataSchema"]:
        """Block until a buffer is free, then return a fresh typed block instance to fill."""
        if self.interface is None:
            raise RuntimeError(f"{type(self).__name__} '{self.name}' is not bound to a SOBIF")
        blk = yield from self.interface.acquire_write()
        self._acquired()
        return blk

    def commit_write(self, block: "DataSchema") -> ProcessGen[None]:
        """Release the filled *block* to the consumer (the ``write_lock`` scope exit)."""
        yield from self.interface.commit_write(block)
        self._released()


@dataclass
class SobIFSlave(_BlockEvents, InterfaceEndpoint):
    """Consumer (``read_lock``) side of a :class:`StreamOfBlocksIF`.

    Acquires the filled block, random-accesses it (``b[idx]``), then releases the
    buffer back to the producer.  In codegen this is the ``hls::read_lock<T>``
    scope inside the consumer task (e.g. ``Gather``).

    ``element_type`` is any DataSchema (scalar, composite, or DataArray).

    ``throughput`` is the consumer's advertised access rate (feeds the LT model):
    a random-READ gather is ``n/min(LW,2)`` (dual-port free 2nd read), a
    random-WRITE scatter is ``n`` (WAW-serialized).  Not used for the P3
    element-granular toy; recorded for the P4 word-granular gather."""

    element_type: type["DataSchema"] | None = None
    throughput: str = "gather"      # "gather" (random-read) | "scatter" (random-write)
    type_name = 'sob_if_slave'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    @property
    def bitwidth(self) -> int:
        """Compute bitwidth from element_type (for compatibility)."""
        if self.element_type is None:
            return 32
        return self.element_type().get_bitwidth()

    def acquire_read(self) -> ProcessGen["DataSchema"]:
        """Block until the producer commits a block, then return it for random access."""
        if self.interface is None:
            raise RuntimeError(f"{type(self).__name__} '{self.name}' is not bound to a SOBIF")
        blk = yield from self.interface.acquire_read()
        self._acquired()
        return blk

    def release_read(self) -> ProcessGen[None]:
        """Release the consumed buffer back to the producer (the ``read_lock`` scope exit)."""
        yield from self.interface.release_read()
        self._released()


@dataclass
class StreamOfBlocksIF(QueuedTransferIF):
    """The block interface (``SOBIF``): a depth-2 ping-pong buffer between one
    :class:`SobIFMaster` producer and one :class:`SobIFSlave` consumer.

    Subclasses :class:`QueuedTransferIF` (reuse the master/slave connect + SimPy
    env plumbing); the new parts are block granularity (any DataSchema element_type),
    the ``write_lock`` / ``read_lock`` handover, and the random-access consumer.
    pysim: a free-buffer counter (``depth`` buffers) + a ready queue, so
    the producer fills buffer *j+1* while the consumer random-reads buffer *j* —
    the overlap.  Codegen: ``hls::stream_of_blocks<T, depth>`` where T is element_type."""

    element_type: type["DataSchema"] | None = None
    depth: int = 2
    type_name = 'stream_of_blocks_if'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        if self.element_type is None:
            raise ValueError("StreamOfBlocksIF requires element_type to be set")
        # Compute bitwidth from element_type for parent class validation
        if self.bitwidth is None:
            self.bitwidth = self.element_type().get_bitwidth()
        self.endpoint_names = ('master', 'slave')
        super().__post_init__()
        # depth-2 ping-pong: `depth` free buffers; a ready queue of committed blocks.
        self._free = simpy.Container(self.env, init=self.depth, capacity=self.depth)
        self._ready = simpy.Store(self.env, capacity=self.depth)
        # Committed blocks the reader has not yet released.  The RTL buffer (Vitis 2025.1,
        # `<ch>_RAM_AUTO_1R1W`) drops its writer's `i_full_n` once depth - 1 blocks are committed and
        # unreleased, and a commit waits for it: a writer may FILL the next block while the reader holds
        # the last, but COMMITS it only after the reader frees the earlier one (one block ahead at depth
        # 2, plans/systolic_characterization.md).  Capacity depth - 1 makes pysim's commit wait the same.
        self._held = simpy.Container(self.env, init=0, capacity=max(1, self.depth - 1))

    def bank(self, shape: tuple[int, ...], partition: tuple = ()) -> "StreamOfBlocksIF":
        """Declare the block's C++ shape and banking for codegen: the block is
        ``ap_uint<W>[shape[0]][shape[1]]...`` (its ``element_type`` lists ``prod(shape)`` elements,
        row-major), split by ``#pragma HLS ARRAY_PARTITION`` per *partition* entry ``(dim, kind,
        factor)`` (``kind`` ``"complete"`` or ``"cyclic"``; *dim* from 1).  Vitis then builds one
        ping-pong per bank, and a reader may take a value from every bank in one cycle
        (``plans/witness/systolic_stream``).  Kept out of the dataclass fields -- an attribute only
        on a channel that declares it -- so no other module's structure signature moves.  Returns
        the interface."""
        shape = tuple(int(d) for d in shape)
        n = int(self.element_type.max_shape[0])
        if int(np.prod(shape)) != n:
            raise ValueError(f"StreamOfBlocksIF {self.name!r}: shape {shape} holds "
                             f"{int(np.prod(shape))} elements, the block has {n}")
        for dim, kind, _factor in partition:
            if not 1 <= int(dim) <= len(shape) or kind not in ("complete", "cyclic"):
                raise ValueError(f"StreamOfBlocksIF {self.name!r}: bad partition {(dim, kind)}")
        self.__dict__["block_shape"] = shape
        self.__dict__["block_partition"] = tuple((int(d), str(k), int(f)) for d, k, f in partition)
        return self

    def acquire_write(self) -> ProcessGen["DataSchema"]:
        """Acquire a free buffer and return a fresh typed block instance to fill."""
        yield self._free.get(1)
        return self.element_type()

    def commit_write(self, block: "DataSchema") -> ProcessGen[None]:
        """Commit the filled block to the consumer's ready queue -- once the reader has released the
        blocks committed before it, as the RTL buffer allows (see ``__post_init__``)."""
        yield self._held.put(1)
        yield self._ready.put(block)

    def acquire_read(self) -> ProcessGen["DataSchema"]:
        """Acquire a committed block for random access."""
        block = yield self._ready.get()
        return block

    def release_read(self) -> ProcessGen[None]:
        """Release the block back to the free pool."""
        yield self._held.get(1)
        yield self._free.put(1)

    def bind(self, ep_name: str, endpoint: InterfaceEndpoint) -> None:
        if ep_name not in ('master', 'slave'):
            raise KeyError(
                f"StreamOfBlocksIF only has 'master' and 'slave' sides, but got '{ep_name}'")
        if ep_name == "master" and not isinstance(endpoint, SobIFMaster):
            raise TypeError("master side of StreamOfBlocksIF must bind to SobIFMaster")
        if ep_name == "slave" and not isinstance(endpoint, SobIFSlave):
            raise TypeError("slave side of StreamOfBlocksIF must bind to SobIFSlave")
        if endpoint.element_type != self.element_type:
            raise ValueError(
                f"Endpoint element_type={endpoint.element_type} does not match "
                f"interface element_type={self.element_type}")
        super().bind(ep_name, endpoint)


# ---------------------------------------------------------------------------
# Crossbar interface
# ---------------------------------------------------------------------------

@dataclass
class CrossBarIF(QueuedTransferIF):
    """
    A crossbar interface connecting ``nports_in`` input ports to ``nports_out``
    output ports.  Each transfer arriving at an input port is routed to exactly
    one output port via a configurable ``route_fn``.

    Endpoint names
    --------------
    ``'in_0'``, ``'in_1'``, … ``'in_{nports_in-1}'``  — bind :class:`CrossBarIFInput`
    ``'out_0'``, ``'out_1'``, … ``'out_{nports_out-1}'`` — bind :class:`CrossBarIFOutput`
    """

    nports_in: int = 2
    """Number of input ports."""

    nports_out: int = 2
    """Number of output ports."""

    route_fn: Callable[[Words, int], int] | None = None
    """
    Routing function ``(words, port_in) -> port_out``.
    If ``None``, the default mapping ``port_out = port_in % nports_out`` is used.
    """

    type_name = 'crossbar_if'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        # Validate port counts before building endpoint_names (used by super().__post_init__)
        if self.nports_in < 1:
            raise ValueError("nports_in must be at least 1")
        if self.nports_out < 1:
            raise ValueError("nports_out must be at least 1")
        self.endpoint_names = tuple(
            [f'in_{i}' for i in range(self.nports_in)] +
            [f'out_{j}' for j in range(self.nports_out)]
        )
        super().__post_init__()

    def write(self, words: Words, port_in: int) -> ProcessGen[None]:
        """
        Route words arriving at ``port_in`` to the appropriate output port.

        Parameters
        ----------
        words : Words
            The block of words to transfer.
        port_in : int
            Index of the input port the words arrived on.
        """
        if port_in < 0 or port_in >= self.nports_in:
            raise ValueError(f"port_in {port_in} out of range [0, {self.nports_in})")

        port_out = (
            self.route_fn(words, port_in)
            if self.route_fn is not None
            else port_in % self.nports_out
        )

        if port_out < 0 or port_out >= self.nports_out:
            raise ValueError(
                f"route_fn returned port_out {port_out} which is out of range "
                f"[0, {self.nports_out})"
            )

        out_ep = self.endpoints[f'out_{port_out}']
        if out_ep is None:
            raise RuntimeError(
                f"Output port out_{port_out} is not bound on crossbar '{self.name}'"
            )

        yield from self._push_to_endpoint(out_ep, words)

    def bind(self, ep_name: str, endpoint: InterfaceEndpoint) -> None:
        if ep_name.startswith('in_'):
            try:
                idx = int(ep_name[3:])
            except ValueError:
                raise KeyError(f"Invalid endpoint name '{ep_name}' for CrossBarIF")
            if idx >= self.nports_in:
                raise KeyError(
                    f"Input port index {idx} is out of range for crossbar with "
                    f"{self.nports_in} input(s)"
                )
            if not isinstance(endpoint, CrossBarIFInput):
                raise TypeError("Input sides of CrossBarIF must bind to CrossBarIFInput")
        elif ep_name.startswith('out_'):
            try:
                idx = int(ep_name[4:])
            except ValueError:
                raise KeyError(f"Invalid endpoint name '{ep_name}' for CrossBarIF")
            if idx >= self.nports_out:
                raise KeyError(
                    f"Output port index {idx} is out of range for crossbar with "
                    f"{self.nports_out} output(s)"
                )
            if not isinstance(endpoint, CrossBarIFOutput):
                raise TypeError("Output sides of CrossBarIF must bind to CrossBarIFOutput")
        else:
            raise KeyError(f"Invalid endpoint name '{ep_name}' for CrossBarIF")

        self._validate_and_set_bitwidth(endpoint)

        if ep_name.startswith('in_'):
            endpoint.port_in = idx

        super().bind(ep_name, endpoint)


@dataclass
class CrossBarIFInput(QueuedTransferIFMaster):
    """
    An input endpoint for a :class:`CrossBarIF`.

    An upstream master calls :meth:`write` to push a burst of words into the
    crossbar; the crossbar's routing function determines which output port
    receives the data.
    """

    port_in: int = field(init=False)
    """Index of the input port this endpoint is bound to. Set by :meth:`CrossBarIF.bind`."""

    type_name = 'crossbar_if_input'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.port_in = -1

    def _make_write_call(self, words: Words) -> ProcessGen[None]:
        return self.interface.write(words, self.port_in)


@dataclass
class CrossBarIFOutput(QueuedTransferIFSlave):
    """
    An output endpoint for a :class:`CrossBarIF`.

    Words routed to this port are buffered internally and delivered to the
    optional :attr:`rx_proc` callback, mirroring the behaviour of
    :class:`StreamIFSlave`.
    """

    type_name = 'crossbar_if_output'

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
