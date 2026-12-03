"""array_protocol.py -- the RTL systolic array's protocol in Python (``plans/systolic_core_v2.md``).

The engine at ``Pmax`` 1 is a feeder and a collector in HLS around a hand-written RTL array
(``waveflow/build/rtl/systolic_array.v``).  This module is that array's protocol, once, for every Python
consumer:

* :func:`feed_steps` -- what the feeder (``systolic_engine_array_feed_task``) sends for one output, step by
  step: row ``i``'s ``X[rt R + i][kk]``, column ``j``'s ``B[kk][ct C + j]`` (``conj(B)`` for ``MUL_AH`` /
  ``GRAM``), FLAG on each tile's first step, DRAIN on every FLAG but a job's first, and on a job's last
  output the run-out (a FLAG that drains its last tile, then ``L - 1`` empty steps);
* :func:`edge_words` / :func:`decode_edge` -- those steps as the RTL's edge words and back, and
  :func:`group_sums` a group word's sums: the lanes through the generated array utils (``pack_lanes``);
* :class:`ArrayModel` -- the array: on each FLAG with DRAIN, the tile that ended -- its exact sums,
  ``Xᵀ·B`` over its steps in integers, as :func:`waveflow.linalg.matmul.matmul_exact` sums them -- as ``G``
  group words in the drain order (per tile, ``dn = i + cg·R``);
* :func:`exit_cycles` -- when each group leaves the RTL, cycles after the FLAG word's handshake.

Those are the bit-level words, for where the bits are the point: the shared vectors
(``tests/linalg/test_systolic_array_vectors.py``, :mod:`waveflow.linalg.array_gate`) that tie ``matmul.py``,
the C++ model (``systolic_engine_array_task``) and the RTL bit for bit.  pysim does not build them:

* :class:`FeedOutput` -- an output's feed, as ``EngineFeed`` hands it to the array: the blocks and the
  flags' places, no step built (:func:`feed_burst`: a burst of the feed stream as long as the edge words it
  stands for, so the stream times it as it did them);
* :class:`TileModel` -- the array at the level of outputs: every tile's exact sums from one product an
  output, the groups in the drain order by a reshape, drained at the same flags as :class:`ArrayModel`'s,
  as ``(G, 2, L)`` ``int64`` lane sums (real, imaginary) -- the collector's input, unpacked.

Words are ``uint64`` chunk arrays, ``(n, k)``, chunk 0 low (the stream words of a wide pysim stream).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _chunks(bits: int) -> int:
    return -(-int(bits) // 64)


def lane_elem(W: int):
    """The array's lane as the generated array utils move it: a complex value of ``W``-bit stored
    integers, real low (``ComplexField``; the C++ side's ``wf_systolic_traits<FID>::*_lanes``)."""
    from waveflow.linalg.formats import mem_elem_type
    from waveflow.utils.fixputils import Format

    return mem_elem_type(Format(int(W), int(W), True), lane_bits=int(W))


def pack_lanes(re, im, W: int) -> np.ndarray:
    """``n`` words of ``nl`` lanes each (*re*, *im* ``(n, nl)`` stored integers), through the array utils
    (:func:`waveflow.hw.arrayutils.write_array`): ``(n, k)`` ``uint64`` chunks of ``2 W nl`` bits."""
    from waveflow.hw.arrayutils import write_array

    re, im = np.asarray(re, np.int64), np.asarray(im, np.int64)
    n, nl = re.shape
    vals = np.zeros(n * nl, dtype=[("re", "<i8"), ("im", "<i8")])
    vals["re"], vals["im"] = re.reshape(-1), im.reshape(-1)
    words = np.asarray(write_array(vals, lane_elem(W), word_bw=2 * int(W) * nl), np.uint64)
    return words.reshape(n, -1)


def unpack_lanes(words, W: int, nl: int) -> tuple[np.ndarray, np.ndarray]:
    """:func:`pack_lanes`' inverse (:func:`waveflow.hw.arrayutils.read_array`): ``(re, im)``, ``(n, nl)``."""
    from waveflow.hw.arrayutils import read_array

    w = np.asarray(words, np.uint64)
    w = w.reshape(w.shape[0], -1)
    n = w.shape[0]
    arr = w[:, 0] if w.shape[1] == 1 else w
    v = np.asarray(read_array(arr, lane_elem(W), 2 * int(W) * int(nl), n * int(nl)).val)
    return v["re"].astype(np.int64).reshape(n, nl), v["im"].astype(np.int64).reshape(n, nl)


def _place(out: np.ndarray, sub, off: int, width: int) -> None:
    """OR *sub* (``(n, ks)`` chunks of a ``width``-bit field) into *out* (``(n, k)``) at bit *off*: how a word
    holds its fields side by side (the edge word's two lane groups and its two bits)."""
    sub = np.asarray(sub, np.uint64).reshape(out.shape[0], -1)
    for c in range(_chunks(width)):
        v = sub[:, c]
        top = width - 64 * c
        if top < 64:
            v = v & np.uint64((1 << top) - 1)
        pos = off + 64 * c
        d, sh = pos // 64, pos % 64
        out[:, d] |= v << np.uint64(sh) if sh else v
        if sh and d + 1 < out.shape[1]:
            out[:, d + 1] |= v >> np.uint64(64 - sh)


def _take(words, off: int, width: int) -> np.ndarray:
    """:func:`_place`'s inverse: the ``width``-bit field at bit *off* of each word, ``(n, ks)`` chunks."""
    w = np.asarray(words, np.uint64)
    w = w.reshape(w.shape[0], -1)
    out = np.zeros((w.shape[0], _chunks(width)), np.uint64)
    for c in range(out.shape[1]):
        pos = off + 64 * c
        d, sh = pos // 64, pos % 64
        v = w[:, d] >> np.uint64(sh) if sh else w[:, d].copy()
        if sh and d + 1 < w.shape[1]:
            v |= w[:, d + 1] << np.uint64(64 - sh)
        top = width - 64 * c
        if top < 64:
            v &= np.uint64((1 << top) - 1)
        out[:, c] = v
    return out


def credits(R: int, C: int, L: int) -> int:
    """The array's credits (``systolic_array.v``'s ``NT``): the tiles of results its two output FIFOs hold.
    As many as fill 32 entries a FIFO -- one column of 32-deep distributed RAM, which a shallower FIFO costs
    as much as -- and never fewer than 4.  A tile's credit is out from its end to its last group's leaving,
    about ``exit_cycles`` plus the collector's restart between jobs (about 20 cycles, csynth 2025.1), so at
    a short tile period (``G`` steps at 8 x 8) four were too few: back-to-back short jobs stalled the feeder
    (``plans/systolic_core_v2.md``, Phase 2a calibration).  4 at 16 x 16 and 32 x 32, 8 at 8 x 8, 16 at 4 x 4."""
    per_tile = (int(R) - int(R) // 2) * (int(C) // int(L))
    return max(4, 32 // per_tile)


@dataclass(frozen=True)
class ArrayShape:
    """The array's parameters (``systolic_array.v``'s): ``R x C`` elements, ``L`` lanes a group, ``AW`` /
    ``BW`` / ``ACCW`` the widths of ``a_t`` / ``ba_t`` / ``acc_t``, the transport stages; ``NT`` its credits
    (:func:`credits`)."""

    R: int
    C: int
    L: int
    AW: int
    BW: int
    ACCW: int
    IPIPE: int = 2
    OPIPE: int = 2

    @property
    def NT(self) -> int:                  # the credits: tiles of results the output FIFOs hold
        return credits(self.R, self.C, self.L)

    @property
    def XW(self) -> int:                  # the X lane group's bits
        return 2 * self.AW * self.R

    @property
    def BWD(self) -> int:                 # the B lane group's bits
        return 2 * self.BW * self.C

    @property
    def FB(self) -> int:                  # FLAG's bit; DRAIN is FB + 1
        return self.XW + self.BWD

    @property
    def EW(self) -> int:
        return 8 * ((self.FB + 2 + 7) // 8)

    @property
    def OW(self) -> int:
        return 8 * ((2 * self.ACCW * self.L + 7) // 8)

    @property
    def CG(self) -> int:
        return self.C // self.L

    @property
    def G(self) -> int:
        return self.R * self.CG


def edge_words(s: ArrayShape, x_re, x_im, b_re, b_im, flag, drain) -> np.ndarray:
    """The edge words of ``n`` steps: *x_* ``(n, R)``, *b_* ``(n, C)`` stored integers, *flag* / *drain*
    ``(n,)``: X's lanes and B's through the array utils, then FLAG and DRAIN (``wf_engine::edge_word``)."""
    x_re = np.asarray(x_re, np.int64)
    n = x_re.shape[0]
    out = np.zeros((n, _chunks(s.EW)), np.uint64)
    _place(out, pack_lanes(x_re, x_im, s.AW), 0, s.XW)
    _place(out, pack_lanes(b_re, b_im, s.BW), s.XW, s.BWD)
    _place(out, np.asarray(flag, np.int64).astype(np.uint64), s.FB, 1)
    _place(out, np.asarray(drain, np.int64).astype(np.uint64), s.FB + 1, 1)
    return out


def decode_edge(s: ArrayShape, words):
    """:func:`edge_words`' inverse: ``(x_re, x_im, b_re, b_im, flag, drain)``."""
    x_re, x_im = unpack_lanes(_take(words, 0, s.XW), s.AW, s.R)
    b_re, b_im = unpack_lanes(_take(words, s.XW, s.BWD), s.BW, s.C)
    flag = _take(words, s.FB, 1)[:, 0].astype(bool)
    drain = _take(words, s.FB + 1, 1)[:, 0].astype(bool)
    return x_re, x_im, b_re, b_im, flag, drain


def group_sums(s: ArrayShape, words) -> tuple[np.ndarray, np.ndarray]:
    """The exact sums of group words (``OW`` bits each): ``(re, im)``, ``(n, L)`` (``wf_engine::group_word``)."""
    return unpack_lanes(_take(words, 0, 2 * s.ACCW * s.L), s.ACCW, s.L)


def tile_period(kp: int, s: ArrayShape) -> int:
    """The feeder's tile period (``wf_engine::rtl_period``): ``max(kp, G, L, C - L + 1)``."""
    return max(int(kp), s.G, s.L, s.C - s.L + 1)


def feed_steps(s: ArrayShape, X_re, X_im, B_re, B_im, *, kp: int, adj: bool, first: bool,
               run_out: bool):
    """The feeder's steps for one output (``systolic_engine_array_feed_task``'s ``STEP`` loop): *X* the block as
    the array reads it (``m x kp``: ``A``, or ``Aᵀ`` for ``MUL_AH`` / ``GRAM``), *B* ``kp x n``; *adj*
    negates ``B``'s imaginary part as it enters; *first* (the job's first output: its first FLAG drains
    nothing), *run_out* (the job's last output: a draining FLAG and ``L - 1`` empty steps after its
    tiles).  Returns ``(x_re, x_im, b_re, b_im, flag, drain)``, a row a step."""
    X_re, X_im = np.asarray(X_re, np.int64), np.asarray(X_im, np.int64)
    B_re, B_im = np.asarray(B_re, np.int64), np.asarray(B_im, np.int64)
    if adj:
        B_im = -B_im
    m, n = X_re.shape[0], B_re.shape[1]
    P = tile_period(kp, s)
    rows: list = []
    for rt in range(m // s.R):
        for ct in range(n // s.C):
            xr = np.zeros((P, s.R), np.int64)
            xi = np.zeros((P, s.R), np.int64)
            br = np.zeros((P, s.C), np.int64)
            bi = np.zeros((P, s.C), np.int64)
            xr[:kp] = X_re[rt * s.R:(rt + 1) * s.R, :kp].T
            xi[:kp] = X_im[rt * s.R:(rt + 1) * s.R, :kp].T
            br[:kp] = B_re[:kp, ct * s.C:(ct + 1) * s.C]
            bi[:kp] = B_im[:kp, ct * s.C:(ct + 1) * s.C]
            fl = np.zeros(P, bool)
            fl[0] = True
            dr = fl.copy()
            if first and not rows:
                dr[0] = False
            rows.append((xr, xi, br, bi, fl, dr))
    if run_out:
        z = lambda w: np.zeros((s.L, w), np.int64)  # noqa: E731
        fl = np.zeros(s.L, bool)
        fl[0] = True
        rows.append((z(s.R), z(s.R), z(s.C), z(s.C), fl, fl.copy()))
    return tuple(np.concatenate([r[k] for r in rows]) for k in range(6))


class ArrayModel:
    """The array, as its outputs see it: it sums each tile -- the steps from one FLAG to the next --
    exactly, and on a FLAG with DRAIN emits the tile that ended as ``G`` group words (``OW`` bits: ``L``
    lanes of ``2 ACCW`` bits, real low) in the drain order.  State carries across calls, as the array's
    across a job's outputs and jobs."""

    def __init__(self, shape: ArrayShape):
        self.s = shape
        self._tile: list = []           # the current tile's steps, (x_re, x_im, b_re, b_im) chunks

    def sums(self):
        """The current tile's exact ``R x C`` sums, ``Xᵀ·B`` over its steps."""
        s = self.s
        if not self._tile:
            z = np.zeros((s.R, s.C), np.int64)
            return z, z.copy()
        xr, xi, br, bi = (np.concatenate([t[k] for t in self._tile]) for k in range(4))
        return xr.T @ br - xi.T @ bi, xr.T @ bi + xi.T @ br

    def group_words(self, re, im) -> np.ndarray:
        """A tile's ``R x C`` sums as its ``G`` group words, in the drain order (``dn = i + cg R``): each
        group's ``L`` lanes through the array utils, zeros to ``OW``."""
        s = self.s
        rows = np.array([dn % s.R for dn in range(s.G)])
        cols = np.array([[(dn // s.R) * s.L + lane for lane in range(s.L)] for dn in range(s.G)])
        re, im = np.asarray(re, np.int64), np.asarray(im, np.int64)
        out = np.zeros((s.G, _chunks(s.OW)), np.uint64)
        _place(out, pack_lanes(re[rows[:, None], cols], im[rows[:, None], cols], s.ACCW), 0, 2 * s.ACCW * s.L)
        return out

    def step(self, x_re, x_im, b_re, b_im, flag, drain) -> list:
        """Take steps (arrays as :func:`feed_steps`'): ``[(k, group words)]`` for each tile drained, ``k`` the
        index of its draining FLAG among these steps."""
        out = []
        flag = np.asarray(flag, bool)
        cuts = list(np.flatnonzero(flag)) + [len(flag)]
        start = 0
        for k in cuts:
            if k > start:
                self._tile.append(tuple(np.asarray(a)[start:k] for a in (x_re, x_im, b_re, b_im)))
            if k < len(flag):
                if drain[k]:
                    out.append((int(k), self.group_words(*self.sums())))
                self._tile = []
            start = k
        return out


@dataclass(eq=False)
class FeedOutput:
    """One output's feed (``systolic_engine_array_feed_task``'s, as :func:`feed_steps` spells it step by step):
    *X* the block as the array reads it (``m x kp``), *B* ``kp x n`` with ``conj`` applied for ``MUL_AH`` /
    ``GRAM``; *first* (the job's first output: its first FLAG drains nothing), *run_out* (the job's last
    output: the run-out after its tiles).  Its steps: ``tiles · P``, then ``L`` on a run-out; a FLAG at each
    tile's first step and at the run-out's."""

    X_re: np.ndarray
    X_im: np.ndarray
    B_re: np.ndarray
    B_im: np.ndarray
    kp: int
    first: bool
    run_out: bool
    _groups: tuple | None = None

    def tiles(self, s: ArrayShape) -> int:
        return (self.X_re.shape[0] // s.R) * (self.B_re.shape[1] // s.C)

    def steps(self, s: ArrayShape) -> int:
        """The edge words :func:`feed_steps` gives for this output."""
        return self.tiles(s) * tile_period(self.kp, s) + (s.L if self.run_out else 0)

    def groups(self, s: ArrayShape) -> np.ndarray:
        """Every tile's exact sums as its groups in the drain order: ``(tiles, G, 2, L)`` ``int64``, tiles in
        the feed's order (row tiles outer), groups ``dn = i + cg R``, ``[.., 0, :]`` real.  One product for the
        output (each tile's sums are its ``R x C`` block of ``X·B``), the tiles and groups by a reshape."""
        if self._groups is None:
            kp, R, C, L = int(self.kp), s.R, s.C, s.L
            xr, xi = np.asarray(self.X_re, np.int64)[:, :kp], np.asarray(self.X_im, np.int64)[:, :kp]
            br, bi = np.asarray(self.B_re, np.int64)[:kp], np.asarray(self.B_im, np.int64)[:kp]
            m, n = xr.shape[0], br.shape[1]
            m, n = m - m % R, n - n % C
            re = xr[:m] @ br[:, :n] - xi[:m] @ bi[:, :n]
            im = xr[:m] @ bi[:, :n] + xi[:m] @ br[:, :n]
            # (rt, i, ct, cg, lane) -> (rt, ct, cg, i, lane): a tile's groups dn = cg R + i
            sums = np.stack([re, im]).reshape(2, m // R, R, n // C, C // L, L)
            g = sums.transpose(1, 3, 4, 2, 0, 5).reshape((m // R) * (n // C), s.G, 2, L)
            self._groups = (g,)
        return self._groups[0]


def feed_burst(out: FeedOutput, start: int, count: int) -> np.ndarray:
    """A burst of the feed stream in pysim: steps ``start .. start + count`` of *out*, no bits -- ``count``
    entries (the stream times a burst by its length, as it did the edge words), each ``(out, start)``."""
    cell = np.empty(1, object)
    cell[0] = (out, int(start))
    return np.broadcast_to(cell, (int(count),))


class TileModel:
    """The array at the level of outputs (:class:`ArrayModel`'s schedule without its words): it drains a
    tile at each FLAG after it -- the next tile's first step, the next output's first step (not on a job's
    first output), or the run-out's -- as ``(G, 2, L)`` lane sums.  State carries across calls, as the
    array's across a job's outputs and jobs."""

    def __init__(self, shape: ArrayShape):
        self.s = shape
        self._pending = None            # the tile accumulating since the last FLAG (None: nothing to drain)

    def take(self, burst) -> list:
        """A burst of :func:`feed_burst`: ``[(k, groups)]`` for each tile drained, ``k`` the index of its
        draining FLAG in the burst."""
        n = len(burst)
        if n == 0:
            return []
        out, start = burst[0]
        s = self.s
        P, T = tile_period(out.kp, s), out.tiles(s)
        last_flag = T * P if out.run_out else (T - 1) * P
        first_flag = -(-start // P) * P
        drained = []
        groups = None
        for f in range(first_flag, min(start + n, last_flag + 1), P):
            t = f // P
            if groups is None:
                groups = out.groups(s)
            g = (None if out.first else self._pending) if t == 0 else groups[t - 1]
            if g is not None:
                drained.append((f - start, g))
            self._pending = groups[t] if t < T else None
        return drained


def exit_cycles(s: ArrayShape) -> list[int]:
    """Cycles from the draining FLAG word's handshake on ``s_in`` to each group's on ``m_out`` (``m_out``
    ready), in the drain order -- the RTL's schedule: the input register and ``IPIPE`` stages, row ``i``'s
    skew ``i``, the flag's way along the row to the group's last lane, the element's four stages and its
    shadow, the chain to its end (two rows a step), ``OPIPE`` stages, the FIFO; then the two FIFOs read in
    turn, a group a cycle."""
    LE = s.R - 1 if (s.R - 1) % 2 == 0 else s.R - 2
    LO = s.R - 1 if (s.R - 1) % 2 == 1 else s.R - 2
    out, prev = [], None
    for dn in range(s.G):
        i, cg = dn % s.R, dn // s.R
        end = LE if i % 2 == 0 else LO
        # h loads at 1 + IPIPE + i + (cg L + L - 1) + 4 + 1; at the chain's end (end - i) / 2 later;
        # through OPIPE; into the FIFO, out the cycle after
        t = 1 + s.IPIPE + i + cg * s.L + s.L - 1 + 4 + 1 + (end - i) // 2 + s.OPIPE + 1
        t = t if prev is None else max(t, prev + 1)
        out.append(t)
        prev = t
    return out
