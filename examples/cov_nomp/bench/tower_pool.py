"""Persistent interferers: elevated transmitters (masts) traced to our site, in each scene.

The persistent part of the interference is base-station-like: another gNB's downlink landing in our uplink
(dynamic TDD, a misaligned operator, atmospheric ducting) or another system on a mast. What sets it apart
from the neighbour UEs is the geometry -- elevated, fixed, often line of sight between masts -- and time:
it lasts hundreds of slots. This traces the geometry: candidate positions on the scene's coverage grid
(outside buildings, in a sector's wedge), raised TOWER_HEIGHT above the ground, traced to the site's three
sector elements with the scene's solver (rt_pool's method; the 4 x 4 array applied afterwards). Time and
power are the workload's (workload.persistent_schedule).

    python -m examples.cov_nomp.bench.tower_pool [--scene=denver|munich] [--per_sector=100] [--threads=2]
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
from examples.cov_nomp.bench import munich_pool as mp  # noqa: E402
from examples.data.denver import scenario as sc  # noqa: E402

HERE = Path(__file__).resolve().parent
TOWER_HEIGHT = 25.0                  #: a mast above the ground at the candidate's grid point (m)
#: Masts are farther than UEs: 300 m to 2 km in Denver; Munich's scene is about 1.5 x 1.2 km.
DIST_RANGE = {"denver": (300.0, 2000.0), "munich": (150.0, 700.0)}
BATCH = {"denver": 100, "munich": 20}


def pool_file(scene: str) -> Path:
    return HERE / "data" / f"{scene}_towers.npz"


def build(scene: str = "denver", per_sector: int = 100, threads: int = 2) -> Path:
    import drjit as dr
    from waveflow.rfenv.sionna_backend import import_sionna, versions

    import_sionna()
    dr.set_thread_count(threads)
    t0 = time.time()
    if scene == "munich":
        xml, solver = mp.munich_xml(), mp.SOLVER
        sc.GNB_HEIGHT = mp.GNB_HEIGHT
    else:
        xml, solver = sc.SCENE_XML, sc.SOLVER
    sc.DIST_RANGE, sc.UE_HEIGHT = DIST_RANGE[scene], TOWER_HEIGHT
    grid = sc.coverage_grid(xml)
    gnb, pos, home = rp.candidates(grid, per_sector, seed=7)
    recs = []
    for i in range(0, pos.shape[0], BATCH[scene]):
        spec = replace(rp.scene_spec(gnb, pos[i:i + BATCH[scene]], xml), solver=solver)
        rec = sc.trace_links(spec)
        rec = {k: (np.swapaxes(v, 0, 1) if k != "spec_hash" else v) for k, v in rec.items()}
        pw = np.where(rec["valid"], np.abs(rec["a"]) ** 2, -1.0)
        top = np.sort(np.argsort(-pw, axis=-1)[..., :mp.MAX_KEEP], axis=-1)
        rec = {k: (np.take_along_axis(v, top if v.ndim == 3 else top[..., None], axis=2) if k != "spec_hash" else v)
               for k, v in rec.items()}
        recs.append(rec)
        print(f"  batch {i // BATCH[scene] + 1}/{-(-pos.shape[0] // BATCH[scene])}: {time.time() - t0:.0f} s", flush=True)
    p = max(r["a"].shape[2] for r in recs)
    cat = {k: np.concatenate([rp._pad(r[k], p, 0) for r in recs]) for k in ("a", "tau", "valid", "los", "k_rx")}
    keep = np.flatnonzero(cat["valid"].any(axis=(1, 2)))       # power is the workload's: any path will do
    p_keep = int(cat["valid"][keep].sum(axis=2).max())
    arrays = {"gnb": gnb, "yaws": np.array(rp.YAWS), "pos": pos[keep], "home": home[keep], "cand_index": keep}
    for k in ("a", "tau", "valid", "los", "k_rx"):
        arrays[k] = cat[k][keep][:, :, :p_keep]
    out = pool_file(scene)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, **arrays)
    meta = {"scene": scene, "tower_height": TOWER_HEIGHT, "dist_range": DIST_RANGE[scene],
            "gnb_height": sc.GNB_HEIGHT, "candidates": int(pos.shape[0]), "per_sector": per_sector,
            "kept": int(keep.size), "max_paths": p_keep, "max_keep": mp.MAX_KEEP,
            "solver": {k: getattr(solver, k) for k in solver.__dataclass_fields__},
            "versions": versions(), "trace_seconds": round(time.time() - t0, 1), "threads": threads}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1) + "\n")
    return out


if __name__ == "__main__":
    args = dict(a.lstrip("-").split("=") for a in sys.argv[1:])
    print("wrote", build(args.get("scene", "denver"), int(args.get("per_sector", 100)), int(args.get("threads", 2))))
