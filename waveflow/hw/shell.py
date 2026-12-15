"""shell.py -- a module behind internal FIFOs: the calibration shell (``harness(..., context="internal")``).

A stage is calibrated alone, in its harness, and used inside a composite.  Built alone, its ports are the
top's AXI-Stream ports (register slices, ``axi4s_word``); inside a composite they are internal
``hls::stream`` FIFOs (``framed_word``).  Its body is the same C++ compiled against other port types and
other interfaces, and its spans differ by about a cycle a loop (``plans/ssr_fft_platform_ledger.md``,
Stage 4: post's two output loops a cycle shorter inside the filter bank than at its own ports -- on the
bank's bottleneck, about 5%).  So a stage that will live inside a composite is calibrated as it will
live: in a shell.

:func:`shell_of` makes, for a module class, a composite class -- ``<Class>Shell``, kernel
``<cpp_kernel_name>_shell`` -- holding one instance of the module and, on each of its stream ports, a
:class:`~waveflow.streams.passthru.StreamPass` with an internal FIFO between the two.  The shell's ports
are the module's, by name, at the module's widths and framing: its workload, golden and calibration
hold-out are the module's own, and the harness drives and records it exactly as it would the module.
Synthesized, it is one kernel whose tasks are the module and the passes; the calibration then reads the
module's times off its FIFOs (:func:`~waveflow.calib.phases.internal_xfers`), and files a record whose
``context`` is ``"internal"`` (:func:`~waveflow.calib.phases.phase_context`).

The shell has the module's build parameters (its ``HwParam`` fields and ``build_fields``), so the system
flow rebuilds it as it rebuilds any DUT.  Ports other than streams (credit streams, memory masters) are
refused: a shell of those is not built yet.
"""
from __future__ import annotations

import dataclasses
import sys
from typing import Any, ClassVar

from waveflow.hw.hw_freerun import FreeRunMod

__all__ = ["SHELL_DEPTH", "ModuleShell", "shell_of"]

#: The depth of each FIFO between a pass and the module, in words.  The module's times are read where it
#: reads and writes them, so the depth decides only how far ahead an input may wait -- as a link's in the
#: composite does.
SHELL_DEPTH = 32

_SHELLS: dict[type, type] = {}


class ModuleShell(FreeRunMod):
    """The base of every shell class (:func:`shell_of`): ``inner`` is the module, ``passes`` the passes by
    port name."""

    #: The module class this shell wraps.
    inner_cls: ClassVar[type] = None

    def __post_init__(self) -> None:
        super().__post_init__()
        from waveflow.hw.hw_module import kernel_name
        from waveflow.hw.hw_system import _boundary_eps
        from waveflow.hw.interface import FramedStreamIFMaster, FramedStreamIFSlave, StreamIF, StreamIFMaster, \
            StreamIFSlave
        from waveflow.streams.passthru import StreamPass

        cls = type(self).inner_cls
        kw = {n: getattr(self, n) for n in _param_names(cls)}
        if "clk" in getattr(cls, "__dataclass_fields__", {}):
            kw["clk"] = self.clk
        self.inner = cls(name=kernel_name(cls, kw) or cls.__name__.lower(), sim=self.sim, **kw)
        self.add_comp(self.inner)
        self.passes: dict[str, Any] = {}
        # Passes of one width and framing are one body at one template argument: they would share an RTL
        # instance name (_U0 / _U1), which the trace manifest refuses to guess.  Each takes a copy of its
        # own (StreamPass is an HlsCopy; its body keeps no state, so this is for naming only).
        copies: dict[tuple, int] = {}
        for port, ep in _boundary_eps(self.inner):
            if not isinstance(ep, (StreamIFSlave, StreamIFMaster)):
                raise NotImplementedError(f"shell_of({cls.__name__}): port '{port}' is a {type(ep).__name__} "
                                          f"-- a shell has passes for stream ports only")
            framed = isinstance(ep, (FramedStreamIFSlave, FramedStreamIFMaster))
            p = StreamPass(name=f"{self.name}_pass_{port}", sim=self.sim, bitwidth=int(ep.bitwidth),
                           framed=framed, has_tlast=bool(getattr(ep, "has_tlast", False)), clk=self.clk)
            inbound = isinstance(ep, StreamIFSlave)
            key = (int(ep.bitwidth), framed)          # the manifest's key: the body and its template args
            if copies.setdefault(key, 0):
                p.set_hls_copy(copies[key])
            copies[key] += 1
            self.add_comp(p)
            master, slave = (p.m_out, ep) if inbound else (ep, p.s_in)
            link = StreamIF(name=f"{self.name}_fifo_{port}_if", sim=self.sim, clk=self.clk,
                            bitwidth=int(ep.bitwidth), framed=framed, depth=SHELL_DEPTH)
            link.bind("master", master)
            link.bind("slave", slave)
            self.add_if(link)
            setattr(self, port, p.s_in if inbound else p.m_out)
            self.passes[port] = p
        self.boundary = list(self.passes)

    # -- the module's scenario, unchanged: the shell's ports are the module's ----------------------
    def workload(self, kind: str = "test") -> dict:
        return self.inner.workload(kind)

    def golden(self, kind: str = "test") -> dict:
        return self.inner.golden(kind)


def _param_names(cls) -> list[str]:
    """What a fresh copy of *cls* is built with (:func:`~waveflow.hw.hw_module.build_params`'s names)."""
    from waveflow.hw.hw_module import _hw_param_names

    return sorted(_hw_param_names(cls)) + list(getattr(cls, "build_fields", ()) or ())


def _resolved_hints(cls) -> dict[str, Any]:
    """Each annotation of *cls*'s MRO, evaluated in its own module (a postponed annotation is a string)."""
    out: dict[str, Any] = {}
    for klass in reversed(cls.__mro__):
        globs = vars(sys.modules.get(klass.__module__)) if klass.__module__ in sys.modules else {}
        for n, hint in getattr(klass, "__annotations__", {}).items():
            if isinstance(hint, str):
                try:
                    hint = eval(hint, dict(globs))  # noqa: S307
                except Exception:
                    hint = Any
            out[n] = hint
    return out


def _field_spec(cls, name: str, hint) -> tuple:
    f = cls.__dataclass_fields__[name]
    if f.default is not dataclasses.MISSING:
        return (name, hint, dataclasses.field(default=f.default))
    if f.default_factory is not dataclasses.MISSING:
        return (name, hint, dataclasses.field(default_factory=f.default_factory))
    return (name, hint)


def shell_of(module_cls: type) -> type:
    """The shell class of *module_cls* (made once, then reused): a composite with the module's build
    parameters and ports, a :class:`~waveflow.streams.passthru.StreamPass` and an internal FIFO on each
    port.  Its kernel is ``<cpp_kernel_name>_shell``."""
    if not isinstance(module_cls, type):
        raise TypeError(f"shell_of takes a module class, got {module_cls!r}")
    got = _SHELLS.get(module_cls)
    if got is not None:
        return got
    base = getattr(module_cls, "cpp_kernel_name", None)
    if not base:
        raise ValueError(f"shell_of({module_cls.__name__}): the module names no csynth'd kernel "
                         f"(cpp_kernel_name)")
    hints = _resolved_hints(module_cls)
    names = _param_names(module_cls)
    fields = [_field_spec(module_cls, n, hints.get(n, Any)) for n in names]
    if "clk" in module_cls.__dataclass_fields__:
        fields.append(_field_spec(module_cls, "clk", hints.get("clk", Any)))
    ns = {
        "inner_cls": module_cls,
        "cpp_kernel_name": f"{base}_shell",
        "kernel_name_params": tuple(getattr(module_cls, "kernel_name_params", ()) or ()),
        "build_fields": tuple(getattr(module_cls, "build_fields", ()) or ()),
        "endpoint_port_widths": getattr(module_cls, "endpoint_port_widths", False),
        "calib_holdout": getattr(module_cls, "calib_holdout", None),
        "__module__": module_cls.__module__,
        "__doc__": f"{module_cls.__name__} behind internal FIFOs (waveflow.hw.shell).",
    }
    shell = dataclasses.make_dataclass(f"{module_cls.__name__}Shell", fields, bases=(ModuleShell,),
                                       namespace=ns)
    _SHELLS[module_cls] = shell
    return shell


def is_shell(module) -> bool:
    cls = module if isinstance(module, type) else type(module)
    return isinstance(cls, type) and issubclass(cls, ModuleShell)

