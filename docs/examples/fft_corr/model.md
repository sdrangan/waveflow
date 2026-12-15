---
title: The correlator's Python model
parent: An FFT correlator from library FFTs
nav_order: 3
---

# The Python model

All of it is in `examples/fft_corr/fft_corr.py`, in four parts: the schemas, the golden and the
scenarios, the three stages, and the composite ([Architecture](architecture.md)).

## The messages

| schema | on | fields |
|---|---|---|
| `CorrCmd` | `s_in`, 256 bits | `tx_id`, `n`: the frame pairs that follow, 1 to 65535 |
| `Tag` | `tag`, 64 bits | `tx_id`, `n`, `frame` (0 to `n-1`), `err`: OK, or why this is the command's last frame |
| `Resp` | `m_out`, 216 bits | `tx_id`, `n`: the frames announced (0 for `BAD_N`) |
| `Status` | `m_status`, 32 bits | `tx_id`, `status`: `OK`, `BAD_N` or `TLAST_EARLY` |

Each is a `DataList` and moves through its schema (`hdr(m, bw)` serializes one to a word). The samples
move through the generated array routines: `pack` and `unpack` are `write_array` / `read_array` at an
`EdgeType`'s element and width, never a word assembled by hand.

## The golden

The golden is the hardware's arithmetic, so it is built from the FFT's own bit-exact model and the
multiply of [Precision](precision.md):

```python
def frame_golden(xr, xi, yr, yi):
    ar, ai = fft_model.pipeline(GEO, xr, xi)        # fft_x
    br, bi = fft_model.pipeline(GEO, yr, yi)        # fft_y
    pr, pi = conj_mult(ar, ai, br, bi)              # mult: exact products, one saturating quantization
    return fft_model.pipeline(GEO_INV, pr, pi)      # ifft
```

What the receiver passes on is one generator, `received(cmds)`, yielding `(cmd, frame, x, y, err)`: a
frame cut short is padded with zeros and carries `TLAST_EARLY`, a command with `n = 0` yields one entry
with no data and `BAD_N`, and it stops at the first error. Every golden reads it, so the error rules are
written once:

- `expected(cmds)`: what `m_out` and `m_status` record, the composite's golden and `tx`'s.
- `CorrRx.golden`: the `x` and `y` words and the tags.
- `CorrTx.workload`: the tags and `z` frames `tx` is fed when tested alone.

## The stages

Each stage is a `FreeRunMod` with a `run_iter` (one firing a message) and its own `workload` and
`golden`, so each is tested alone before the composite:

| stage | one firing |
|---|---|
| `CorrRx` | a command: `CorrCmd`, then per frame its `NW = 256` words split into `x` and `y`, then the frame's tag; an error stops it |
| `ConjMult` | a frame of each spectrum in, a frame of `zhat` out (`hls_stateless = True`: no state) |
| `CorrTx` | a tag: `Resp` on the first frame, the frame's `z`, the `Status` after the last; an error stops it |

pysim's unit is a burst, not a cycle, so a stage's firing is not its HLS body's loop: `CorrTx` gathers a
command's frames and writes them as the one burst the RTL's TLAST closes, while its HLS body forwards
each word as it comes.

Each stage's cycles come from timed phases declared in `__post_init__` and waited on in `run_iter`, fitted
in the stage's own harness at RTL: [The timing model](calibration.md).

## The scenarios

| scenario | commands |
|---|---|
| `test` | a lagged copy; two noise pairs; a loud pair that saturates the multiply; three pairs, the lagged copy in the middle |
| `long` | twelve noise pairs in one command (more than the chain holds), then a lagged copy |
| `early` | one pair; two pairs whose burst ends half-way through the second frame; one pair that must never be answered |
| `bad_n` | one pair; `n = 0`; one pair that must never be answered |
| `stream` | eight one-pair commands back to back, noise and a lagged copy alternating: what a command costs between commands |

The tests (`tests/examples/test_fft_corr.py`) compare every output word for word with the golden and
**count the bursts** on both outputs: a stage that hangs after an error looks like a run that ended.
