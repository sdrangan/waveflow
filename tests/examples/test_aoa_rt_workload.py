"""The emitter detector's ray-traced workload on the three-sector site (``plans/aoa_sionna_workload.md``,
*Gates*).

The fast gates need numpy only (the committed pool); the ``sionna`` gates retrace.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.aoa_detect import rt_pool
from examples.aoa_detect.array import element_gain_db, steering
from examples.aoa_detect.golden import AoaGolden, Decision, GoldenConfig
from examples.aoa_detect.ring import RingLayout
from examples.aoa_detect.score import grid_cell, score_sectors, stream_loss
from examples.aoa_detect.workload import (
    Emitter,
    Workload,
    WorkloadConfig,
    accuracy_workload,
    place_emitter,
    timing_workload,
)
from waveflow.rfenv.apply import ChannelApplier
from waveflow.rfenv.paths import ABSOLUTE_DELAYS, SCHEMA_VERSION, PathSet, channel_map, spec_hash

C = 299_792_458.0
FS = 30.72e6
SITE = {"mode": "rt", "C": 12, "n_sect": 3}


@pytest.fixture(scope="module")
def pool():
    return rt_pool.load()


# -- the pool -----------------------------------------------------------------------------------------
def test_the_pool_file_matches_its_metadata(pool):
    m = pool.meta
    assert len(pool) == m["kept"] == m["eligible"]
    assert m["candidates"] == m["no_path"] + m["below_floor"] + m["eligible"] == 3 * m["candidates_per_sector"]
    assert list(np.bincount(pool.home, minlength=3)) == m["kept_per_sector"]
    home_los = pool.has_los[np.arange(len(pool)), pool.home]
    assert int(home_los.sum()) == m["los_home"]
    assert pool.valid.sum(axis=2).max() == m["max_paths"] == pool.a.shape[2]
    assert len(m["spec_hash"]) == -(-m["candidates"] // rt_pool.BATCH)
    assert m["versions"]["sionna-rt"] == "2.2.0"
    np.testing.assert_allclose(pool.yaws, rt_pool.YAWS)


def test_every_position_is_in_its_home_wedge_with_a_path_above_the_floor(pool):
    lp, _ = pool.los_direction()
    home_phi = lp[np.arange(len(pool)), pool.home]
    assert np.all(np.abs(home_phi) <= np.radians(60.0))
    assert np.all(pool.range_m < 2000.0)
    p = np.where(pool.valid, np.abs(pool.a) ** 2, 0.0).max(axis=(1, 2))
    assert np.all(rt_pool.PT_MAX_DBM + 10 * np.log10(p) > rt_pool.NOISE_DBM)
    assert np.all(pool.los <= pool.valid)
    assert np.all(pool.los.sum(axis=2) <= 1)


def test_paths_are_sorted_by_delay_and_the_line_of_sight_comes_first(pool):
    tau = np.where(pool.valid, pool.tau, 1.0)
    assert np.all(np.diff(tau, axis=2) >= 0)
    assert np.all(np.diff(pool.valid.astype(int), axis=2) <= 0)       # padding at the end
    los = pool.has_los
    assert np.all(pool.los[..., 0][los])
    d = np.linalg.norm(pool.pos - pool.gnb, axis=1)
    n, s = np.nonzero(los)
    np.testing.assert_allclose(pool.tau[n, s, 0], d[n] / C, rtol=1e-6)
    # co-located sectors: a line of sight is the emitter's earliest path to any sector
    np.testing.assert_allclose(pool.ref_delay()[n], d[n] / C, rtol=1e-6)


def test_the_truth_is_per_sector_the_line_of_sight_else_the_strongest_path(pool):
    t = pool.truth()
    los, path = pool.has_los, pool.has_path
    assert (los & ~path).sum() == 0 and (path & ~los).any() and (~path).any()
    np.testing.assert_allclose(t["phi"][los], t["los_phi"][los])
    np.testing.assert_allclose(t["eps"][los], t["los_eps"][los])
    pp, pe = pool.path_directions()
    np.testing.assert_allclose(pp[..., 0][los], t["los_phi"][los], atol=1e-5)
    np.testing.assert_allclose(pe[..., 0][los], t["los_eps"][los], atol=1e-5)
    nl = path & ~los
    i = pool.strongest()
    sp = np.take_along_axis(pp, i[..., None], axis=2)[..., 0]
    np.testing.assert_allclose(t["phi"][nl], sp[nl])
    assert np.isnan(t["phi"][~path]).all() and np.isnan(t["eps"][~path]).all()
    # a sector's frame is its yaw's: the line of sight's azimuths in two sectors differ by 120 degrees
    d = np.degrees(t["los_phi"][:, 0] - t["los_phi"][:, 1])
    ok = np.abs(t["los_phi"][:, 0]) < np.radians(50)
    np.testing.assert_allclose(np.mod(d[ok], 360.0), 120.0, atol=1e-6)


# -- the signal -----------------------------------------------------------------------------------
def test_one_path_is_the_geometric_models_plane_wave():
    """A single path at the time reference: the samples are ``g a(theta) s``, D samples late."""
    rng = np.random.default_rng(3)
    phi, eps, g = np.radians(23.0), np.radians(-4.0), 2.5 * np.exp(0.7j)
    sig = rt_pool.EmitterSignal(np.array([g / 2.5]), np.array([0.0]), np.array([phi]),
                                np.array([eps]), 2.5, 4, 4, FS)
    d = sig.applier.group_delay_samp
    s = rng.standard_normal(sig.history_len + 512) + 1j * rng.standard_normal(sig.history_len + 512)
    sig.prime(s[: sig.history_len])
    h = sig.history_len
    y = np.vstack([sig.block(s[h + k * 256: h + (k + 1) * 256]) for k in range(2)])
    want = g * s[h - d: h - d + 512, None] * steering(phi, eps, 4, 4)[None]
    np.testing.assert_allclose(y, want, atol=1e-12)


def _full_pathset(a_rp: np.ndarray, tau: np.ndarray) -> PathSet:
    n_rx, n_p = a_rp.shape
    shape = (n_rx, 1, n_p)
    spec = {"test": "full"}
    return PathSet(a=a_rp.reshape(shape), tau=np.broadcast_to(tau, shape).copy(),
                   doppler=np.zeros(shape), valid=np.ones(shape, bool),
                   manifest={"schema_version": SCHEMA_VERSION, "carrier_hz": 3.5e9,
                             "delays": ABSOLUTE_DELAYS,
                             "channels": channel_map([("rx", i) for i in range(n_rx)], [("tx", 0)]),
                             "generator": {"name": "test"}, "spec": spec,
                             "spec_hash": spec_hash(spec), "created": "2026-11-29"})


def test_the_paths_then_the_array_equal_the_applier_on_the_full_array(pool):
    """The per-path application equals ChannelApplier on the 16-channel PathSet, for the pool's
    richest multipath links (fractional delays)."""
    rng = np.random.default_rng(4)
    nv = pool.valid.sum(axis=2)
    for flat in np.argsort(-nv.ravel())[:3]:
        i, s = np.unravel_index(flat, nv.shape)
        v = pool.valid[i, s]
        phi, eps = (x[i, s][v] for x in pool.path_directions())
        amp = 1e5
        sig = rt_pool.emitter_signal(pool, int(i), int(s), amp, 4, 4, FS)
        S = steering(phi, eps, 4, 4)                                  # (P, 16)
        ref = ChannelApplier(_full_pathset((pool.a[i, s][v] * amp)[None, :] * S.T,
                                           pool.tau[i, s][v] - pool.ref_delay()[i]), FS)
        for k in range(3):
            x = rng.standard_normal(256) + 1j * rng.standard_normal(256)
            np.testing.assert_allclose(sig.block(x), ref.process(x[None], k * 256).T,
                                       rtol=1e-10, atol=1e-10 * amp)


def test_a_sector_with_no_path_has_no_signal(pool):
    i, s = (int(x[0]) for x in np.nonzero(~pool.has_path))
    assert rt_pool.emitter_signal(pool, i, s, 1.0, 4, 4, FS) is None
    assert pool.element_gain_db(4, 4, FS)[i, s] == -np.inf


def test_a_line_of_sight_emitters_power_is_its_snr(pool):
    """One path: the mean power per element is the per-element SNR the truth log records."""
    nv = pool.valid.sum(axis=2)
    i, s = (int(x[0]) for x in np.nonzero((nv == 1) & pool.has_los))
    g = pool.element_gain_db(4, 4, FS)[i, s]
    assert g == pytest.approx(pool.gain_db()[i, s], abs=1e-9)
    sig = rt_pool.emitter_signal(pool, i, s, 1.0 / np.sqrt(10 ** (g / 10)), 4, 4, FS)
    rng = np.random.default_rng(5)
    x = (rng.standard_normal(200_000) + 1j * rng.standard_normal(200_000)) / np.sqrt(2)
    assert 10 * np.log10(np.mean(np.abs(sig.block(x)) ** 2)) == pytest.approx(0.0, abs=0.05)


def test_a_multipath_emitters_power_is_its_snr(pool):
    """Several paths, some within a sample of each other: the measured mean power per element is the
    element gain, not the paths' power sum."""
    rng = np.random.default_rng(6)
    g, gs = pool.element_gain_db(4, 4, FS), pool.gain_db()
    multi = (pool.valid.sum(axis=2) >= 2)
    diff = np.where(multi, np.abs(g - gs), -1.0)
    i, s = np.unravel_index(int(np.argmax(diff)), diff.shape)
    assert diff[i, s] > 0.5
    sig = rt_pool.emitter_signal(pool, int(i), int(s), 1.0 / np.sqrt(10 ** (g[i, s] / 10)), 4, 4, FS)
    x = (rng.standard_normal(400_000) + 1j * rng.standard_normal(400_000)) / np.sqrt(2)
    sig.prime(x[: sig.history_len])
    p = np.mean(np.abs(sig.block(x[sig.history_len:])) ** 2)
    assert 10 * np.log10(p) == pytest.approx(0.0, abs=0.03)


# -- the mode ---------------------------------------------------------------------------------------
def test_the_site_workload_is_fixed_by_its_seed_and_logs_every_sectors_truth(pool):
    def run():
        w = Workload(timing_workload(seed=7, **SITE))
        return [(re.copy(), im.copy()) for _, re, im in w.blocks(40)], w.finish()

    b1, t1 = run()
    b2, t2 = run()
    assert all(np.array_equal(x[0], y[0]) and np.array_equal(x[1], y[1]) for x, y in zip(b1, b2))
    assert [vars(e) for e in t1] == [vars(e) for e in t2]
    assert b1[0][0].shape == (12, 256, 16)
    assert len(t1) > 15
    truth = pool.truth()
    cfg = WorkloadConfig(**SITE)
    gain = pool.element_gain_db(cfg.n_h, cfg.n_v, cfg.fs)
    assert {e.home for e in t1} == {0, 1, 2}
    for e in t1:
        i, h = e.pool_index, e.home
        assert 0 <= e.channel < 4 and h == pool.home[i]
        assert e.los == bool(truth["los"][i, h]) and e.snr_db == max(e.sector_snr_db)
        np.testing.assert_array_equal(e.sector_phi, truth["phi"][i])
        np.testing.assert_array_equal(e.sector_eps, truth["eps"][i])
        np.testing.assert_allclose(e.sector_snr_db, e.pt_dbm + gain[i] - cfg.noise_dbm)
        assert 5.0 <= e.pt_dbm <= 30.0


def test_an_emitter_reaches_every_sector_of_its_frequency_and_nothing_else():
    """Idle frequencies are noise in all three sectors; a busy one carries its emitter in the home
    sector at its SNR, and the same waveform in its other sectors."""
    w = Workload(timing_workload(seed=2, p_burst=0.0, p_pulse_enter=0.0, **SITE))
    cfg = w.cfg
    seen = 0
    for n, re, im in w.blocks(80):
        x = (re + 1j * im) / cfg.noise_lsb
        for f in range(cfg.n_freq):
            e = next((e for e in w.truth if e.channel == f and e.on_at(n)), None)
            for s in range(3):
                p = 10 * np.log10(np.mean(np.abs(x[cfg.stream(s, f)]) ** 2))
                if e is None or e.sector_snr_db[s] < -25:
                    assert abs(p) < 0.5
                elif e.sector_snr_db[s] > 15:
                    assert p == pytest.approx(10 * np.log10(1 + 10 ** (e.sector_snr_db[s] / 10)), abs=1.5)
            strong = [s for s in range(3) if e is not None and e.sector_snr_db[s] > 10]
            if len(strong) >= 2:
                a, b = (x[cfg.stream(s, f)][:, 0] for s in strong[:2])
                rho = abs(np.vdot(a, b)) / np.sqrt(np.vdot(a, a).real * np.vdot(b, b).real)
                assert rho > 0.5               # one waveform, two sectors (multipath decorrelates some)
                seen += 1
    assert seen > 0


def test_one_sector_draws_only_its_own_positions(pool):
    cfg = timing_workload(mode="rt", seed=3)
    rng = np.random.default_rng(0)
    assert {place_emitter(rng, cfg)["home"] for _ in range(300)} == {0}
    with pytest.raises(ValueError, match="rt mode"):
        Workload(timing_workload(n_sect=3, C=12))


def test_the_accuracy_twin_draws_the_best_sectors_snr_uniformly():
    cfg = accuracy_workload(**SITE)
    assert cfg.mode == "rt" and cfg.rt_power == "snr"
    rng = np.random.default_rng(0)
    snr = np.array([place_emitter(rng, cfg)["snr_db"] for _ in range(4000)])
    assert snr.min() >= -20 and snr.max() <= 30
    assert abs(np.mean(snr) - 5.0) < 0.6


# -- the metric -------------------------------------------------------------------------------------
def _emitter(**kw):
    base = dict(channel=1, start=10, end=15, phi=0.0, eps=0.0, snr_db=10.0, home=0)
    return Emitter(**{**base, **kw})


def _arrival(gcfg, stream, block, phi, eps):
    ip, ie = grid_cell(phi, eps, gcfg)
    ell = int(np.clip(ip, 0, gcfg.L_phi - 1)) * gcfg.L_eps + int(np.clip(ie, 0, gcfg.L_eps - 1))
    g = AoaGolden(gcfg)
    return Decision(stream, block, "arrival", ell, float(g.grid_phi[ell]), float(g.grid_eps[ell]))


def test_an_emitter_is_detected_when_correct_in_any_sector_and_side_lobes_do_not_count():
    wcfg, gcfg = WorkloadConfig(**SITE), GoldenConfig(C=12)
    e = _emitter(phi=np.radians(20), eps=np.radians(-3),
                 sector_phi=(np.radians(20), np.radians(-100), np.radians(140)),
                 sector_eps=(np.radians(-3),) * 3, sector_snr_db=(10.0, -5.0, -np.inf))
    # a side-lobe arrival in sector 1 points at its grid's edge: not correct
    side = _arrival(gcfg, wcfg.stream(1, 1), 11, np.radians(-100), np.radians(-3))
    s = score_sectors([side], [e], 20, wcfg, gcfg)
    assert s.missed == 1 and s.detected == 0 and s.false_alarms == 0
    assert s.stream_pairs == [(0, 0), (0, 1)] and s.stream_detected == [False, True]
    # the home sector one cell off is correct, and the delay is its block's
    home = _arrival(gcfg, wcfg.stream(0, 1), 12, np.radians(20 + 3.75), np.radians(-3))
    s = score_sectors([side, home], [e], 20, wcfg, gcfg)
    assert s.detected == 1 and s.detected_sector == [0] and s.detect_delay_blocks == [2]
    assert s.angle_err_deg[0] < 5
    # two cells off is not
    far = _arrival(gcfg, wcfg.stream(0, 1), 12, np.radians(20 + 2 * 3.75 + 0.1), np.radians(-3))
    assert score_sectors([far], [e], 20, wcfg, gcfg).detected == 0
    # an arrival on another frequency is a false alarm; one before the emitter, too
    fa = _arrival(gcfg, wcfg.stream(0, 2), 12, np.radians(20), np.radians(-3))
    early = _arrival(gcfg, wcfg.stream(0, 1), 9, np.radians(20), np.radians(-3))
    assert score_sectors([fa, early], [e], 20, wcfg, gcfg).false_alarms == 2


def test_at_a_sector_boundary_either_sector_can_be_correct():
    """An emitter 1 degree past sector 0's edge (61 degrees) is -59 in sector 1: both grids' edge cells
    are within a cell of it."""
    wcfg, gcfg = WorkloadConfig(**SITE), GoldenConfig(C=12)
    e = _emitter(sector_phi=(np.radians(61), np.radians(-59), np.radians(181)),
                 sector_eps=(np.radians(-2),) * 3, sector_snr_db=(5.0, 5.0, -30.0))
    for sec, phi in ((0, 61), (1, -59)):
        d = _arrival(gcfg, wcfg.stream(sec, 1), 11, np.radians(phi), np.radians(-2))
        assert score_sectors([d], [e], 20, wcfg, gcfg).detected_sector == [sec]


def test_the_golden_on_the_site_detects_in_the_home_sector():
    """The fixed-point golden on 300 blocks of the site: nearly every emitter detected, first in its
    home sector, at the angular accuracy of the free-space model; and the stream loss of a run against
    itself is zero."""
    wcfg = timing_workload(seed=1, **SITE)
    w = Workload(wcfg)
    blocks = list(w.blocks(300))
    g = AoaGolden(GoldenConfig(C=12))
    g.run(blocks)
    s = score_sectors(g.decisions, w.truth, 300, wcfg, g.cfg)
    assert s.emitters > 100 and s.detected / s.emitters > 0.95
    home = [e.home for e in w.truth if e.start < 300]
    assert all(d in (-1, h) for d, h in zip(s.detected_sector, home))
    assert np.median(s.angle_err_deg) < 1.5
    assert stream_loss(s, s) == 0.0


# -- C = 12 in pysim ---------------------------------------------------------------------------------
def test_the_ring_at_twelve_channels_takes_two_words_a_cycle():
    lay = RingLayout(C=12, R=8, n_banks=2, wpc=2)
    assert lay.bank_bits == 512 and lay.slot_words == 6 * 256 and lay.bank_words == 12_288
    assert lay.mem_words == 16_384 and lay.bank_bytes == 16_384 * 64
    assert lay.chan_addr(7, 11) + lay.chan_words == lay.bank_words
    assert RingLayout(C=12, R=8, n_banks=4, wpc=2).bank_bits == 256
    with pytest.raises(ValueError, match="power of two"):
        lay.check_t2p()
    with pytest.raises(ValueError, match="divide"):
        RingLayout(C=12, n_banks=8, wpc=2)
    RingLayout(C=8, R=8, n_banks=4).check_t2p()          # v3's ring is unchanged


def test_sector_gating_keeps_the_strongest_sectors_of_each_frequency():
    from examples.aoa_detect.golden import sector_gate

    e = np.array([10, 40, 5, 0,   20, 40, 9, 0,   80, 41, 3, 0])     # 3 sectors x 4 frequencies
    assert sector_gate(e, 3, None).all() and sector_gate(e, 1, 0).all()
    assert list(sector_gate(e, 3, 0)) == [0, 0, 0, 1, 0, 0, 1, 1, 1, 1, 0, 1]
    assert list(sector_gate(e, 3, 1)) == [0, 1, 1, 1, 0, 1, 1, 1, 1, 1, 0, 1]


def test_sector_gating_halves_the_goldens_searches_and_keeps_its_detections():
    wcfg = timing_workload(seed=1, **SITE)
    w = Workload(wcfg)
    blocks = list(w.blocks(300))
    gs = []
    for k in (None, 1):
        g = AoaGolden(GoldenConfig(C=12, n_sect=3, gate_shift=k))
        g.run(blocks)
        gs.append((g, score_sectors(g.decisions, w.truth, 300, wcfg, g.cfg)))
    (g0, s0), (g1, s1) = gs
    assert g1.counts["searches"] < 0.6 * g0.counts["searches"]
    assert s1.emitter_detected == s0.emitter_detected


@pytest.mark.parametrize("n_banks,gate_shift", [(2, None), (4, None), (2, 1)])
def test_the_dut_at_twelve_channels_answers_as_the_golden(n_banks, gate_shift):
    """The whole DUT in pysim at C = 12, two words a cycle, with units to spare on a light site load:
    every job the golden ran, nothing late or dropped, and the same emitters detected."""
    from examples.aoa_detect.study import system_decisions
    from examples.aoa_detect.system import AoaSystem

    wcfg = timing_workload(seed=4, p_on=1 / 32, p_burst=0.0, p_pulse_enter=0.0, **SITE)
    w = Workload(wcfg)
    blocks = list(w.blocks(80))
    g = AoaGolden(GoldenConfig(C=12, n_sect=3, gate_shift=gate_shift))
    g.run(blocks)
    sysm = AoaSystem(golden=AoaGolden(GoldenConfig(C=12, n_sect=3, gate_shift=gate_shift)), n_search=4,
                     n_check=4, A=16, engine="fed",
                     n_banks=n_banks, wpc=2, R=8, catch_up=True, front="shared").run(blocks, tail_blocks=12)
    assert sysm.ctl.counts["late"] == 0 and sysm.cap.counts["dropped"] == 0
    assert sysm.ctl.counts["searches"] == g.counts["searches"] > 10
    ref = score_sectors(g.decisions, w.truth, 80, wcfg, g.cfg)
    got = score_sectors(system_decisions(sysm), w.truth, 80, wcfg, g.cfg)
    assert got.emitter_detected == ref.emitter_detected
    assert stream_loss(ref, got) == 0.0


# -- retraced (Sionna RT) ---------------------------------------------------------------------------
@pytest.mark.sionna
def test_the_committed_pool_is_what_a_fresh_trace_gives(pool):
    """The first batch retraced: its spec hash and every kept position's paths, bit for bit."""
    from examples.data.denver import scenario as sc

    grid = sc.coverage_grid()
    gnb, pos, home = rt_pool.candidates(grid)
    np.testing.assert_array_equal(gnb, pool.gnb)
    rec = rt_pool.trace_batch(gnb, pos[: rt_pool.BATCH])
    assert rec["spec_hash"] == pool.meta["spec_hash"][0]
    with np.load(rt_pool.POOL_FILE) as f:
        cand = f["cand_index"]
    sel = cand < rt_pool.BATCH
    np.testing.assert_array_equal(pos[cand[sel]], pool.pos[sel])
    np.testing.assert_array_equal(home[cand[sel]], pool.home[sel])
    n = int(pool.valid[sel].sum(axis=2).max())
    assert int(rec["valid"][cand[sel]].sum(axis=2).max()) == n
    for k in ("a", "tau", "valid", "los", "k_rx"):
        np.testing.assert_array_equal(rec[k][cand[sel]][:, :, :n], getattr(pool, k)[sel][:, :, :n],
                                      err_msg=k)


@pytest.mark.sionna
def test_an_emitter_alone_in_an_empty_scene_is_the_geometric_model_in_every_sector():
    """One emitter, no buildings: one path to each sector, the line of sight, its direction the
    geometry's and its gain free-space loss plus that sector's tilted element (``element_gain_db`` in
    its frame) plus the UE's dipole pointed at the site (1.76 dBi)."""
    from waveflow.rfenv.sionna_backend import SceneSpec

    from examples.data.denver import scenario as sc

    gnb = np.array([0.0, 0.0, 40.0])
    pos = np.array([[700.0, 250.0, 1.5], [-900.0, 1100.0, 1.5]])
    spec = rt_pool.scene_spec(gnb, pos)
    spec = SceneSpec(scene="empty", frequency_hz=spec.frequency_hz, transmitters=spec.transmitters,
                     receivers=spec.receivers, tx_array=spec.tx_array, rx_array=spec.rx_array,
                     solver=spec.solver)
    rec = sc.trace_links(spec)
    for i, p in enumerate(pos):
        u = (p - gnb) / np.linalg.norm(p - gnb)
        d = np.linalg.norm(p - gnb)
        for s, yaw in enumerate(rt_pool.YAWS):
            assert rec["valid"][s, i].sum() == 1 and rec["los"][s, i, 0]
            np.testing.assert_allclose(rec["k_rx"][s, i, 0], u, atol=1e-6)
            phi, eps = rt_pool.direction(u, yaw)
            want = (-20 * np.log10(4 * np.pi * d / sc.WAVELENGTH)
                    + element_gain_db(phi, eps, np.radians(rt_pool.TILT_DEG)) + 1.76)
            # the model's tilt is a shift in elevation, exact near boresight: off it (the back lobes),
            # the tilted element's pattern differs by a tenth of a dB
            tol = 0.02 if abs(phi) <= np.radians(60) else 0.3
            assert 20 * np.log10(abs(rec["a"][s, i, 0])) == pytest.approx(want, abs=tol)
