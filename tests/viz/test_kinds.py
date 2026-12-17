"""The kind registry (plans/block_diagram.md §3): every built-in names a real class, matching walks the
MRO most specific first, predicates and new kinds extend it, and sketch names resolve or fail helpfully."""

from __future__ import annotations

import importlib

import pytest

from waveflow.viz import kinds as K


def _import(path: str):
    mod, cls = path.rsplit(".", 1)
    return getattr(importlib.import_module(mod), cls)


@pytest.mark.parametrize("kind", K.node_kinds() + K.edge_kinds(), ids=lambda k: k.name)
def test_every_builtin_names_a_class_that_exists(kind):
    """A renamed class would silently fall back to a generic box; here it fails instead."""
    for path in K._class_keys(kind.match):
        cls = _import(path)
        assert f"{cls.__module__}.{cls.__qualname__}" == path, path


def test_most_specific_class_wins():
    from waveflow.dsp.ssr_fft.hw import SsrFft
    from waveflow.hw.hw_freerun import FreeRunMod

    assert issubclass(SsrFft, FreeRunMod)
    obj = SsrFft.__new__(SsrFft)
    assert K.node_kind_of(obj).name == "library_kernel"


def test_a_new_kind_and_a_predicate_extend_the_registry():
    class Beamformer:
        pass

    try:
        K.register_node_kind(K.NodeKind(name="test_bf", match=Beamformer, role="dut"))
        assert K.node_kind_of(Beamformer()).name == "test_bf"
        K.register_node_kind(K.NodeKind(name="test_pred", match=lambda o: getattr(o, "special", False),
                                        role="environment", priority=5))
        b = Beamformer()
        b.special = True
        assert K.node_kind_of(b).name == "test_pred"
    finally:
        K._NODE_KINDS[:] = [k for k in K._NODE_KINDS if not k.name.startswith("test_")]


def test_sketch_names_resolve_or_suggest():
    path, kind = K.resolve_name("SsrFft")
    assert path == "waveflow.dsp.ssr_fft.hw.SsrFft" and kind.name == "library_kernel"
    assert K.resolve_name("rf_channel")[1].role == "environment"
    with pytest.raises(KeyError, match="SsrFft"):
        K.resolve_name("SsrFFT")
