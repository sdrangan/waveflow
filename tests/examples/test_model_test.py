"""Affine pysim contract: counts, framing, float32 results, and fatal early TLAST."""
import numpy as np

from examples.model_test.affine_kernel import (
    W, AffineKernel, Cmd, Float32, Resp, Status, StatusCode, default_cmds, expected, stimulus,
)
from waveflow.hw.arrayutils import read_array
from waveflow.hw.harness import harness


def _check(cmds, counts):
    system = harness(AffineKernel, workload={"s_in": stimulus(cmds)})
    system.run()
    out = system.stand_ins["m_out"].words
    statuses = system.stand_ins["m_status"].words
    assert len(out) == 2 * len(counts)
    assert len(statuses) == len(counts)
    assert [len(words) for words in out[1::2]] == counts
    want_out, want_statuses = expected(cmds)
    for got, want in zip([*out, *statuses], want_out + want_statuses, strict=True):
        np.testing.assert_array_equal(got, want)
    return out, [Status().deserialize(words, word_bw=W) for words in statuses]


def test_different_lengths_and_coefficients():
    cmds = [Cmd(i, np.linspace(-2, 1, n, dtype=np.float32), a, b)
            for i, n, a, b in [(23, 9, -1.3, 0.7), (7, 4, 0, 2), (92, 33, 0.125, -1)]]
    _check(cmds, [9, 4, 33])


def test_single_sample():
    out, statuses = _check([Cmd(4, np.array([0.5], np.float32), -3, 0.25)], [1])
    assert read_array(out[1], elem_type=Float32, word_bw=W, shape=1).val[0] == -1.25
    assert statuses[0].status == StatusCode.OK


def test_early_tlast_closes_short_and_halts():
    cmds = default_cmds()
    assert len(cmds) == 4  # A valid fourth command is sent, not just omitted by the driver.
    out, statuses = _check(cmds, [17, 1, 2])
    headers = [Resp().deserialize(words, word_bw=W) for words in out[::2]]
    assert [(h.tx_id, h.n) for h in headers] == [(11, 17), (12, 1), (13, 5)]
    assert [(s.tx_id, s.status) for s in statuses] == [
        (11, StatusCode.OK), (12, StatusCode.OK), (13, StatusCode.TLAST_EARLY),
    ]
