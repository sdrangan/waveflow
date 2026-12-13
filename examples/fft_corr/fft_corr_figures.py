"""The activity figure of ``docs/examples/fft_corr/timing.md``: every channel of the correlator, a word
per mark, from the ``trace_`` run (the ``test`` scenario at RTL, its waveform dumped).

The top's own nets carry every channel's handshake: a boundary port's ``TVALID``/``TREADY``, and for
an internal FIFO the consumer's ``<task>_<chan>_read`` with the FIFO's ``<chan>_empty_n``.  A channel
whose consumer is an FFT block call is read the same way: the call's ``<block>_U0_<chan>_read``.

Run, after ``python -m examples.fft_corr.fft_corr_build --through trace_compare``::

    python -m examples.fft_corr.fft_corr_figures

It writes ``docs/examples/fft_corr/images/activity.svg`` and prints, per lane, its first and last
word and its gaps, the facts the page reads off the figure.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

import matplotlib

matplotlib.use("svg")
matplotlib.rcParams["svg.hashsalt"] = "fft_corr_figures"     # a re-render diffs only if the figure did
import matplotlib.pyplot as plt  # noqa: E402

from waveflow.utils.timing import ActivityDiagram  # noqa: E402
from waveflow.utils.vcd import handshake_cycles  # noqa: E402

HERE = Path(__file__).resolve().parent
VCD = HERE / "xsi_work" / "trace_fft_corr_top" / "fft_corr_top_trace.vcd"
OUT = HERE.parents[1] / "docs" / "examples" / "fft_corr" / "images" / "activity.svg"

_RX, _TX, _MULT = ("corr_rx_task_axis_framed_word_64_U0", "corr_tx_task_framed_word_axis_axis_U0",
                   "conj_mult_task_U0")
_FX, _FY, _INV = ("ssr_fft_L1024_16_2_18_2_block_U0", "ssr_fft_L1024_16_2_18_2_c1_block_U0",
                  "ssr_fft_L1024_16_2_18_2_inv_block_U0")

C_IN, C_FWD, C_MULT, C_INV, C_OUT, C_TAG = ("#4C78A8", "#E45756", "#F58518", "#54A24B", "#B279A2",
                                            "#9D755D")

#: ``(label, (valid, ready), colour)``, top to bottom in dataflow order.
LANES = [
    ("s_in",   ("s_in_TVALID", "s_in_TREADY"),          C_IN),
    ("x",      ("x_empty_n", f"{_FX}_x_read"),           C_IN),
    ("y",      ("y_empty_n", f"{_FY}_y_read"),           C_IN),
    ("xhat",   ("xhat_empty_n", f"{_MULT}_xhat_read"),   C_FWD),
    ("yhat",   ("yhat_empty_n", f"{_MULT}_yhat_read"),   C_FWD),
    ("zhat",   ("zhat_empty_n", f"{_INV}_zhat_read"),    C_MULT),
    ("zo",     ("zo_empty_n", f"{_TX}_zo_read"),         C_INV),
    ("tag",    ("tag_empty_n", f"{_TX}_tag_read"),       C_TAG),
    ("m_out",  ("m_out_TVALID", "m_out_TREADY"),        C_OUT),
    ("m_status", ("m_status_TVALID", "m_status_TREADY"), C_OUT),
]


def lanes(vcd: Path = VCD) -> list[tuple[str, np.ndarray, str]]:
    """Each lane's handshake cycles, on one clock."""
    hs = handshake_cycles(vcd, {name: pair for name, pair, _ in LANES})
    return [(name, hs[name], colour) for name, _, colour in LANES]


def gaps(ev: np.ndarray, min_gap: int = 2) -> list[tuple[int, int]]:
    """``(after cycle, idle cycles)`` for each run of at least *min_gap* idle cycles between words."""
    d = np.diff(ev)
    return [(int(ev[i]), int(d[i]) - 1) for i in np.flatnonzero(d > min_gap)]


def main() -> None:
    ls = lanes()
    t0 = int(min(ev[0] for _, ev, _ in ls if len(ev)))
    for name, ev, _ in ls:
        print(f"{name:9s} words {len(ev):5d}  first {int(ev[0]) - t0:6d}  last {int(ev[-1]) - t0:6d}  "
              f"gaps {[(a - t0, g) for a, g in gaps(ev)][:12]}")
    ad = ActivityDiagram([(name, ev - t0, c) for name, ev, c in ls])
    hi = int(max(ev[-1] for _, ev, _ in ls)) - t0 + 100
    fig, _, _ = ad.plot(mode="band", trange=(0, hi), fig_height=4.4,
                        title="fft_corr at RTL, the test scenario: a bar is a channel moving a word "
                              "every cycle (Vitis 2025.1)")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, format="svg", bbox_inches="tight", metadata={"Date": None})
    plt.close(fig)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
