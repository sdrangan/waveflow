"""A rich-multipath emitter pool: Sionna RT's Munich scene, traced like the Denver pool but with a fuller solver.

The geometry and the method are examples/aoa_detect/rt_pool.py's (a site 40 m above the grid point nearest
the scene's origin, three sectors at yaws 0, 120 and 240 degrees with one tilted tr38901 element each,
candidate positions on the 10 m coverage grid 100 m to 2 km away, outside buildings, in each sector's wedge;
every path kept with its amplitude, delay and arrival direction; the 4 x 4 array applied afterwards). What
differs: the scene (dense city blocks), positions 50 to 500 m away, and the
solver -- depth 5, specular reflection, refraction, and edge diffraction (Sionna's deterministic solver
traces no diffuse reflection) -- so most positions see many paths from many directions. Each position keeps
its MAX_KEEP strongest paths per sector.

    python -m examples.cov_nomp.bench.munich_pool [--per_sector=400] [--threads=2]   # writes data/munich_pool.npz
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from examples.aoa_detect import rt_pool as rp  # noqa: E402
from examples.data.denver import scenario as sc  # noqa: E402

HERE = Path(__file__).resolve().parent
POOL_FILE = HERE / "data" / "munich_pool.npz"
MAX_KEEP = 24
BATCH = 20                           #: transmitters a trace (memory: depth 5 with diffraction is heavy)
SOLVER = replace(sc.SOLVER, max_depth=5, diffraction=True, edge_diffraction=True,
                 samples_per_src=100_000, max_num_paths_per_src=400)
#: The Munich scene is about 1.5 x 1.2 km of dense blocks (buildings to 97 m): a 40 m site on the street
#: at the scene's origin, and positions 50 to 500 m away, keep the emitters among the buildings.
GNB_HEIGHT = 40.0
DIST_RANGE = (50.0, 500.0)


def munich_xml() -> Path:
    import sionna.rt.scene as s
    return Path(s.munich)


def scene_spec(gnb, pos, scene_xml):
    spec = rp.scene_spec(gnb, pos, scene_xml)
    return replace(spec, solver=SOLVER)


def build(per_sector: int = 400, threads: int = 2, out: Path = POOL_FILE) -> Path:
    import drjit as dr
    from waveflow.rfenv.sionna_backend import import_sionna, versions

    import_sionna()
    dr.set_thread_count(threads)
    sc.GNB_HEIGHT, sc.DIST_RANGE = GNB_HEIGHT, DIST_RANGE
    xml = munich_xml()
    t0 = time.time()
    grid = sc.coverage_grid(xml)
    gnb, pos, home = rp.candidates(grid, per_sector)
    recs = []
    for i in range(0, pos.shape[0], BATCH):
        rec = sc.trace_links(scene_spec(gnb, pos[i:i + BATCH], xml))
        rec = {k: (np.swapaxes(v, 0, 1) if k != "spec_hash" else v) for k, v in rec.items()}
        # keep the strongest MAX_KEEP paths per position and sector, by delay order within them
        pw = np.where(rec["valid"], np.abs(rec["a"]) ** 2, -1.0)
        top = np.sort(np.argsort(-pw, axis=-1)[..., :MAX_KEEP], axis=-1)
        rec = {k: (np.take_along_axis(v, top if v.ndim == 3 else top[..., None], axis=2) if k != "spec_hash" else v)
               for k, v in rec.items()}
        recs.append(rec)
        print(f"  batch {i // BATCH + 1}/{-(-pos.shape[0] // BATCH)}: {time.time() - t0:.0f} s", flush=True)
    p = max(r["a"].shape[2] for r in recs)
    cat = {k: np.concatenate([rp._pad(r[k], p, 0) for r in recs]) for k in ("a", "tau", "valid", "los", "k_rx")}
    gain = np.where(cat["valid"], np.abs(cat["a"]) ** 2, 0.0).max(axis=2)
    no_path = ~cat["valid"].any(axis=(1, 2))
    above = (rp.PT_MAX_DBM + 10.0 * np.log10(np.maximum(gain.max(axis=1), 1e-300)) > rp.NOISE_DBM) & ~no_path
    keep = np.flatnonzero(above)
    p_keep = int(cat["valid"][keep].sum(axis=2).max())
    arrays = {"gnb": gnb, "yaws": np.array(rp.YAWS), "pos": pos[keep], "home": home[keep], "cand_index": keep}
    for k in ("a", "tau", "valid", "los", "k_rx"):
        arrays[k] = cat[k][keep][:, :, :p_keep]
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **arrays)
    meta = {"scene": "sionna.rt.scene.munich", "solver": {k: getattr(SOLVER, k) for k in SOLVER.__dataclass_fields__},
            "max_keep": MAX_KEEP, "gnb_height": GNB_HEIGHT, "dist_range": DIST_RANGE, "candidates": int(pos.shape[0]), "batch": BATCH, "per_sector": per_sector,
            "kept": int(keep.size), "no_path": int(no_path.sum()), "max_paths": p_keep,
            "versions": versions(), "trace_seconds": round(time.time() - t0, 1), "threads": threads}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1) + "\n")
    return out


def stats(path: Path = POOL_FILE, sector: int = 0) -> dict:
    """The same statistics as the Denver pool's, from the home sector."""
    pool = rp.load(str(path))
    h = pool.home == sector
    v = pool.valid[h, sector]
    pw = np.where(v, np.abs(pool.a[h, sector]) ** 2, 0)
    share = pw.max(1) / np.maximum(pw.sum(1), 1e-300)
    tau = np.where(v, pool.tau[h, sector], np.nan)
    ds = np.nanmax(tau, 1) - np.nanmin(tau, 1)
    # paths within 10 dB of the strongest, and the spread of their azimuths
    phi, eps = pool.path_directions()
    strong = v & (pw >= 0.1 * pw.max(1, keepdims=True))
    az = np.where(strong, np.rad2deg(phi[h, sector]), np.nan)
    return dict(positions=int(h.sum()), los=float(pool.los[h, sector].any(1).mean()),
                paths_median=float(np.median(v.sum(1))),
                within_10db_median=float(np.median(strong.sum(1))),
                strongest_share_p10_p50=np.percentile(share, [10, 50]).round(2).tolist(),
                delay_spread_ns_p50_p90=np.round(np.nanpercentile(ds, [50, 90]) * 1e9).tolist(),
                az_spread_deg_p50_p90=np.round(np.nanpercentile(np.nanmax(az, 1) - np.nanmin(az, 1), [50, 90])).tolist())


if __name__ == "__main__":
    args = sys.argv[1:]
    per = int(next((a.split("=")[1] for a in args if a.startswith("--per_sector=")), 400))
    thr = int(next((a.split("=")[1] for a in args if a.startswith("--threads=")), 2))
    if "--stats" not in args:
        print("wrote", build(per, thr))
    print("Munich:", stats())
    print("Denver:", stats(rp.POOL_FILE))
