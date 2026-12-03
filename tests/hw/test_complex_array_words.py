"""A complex array whose components are machine numbers serializes as its (re, im) pairs' own bytes:
the same words, padding, dtype and shape as the lanes' shifts, and the same values read back.  One wider
than 64 bits (parts of 33 to 64 bits) moves with numpy too, each part a field of its lane: the
per-element serializer's words and values."""

from __future__ import annotations

import numpy as np
import pytest

from waveflow.hw.complexfield import ComplexField
from waveflow.hw.dataschema import DataArray, FloatField, IntField
from waveflow.hw.fixpoint import FixedField
from waveflow.utils.complexutils import complex_dtype

DIRECT = [
    IntField.specialize(8),
    IntField.specialize(16),
    IntField.specialize(16, signed=False),
    IntField.specialize(32),
    IntField.specialize(64),
    IntField.specialize(64, signed=False),
    FixedField.specialize(16, 4),
    FixedField.specialize(32, 9, signed=False),
    FloatField.specialize(32),
    FloatField.specialize(64),
]


def values(elem: type[ComplexField], n: int, seed: int) -> np.ndarray:
    """Random stored values of ``elem``, its extremes first."""
    rng = np.random.default_rng(seed)
    if elem.kind == "float":
        v = (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(elem._np_complex_type())
        v[: min(n, 2)] = [complex(-0.0, np.inf), complex(np.finfo(np.float32).max, -1e-30)][: min(n, 2)]
        return v
    fmt = elem.inner_format()
    lo, hi = (-(1 << (fmt.W - 1)), (1 << (fmt.W - 1)) - 1) if fmt.signed else (0, (1 << fmt.W) - 1)
    out = np.empty(n, complex_dtype(fmt))
    for part in ("re", "im"):
        out[part] = rng.integers(lo, hi, n, dtype=fmt.dtype, endpoint=True)
    out["re"][: min(n, 2)], out["im"][: min(n, 2)] = (lo, hi)[: min(n, 2)], (hi, lo)[: min(n, 2)]
    return out


def lanes_path(monkeypatch):
    """Switch the byte path off: the array then takes its lanes' shifts."""
    monkeypatch.setattr(ComplexField, "_words_numpy", classmethod(lambda cls, *a: None))
    monkeypatch.setattr(ComplexField, "_from_words_numpy", classmethod(lambda cls, *a: None))


@pytest.mark.parametrize("inner", DIRECT, ids=lambda t: t.__name__)
@pytest.mark.parametrize("word_bw", [32, 64, 128, 256])
@pytest.mark.parametrize("n", [1, 5, 64])
def test_direct_words_are_the_lanes(monkeypatch, inner, word_bw, n):
    elem = ComplexField.specialize(inner)
    if word_bw % elem.get_bitwidth():
        pytest.skip("the word does not hold whole elements")
    arr_t = DataArray.specialize(elem, max_shape=(n,))
    v = values(elem, n, seed=n + word_bw)
    assert elem._part_dtype(word_bw) is not None              # the byte path is taken
    fast = arr_t(v).serialize(word_bw)
    back = arr_t().deserialize(fast, word_bw).val
    with monkeypatch.context() as m:
        lanes_path(m)
        slow = arr_t(v).serialize(word_bw)
        slow_back = arr_t().deserialize(slow, word_bw).val
    assert fast.dtype == slow.dtype and fast.shape == slow.shape
    assert np.array_equal(fast, slow)
    assert back.dtype == slow_back.dtype == v.dtype
    assert back.tobytes() == slow_back.tobytes() == v.tobytes()   # bit for bit, NaN and -0.0 too


def test_other_widths_take_the_lanes():
    """A 12-bit component is not a machine number, a 96-bit word not whole 64-bit chunks."""
    assert ComplexField.specialize(FixedField.specialize(12, 3))._part_dtype(96) is None
    elem = ComplexField.specialize(IntField.specialize(16))
    assert elem._part_dtype(96) is None and elem._part_dtype(128) is not None
    assert ComplexField.specialize(FloatField.specialize(32))._part_dtype(32) is None


def test_reads_drop_bits_above_the_word():
    """A 32-bit word handed over as a wider integer reads as its low 32 bits, as the lanes do."""
    elem = ComplexField.specialize(IntField.specialize(16))
    arr_t = DataArray.specialize(elem, max_shape=(3,))
    v = values(elem, 3, seed=1)
    words = arr_t(v).serialize(32).astype(np.uint64) | np.uint64(0xABCD << 40)
    assert arr_t().deserialize(words, 32).val.tobytes() == v.tobytes()


WIDE = [
    IntField.specialize(33),
    IntField.specialize(34),
    IntField.specialize(42, signed=False),
    IntField.specialize(63),
    FixedField.specialize(34, 9),
    FixedField.specialize(48, 20, signed=False),
    FloatField.specialize(64),
]


def _refuse(*_a, **_k):
    raise AssertionError("an element went through the per-element serializer")


@pytest.mark.parametrize("inner", WIDE, ids=lambda t: t.__name__)
@pytest.mark.parametrize("pf,spare", [(1, 0), (2, 0), (3, 0), (16, 0), (2, 40)])
@pytest.mark.parametrize("n", [1, 5, 64])
def test_wide_elements_move_as_fields(monkeypatch, inner, pf, spare, n):
    """A value wider than a ``uint64`` (the systolic array's exact sums: 34-bit parts and up) moves with
    numpy, each part a field of its lane: the per-element serializer's words and values bit for bit, with
    parts straddling chunks, a word's spare bits above its lanes, a last word part-filled -- and that
    serializer never runs."""
    elem = ComplexField.specialize(inner)
    word_bw = pf * elem.get_bitwidth() + spare
    arr_t = DataArray.specialize(elem, max_shape=(n,))
    v = values(elem, n, seed=n + word_bw)
    with monkeypatch.context() as m:
        m.setattr(ComplexField, "_flat_fields", classmethod(lambda cls: None))
        m.setattr(ComplexField, "_words_numpy", classmethod(lambda cls, *a: None))
        m.setattr(ComplexField, "_from_words_numpy", classmethod(lambda cls, *a: None))
        slow = arr_t(v).serialize(word_bw)
        slow_back = arr_t().deserialize(slow, word_bw).val
    with monkeypatch.context() as m:
        m.setattr(ComplexField, "_words_numpy", classmethod(lambda cls, *a: None))  # the chunks, not the bytes
        m.setattr(ComplexField, "_from_words_numpy", classmethod(lambda cls, *a: None))
        for name in ("_serialize_recursive", "_deserialize_recursive", "_to_flat_bits", "_from_flat_bits"):
            m.setattr(ComplexField, name, _refuse)
        fast = arr_t(v).serialize(word_bw)
        back = arr_t().deserialize(fast, word_bw).val
    assert fast.dtype == slow.dtype == np.uint64 and fast.shape == slow.shape == (-(-n // pf), -(-word_bw // 64))
    assert np.array_equal(fast, slow)
    assert back.dtype == slow_back.dtype == v.dtype
    assert back.tobytes() == slow_back.tobytes() == v.tobytes()   # bit for bit, NaN and -0.0 too
