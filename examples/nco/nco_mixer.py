"""The NCO as a mixer, in its harness: frequency-offset correction (``docs/examples/nco/index.md``).

A QPSK signal arrives with a carrier offset of ``F_OFF`` (31.25 MHz at 1 GS/s). ``Nco`` -- the
library block, ``S = 4`` samples a cycle, a quarter-wave table and a complex multiply -- is commanded
at ``-F_OFF`` and brings it back to baseband. The samples come in two commands, the second with
``CONTINUE_PHASE``, so the correction carries across them without a phase jump.

The harness checks pysim word for word against the bit-exact model (``nco_expected``); the result is
then compared with the clean signal in floating point. With the block's timing record (the packaged
platform), pysim also gives the cycle each status leaves.

    python -m examples.nco.nco_mixer
"""
from __future__ import annotations

import numpy as np

from waveflow.dsp.nco import model as m
from waveflow.dsp.nco.hw import (
    Nco,
    NcoCode,
    NcoJob,
    NcoStatus,
    nco_expected,
    nco_stimulus,
)
from waveflow.hw.harness import harness
from waveflow.simulation.simulation import Simulation
from waveflow.utils import complexutils as cx
from waveflow.utils import fixputils as fp

S = 4                                  # samples a cycle: 1 GS/s at the 250 MHz fabric clock
FS = S * 250e6
F_OFF = 31.25e6                        # the carrier offset to remove
N_SYM, SPS = 64, 4                     # QPSK symbols, samples a symbol: 256 samples
CHUNKS = (128, 128)                    # two commands; the second continues the first's phase
SEED = 7


def mixer() -> Nco:
    """The block, as the RTL gate ``mix_multiply_lut_s4`` builds it (its timing and resources are
    records on the packaged platform)."""
    return Nco(name="nco", sim=Simulation(), s=S, impl="lut", datapath="multiply")


def dphase(f: float, wp: int = 32) -> int:
    """The phase step a sample for a tone at *f* (negative: below DC), as a ``wp``-bit word."""
    return round(f / FS * 2**wp) % 2**wp


def signal(seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """``(clean, received)``: QPSK at half scale, and the same with the offset, in floating point."""
    rng = np.random.default_rng(seed)
    sym = (rng.choice([-1.0, 1.0], N_SYM) + 1j * rng.choice([-1.0, 1.0], N_SYM)) * 0.5 / np.sqrt(2)
    clean = np.repeat(sym, SPS)
    n = np.arange(clean.size)
    return clean, clean * np.exp(2j * np.pi * F_OFF / FS * n)


def to_data(z: np.ndarray, nco: Nco) -> np.ndarray:
    """Complex floats as the mixer's input samples (its ``data_fmt``, Q1.15), rounded."""
    f = nco.cfg.data_fmt
    q = 2 ** (f.W - f.int_bits)
    return cx.make_complex(np.round(z.real * q).astype(np.int64), np.round(z.imag * q).astype(np.int64), f)


def to_float(v: np.ndarray, nco: Nco) -> np.ndarray:
    """The mixer's output samples as complex floats."""
    f = nco.cfg.out_fmt
    return fp.to_float(cx.re_of(v), f) + 1j * fp.to_float(cx.im_of(v), f)


def jobs(nco: Nco, received: np.ndarray, short: int | None = None) -> list[NcoJob]:
    """The commands: one a chunk, at ``-F_OFF``, the second and later continuing the phase. With
    *short*, a third command whose data stops after *short* samples (fatal: ``TLAST_EARLY``) and a
    fourth that is never answered."""
    x = to_data(received, nco)
    out, at = [], 0
    for i, n in enumerate(CHUNKS):
        out.append(NcoJob(tx_id=1 + i, n=n, phase0=0, dphase=dphase(-F_OFF), cont=i > 0,
                          data=x[at:at + n]))
        at += n
    if short is not None:
        out.append(NcoJob(tx_id=3, n=64, dphase=dphase(-F_OFF), cont=True, data=x[:64], sent=short))
        out.append(NcoJob(tx_id=4, n=64, dphase=dphase(-F_OFF), cont=True, data=x[:64]))
    return out


def run(short: int | None = None):
    """The harness run: ``(sysm, nco, jobs, got)`` with ``got`` each output's recorded bursts."""
    nco = mixer()
    _clean, received = signal()
    js = jobs(nco, received, short)
    sysm = harness(nco, workload=nco_stimulus(nco, js))
    sysm.run()
    got = {p: sysm.stand_ins[p].words for p in ("m_out", "m_status")}
    return sysm, nco, js, got


def system():
    """The harness as a system, unrun: what ``waveflow diagram`` draws (``docs/examples/diagrams.yaml``)."""
    nco = mixer()
    return harness(nco, workload=nco_stimulus(nco, jobs(nco, signal()[1])))


def codes(status_bursts) -> list[tuple[int, NcoCode]]:
    """``(tx_id, code)`` of each status burst."""
    out = []
    for b in status_bursts:
        st = NcoStatus().deserialize(np.asarray(b, dtype=np.uint64), word_bw=64)
        out.append((int(st.tx_id), NcoCode(int(st.code))))
    return out


def corrected(nco: Nco, js: list[NcoJob]) -> np.ndarray:
    """The model's output for *js*, all chunks in order, as complex floats."""
    y, phase = [], 0
    for j in js:
        v, phase = m.rotate(j.data[: j.n_sent], phase if j.cont else j.phase0, j.dphase, nco.cfg)
        y.append(to_float(v, nco))
    return np.concatenate(y)


def main() -> None:
    sysm, nco, js, got = run()
    want = nco_expected(nco, js)
    same = all(len(got[p]) == len(want[p]) and all(np.array_equal(a, b) for a, b in zip(got[p], want[p]))
               for p in want)
    clean, _ = signal()
    err = np.abs(corrected(nco, js) - clean) * 2**15
    per = nco.clk.period
    print(f"pysim == model, word for word: {same}; statuses {codes(got['m_status'])}")
    print(f"after correction: max error {err.max():.2f} LSB, rms {np.sqrt(np.mean(err**2)):.2f} LSB")
    print("status cycles (pysim, the block's timing record):",
          [round(r[2] / per) for r in sysm.dut().m_status.xfer_log])


if __name__ == "__main__":
    main()
