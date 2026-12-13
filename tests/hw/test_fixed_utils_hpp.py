"""fixed_utils.hpp -- host-compile check of ``fixed_utils::shift<N>`` against its Python twin.

``fixed_utils::shift<N>`` scales a real ``ap_fixed`` / ``ap_ufixed`` by ``2^N`` by moving the
binary point (``fixputils.shift``): the stored bits are kept, the type becomes ``<W, I + N>``.
This compiles a program against the real Vitis ``ap_fixed`` headers with a host C++ compiler (no
Vitis run): ``static_assert``s pin the result type to ``shift_format``, and the values it prints
are compared with ``fixputils.shift`` on the same stored integers.  Skipped when no compiler or
no Vitis include dir is found.
"""
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

from tests.hw.test_arrayutils_datalist_elem import _mingw
from waveflow.toolchain.toolchain import find_vitis_include_dir
from waveflow.utils import fixputils as fp

_HEADER_DIR = Path(__file__).resolve().parents[2] / "waveflow" / "build"

_PROGRAM = r"""
#include "fixed_utils.hpp"
#include <cstdio>
#include <fstream>
#include <type_traits>

typedef ap_fixed<12, 3, AP_RND, AP_SAT> S;     // a signed value, non-default modes kept
typedef ap_ufixed<10, 2> U;

static_assert(decltype(fixed_utils::shift<-3>(S()))::width == 12, "W kept");
static_assert(decltype(fixed_utils::shift<-3>(S()))::iwidth == 0, "I - 3");
static_assert(decltype(fixed_utils::shift<4>(S()))::iwidth == 7, "I + 4");
static_assert(std::is_same<decltype(fixed_utils::shift<2>(U())), ap_ufixed<10, 4> >::value,
              "unsigned stays unsigned, I + 2");
static_assert(std::is_same<decltype(fixed_utils::shift<-3>(S())),
                           ap_fixed<12, 0, AP_RND, AP_SAT> >::value, "the modes are kept");

int main(int argc, char** argv) {
    std::ifstream f(argv[1]);
    long long s;
    while (f >> s) {
        S x = streamutils::bits_to_fixed<S>(ap_uint<12>((unsigned long long)s));
        // the value of x / 8 and x * 16 (exact in double), and the stored bits of x / 8
        std::printf("%.17g %.17g %lld\n", fixed_utils::shift<-3>(x).to_double(),
                    fixed_utils::shift<4>(x).to_double(),
                    (long long)streamutils::fixed_to_bits(fixed_utils::shift<-3>(x)).to_uint64());
    }
    U u = 3.25;
    return fixed_utils::shift<2>(u).to_double() == 13.0 ? 0 : 1;
}
"""


def test_fixed_utils_shift_matches_fixputils(tmp_path):
    gxx, vitis_inc = _mingw(), find_vitis_include_dir()
    if gxx is None or vitis_inc is None:
        pytest.skip("needs a host C++ compiler and the Vitis include dir (ap_fixed.h)")
    src, exe = tmp_path / "fu_check.cpp", tmp_path / "fu_check.exe"
    src.write_text(_PROGRAM, encoding="utf-8")
    env = dict(os.environ, PATH=f"{Path(gxx).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    cp = subprocess.run([str(gxx), "-std=c++17", f"-I{_HEADER_DIR}", f"-I{vitis_inc}", str(src),
                         "-o", str(exe)], capture_output=True, text=True, env=env)
    assert cp.returncode == 0, f"fixed_utils.hpp failed to compile:\n{cp.stderr}"

    fmt = fp.Format(12, 3, q_mode=fp.QMode.AP_RND, o_mode=fp.OMode.AP_SAT)
    stored = np.concatenate([[-2048, -1, 0, 1, 2047], np.random.default_rng(0).integers(-2048, 2048, 64)])
    vec = tmp_path / "in.txt"
    vec.write_text("\n".join(str(int(s)) for s in stored), encoding="utf-8")
    run = subprocess.run([str(exe), str(vec)], capture_output=True, text=True, env=env)
    assert run.returncode == 0, f"the unsigned shift's value is wrong:\n{run.stdout}\n{run.stderr}"
    got = np.array([[float(v) for v in ln.split()] for ln in run.stdout.splitlines()])

    down, fd = fp.shift(stored, fmt, -3)
    up, fu = fp.shift(stored, fmt, 4)
    assert (fd.W, fd.int_bits) == (12, 0) and (fu.W, fu.int_bits) == (12, 7)
    assert np.array_equal(got[:, 0], fp.to_float(down, fd))
    assert np.array_equal(got[:, 1], fp.to_float(up, fu))
    assert np.array_equal(got[:, 2].astype(np.int64), fp.to_bits(down, 12).astype(np.int64))
