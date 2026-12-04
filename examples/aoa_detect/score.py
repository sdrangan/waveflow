"""score.py -- the accuracy metrics: result messages against the truth log.

``docs/examples/aoa_detect/problem.md``, *What is measured*.  Delays are in **blocks** here: the golden
decides at once, so its delay counts only the blocks that pass before a decision.  The timed models add
the decision time within a block.

* **missed detection**: an emitter with no arrival decision in its channel while it is on;
* **false alarm**: an arrival decision in a channel with no emitter on at that block;
* **early stop**: a departure decision while the channel's emitter is still on;
* **angular error**: the angle between the decided and the true direction, at each emitter's first
  arrival decision; also the azimuth and elevation errors, and the SNR error.

Since the workload spans SNRs below the detection limit, misses cannot be zero.  Detection is scored
as a **curve**, the fraction detected against the per-element SNR (:func:`detection_curve`), and one
number from it, the **SNR at 90% detection** (:func:`snr_at_pd`): a loss from the formats or the timing
is a shift in dB.  :func:`loss_split` attributes each miss to its cause by comparing runs on the same
samples: **inherent** (missed by the float golden), **format** (detected in float, missed in fixed
point) and **timing** (detected by the fixed-point golden, missed by the timed system).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np


@dataclass
class Score:
    emitters: int = 0
    detected: int = 0
    missed: int = 0
    false_alarms: int = 0
    early_stops: int = 0
    detect_delay_blocks: list[int] = field(default_factory=list)
    depart_delay_blocks: list[int] = field(default_factory=list)
    angle_err_deg: list[float] = field(default_factory=list)
    az_err_deg: list[float] = field(default_factory=list)
    el_err_deg: list[float] = field(default_factory=list)
    snr_err_db: list[float] = field(default_factory=list)
    # per scored emitter, in truth order: its per-element SNR, and whether it was detected
    emitter_snr_db: list[float] = field(default_factory=list)
    emitter_detected: list[bool] = field(default_factory=list)
    # per detected emitter: its SNR (for the angular error against SNR)
    detected_snr_db: list[float] = field(default_factory=list)


def _angle_between(phi1, eps1, phi2, eps2) -> float:
    def unit(p, e):
        return np.array([np.cos(e) * np.cos(p), np.cos(e) * np.sin(p), np.sin(e)])
    c = float(np.clip(unit(phi1, eps1) @ unit(phi2, eps2), -1.0, 1.0))
    return float(np.degrees(np.arccos(c)))


def score(decisions, truth, n_blocks: int, n_rx: int) -> Score:
    """Score ``decisions`` (:class:`~examples.aoa_detect.golden.Decision`) against ``truth``
    (:class:`~examples.aoa_detect.workload.Emitter`) over blocks ``[0, n_blocks)``."""
    s = Score()
    by_ch: dict[int, list] = {}
    for e in truth:
        by_ch.setdefault(e.channel, []).append(e)

    def emitter_at(ch, b):
        for e in by_ch.get(ch, []):
            if e.on_at(b):
                return e
        return None

    for d in decisions:
        e = emitter_at(d.channel, d.block)
        if d.kind == "arrival" and e is None:
            s.false_alarms += 1
        elif d.kind == "departure" and e is not None:
            s.early_stops += 1

    for e in truth:
        if e.start >= n_blocks:
            continue
        s.emitters += 1
        end = n_blocks if e.end is None else min(e.end, n_blocks)
        arr = [d for d in decisions
               if d.channel == e.channel and d.kind == "arrival" and e.start <= d.block < end]
        s.emitter_snr_db.append(e.snr_db)
        s.emitter_detected.append(bool(arr))
        if not arr:
            s.missed += 1
            continue
        s.detected += 1
        s.detected_snr_db.append(e.snr_db)
        d = min(arr, key=lambda x: x.block)
        s.detect_delay_blocks.append(d.block - e.start)
        s.angle_err_deg.append(_angle_between(d.phi, d.eps, e.phi, e.eps))
        s.az_err_deg.append(float(np.degrees(d.phi - e.phi)))
        s.el_err_deg.append(float(np.degrees(d.eps - e.eps)))
        g_true = n_rx * 10.0 ** (e.snr_db / 10.0)
        if d.gamma_hat > 0:
            s.snr_err_db.append(float(10.0 * np.log10(d.gamma_hat / g_true)))
        if e.end is not None and e.end < n_blocks:
            dep = [x for x in decisions if x.channel == e.channel and x.kind == "departure"
                   and x.block >= e.end]
            if dep:
                s.depart_delay_blocks.append(min(x.block for x in dep) - e.end)
    return s


def detection_curve(s: Score, lo: float = -20.0, hi: float = 30.0, step: float = 1.0):
    """The fraction detected per SNR bin: ``(centres, pd, counts)``; ``pd`` is NaN for an empty bin."""
    edges = np.arange(lo, hi + step / 2, step)
    snr = np.asarray(s.emitter_snr_db, dtype=float)
    det = np.asarray(s.emitter_detected, dtype=bool)
    idx = np.digitize(snr, edges) - 1
    n = len(edges) - 1
    counts = np.bincount(idx[(idx >= 0) & (idx < n)], minlength=n)
    hits = np.bincount(idx[(idx >= 0) & (idx < n)], weights=det[(idx >= 0) & (idx < n)], minlength=n)
    with np.errstate(invalid="ignore", divide="ignore"):
        pd = np.where(counts > 0, hits / np.maximum(counts, 1), np.nan)
    return 0.5 * (edges[:-1] + edges[1:]), pd, counts


def snr_at_pd(s: Score, target: float = 0.9) -> float:
    """The per-element SNR at which the fraction detected reaches ``target``.

    A logistic fit of detection against SNR, ``P(detect) = 1 / (1 + exp(-(a + b z)))`` with ``z`` the
    standardized SNR, by Newton's method with step halving on the likelihood, rather than reading a
    noisy binned curve.  NaN if every emitter, or none, was detected.
    """
    x = np.asarray(s.emitter_snr_db, dtype=float)
    y = np.asarray(s.emitter_detected, dtype=float)
    if len(x) < 10 or y.min() == y.max():
        return float("nan")
    mu, sd = x.mean(), x.std()
    X = np.column_stack([np.ones_like(x), (x - mu) / sd])

    def loglik(w):
        t = X @ w
        return float((y * t - np.logaddexp(0.0, t)).sum())

    w = np.zeros(2)
    ll = loglik(w)
    for _ in range(200):
        p = 0.5 * (1.0 + np.tanh(0.5 * (X @ w)))       # the logistic, without overflow
        g = X.T @ (y - p)
        H = X.T @ (X * (p * (1 - p))[:, None]) + 1e-9 * np.eye(2)
        dw = np.linalg.solve(H, g)
        step = 1.0
        while step > 1e-6 and loglik(w + step * dw) < ll:
            step /= 2.0
        w = w + step * dw
        new = loglik(w)
        if abs(new - ll) < 1e-10:
            break
        ll = new
    a, b = w
    if b <= 0:
        return float("nan")
    return float(mu + sd * (np.log(target / (1 - target)) - a) / b)


def angle_error_curve(s: Score, lo: float = -20.0, hi: float = 30.0, step: float = 5.0):
    """The median angular error per SNR bin, over detected emitters: ``(centres, median_deg, counts)``."""
    edges = np.arange(lo, hi + step / 2, step)
    snr = np.asarray(s.detected_snr_db, dtype=float)
    err = np.asarray(s.angle_err_deg, dtype=float)
    centres, med, counts = [], [], []
    for a, b in pairwise(edges):
        m = (snr >= a) & (snr < b)
        centres.append(0.5 * (a + b))
        counts.append(int(m.sum()))
        med.append(float(np.median(err[m])) if m.any() else float("nan"))
    return np.array(centres), np.array(med), np.array(counts)


@dataclass
class LossSplit:
    """Every scored emitter's misses, by cause (runs on the same samples)."""

    emitters: int = 0
    inherent: int = 0      # missed by the float golden
    format: int = 0        # detected in float, missed in fixed point
    timing: int = 0        # detected by the fixed-point golden, missed by the system
    recovered: int = 0     # missed by a reference, detected by a later stage (by chance)


def loss_split(float_score: Score, fixed_score: Score, system_score: Score | None = None) -> LossSplit:
    """Attribute misses to their cause.  Each score comes from :func:`score` on the same truth and
    samples; ``system_score`` (the timed system) defaults to the fixed-point golden itself."""
    sys_s = fixed_score if system_score is None else system_score
    f, x, t = (np.asarray(v.emitter_detected, dtype=bool) for v in (float_score, fixed_score, sys_s))
    if not (len(f) == len(x) == len(t)):
        raise ValueError("loss_split: the scores cover different emitters")
    out = LossSplit(emitters=len(f))
    out.inherent = int((~f).sum())
    out.format = int((f & ~x).sum())
    out.timing = int((x & ~t).sum())
    out.recovered = int((~f & x).sum() + (~x & t).sum())
    return out


# -- the three-sector site (the rt workload with n_sect > 1) ------------------------------------------
@dataclass
class SectorScore(Score):
    """:func:`score_sectors`' result.  The :class:`Score` fields are per emitter (its home sector's SNR,
    detected when **correct in any sector**); the stream fields are per (emitter, sector) pair with a
    path, detected when **any** arrival decision fell in that stream while the emitter was on."""

    stream_pairs: list[tuple[int, int]] = field(default_factory=list)   # (emitter index, sector)
    stream_detected: list[bool] = field(default_factory=list)
    #: per scored emitter: the sector of its first correct detection (-1 if none)
    detected_sector: list[int] = field(default_factory=list)


def grid_cell(phi, eps, gcfg) -> tuple[np.ndarray, np.ndarray]:
    """The golden's grid cell ``(i_phi, i_eps)`` a direction falls in (the grid's ``ell = i_phi *
    L_eps + i_eps``, ``golden.AoaGolden._grid``), **not** clipped: a direction outside the grid has an
    index below 0 or above the last, so only a decision within the tolerance of it -- at the grid's
    edge, for a direction just outside -- can be correct."""
    pm = np.radians(gcfg.phi_max_deg)
    e0, e1 = np.radians(gcfg.eps_range_deg[0]), np.radians(gcfg.eps_range_deg[1])
    ip = np.floor((np.asarray(phi) + pm) / (2 * pm / gcfg.L_phi))
    ie = np.floor((np.asarray(eps) - e0) / ((e1 - e0) / gcfg.L_eps))
    return ip.astype(np.int64), ie.astype(np.int64)


def score_sectors(decisions, truth, n_blocks: int, wcfg, gcfg, tol_cells: int = 1) -> SectorScore:
    """Score a three-sector run (``plans/aoa_sionna_workload.md``, *The metric*).

    Stream ``j`` is sector ``j // n_freq``'s frequency channel ``j % n_freq`` (``wcfg.stream``); an
    emitter's ``channel`` is its frequency channel.

    * **A correct detection** of an emitter: an arrival decision in stream ``(s, f)`` while it is on
      whose grid cell is within ``tol_cells`` cells, in azimuth and in elevation, of the cell nearest
      its truth in sector ``s``'s frame (:func:`grid_cell`, unclipped: a sector whose view the emitter is
      more than ``tol_cells`` outside cannot detect it correctly).  A sector with no path has no truth.
    * **Detected**: correct in at least one sector.  The delay and the angular error are the first
      correct detection's.  Further detections, in its other sectors, are neither credited nor
      penalized here (their searches cost hardware time, which the timing shows).
    * **Stream-level**: per (emitter, sector) pair with a path, whether any arrival fell in its stream
      while it was on (no angle check): the strict per-sector view, reported beside.
    * **False alarm**: an arrival in stream ``(s, f)`` while nothing is on frequency ``f``; **early
      stop**: a departure there while its emitter is on.
    """
    nf, ns = wcfg.n_freq, wcfg.n_sect
    out = SectorScore()
    by_f: dict[int, list] = {}
    for e in truth:
        by_f.setdefault(e.channel, []).append(e)

    def emitter_at(f, b):
        for e in by_f.get(f, []):
            if e.on_at(b):
                return e
        return None

    arrivals: dict[int, list] = {}
    for d in decisions:
        s, f = divmod(int(d.channel), nf)
        e = emitter_at(f, d.block)
        if d.kind == "arrival":
            if e is None:
                out.false_alarms += 1
            arrivals.setdefault(f, []).append((s, d))
        elif e is not None:
            out.early_stops += 1

    for k, e in enumerate(truth):
        if e.start >= n_blocks:
            continue
        out.emitters += 1
        end = n_blocks if e.end is None else min(e.end, n_blocks)
        mine = sorted(((s, d) for s, d in arrivals.get(e.channel, []) if e.start <= d.block < end),
                      key=lambda x: (x[1].block, x[0] != e.home, x[0]))
        sphi = e.sector_phi if e.sector_phi is not None else (e.phi,) * ns
        seps = e.sector_eps if e.sector_eps is not None else (e.eps,) * ns
        ssnr = e.sector_snr_db if e.sector_snr_db is not None else (e.snr_db,) * ns
        for s in range(ns):
            if np.isfinite(ssnr[s]):
                out.stream_pairs.append((k, s))
                out.stream_detected.append(any(x == s for x, _ in mine))
        first = None
        for s, d in mine:
            if not np.isfinite(sphi[s]) or d.ell < 0:
                continue
            tp, te = grid_cell(sphi[s], seps[s], gcfg)
            dp, de = divmod(int(d.ell), gcfg.L_eps)
            if abs(dp - int(tp)) <= tol_cells and abs(de - int(te)) <= tol_cells:
                first = (s, d)
                break
        out.emitter_snr_db.append(e.snr_db)
        out.emitter_detected.append(first is not None)
        out.detected_sector.append(-1 if first is None else first[0])
        if first is None:
            out.missed += 1
            continue
        s, d = first
        out.detected += 1
        out.detected_snr_db.append(e.snr_db)
        out.detect_delay_blocks.append(d.block - e.start)
        out.angle_err_deg.append(_angle_between(d.phi, d.eps, sphi[s], seps[s]))
        out.az_err_deg.append(float(np.degrees(d.phi - sphi[s])))
        out.el_err_deg.append(float(np.degrees(d.eps - seps[s])))
    return out


def stream_loss(ref: SectorScore, sys_s: SectorScore) -> float:
    """Of the (emitter, sector) streams the reference detected, the fraction the system did not."""
    if ref.stream_pairs != sys_s.stream_pairs:
        raise ValueError("stream_loss: the scores cover different streams")
    r, t = (np.asarray(v.stream_detected, dtype=bool) for v in (ref, sys_s))
    return float((r & ~t).sum() / max(1, r.sum()))


# -- per block (plans/aoa_buffer_pool.md, *The per-block metric*) -------------------------------------
@dataclass
class BlockAnswers:
    """What a detector said about each (frequency, block) of the site, from its decisions
    (:func:`block_answers`): whether an emitter is present in any sector, and if so the sector it is
    reported in and its global azimuth (the sector's azimuth plus the sector's yaw), rad."""

    present: np.ndarray            # (n_freq, n_blocks) bool
    sector: np.ndarray             # (n_freq, n_blocks) int, -1 where absent
    az: np.ndarray                 # (n_freq, n_blocks) float, global azimuth, rad; NaN where absent
    #: per stream (``sector * n_freq + freq``) and block: whether that stream is active
    stream_active: np.ndarray      # (n_streams, n_blocks) bool


def sector_yaw(s: int, n_sect: int) -> float:
    """Sector *s*'s boresight in the global frame, rad (``rt_pool``: yaws 0, 120, 240 degrees)."""
    return 2 * np.pi * s / n_sect


def wrap(a):
    """An angle wrapped to ``[-pi, pi)``."""
    return (np.asarray(a) + np.pi) % (2 * np.pi) - np.pi


def block_answers(decisions, n_blocks: int, wcfg) -> BlockAnswers:
    """Each stream is active from the block of its arrival decision to the block before its departure
    decision (a departure decided on block ``b`` says ``b`` is empty); the frequency is present when any
    of its sectors is active, reported in the active sector with the largest SNR estimate."""
    nf, ns = wcfg.n_freq, wcfg.n_sect
    act = np.zeros((nf * ns, n_blocks), dtype=bool)
    phi = np.full((nf * ns, n_blocks), np.nan)
    gam = np.full((nf * ns, n_blocks), -np.inf)
    by: dict[int, list] = {}
    for d in decisions:
        by.setdefault(int(d.channel), []).append(d)
    for j, ds in by.items():
        ds = sorted(ds, key=lambda d: d.block)
        for i, d in enumerate(ds):
            if d.kind != "arrival" or d.block >= n_blocks:
                continue
            end = next((x.block for x in ds[i + 1:] if x.kind == "departure"), n_blocks)
            act[j, d.block:end] = True
            phi[j, d.block:end] = d.phi
            gam[j, d.block:end] = d.gamma_hat if np.isfinite(d.gamma_hat) else 0.0
    a3, p3, g3 = (x.reshape(ns, nf, n_blocks) for x in (act, phi, gam))
    present = a3.any(axis=0)
    best = np.where(a3, g3, -np.inf).argmax(axis=0)
    sector = np.where(present, best, -1)
    yaw = np.array([sector_yaw(s, ns) for s in range(ns)])
    az = np.where(present, wrap(np.take_along_axis(p3, best[None], 0)[0] + yaw[best]), np.nan)
    return BlockAnswers(present, sector, az, act)


def block_truth(truth, n_blocks: int, wcfg) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(present, home sector, global azimuth)`` per (frequency, block): an emitter is on for whole
    blocks (``workload``: ``[start, end)``), its direction its home sector's truth (the line of sight,
    else its strongest path there) turned to the global frame."""
    nf, ns = wcfg.n_freq, wcfg.n_sect
    present = np.zeros((nf, n_blocks), dtype=bool)
    home = np.full((nf, n_blocks), -1)
    az = np.full((nf, n_blocks), np.nan)
    for e in truth:
        if e.start >= n_blocks:
            continue
        end = n_blocks if e.end is None else min(e.end, n_blocks)
        sphi = e.sector_phi if e.sector_phi is not None else (e.phi,) * ns
        present[e.channel, e.start:end] = True
        home[e.channel, e.start:end] = e.home
        az[e.channel, e.start:end] = wrap(sphi[e.home] + sector_yaw(e.home, ns))
    return present, home, az


def stream_commit_cycles(job_log, block_in: dict, end_cycles: float, n_streams: int,
                         n_blocks: int) -> np.ndarray:
    """When each (stream, block)'s answer is **committed** -- can no longer change -- in cycles from
    the block's last word in: a block whose end the capture evaluated with no job of that stream
    outstanding is committed then (``end_cycles`` after its last word); a block that a job's own block
    or a block skipped while the job was out is committed when that job is answered.  NaN for a
    block whose covering job never returned in the run.  *job_log* is the controller's
    (``[kind, stream, block, cycle notified, cycle answered, late]``)."""
    t_in = np.array([block_in.get(n, np.nan) for n in range(n_blocks)], dtype=float)
    out = np.tile(np.full(n_blocks, float(end_cycles)), (n_streams, 1))
    t_dec = t_in + end_cycles
    for _k, j, b, _t_n, t_a, _late in job_log:
        if b >= n_blocks:
            continue
        t_a = np.inf if t_a is None else t_a
        n = b
        while n < n_blocks and (n == b or t_dec[n] < t_a):
            out[j, n] = (t_a - t_in[n]) if np.isfinite(t_a) else np.nan
            n += 1
    return out


@dataclass
class BlockScore:
    """:func:`score_blocks`' result: per (frequency, block)."""

    occupied: int = 0              # blocks with an emitter on
    empty: int = 0
    missed: int = 0                # occupied, reported absent
    false_alarms: int = 0          # empty, reported present
    wrong_sector: int = 0          # correctly present, reported in a sector other than the home one
    az_err_deg: list = field(default_factory=list)      # correctly present: |global azimuth error|
    delay_cycles: list = field(default_factory=list)    # correctly present: commit, from the block's end
    late: int = 0                  # correctly present but committed after the deadline (then missed)

    @property
    def miss_rate(self) -> float:
        return self.missed / max(1, self.occupied)

    @property
    def fa_rate(self) -> float:
        return self.false_alarms / max(1, self.empty)

    def summary(self) -> dict:
        az, dl = np.asarray(self.az_err_deg, float), np.asarray(self.delay_cycles)
        # a block whose reference has no azimuth (NaN) is left out of the azimuth error: one did at load 0.75,
        # seed 3, and made the whole run's median NaN (found 2026-12-04)
        az = az[~np.isnan(az)]
        q = lambda x, p: float(np.percentile(x, p)) if x.size else None
        return {"occupied": self.occupied, "empty": self.empty, "miss_rate": self.miss_rate,
                "fa_rate": self.fa_rate, "wrong_sector": self.wrong_sector / max(1, len(self.az_err_deg)),
                "az_median_deg": q(az, 50), "az_p90_deg": q(az, 90), "delay_median": q(dl, 50),
                "delay_p90": q(dl, 90), "delay_p99": q(dl, 99), "late": self.late}


def score_blocks(ans: BlockAnswers, ref_present: np.ndarray, ref_home=None, ref_az=None,
                 commit=None, deadline: float | None = None, n_sect: int = 3) -> BlockScore:
    """Score per-block answers against a reference: the truth (:func:`block_truth`) or the golden's own
    answers (:func:`block_answers` of its decisions, with ``ref_home`` / ``ref_az`` ``None``: presence
    only).  *commit* (``(n_streams, n_blocks)``, :func:`stream_commit_cycles`) gives the delay: a
    frequency's answer is committed when its last sector's is.  With a *deadline* (cycles), a present
    answer committed later counts as a miss."""
    s = BlockScore()
    occ, rep = np.asarray(ref_present, bool), ans.present.copy()
    nf, nb = occ.shape
    if commit is not None:
        dly = np.asarray(commit).reshape(n_sect, nf, nb).max(axis=0)
        if deadline is not None:
            lt = rep & occ & ~(dly <= deadline)
            s.late = int(lt.sum())
            rep &= ~lt
    s.occupied, s.empty = int(occ.sum()), int((~occ).sum())
    s.missed = int((occ & ~rep).sum())
    s.false_alarms = int((~occ & rep).sum())
    hit = occ & rep
    if ref_az is not None:
        s.az_err_deg = list(np.abs(np.degrees(wrap(ans.az[hit] - np.asarray(ref_az)[hit]))))
    if ref_home is not None:
        s.wrong_sector = int((ans.sector[hit] != np.asarray(ref_home)[hit]).sum())
    if commit is not None:
        s.delay_cycles = list(dly[hit])
    return s
