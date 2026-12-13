"""A composite that offers a generated block function is one call in the top that holds it
(``plans/ssr_fft_as_block.md`` Stage 4).

``SsrFft`` offers one (``kernel_block()``): ``ssr_fft_<config>[_c<k>]_block(s_in, m_out)``, holding its
own channels and tasks.  A top holding FFTs then declares none of their channels and instantiates none of
their tasks; it calls the block.  Stage 0 measured that this costs nothing (Vitis 2025.1, ``L = 64``: the
same interval, latency and resources as the flat top).  The FFT as the top is unchanged: its tasks are the
top's.
"""
from __future__ import annotations

import pytest

import examples.fft_corr.fft_corr as fc
from examples.fft_corr.fft_corr_build import gen_top
from waveflow.build.composite_gen import (composite_top_spec, hls_block, kernel_tasks, render_block,
                                          render_top)
from waveflow.dsp.ssr_fft import hls
from waveflow.dsp.ssr_fft.hw import SsrFft
from waveflow.simulation.simulation import Simulation


def _corr():
    return fc.FftCorr(name="fft_corr", sim=Simulation())


def test_an_fft_inside_a_composite_is_one_block():
    corr = _corr()
    assert hls_block(corr.fft_x) and not hls_block(corr.rx)
    assert kernel_tasks(corr) == [corr.rx, corr.fft_x, corr.fft_y, corr.mult, corr.ifft, corr.tx]


def test_the_top_calls_each_fft_once_and_holds_only_its_own_channels(tmp_path):
    gen_top(_corr(), tmp_path)
    top = (tmp_path / "gen" / f"{fc.FftCorr.cpp_kernel_name}.cpp").read_text()
    assert top.count("hls_thread_local hls::task") == 3                       # rx, mult, tx
    for blk in ("ssr_fft_L1024_16_2_18_2_block(x, xhat);",
                "ssr_fft_L1024_16_2_18_2_c1_block(y, yhat);",
                "ssr_fft_L1024_16_2_18_2_inv_block(zhat, zo);"):
        assert blk in top
    assert top.count("hls_thread_local hls::stream") == len(fc.DEPTH)       # x .. tag: none of the FFTs'
    assert '#include "ssr_fft_L1024_16_2_18_2_c1_block.h"' in top


def test_the_fft_as_the_top_keeps_its_tasks():
    fft = SsrFft(name="fft", sim=Simulation(), L=64, reorder="pingpong")
    spec = composite_top_spec(fft, port_widths={n: int(ep.bitwidth) for n, ep in fft.boundary})
    assert len(spec.tasks) == len(fft.tasks) and not any(t.call for t in spec.tasks)


def test_the_block_is_the_fft_top_without_its_ports():
    """The block's body is the FFT's own top: the same channels and tasks, its ports parameters."""
    fft = SsrFft(name="fft", sim=Simulation(), L=64, reorder="pingpong")
    spec = composite_top_spec(fft, port_widths={n: int(ep.bitwidth) for n, ep in fft.boundary})
    blk = render_block(spec, fft.kernel_block().task_fn)
    top = render_top(spec)
    body = [ln for ln in top.splitlines() if ln.strip().startswith("hls_thread_local")]
    assert body and all(ln in blk for ln in body)
    assert "#pragma HLS INTERFACE" not in blk
    assert ("static void ssr_fft_L64_16_2_18_2_block(hls::stream<ap_uint<128> >& s_in, "
            "hls::stream<ap_uint<184> >& m_out)") in blk


def test_write_sources_for_writes_each_block(tmp_path):
    hls.write_sources_for(_corr(), tmp_path, "include")
    for ns in ("ssr_fft_L1024_16_2_18_2", "ssr_fft_L1024_16_2_18_2_c1", "ssr_fft_L1024_16_2_18_2_inv"):
        text = (tmp_path / "include" / f"{ns}_block.h").read_text()
        assert f"static void {ns}_block(" in text
        assert f'#include "{ns}_tasks.h"' in text


def test_a_block_has_no_trace_manifest():
    """The manifest names the top's own nets; a block's tasks are a level down, so it declines."""
    with pytest.raises(ValueError, match="block"):
        composite_top_spec(_corr(), width=fc.W_IN).trace_manifest()
