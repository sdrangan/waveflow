"""Step 7.1: lane groups and the packing of matrices into message words (Python side)."""

from __future__ import annotations

import numpy as np
import pytest

from waveflow.hw.complexfield import ComplexField
from waveflow.linalg import lanes as LN
from waveflow.utils.fixputils import Format, OMode, QMode


def reg(W: int, I: int) -> Format:
    return Format(W, I, True, QMode.AP_RND, OMode.AP_SAT)


def stored(W: int, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Random stored integers of a W-bit signed register, extremes included."""
    rng = np.random.default_rng(seed)
    lo, hi = -(1 << (W - 1)), (1 << (W - 1)) - 1
    re = rng.integers(lo, hi + 1, n)
    im = rng.integers(lo, hi + 1, n)
    k = min(n, 2)
    re[:k], im[:k] = (lo, hi)[:k], (hi, lo)[:k]
    return re, im


@pytest.mark.parametrize("W,L", [(8, 1), (8, 4), (12, 4), (16, 16)])
def test_pack_and_unpack_a_group(W, L):
    re, im = stored(W, L, seed=W * L)
    g = LN.pack_group(re, im, W)
    assert 0 <= g < 1 << (2 * W * L)
    assert LN.unpack_group(g, W, L) == ([int(v) for v in re], [int(v) for v in im])
    # lane 0's real part is the lowest W bits, its imaginary part the next W
    assert g & ((1 << W) - 1) == int(re[0]) & ((1 << W) - 1)
    assert (g >> W) & ((1 << W) - 1) == int(im[0]) & ((1 << W) - 1)


def _chunks_to_int(words) -> list[int]:
    w = np.asarray(words, np.uint64)
    w = w[:, None] if w.ndim == 1 else w
    return [sum(int(v) << (64 * c) for c, v in enumerate(row)) for row in w]


@pytest.mark.parametrize("W,L", [(8, 4), (12, 16), (16, 16), (32, 3), (33, 2), (34, 16), (42, 5), (42, 16), (64, 3)])
def test_many_groups_are_the_single_group_bits(W, L):
    """``pack_groups`` / ``unpack_groups`` are ``pack_group`` / ``unpack_group`` over many groups, bit for bit,
    at any part width to 64 -- a lane's ``2W`` bits wider than a ``uint64`` (``W`` 34, 42: the systolic
    engine's exact sums), a part straddling two chunks -- extremes included."""
    n = 7
    re, im = stored(W, n * L, seed=W + L)
    re, im = re.reshape(n, L), im.reshape(n, L)
    words = LN.pack_groups(re, im, W)
    assert _chunks_to_int(words) == [LN.pack_group(r, i, W) for r, i in zip(re, im)]
    back = LN.unpack_groups(words, W, L)
    assert (back[0] == re).all() and (back[1] == im).all()
    with pytest.raises(ValueError, match="1 to 64 bits"):
        LN.pack_groups(re, im, 65)


#: ``pack_groups``' words when it shifted the lanes itself (2026-12-03, before it went through the array
#: utils): a digest of each, at the part widths the engines use -- 12 (lanes of 24 bits), 16 (the parts' own
#: bytes), 34 and 42 (a lane wider than 64 bits) -- for ``n`` 37 groups from a seed.
BEFORE = {(12, 16): "556f0e296489a8a0", (16, 16): "812f18f82788629f", (34, 16): "602a13c2ca35d878",
          (42, 5): "0f2576d3a6e95fd5", (12, 3): "093bbf0fb4fb6c1e", (34, 3): "a2f9b21dc155e614"}


@pytest.mark.parametrize("W,L", list(BEFORE))
def test_the_groups_are_the_array_utils_words_as_before(monkeypatch, W, L):
    """``pack_groups`` / ``unpack_groups`` are the array utils (``write_array`` / ``read_array`` of
    ``lane_elem(W)``): the words the hand-written shifts gave, and vectorized at every width -- no lane goes
    through the per-element serializer."""
    import hashlib

    from waveflow.hw.arrayutils import write_array

    n = 37
    rng = np.random.default_rng(W * 100 + L)
    lo, hi = -(1 << (W - 1)), 1 << (W - 1)
    re, im = rng.integers(lo, hi, (n, L)), rng.integers(lo, hi, (n, L))

    def refuse(*_a, **_k):
        raise AssertionError("a lane went through the per-element serializer")

    for name in ("_serialize_recursive", "_deserialize_recursive", "_to_flat_bits", "_from_flat_bits"):
        monkeypatch.setattr(ComplexField, name, refuse)
    words = np.ascontiguousarray(LN.pack_groups(re, im, W), np.uint64)
    assert hashlib.sha256(words.tobytes()).hexdigest()[:16] == BEFORE[(W, L)]
    vals = np.empty(n * L, dtype=[("re", "<i8"), ("im", "<i8")])
    vals["re"], vals["im"] = re.reshape(-1), im.reshape(-1)
    direct = np.asarray(write_array(vals, LN.lane_elem(W), word_bw=2 * W * L), np.uint64)
    assert np.array_equal(words.reshape(direct.shape), direct)
    back = LN.unpack_groups(words, W, L)
    assert (back[0] == re).all() and (back[1] == im).all()
    assert LN.pack_groups(re[:0], im[:0], W).shape[0] == 0
    assert LN.unpack_groups(words[:0], W, L)[0].shape == (0, L)


def test_block_type_holds_the_groups():
    blk = LN.block_type(12, 8, 4)
    assert blk.max_shape == (8,)
    assert LN.group_type(12, 4).bitwidth == 96


@pytest.mark.parametrize(
    "lane_bits,word_bits,W,I",
    [
        (8, 32, 8, 2),
        (8, 64, 8, 2),
        (16, 32, 8, 2),
        (16, 64, 8, 2),
        (16, 32, 12, 3),
        (16, 64, 12, 3),
        (16, 64, 16, 5),
    ],
)
def test_words_round_trip(lane_bits, word_bits, W, I):
    fmt = reg(W, I)
    re, im = stored(W, 37, seed=lane_bits + word_bits + W)
    words = LN.to_words(re, im, fmt, lane_bits, word_bits)
    assert len(words) == LN.nwords(37, lane_bits, word_bits)
    assert LN.elems_per_word(lane_bits, word_bits) == word_bits // (2 * lane_bits)
    back = LN.from_words(words, 37, fmt, lane_bits, word_bits)
    assert np.array_equal(back[0], re) and np.array_equal(back[1], im)


@pytest.mark.parametrize("word_bits", [32, 64, 128])
@pytest.mark.parametrize(
    "lane_bits,fmt",
    [
        (8, reg(8, 2)),
        (16, reg(12, 3)),
        (16, reg(16, 5)),
        (16, Format(10, 4, False)),
        (32, reg(24, 6)),
        (32, Format(32, 8, True)),
        (64, reg(40, 9)),
        (64, reg(64, 9)),
        (64, Format(1, 1, True)),
        (64, Format(50, 7, False)),
    ],
)
@pytest.mark.parametrize("n", [1, 7, 64, 1000])
def test_direct_words_are_the_general_paths(monkeypatch, word_bits, lane_bits, fmt, n):
    """The direct path (machine-width lanes: a reinterpretation of the buffer) gives the general
    ComplexField path's words, padding and shape included, and reads them back the same way.  The
    general path here is the lanes' shifts: the array's own byte path is switched off too."""
    if word_bits % (2 * lane_bits):
        pytest.skip("the word does not hold whole elements")
    assert LN._direct_dtype(fmt, lane_bits) is not None
    if fmt.signed:
        re, im = stored(fmt.W, n, seed=n + lane_bits)
    else:
        rng = np.random.default_rng(n)
        re = rng.integers(0, 1 << fmt.W, n, dtype=np.uint64).astype(np.int64)
        im = rng.integers(0, 1 << fmt.W, n, dtype=np.uint64).astype(np.int64)
    fast = LN.to_words(re, im, fmt, lane_bits, word_bits)
    back = LN.from_words(fast, n, fmt, lane_bits, word_bits)
    with monkeypatch.context() as m:
        m.setattr(LN, "_direct_dtype", lambda *a: None)
        m.setattr(ComplexField, "_words_numpy", classmethod(lambda cls, *a: None))
        m.setattr(ComplexField, "_from_words_numpy", classmethod(lambda cls, *a: None))
        slow = LN.to_words(re, im, fmt, lane_bits, word_bits)
        slow_back = LN.from_words(slow, n, fmt, lane_bits, word_bits)
    assert fast.dtype == slow.dtype and fast.shape == slow.shape
    assert np.array_equal(fast, slow)
    for a, b, v in zip(back, slow_back, (re, im)):
        assert a.dtype == b.dtype and np.array_equal(a, b) and np.array_equal(a, v)


def test_words_refuse_what_they_cannot_hold():
    with pytest.raises(ValueError, match="not in"):
        LN.elems_per_word(16, 48)
    with pytest.raises(ValueError, match="whole"):
        LN.elems_per_word(24, 32)
    words = LN.to_words([1], [1], Format(16, 3, True), 16, 64)  # 16 fraction-bit values
    with pytest.raises(ValueError, match="finer than"):
        LN.from_words(words, 1, reg(12, 3), 16, 64)
