"""freshness.py — when a system's steps have nothing to do (``plans/unit_harness.md`` Stage 6).

A system's steps (scenario, pysim, the RTL run, compare, a calibration) used to run every time: each
reads Python and C++ the DAG cannot see.  Stage 6 asks the opposite of a unit nobody changed -- **no
work** -- so each step of a system is fresh while one digest of everything its run depends on is the
one it last ran with (:func:`system_digest`):

* the DUT's **structure** (``structure_signature`` of its root) and the testbench participants'
  init-time knobs (their ``DynParam``\\ s: bundles, policies);
* the **design's sources** (:func:`design_sources`): the file of every class in the system (and the
  system's own class), of the callables it was given (``inputs``, ``check``, ``fresh``, ``golden``,
  ``calibration``), and of the module that built it (the nearest caller outside the framework when
  the ``HwSystem`` was constructed) -- with, transitively, every module of the design they import,
  read from their ``import`` statements (a function's local import too; nothing is imported to find
  them, and the set does not depend on what one process happened to import).  So a change to the
  builder's Python that moves no byte of the scenario -- a testbench setting, the pysim check, an
  expectation in a helper -- is seen.  The framework, the standard library and installed packages
  are not walked;
* the testbench participants' **C++ twins** that live beside the design (``BfmModel.header``);
* the **data files** the system declares (``HwSystem(sources=...)``): what its scenario, check or
  golden read that is not Python.  A data file only the check reads must be declared; one the
  scenario reads is seen anyway, in the scenario's bytes;
* the framework itself (every ``waveflow/`` source: a framework change re-verifies everything);
* the **scenario** (``scenario_digest``: the bytes both runs read);
* the **RTL** of the system's HLS tops (their csynth source stamps);
* for a step whose result they change (``uses_records``: pysim, whose timing they are), the
  **calibration records** its modules load -- each module's own, by its identity, so a changed
  generator record leaves the core's harness fresh, and makes the pysim of every system holding the
  generator stale: a parent's estimate follows its units' records.  The RTL run does not read them.

The static part is computed once per system object, before it runs (a run changes counters a
signature would see); the RTL stamps and the records are read each time, since a csynth or a
calibration earlier in the same build changes them -- until the system has run: then the records digest
it ran with is kept (:func:`pin_records_digest`), since the run moved the identities they are found by.

What the digest cannot see: a data file only the check or the golden reads, undeclared; a file a
twin header ``#include``\\ s; Python reached other than by an ``import`` statement (``importlib``, a
path built at run time); and an edit any of these steps' outputs do not depend on still re-runs them
(a comment in an imported helper) -- the rule is conservative, by file.
"""
from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path

_FRAMEWORK: str | None = None
_SUFFIXES = (".py", ".h", ".hpp", ".v", ".tcl", ".cpp", ".bat", ".sh")


def framework_digest() -> str:
    """Every source file of the ``waveflow`` package, hashed once per process."""
    global _FRAMEWORK
    if _FRAMEWORK is None:
        import waveflow

        root = Path(waveflow.__file__).resolve().parent
        h = hashlib.sha256()
        for p in sorted(root.rglob("*")):
            if p.suffix in _SUFFIXES and p.is_file() and "__pycache__" not in p.parts:
                h.update(p.relative_to(root).as_posix().encode())
                h.update(p.read_bytes())
        _FRAMEWORK = h.hexdigest()
    return _FRAMEWORK


def _excluded_roots() -> tuple[Path, ...]:
    """The directories whose files are not the design's: the framework (``framework_digest`` has it),
    the standard library and the installed packages."""
    import sysconfig

    import waveflow

    roots = {Path(waveflow.__file__).resolve().parent}
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        try:
            roots.add(Path(sysconfig.get_path(key)).resolve())
        except (KeyError, TypeError, OSError):
            pass
    return tuple(roots)


def _is_design_file(p: Path, excluded: tuple[Path, ...]) -> bool:
    """*p* is a source of the design (an example's, a user's, a test's), not the framework's, the
    standard library's or an installed package's."""
    if "site-packages" in p.parts or "dist-packages" in p.parts:
        return False
    return not any(r == p or r in p.parents for r in excluded)


def _spec(name: str):
    """The import spec of module *name*, found **without importing it** (nor any parent not yet
    imported): a design's module may be heavy or have side effects, and a third-party package is
    never walked.  ``None``: not found."""
    import importlib.machinery
    import sys

    m = sys.modules.get(name)
    if m is not None:
        return getattr(m, "__spec__", None)
    parent, _, last = name.rpartition(".")
    try:
        if not parent:
            return importlib.machinery.PathFinder.find_spec(name)
        ps = _spec(parent)
        locs = getattr(ps, "submodule_search_locations", None) if ps is not None else None
        return importlib.machinery.PathFinder.find_spec(last, list(locs)) if locs else None
    except (ImportError, ValueError, AttributeError):
        return None


def _imported_names(path: Path, modname: str | None) -> set[str]:
    """Every module *path* imports, anywhere in it (a function's local import too), as absolute
    names, with their parent packages; ``from a import b`` names both ``a`` and ``a.b`` (``b`` may
    be a submodule)."""
    import ast

    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (SyntaxError, ValueError, OSError):
        return set()
    pkg = None
    if modname:
        pkg = modname if path.name == "__init__.py" else modname.rpartition(".")[0]
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                if pkg is None:
                    continue
                parts = pkg.split(".") if pkg else []
                if node.level - 1 > len(parts):
                    continue
                head = ".".join(parts[:len(parts) - (node.level - 1)])
                base = ".".join(x for x in (head, base) if x)
            if not base:
                continue
            out.add(base)
            out.update(f"{base}.{a.name}" for a in node.names if a.name != "*")
    # Importing ``a.b.c`` runs ``a`` and ``a.b`` (their ``__init__``) too.
    return out | {n.rsplit(".", k)[0] for n in out for k in range(1, n.count(".") + 1)}


def _module_name_of(obj) -> str | None:
    """The module *obj* (a class, a function, a lambda, a bound method) was defined in."""
    obj = getattr(obj, "__func__", obj)
    return getattr(obj, "__module__", None)


def _file_of(obj) -> Path | None:
    obj = getattr(obj, "__func__", obj)
    try:
        f = inspect.getsourcefile(obj)
    except (TypeError, OSError):
        f = None
    if not f:
        code = getattr(obj, "__code__", None)
        f = getattr(code, "co_filename", None)
    if not f or f.startswith("<"):
        return None
    return Path(f).resolve()


def _roots(sysm, objs) -> list[tuple[Path, str | None]]:
    """Where the design's Python starts: the file of every class (and base) of *objs* and of the
    system's own class; the files of the callables the system was given (its inputs, check, fresh,
    golden, calibration -- typically closures in the module that builds it); and that module itself
    (``HwSystem._wf_built_in``: the nearest frame outside the framework when it was constructed)."""
    out: list[tuple[Path, str | None]] = []
    for cls in {c for o in [*objs, sysm] for c in type(o).__mro__}:
        f = _file_of(cls)
        if f is not None:
            out.append((f, _module_name_of(cls)))
    for attr in ("_inputs", "_check", "_fresh", "_golden", "_calibration"):
        fn = getattr(sysm, attr, None)
        if callable(fn):
            f = _file_of(fn)
            if f is not None:
                out.append((f, _module_name_of(fn)))
    built = getattr(sysm, "_wf_built_in", None)
    if built is not None:
        out.append((Path(built[0]).resolve(), built[1]))
    return out


def design_sources(sysm, objs) -> list[Path]:
    """Every Python file of the design that *sysm*'s run depends on (sorted): the :func:`_roots` and,
    transitively, every design module they import -- found by reading the files' ``import``
    statements, so the set does not depend on what one process happened to import first.  A module
    of the framework, the standard library or an installed package is not walked."""
    excluded = _excluded_roots()
    seen: set[Path] = set()
    todo = [(p, m) for p, m in _roots(sysm, objs) if _is_design_file(p, excluded)]
    while todo:
        path, modname = todo.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for name in sorted(_imported_names(path, modname)):
            if name.split(".")[0] in ("waveflow",) or name.split(".")[0] in _stdlib():
                continue
            spec = _spec(name)
            origin = getattr(spec, "origin", None) if spec is not None else None
            if not origin or origin in ("built-in", "frozen") or not origin.endswith(".py"):
                continue
            f = Path(origin).resolve()
            if f not in seen and _is_design_file(f, excluded):
                todo.append((f, name))
    return sorted(seen)


def _stdlib() -> frozenset:
    import sys

    return frozenset(getattr(sys, "stdlib_module_names", ()))


def _twin_headers(sysm, objs) -> list[Path]:
    """The C++ twins the RTL testbench builds from beside the design (``BfmModel.header``): a
    testbench participant's model that lives with the example, not in the framework."""
    from waveflow.build.composite_gen import LoweringError, bfm_model_header, bfm_models
    from waveflow.hw.hw_module import declares_hook

    out: set[Path] = set()
    for o in objs:
        if not declares_hook(o, "bfm_model"):
            continue
        try:
            models = bfm_models(o)
        except (LoweringError, TypeError, ValueError, AttributeError):
            models = ()                # a model that cannot be resolved fails where it is used
        out.update(Path(bfm_model_header(o, bm)).resolve() for bm in models
                   if getattr(bm, "header", None) is not None)
    return sorted(out)


def declared_sources(sysm) -> list[Path]:
    """The data inputs *sysm* declares (``HwSystem.sources``): files or directories its scenario,
    its check or its golden read that are not Python -- a table, a channel file.  A relative path is
    relative to the file that built the system."""
    base = None
    built = getattr(sysm, "_wf_built_in", None)
    if built is not None:
        base = Path(built[0]).resolve().parent
    out = []
    for s in getattr(sysm, "sources", ()) or ():
        p = Path(s)
        if not p.is_absolute() and base is not None:
            p = base / p
        out.append(p.resolve())
    return sorted(set(out))


def _hash_files(h, files) -> None:
    for p in files:
        h.update(p.as_posix().encode())
        if p.is_dir():
            for c in sorted(p.rglob("*")):
                if c.is_file() and "__pycache__" not in c.parts:
                    h.update(c.relative_to(p).as_posix().encode())
                    h.update(c.read_bytes())
        elif p.is_file():
            h.update(p.read_bytes())
        else:
            h.update(b"<missing>")
        h.update(b"\0")


def _sources_digest(sysm, objs) -> str:
    """The design's Python (:func:`design_sources`), its testbench twins' C++
    (:func:`_twin_headers`) and its declared data inputs (:func:`declared_sources`), hashed."""
    h = hashlib.sha256()
    for part in (design_sources(sysm, objs), _twin_headers(sysm, objs), declared_sources(sysm)):
        _hash_files(h, part)
        h.update(b"\1")
    return h.hexdigest()


def _static_digest(sysm) -> str:
    """The part of :func:`system_digest` a run cannot change, once per system object."""
    cached = getattr(sysm, "_wf_static_digest", None)
    if cached is not None:
        return cached
    from waveflow.build.elaborate import structure_signature
    from waveflow.calib.phases import scenario_digest
    from waveflow.hw.hw_module import discover_dyn_params

    dut = sysm.dut()
    elems = list(sysm.elements())
    # Only participants that carry a knob: an endpoint left unnamed takes a process-wide counter's
    # name, which would make two builds of one system differ.
    knobs = sorted((o.name, sorted((k, repr(v)) for k, v in discover_dyn_params(o).items()))
                   for o in elems if not _inside(o, dut) and discover_dyn_params(o))
    h = hashlib.sha256()
    for part in (framework_digest(), _sources_digest(sysm, elems), repr(structure_signature(dut)),
                 repr(knobs), scenario_digest(sysm)):
        h.update(part.encode())
        h.update(b"\0")
    sysm._wf_static_digest = h.hexdigest()
    return sysm._wf_static_digest


def _inside(mod, root) -> bool:
    while mod is not None:
        if mod is root:
            return True
        mod = getattr(mod, "parent", None)
    return False


def pin_records_digest(sysm) -> None:
    """Keep the records digest *sysm* is about to run with as its own, from now on.  A run moves the
    identities the records are found by (the modules' counters), so a digest taken after it names other
    records -- and the pysim step that ran would look stale to a second build in the same process, and run
    the used object again (``plans/ssr_fft_platform_ledger.md`` Stage 10).  A system object runs once: the
    records it ran with are the ones its steps' freshness is about."""
    sysm._wf_records_digest = None
    sysm._wf_records_digest = _records_digest(sysm)


def _records_digest(sysm) -> str:
    """The calibration records the system's modules load -- each module's own, by identity.  A
    calibrating system (``sysm._wf_calibrating``) leaves them out: it writes them.  Once the system has
    run, the digest it ran with (:func:`pin_records_digest`)."""
    pinned = getattr(sysm, "_wf_records_digest", None)
    if pinned is not None:
        return pinned
    if getattr(sysm, "_wf_calibrating", False):
        return ""
    from waveflow.calib.record_store import ModuleStore
    from waveflow.hw.memory import MemoryMod

    out = []
    todo = [sysm.dut()]
    while todo:
        m = todo.pop(0)
        todo.extend(getattr(m, "sub_comps", {}).values())
        phases = getattr(m, "timing_phases", None) or {}
        dirs = {ph.calib_dir for ph in phases.values() if ph.calib_dir is not None}
        if isinstance(m, MemoryMod) and m.calib_dir is not None:
            dirs.add(Path(m.calib_dir))
        for d in sorted(dirs, key=str):
            if not (Path(d) / "modules").is_dir():
                continue
            store = ModuleStore(d)
            if phases:
                from waveflow.calib.phases import stored_phases
                rec = stored_phases(store, m)
            else:
                from waveflow.calib.mem_timing import stored_mem_timing
                rec = stored_mem_timing(store, m)
            out.append((m.name, None if rec is None else json.dumps(rec.payload, sort_keys=True)))
    return hashlib.sha256(repr(sorted(out, key=lambda x: x[0])).encode()).hexdigest()


def system_digest(sysm, root, *, records: bool = True, rtl: bool = True) -> str:
    """What a system's run depends on, as one digest (see the module docstring); *records*: with the
    calibration records its modules load; *rtl*: with its tops' RTL stamps (a step that reads no RTL
    -- the scenario, pysim -- leaves them out)."""
    from waveflow.build.rtl_digest import read_stamp

    stamps = [(t, read_stamp(root, t)) for t in getattr(sysm, "_wf_tops", ())] if rtl else []
    h = hashlib.sha256()
    for part in (_static_digest(sysm), repr(sorted(stamps, key=lambda x: x[0])),
                 _records_digest(sysm) if records else ""):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()


def stamp_file(work: Path, step_name: str) -> Path:
    """Where a system step records the digest it ran with."""
    return Path(work) / ".wf_fresh" / f"{step_name}.txt"


__all__ = ["declared_sources", "design_sources", "framework_digest", "stamp_file",
           "system_digest"]
