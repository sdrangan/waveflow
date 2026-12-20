"""Stage 2 of plans/nco_cordic.md, without Vitis: the C++ core (``wf_nco.h``) against the Python model,
bit for bit, compiled with g++ on AMD's ``ap_fixed`` headers.

Where the headers come from: ``WAVEFLOW_AP_TYPES`` (a checkout of the open-source
github.com/Xilinx/HLS_arbitrary_Precision_Types, its ``include/``), else the Vitis install's include
directory. Neither present: the test skips, saying so. Vitis csim of the whole kernels is the lab's
(``-m vitis``); this checks the arithmetic, which is where a golden and a body drift apart.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from waveflow.build.build import BuildConfig, BuildDag
from waveflow.build.streamutils import ArithUtilsStep, StreamUtilsStep
from waveflow.dsp.nco import model as m
from waveflow.dsp.nco.hls import NcoBodyStep, NcoCfgStep
from waveflow.dsp.nco.hw import angle_field, sample_field
from waveflow.hw.arrayutils import ArrayUtilsStep
from waveflow.utils import complexutils as cx

HERE = Path(__file__).resolve().parent
MOCK = HERE / "cpp_mock"


def _ap_include() -> Path | None:
    env = os.environ.get("WAVEFLOW_AP_TYPES")
    if env and (Path(env) / "ap_fixed.h").exists():
        return Path(env)
    from waveflow.toolchain.toolchain import find_vitis_include_dir
    inc = find_vitis_include_dir()
    return inc if inc and (Path(inc) / "ap_fixed.h").exists() else None


AP = _ap_include()
pytestmark = pytest.mark.skipif(AP is None or shutil.which("g++") is None,
                                reason="no ap_fixed headers (set WAVEFLOW_AP_TYPES) or no g++")

CFGS = {
    "cordic": m.NcoConfig(),
    "lut_mult": m.NcoConfig(sincos=m.SinCosConfig(impl="lut"), datapath="multiply"),
    "nocomp_shift": m.NcoConfig(gain_comp=False, shift=-1),
    "narrow": m.NcoConfig(sincos=m.SinCosConfig(wa=14, n_iter=12, out_fmt=m.Format(12, 1, True, m.QMode.AP_RND,
                                                                                m.OMode.AP_SAT)),
                          data_fmt=m.Format(12, 1), out_fmt=m.Format(14, 2, True, m.QMode.AP_RND, m.OMode.AP_SAT),
                          shift=1),
    "lut_narrow": m.NcoConfig(sincos=m.SinCosConfig(impl="lut", wa=14, lut_addr=8), datapath="multiply"),
}


def _sweep_cfg(i: int) -> m.NcoConfig:
    from waveflow.dsp.nco.calib import RESOURCE_FIT, block

    return block(RESOURCE_FIT[i])[0].nco_config()


#: The resource sweep's corners (``waveflow.dsp.nco.calib.RESOURCE_FIT``): the widest and narrowest
#: widths, the deepest and shallowest tables, the most iterations, gain compensation off.
for _i in (0, 2, 8, 11, 14, 20, 23):
    CFGS[f"sweep{_i}"] = _sweep_cfg(_i)


def _build(tmp: Path, name: str, cfg: m.NcoConfig) -> Path:
    dag = BuildDag()
    dag.add(StreamUtilsStep(output_dir="include"))
    dag.add(ArithUtilsStep(output_dir="include"))
    dag.add(NcoBodyStep(output_dir="include"))
    for t in dict.fromkeys([angle_field(cfg.sincos.wa), sample_field(cfg.sincos.out_fmt), sample_field(cfg.out_fmt),
                            sample_field(cfg.data_fmt)]):
        dag.add(ArrayUtilsStep(t, [64]))
    dag.add(NcoCfgStep(cfg, name, 1, output_dir="include"))
    res = dag.run(BuildConfig(root_dir=tmp, params={}), force=True)
    assert all(r.success for r in res.values()), {k: r.success for k, r in res.items()}
    exe = tmp / f"chk_{name}"
    subprocess.run(["g++", "-std=c++17", "-O1", "-w", f"-DCFG={name}", f'-DCFG_HEADER="{name}.h"',
                    "-I", str(tmp / "include"), "-I", str(AP), "-I", str(MOCK),
                    str(HERE / "cpp" / "core_check.cpp"), "-o", str(exe)], check=True)
    return exe


def _run(exe: Path, lines: list[str]) -> np.ndarray:
    out = subprocess.run([str(exe)], input="\n".join(lines), capture_output=True, text=True, check=True)
    return np.array(out.stdout.split(), dtype=np.int64).reshape(-1, 2)


def _signed(v: np.ndarray, w: int) -> np.ndarray:
    return np.where(v >= (1 << (w - 1)), v - (1 << w), v)


@pytest.mark.parametrize("name", list(CFGS))
def test_sincos_bit_exact(tmp_path, name):
    """Every angle at wa = 14, every 7th at wa = 18: (cos, sin) as the model's, bit for bit."""
    cfg = CFGS[name]
    exe = _build(tmp_path, name, cfg)
    wa = cfg.sincos.wa
    ang = np.arange(0, 1 << wa, 1 if wa <= 14 else 7, dtype=np.uint64)
    got = _run(exe, [f"s {a}" for a in ang])
    c, s = m.sincos(ang, cfg.sincos)
    w = cfg.sincos.out_fmt.W
    assert np.array_equal(_signed(got[:, 0], w), c) and np.array_equal(_signed(got[:, 1], w), s)


@pytest.mark.parametrize("name", list(CFGS))
def test_rotate_bit_exact(tmp_path, name):
    """The mixer on 20 000 random full-scale samples along a phase ramp: as ``model.rotate``."""
    cfg = CFGS[name]
    exe = _build(tmp_path, name, cfg)
    n, rng = 20000, np.random.default_rng(5)
    dfmt = cfg.data_fmt
    lim = 1 << (dfmt.W - 1)
    re, im = rng.integers(-lim, lim, n), rng.integers(-lim, lim, n)
    p0, dp = 0x12345678, 0x9E3779B9
    ph, _ = m.phase_acc(p0, dp, n, cfg.wp)
    ang = m.phase_to_angle(ph, cfg.wp, cfg.sincos.wa)
    mask = (1 << dfmt.W) - 1
    got = _run(exe, [f"r {a} {r & mask} {i & mask}" for a, r, i in zip(ang, re, im)])
    want, _ = m.rotate(cx.make_complex(re, im, dfmt), p0, dp, cfg)
    w = cfg.out_fmt.W
    assert np.array_equal(_signed(got[:, 0], w), cx.re_of(want))
    assert np.array_equal(_signed(got[:, 1], w), cx.im_of(want))
