"""``examples/nco`` without a toolchain: the mixer in its harness, frequency-offset correction.

The RTL rung is the block's gate at the same configuration, ``mix_multiply_lut_s4`` in
``tests/dsp/nco/test_xsi.py`` (``-m xsi``). Here: pysim equals the bit-exact model word for word with
every burst and status counted, the correction lands within two LSBs of the clean signal, the phase
carries across commands, a short data burst is fatal, and the block's timing record is loaded.
"""
from __future__ import annotations

import numpy as np
import pytest

from examples.nco.nco_mixer import CHUNKS, S, codes, corrected, dphase, run, signal
from waveflow.dsp.nco import model as m
from waveflow.dsp.nco.hw import NcoCode, nco_expected


def _same(got, want):
    for p in want:
        assert len(got[p]) == len(want[p]), p
        for a, b in zip(got[p], want[p]):
            assert np.array_equal(a, b), p


def test_pysim_is_the_model_word_for_word():
    _sysm, nco, js, got = run()
    _same(got, nco_expected(nco, js))
    assert len(got["m_out"]) == 2 * len(CHUNKS)             # a response and the samples, a command
    assert sum(len(b) for b in got["m_out"][1::2]) == sum(CHUNKS) // S
    assert codes(got["m_status"]) == [(1, NcoCode.OK), (2, NcoCode.OK)]


def test_the_offset_is_removed():
    _sysm, nco, js, _got = run()
    clean, _ = signal()
    err = np.abs(corrected(nco, js) - clean) * 2**15
    assert err.max() <= 2.0                                  # LSBs of Q1.15: 1.45 measured


def test_the_phase_carries_across_commands():
    """Two commands with CONTINUE_PHASE give what one command over both chunks gives."""
    _sysm, nco, js, _got = run()
    whole, _ = m.rotate(np.concatenate([j.data for j in js]), 0, dphase(-31.25e6), nco.cfg)
    split = np.concatenate([m.rotate(js[0].data, 0, js[0].dphase, nco.cfg)[0],
                            m.rotate(js[1].data, m.rotate(js[0].data, 0, js[0].dphase, nco.cfg)[1],
                                     js[1].dphase, nco.cfg)[0]])
    assert np.array_equal(whole, split)


def test_a_short_data_burst_is_fatal():
    _sysm, nco, js, got = run(short=20)
    _same(got, nco_expected(nco, js))
    # The third command answers its 20 samples and TLAST_EARLY; the fourth is never answered.
    assert codes(got["m_status"]) == [(1, NcoCode.OK), (2, NcoCode.OK), (3, NcoCode.TLAST_EARLY)]
    assert len(got["m_out"]) == 6


def test_the_timing_record_is_loaded():
    """The status cycles with the block's record on the packaged platform (its seed would give
    others): a record lost or re-keyed fails here."""
    sysm, nco, _js, _got = run()
    assert nco.samp_phase._stored_params() is not None
    per = nco.clk.period
    assert [round(r[2] / per) for r in sysm.dut().m_status.xfer_log] == [52, 103]


@pytest.mark.parametrize("f", [31.25e6, -31.25e6])
def test_dphase_is_turns_a_sample(f):
    assert dphase(f) == round(f / (S * 250e6) * 2**32) % 2**32


def _gate_entries():
    import json

    from waveflow.dsp.nco.timing import ledger_dir, points

    for label, ((kind, params), where) in points().items():
        if where.startswith("gate:"):
            yield where[5:], kind, params, json.loads((ledger_dir() / f"{label}.json").read_text())


def test_the_measured_tables_are_the_records():
    """The page's two tables are the gates' csynth reports (filed in the resource ledger, so the model
    answers them EXACT) and their timing records, so a re-measured point cannot leave the page stale."""
    from pathlib import Path

    from waveflow.dsp.nco.calib import estimate_point, point

    page = (Path(__file__).resolve().parents[2] / "docs/examples/nco/index.md").read_text(encoding="utf-8")
    for _gate, kind, params, e in _gate_entries():
        c = e["csynth"]
        est = estimate_point(point(kind, **params))
        assert est["confidence"].level.value == "EXACT", (kind, params)
        assert {k: est[k] for k in ("lut", "ff", "dsp", "bram")} == {k: c[k] for k in ("lut", "ff", "dsp", "bram")}
        cell = f"| {c['lut']:,} | {c['ff']:,} | {c['dsp']} | {c['bram']} | {c['clock_ns']:.3f} |"
        assert cell in page, (kind, params, cell)
        (rep,) = e["phase_calib"].values()
        spans = {s: r["params"]["intercept"] for s, r in rep["samples"].items()}
        if "latency" in spans and "start" in spans:
            assert f"data + {spans['latency']:.0f} and command + {spans['start']:.0f}" in page
        elif "start" in spans:
            assert f"command + {spans['start']:.0f}" in page
        else:
            assert f"latency {spans['latency']:.0f} |" in page


@pytest.mark.parametrize("kind,params,row", [
    ("sincos", {"s": 1, "impl": "lut"}, "| `SinCos`, table, `S` 1 |"),
    ("nco", {"s": 1, "impl": "lut", "datapath": "multiply"}, "| mixer, table + multiply, `S` 1 |"),
    ("nco", {"s": 4, "impl": "cordic", "datapath": "cordic", "n_iter": 14}, "| mixer, CORDIC, `n_iter` 14, `S` 4 |"),
    ("nco_src", {"s": 4, "impl": "lut"}, "| source, table, `S` 4 |"),
])
def test_the_guide_cost_table_is_the_ledger(kind, params, row):
    """``docs/guide/dsp/nco.md``'s cost table: each row a measured (EXACT) point of the ledger."""
    from pathlib import Path

    from waveflow.dsp.nco.calib import estimate_point, point

    page = (Path(__file__).resolve().parents[2] / "docs/guide/dsp/nco.md").read_text(encoding="utf-8")
    est = estimate_point(point(kind, **params))
    assert est["confidence"].level.value == "EXACT"
    line = next(ln for ln in page.splitlines() if ln.startswith(row))
    clock = est["confidence"].facts["clock_ns"]
    assert line == f"{row} {est['lut']} | {est['ff']} | {est['dsp']} | {est['bram']} | {clock:.3f} |", line
