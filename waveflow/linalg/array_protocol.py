"""array_protocol.py -- the RTL systolic array's protocol in Python (``plans/systolic_core_v2.md``).

The engine at ``Pmax`` 1 is a feeder and a collector in HLS around a hand-written RTL array
(``waveflow/build/rtl/systolic_array.v``).  This module is that array's protocol, once, for every Python
consumer:

* :func:`feed_steps` -- what the feeder (``systolic_engine_array_feed_task``) sends for one output, step by
  step: row ``i``'s ``X[rt R + i][kk]``, column ``j``'s ``B[kk][ct C + j]`` (``conj(B)`` for ``MUL_AH`` /
  ``GRAM``), FLAG on each tile's first step, DRAIN on every FLAG but a job's first, and on a job's last
  output the run-out (a FLAG that drains its last tile, then ``L - 1`` empty steps);
* :func:`edge_words` / :func:`decode_edge` -- those steps as the RTL's edge words and back;
* :class:`ArrayModel` -- the array: on each FLAG with DRAIN, the tile that ended -- its exact sums,
  ``Xᵀ·B`` over its steps in integers, as :func:`waveflow.linalg.matmul.matmul_exact` sums them -- as ``G``
  group words in the drain order (per tile, ``dn = i + cg·R``);
* :func:`exit_cycles` -- when each group leaves the RTL, cycles after the FLAG word's handshake.

``EngineFeed`` / ``SystolicArray`` / ``EngineCollectAcc``'s pysim use it, and so do the shared vectors
(``tests/linalg/test_systolic_array_vectors.py``) that tie ``matmul.py``, the C++ model
(``systolic_engine_array_task``) and the RTL bit for bit.

Words are ``uint64`` chunk arrays, ``(n, k)``, chunk 0 low (the stream words of a wide pysim stream).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _chunks(bits: int) -> int:
    return -(-int(bits) // 64)


def pack_fields(fields, n: int, bits: int) -> np.ndarray:
    """``(n, k)`` words from bit fields ``[(values, offset, width), ...]`` (each ``values`` ``(n,)`` integers,
    two's complement in ``width`` bits, ``width`` <= 64)."""
    out = np.zeros((int(n), _chunks(bits)), np.uint64)
    for vals, off, width in fields:
        v = np.asarray(vals, np.int64).astype(np.uint64)
        if width < 64:
            v = v & np.uint64((1 << width) - 1)
        c, sh = off // 64, off % 64
        out[:, c] |= v << np.uint64(sh) if sh else v
        if sh and sh + width > 64:
            out[:, c + 1] |= v >> np.uint64(64 - sh)
    return out


def unpack_field(words, off: int, width: int, signed: bool = True) -> np.ndarray:
    """The ``width``-bit field at bit ``off`` of each word of ``(n, k)`` *words*, as ``int64``."""
    w = np.asarray(words, np.uint64)
    if w.ndim == 1:
        w = w.reshape(-1, 1)
    c, sh = off // 64, off % 64
    v = w[:, c] >> np.uint64(sh) if sh else w[:, c].copy()
    if sh and sh + width > 64:
        v |= w[:, c + 1] << np.uint64(64 - sh)
    if width < 64:
        v &= np.uint64((1 << width) - 1)
    v = v.astype(np.int64)
    if signed and width < 64:
        v = np.where(v >= (1 << (width - 1)), v - (1 << width), v)
    return v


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
    ``(n,)``."""
    x_re, x_im = np.asarray(x_re, np.int64), np.asarray(x_im, np.int64)
    b_re, b_im = np.asarray(b_re, np.int64), np.asarray(b_im, np.int64)
    n = x_re.shape[0]
    fields = []
    for i in range(s.R):
        fields += [(x_re[:, i], 2 * s.AW * i, s.AW), (x_im[:, i], 2 * s.AW * i + s.AW, s.AW)]
    for j in range(s.C):
        o = s.XW + 2 * s.BW * j
        fields += [(b_re[:, j], o, s.BW), (b_im[:, j], o + s.BW, s.BW)]
    fields += [(np.asarray(flag, np.int64), s.FB, 1), (np.asarray(drain, np.int64), s.FB + 1, 1)]
    return pack_fields(fields, n, s.EW)


def decode_edge(s: ArrayShape, words):
    """:func:`edge_words`' inverse: ``(x_re, x_im, b_re, b_im, flag, drain)``."""
    x_re = np.stack([unpack_field(words, 2 * s.AW * i, s.AW) for i in range(s.R)], 1)
    x_im = np.stack([unpack_field(words, 2 * s.AW * i + s.AW, s.AW) for i in range(s.R)], 1)
    b_re = np.stack([unpack_field(words, s.XW + 2 * s.BW * j, s.BW) for j in range(s.C)], 1)
    b_im = np.stack([unpack_field(words, s.XW + 2 * s.BW * j + s.BW, s.BW) for j in range(s.C)], 1)
    flag = unpack_field(words, s.FB, 1, signed=False).astype(bool)
    drain = unpack_field(words, s.FB + 1, 1, signed=False).astype(bool)
    return x_re, x_im, b_re, b_im, flag, drain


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
        """A tile's ``R x C`` sums as its ``G`` group words, in the drain order (``dn = i + cg R``)."""
        s = self.s
        order = [(dn % s.R, dn // s.R) for dn in range(s.G)]
        fields = []
        for lane in range(s.L):
            r = np.array([re[i, cg * s.L + lane] for i, cg in order], np.int64)
            m = np.array([im[i, cg * s.L + lane] for i, cg in order], np.int64)
            fields += [(r, 2 * s.ACCW * lane, s.ACCW), (m, 2 * s.ACCW * lane + s.ACCW, s.ACCW)]
        return pack_fields(fields, s.G, s.OW)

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
