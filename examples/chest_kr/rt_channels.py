"""rt_channels.py -- ray-traced channels for the channel estimator (step C2, brief.md), from Sionna RT.

Two of Sionna RT's built-in scenes: ``simple_street_canyon`` (a street between buildings, a small cell)
and ``munich`` (a city centre, a macro cell).  In each, a base station with a 4-element array (half a
wavelength apart) sits above the roofs near the middle, and 8 users at street level transmit to it, at
3.5 GHz.  Each user is a column of the channel file (``[4 antennas, 8 users, paths]``); the workload
takes one user a slot.

The users are dropped at random (seeded) where the sky is open above them -- a ray cast straight up
from 1.5 m hits nothing -- so none stands inside a building, between 30 and 250 m from the base station.

The channel files are committed under ``data/``: everything else needs only numpy.  Retrace them (and
redraw the drops) with ``python -m examples.chest_kr.rt_channels``, which needs ``pip install -e
".[sionna]"``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from waveflow.rfenv.cache import load_or_trace
from waveflow.rfenv.paths import PathSet
from waveflow.rfenv.sionna_backend import ArraySpec, DeviceSpec, SceneSpec, SolverSpec

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
CARRIER_HZ = 3.5e9
N_UE = 8
UE_HEIGHT = 1.5
#: The scenes and where the base station looks for a roof near: (scene, (x, y) of the site, mast height
#: above the roof in m, user distance range in m).
ENVIRONMENTS = {
    "street_canyon": ("simple_street_canyon", (-30.0, 0.0), 5.0, (30.0, 90.0)),
    "munich": ("munich", (0.0, 0.0), 10.0, (30.0, 250.0)),
}


def _drops_file(env: str) -> Path:
    return DATA / f"{env}_drops.json"


def spec(env: str) -> SceneSpec:
    """The scene specification of *env*, from its committed drops."""
    scene = ENVIRONMENTS[env][0]
    d = json.loads(_drops_file(env).read_text())
    return SceneSpec(
        scene=scene,
        frequency_hz=CARRIER_HZ,
        transmitters=tuple(DeviceSpec(f"ue{i}", tuple(p)) for i, p in enumerate(d["ues"])),
        receivers=(DeviceSpec("gnb", tuple(d["gnb"]), look_at=tuple(d["ues"][0][:2]) + (UE_HEIGHT,)),),
        rx_array=ArraySpec(num_rows=1, num_cols=4),
        solver=SolverSpec(max_depth=4, diffraction=True, edge_diffraction=True),
    )


def channel(env: str) -> PathSet:
    """The committed channel file of *env*, checked against its specification, never traced here."""
    return load_or_trace(spec(env), DATA / env, retrace="never")


def draw_drops(env: str, seed: int = 0) -> dict:
    """Place the base station on the roof nearest its site and *N_UE* users under open sky (needs
    Sionna RT)."""
    from waveflow.rfenv.sionna_backend import import_sionna

    rt, mi = import_sionna()
    scene_name, (sx, sy), mast, (rmin, rmax) = ENVIRONMENTS[env]
    scene = rt.load_scene(getattr(rt.scene, scene_name))
    top = float(scene.mi_scene.bbox().max.z) + 10.0

    def ground_up(x, y):
        """The height of the first surface above (x, y, 1.5) looking up, or None if the sky is open."""
        si = scene.mi_scene.ray_intersect(mi.Ray3f(mi.Point3f(x, y, UE_HEIGHT), mi.Vector3f(0, 0, 1)))
        return float(si.t[0]) if bool(si.is_valid()[0]) else None

    def roof(x, y):
        si = scene.mi_scene.ray_intersect(mi.Ray3f(mi.Point3f(x, y, top), mi.Vector3f(0, 0, -1)))
        return top - float(si.t[0]) if bool(si.is_valid()[0]) else 0.0

    gnb = (sx, sy, roof(sx, sy) + mast)
    rng = np.random.default_rng(seed)
    ues: list[list[float]] = []
    while len(ues) < N_UE:
        r, th = rng.uniform(rmin, rmax), rng.uniform(0, 2 * np.pi)
        x, y = float(sx + r * np.cos(th)), float(sy + r * np.sin(th))
        if ground_up(x, y) is None and roof(x, y) < 0.5:
            ues.append([round(float(x), 2), round(float(y), 2), UE_HEIGHT])
    return {"scene": scene_name, "seed": seed, "gnb": [round(float(v), 2) for v in gnb], "ues": ues}


def retrace(env: str, seed: int = 0) -> PathSet:
    DATA.mkdir(exist_ok=True)
    _drops_file(env).write_text(json.dumps(draw_drops(env, seed), indent=1) + "\n")
    return load_or_trace(spec(env), DATA / env, retrace="always")


if __name__ == "__main__":
    for env in ENVIRONMENTS:
        ps = retrace(env)
        n_valid = ps.valid[0].sum(axis=-1)
        print(f"{env}: {ps.a.shape}, paths per user {n_valid.tolist()}")
