"""sensing.py -- the sensing workload: every RB's covariance every OFDM symbol, and the score over every cell.

No cellular framing.  A wideband 16-element receiver (the 4 x 4 array of workload.py, 273 RBs of 12 subcarriers
at 30 kHz -- 122.88 Msps) senses the interference around it and must report, for every RB and every OFDM symbol
(35.7 us), a model of its spatial covariance: a few directions and powers.

**Emitters**, at ray-traced positions (the scene's pools, in the sector's view):

* ``n_bursty`` emitters at street level: each occupies a contiguous band (length log-uniform over
  ``band_rbs``), switches on and off as a two-state Markov chain whose mean on and off dwells are drawn
  log-uniform over ``dwell_sym`` (symbols) -- some flicker, some sit for thousands of symbols -- and at each
  switch on moves to a new band with probability ``rehop``.  Per-element INR per subcarrier uniform over
  ``inr_db``.
* ``n_masts`` on masts (tower_pool.py): always on over a fixed wide band, their power drifting slowly (an AR(1)
  in dB, ``mast_drift_db``, correlation ``mast_drift_sym`` symbols, updated every ``drift_step`` symbols).

**What a symbol gives**, per RB: the raw covariance of its 12 subcarriers, ``R = (1/12) sum y y^H`` -- 12
snapshots -- and its truth ``Q = I + sum_e g_e P_e``, ``P_e`` the mean of ``u_e(f) u_e(f)^H`` over the RB's
subcarriers.  Bands are whole RBs, so a truth changes only when an emitter switches (or a mast's drift steps).

**The score** (:class:`SenseScorer`): every RB, every symbol.  For symbol ``s`` the downstream task uses, at the
end of symbol ``s - d``, the latest model published for each RB (none: the empty report); each cell's regret is
``d1(Q, Q(theta)) - d1(Q, Q(theta*))``, ``theta*`` the best ``K_max``-direction fit to the truth (cached per
distinct truth), and the total is normalized by the empty report's ``sum d1(Q, I)``.  An empty cell (``Q = I``)
costs nothing reported empty, and a phantom there costs its full distance.

The stream is generated a symbol at a time from its seed (:class:`SenseStream`), so a long run never holds more
than one symbol, and two runs with one seed see the same symbols.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from examples.cov_nomp.bench import golden as g
from examples.cov_nomp.bench import workload as wl

N, N_RB, SC, SCS = wl.N, wl.N_RB, wl.SC, wl.SCS
SYMBOL_S = 1 / SCS * (1 + 1 / 14)     #: a symbol with its cyclic prefix, ~35.7 us


@dataclass
class SenseConfig:
    scene: str = "denver"
    sector: int = 0
    az_max: float = 60.0
    n_bursty: int = 24
    inr_db: tuple = (-10.0, 10.0)    #: bursty emitters: per-element INR per subcarrier, uniform
    band_rbs: tuple = (4, 64)        #: their band, log-uniform (RBs)
    dwell_sym: tuple = (1.0, 1000.0) #: mean on and mean off dwell, each drawn log-uniform (symbols)
    rehop: float = 0.5               #: probability of a new band at each switch on
    n_masts: int = 3
    mast_inr_db: tuple = (-5.0, 15.0)
    mast_band_rbs: tuple = (48, 273)
    mast_drift_db: float = 2.0
    mast_drift_sym: float = 2000.0
    drift_step: int = 64             #: symbols between a mast's drift steps (so truths repeat, and cache)


def _loguniform(rng, lo, hi):
    return float(np.exp(rng.uniform(np.log(lo), np.log(hi))))


class SenseStream:
    """The workload, a symbol at a time: :meth:`step` returns ``(R, Q, keys)`` for the next symbol -- ``R``
    (273, 16, 16) complex64, ``Q`` (273, 16, 16), and per RB a hashable key of its truth (the emitters on it and
    their gains)."""

    def __init__(self, cfg: SenseConfig = SenseConfig(), seed: int = 1):
        self.cfg = cfg
        rng = np.random.default_rng([seed, 21])
        self.rng = np.random.default_rng([seed, 22])                 # the symbols' noise and signals
        ncfg = wl.NrConfig(scene=cfg.scene, sector=cfg.sector, az_max=cfg.az_max)
        pool, PHI, EPS = wl.load_pool(cfg.scene)
        idx = wl._in_view(ncfg, pool, PHI)
        self.em = [wl._source(0, p, rng.uniform(*cfg.inr_db), pool, PHI, EPS, cfg.sector)
                   for p in rng.choice(idx, cfg.n_bursty, replace=False)]
        if cfg.n_masts:
            tp, TPHI, TEPS = wl.load_pool(cfg.scene, towers=True)
            tidx = wl._in_view(ncfg, tp, TPHI)
            self.em += [wl._source(-1, p, rng.uniform(*cfg.mast_inr_db), tp, TPHI, TEPS, cfg.sector)
                        for p in rng.choice(tidx, cfg.n_masts, replace=False)]
        n_sc = N_RB * SC
        f_hz = (np.arange(n_sc) - n_sc / 2) * SCS
        self.U = wl.signatures(self.em, f_hz)                        # per emitter (n_sc, 16)
        self.P = [np.einsum("rfi,rfj->rij", U.reshape(N_RB, SC, N), U.reshape(N_RB, SC, N).conj()) / SC
                  for U in self.U]                                    # per emitter (273, 16, 16)
        # the emitters' state
        self.state = []
        for e in self.em:
            if e.cell == -1:
                n = int(rng.integers(cfg.mast_band_rbs[0], cfg.mast_band_rbs[1] + 1))
                r0 = int(rng.integers(0, N_RB - n + 1))
                self.state.append(dict(mast=True, on=True, band=(r0, r0 + n), drift=rng.normal(0, cfg.mast_drift_db)))
            else:
                on_m, off_m = _loguniform(rng, *cfg.dwell_sym), _loguniform(rng, *cfg.dwell_sym)
                st = dict(mast=False, on_m=on_m, off_m=off_m, on=rng.random() < on_m / (on_m + off_m), band=None,
                          drift=0.0)
                st["band"] = self._band(rng)
                self.state.append(st)
        self._srng = rng                                              # the emitters' switching
        self.k = 0

    def _band(self, rng):
        n = int(round(_loguniform(rng, *self.cfg.band_rbs)))
        r0 = int(rng.integers(0, N_RB - n + 1))
        return (r0, r0 + n)

    def _advance(self):
        cfg, rng = self.cfg, self._srng
        rho = np.exp(-cfg.drift_step / cfg.mast_drift_sym)
        for st in self.state:
            if st["mast"]:
                if self.k % cfg.drift_step == 0 and self.k:
                    st["drift"] = rho * st["drift"] + np.sqrt(1 - rho ** 2) * rng.normal(0, cfg.mast_drift_db)
                continue
            if rng.random() < 1.0 / (st["on_m"] if st["on"] else st["off_m"]):
                st["on"] = not st["on"]
                if st["on"] and rng.random() < cfg.rehop:
                    st["band"] = self._band(rng)

    def active(self):
        """(emitter, r0, r1, gain) of each emitter on this symbol."""
        return [(i, st["band"][0], st["band"][1], 10 ** (st["drift"] / 10))
                for i, st in enumerate(self.state) if st["on"]]

    def step(self):
        if self.k:
            self._advance()
        self.k += 1
        rng = self.rng
        n_sc = N_RB * SC
        Y = (rng.standard_normal((n_sc, N)) + 1j * rng.standard_normal((n_sc, N))) / np.sqrt(2)
        Q = np.broadcast_to(np.eye(N, dtype=complex), (N_RB, N, N)).copy()
        keys = [[] for _ in range(N_RB)]
        for i, r0, r1, gn in self.active():
            lo, hi = r0 * SC, r1 * SC
            x = (rng.standard_normal(hi - lo) + 1j * rng.standard_normal(hi - lo)) / np.sqrt(2)
            Y[lo:hi] += x[:, None] * self.U[i][lo:hi] * np.sqrt(gn)
            Q[r0:r1] += gn * self.P[i][r0:r1]
            for rb in range(r0, r1):
                keys[rb].append((i, round(gn, 4)))
        Yr = Y.reshape(N_RB, SC, N)
        R = (np.einsum("rfi,rfj->rij", Yr, Yr.conj()) / SC).astype(np.complex64)
        return R, Q, [(rb, tuple(k)) for rb, k in enumerate(keys)]


def _d1_batch(Q: np.ndarray, Qh: np.ndarray) -> np.ndarray:
    lam = np.clip(np.linalg.eigvals(np.linalg.solve(Q, Qh)).real, 1e-12, None)
    return np.abs(np.log(lam)).sum(axis=-1)


@dataclass
class SenseScorer:
    """Accumulates the regret over every (RB, symbol) cell scored."""
    k_max: int = 3
    num: float = 0.0
    den: float = 0.0
    floor: float = 0.0
    cells: int = 0
    tail: list = field(default_factory=list)                         # per symbol, the regret normalized
    _best: dict = field(default_factory=dict)

    def best(self, key, Q) -> float:
        if not key[1]:
            return 0.0
        if key not in self._best:
            r = g.Nomp(g.Params(newton_max=20, refine_rounds=3, refine_newton=5, k_max=self.k_max)).run(
                Q, 10 ** 6, thr=1e-6)
            self._best[key] = g.log_eig_dist(Q, r.Q())[0]
        return self._best[key]

    def add(self, Q: np.ndarray, keys, Qh: np.ndarray) -> None:
        """One symbol: its truths *Q* (273, 16, 16) and keys, and the models the task holds, as covariances *Qh*
        (273, 16, 16; the identity where it holds none)."""
        d = _d1_batch(Q, Qh)
        nil = _d1_batch(Q, np.broadcast_to(np.eye(N), Q.shape))
        b = np.array([self.best(k, Q[rb]) for rb, k in keys])
        self.num += float(np.sum(d - b))
        self.den += float(np.sum(nil))
        self.floor += float(np.sum(b))
        self.cells += len(keys)
        if nil.sum() > 0:
            self.tail.append(float(np.sum(d - b) / nil.sum()))

    @property
    def regret(self) -> float:
        return self.num / self.den if self.den else 0.0
