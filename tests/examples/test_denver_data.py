"""The shared Denver scene (examples/data/denver): the files are complete, the drop placement and the
channel helpers behave as documented.  None of these need Sionna."""

from __future__ import annotations

import re

import numpy as np
import pytest

from examples.data.denver import channel as ch
from examples.data.denver import scenario as sc


def test_scene_meshes_complete():
    """Every mesh the XML names is present, and no mesh is unreferenced."""
    xml = sc.SCENE_XML.read_text()
    refs = set(re.findall(r'value="meshes/([^"]+\.ply)"', xml))
    on_disk = {p.name for p in (sc.HERE / "meshes").glob("*.ply")}
    assert len(refs) == 2573
    assert refs == on_disk


def _flat_grid(half: float = 2500.0, step: float = 10.0) -> sc.Grid:
    """A flat ground at z = 0 with one block of buildings, centred on the origin."""
    x = np.arange(-half, half, step)
    xgrid, ygrid = np.meshgrid(x, x)
    zmin = np.zeros_like(xgrid)
    zmax = np.zeros_like(xgrid)
    block = (np.abs(xgrid - 300.0) < 100.0) & (np.abs(ygrid) < 100.0)
    zmax[block] = 20.0
    return sc.Grid(xgrid, ygrid, zmin, zmax, (zmax - zmin) > sc.BLDG_TOL)


def test_make_drop_placement():
    grid = _flat_grid()
    d = sc.make_drop(7, grid)
    n = sc.N_SECT * sc.N_UE
    assert d.ue_pos.shape == (n, 3) and d.ue_vel.shape == (n, 3)
    assert np.bincount(d.ue_sector).tolist() == [sc.N_UE] * sc.N_SECT
    assert d.gnb_pos[2] == pytest.approx(sc.GNB_HEIGHT)
    assert np.allclose(d.ue_pos[:, 2], sc.UE_HEIGHT)
    rel = d.ue_pos - d.gnb_pos
    dist = np.linalg.norm(rel, axis=1)
    assert np.all((dist > sc.DIST_RANGE[0]) & (dist < sc.DIST_RANGE[1]))
    # Each UE inside its sector's 120-degree wedge.
    ang = np.arctan2(rel[:, 1], rel[:, 0])
    off = np.angle(np.exp(1j * (ang - d.yaws[d.ue_sector])))
    assert np.all(np.abs(off) < sc.RX_BEAMWIDTH / 2.0)
    # Never on a building.
    on_bldg = (np.abs(d.ue_pos[:, 0] - 300.0) < 100.0) & (
        np.abs(d.ue_pos[:, 1]) < 100.0
    )
    assert not on_bldg.any()
    speed = np.linalg.norm(d.ue_vel, axis=1)
    assert np.all(speed <= sc.SPEED_RANGE[1])
    assert np.allclose(d.positions(1), d.ue_pos + d.ue_vel * sc.T_LT)


def test_make_drop_fixed_by_seed():
    grid = _flat_grid()
    a, b, c = sc.make_drop(3, grid), sc.make_drop(3, grid), sc.make_drop(4, grid)
    assert np.array_equal(a.ue_pos, b.ue_pos) and np.array_equal(a.ue_vel, b.ue_vel)
    assert not np.array_equal(a.ue_pos, c.ue_pos)


def _synthetic_drop(rng: np.random.Generator, n_sect=3, n_ue=4, n_path=5) -> dict:
    shape = (n_sect, n_ue, n_path)
    k = rng.standard_normal(shape + (3,))
    k /= np.linalg.norm(k, axis=-1, keepdims=True)
    valid = rng.random(shape) > 0.3
    return {
        "yaws": 2.0 * np.pi * np.arange(n_sect) / n_sect,
        "a0": rng.standard_normal(shape) + 1j * rng.standard_normal(shape),
        "tau0": rng.uniform(1e-7, 5e-6, shape),
        "valid0": valid,
        "k_rx0": k,
    }


def test_channel_matches_direct_sum(monkeypatch):
    """H[s, ant, u, f] = sum_p a exp(j 2pi/lambda r.k) exp(-j 2pi f tau) over the valid paths."""
    rng = np.random.default_rng(0)
    drop = _synthetic_drop(rng)
    n = 2
    r = rng.uniform(-0.1, 0.1, (3, n * n))
    monkeypatch.setattr(ch, "element_positions", lambda n_, yaw: r)
    f = np.array([-1e6, 0.0, 2e6])
    h = ch.channel(drop, 0, n, freqs=f)
    assert h.shape == (3, n * n, 4, f.size)
    s, ant, u, fi = 1, 3, 2, 2
    p = drop["valid0"][s, u]
    ref = np.sum(
        drop["a0"][s, u, p]
        * np.exp(2j * np.pi / sc.WAVELENGTH * (drop["k_rx0"][s, u, p] @ r[:, ant]))
        * np.exp(-2j * np.pi * f[fi] * drop["tau0"][s, u, p])
    )
    assert h[s, ant, u, fi] == pytest.approx(ref)


def test_band_frequencies():
    assert ch.band_frequencies("1.44MHz").size == ch.N_RB
    f = ch.band_frequencies("100MHz")
    assert f.size == 66 and f[-1] - f[0] == pytest.approx(792 * ch.SCS)
    with pytest.raises(ValueError):
        ch.band_frequencies("20MHz")


def test_power_control():
    """The strongest sector serves; weak UEs are out; the rest land at min(SNR max, upper)."""
    gains_db = np.array([-80.0, -120.0, -200.0])  # strong, mid, outage
    h = np.zeros((2, 1, 3, 1), complex)
    h[1, 0, :, 0] = 10.0 ** (gains_db / 20.0)
    h[0, 0, :, 0] = 0.5 * h[1, 0, :, 0]
    target = (-6.0, 14.0)
    pc = ch.power_control(h, target)
    assert pc.gnb_idx.tolist() == [1, 1, -1]
    assert pc.iconn.tolist() == [0, 1]
    snr = 10 * np.log10((np.abs(ch.scaled(h, pc)[1, 0, :2, 0]) ** 2))
    snr_max = ch.PTX_MAX_DBM + gains_db[:2] - ch.NOISE_FLOOR_DBM
    assert snr == pytest.approx(np.minimum(snr_max, target[1]))
    assert pc.scale[2] == 0.0
