---
title: The correlator's timing model
parent: An FFT correlator from library FFTs
nav_order: 6
---

# The timing model: each stage calibrated alone, then composed

pysim is only worth running if its cycle counts are the RTL's. This page shows how the correlator's are
obtained. **No stage's timing is read off the correlator.** Each of the three stages written for the
example (`rx`, `mult`, `tx`) is calibrated on its own, in its own harness, at RTL. The three FFTs use the
library's calibration, measured on the platform. Then the correlator is assembled from these models and
checked against its own RTL. That last check is the test of the process: whatever pysim gets right or
wrong about the whole comes from the parts.

Every number is measured with Vitis HLS / xsim 2025.1 on the xczu48dr at 250 MHz.

## The process

1. **Declare what the body takes time for.** In each stage's `__post_init__`, a
   [timed phase](../../guide/timing_model/timed_phases.md) names every step the HLS body spends cycles on
   beyond moving a word a cycle. Each span runs from one endpoint event to another. A seed stands in until
   a fit exists.
2. **Wait on the phases in `run_iter`.** pysim's firing waits on the phase where the body would:
   `yield phase.timeout()` for a step, or `yield from phase.pipeline(...)` for a loop that streams.
3. **Give the stage a calibration workload.** `scenario("calib")` (commands of 1 to 3 frames back to
   back, then an `n = 0`) reaches every phase. Each stage also has `calib_holdout = {}`: its phases are
   constants with no feature, so nothing is held out of the fit.
4. **Fit each stage alone at RTL.** `add_calib_steps` in `fft_corr_build.py` builds the stage's own
   harness, synthesizes its top, runs it in XSI and fits the phases. The fit pairs each pysim phase record
   with the RTL transfers at its endpoints.
5. **File the result.** Each fit is a record in `examples/fft_corr/calib/`, kept under the stage's
   identity (its class and parameters). The identity does not depend on where the stage sits, so the
   stage inside the correlator finds the same record as the stage in its harness.
6. **Compose and check.** `python -m examples.fft_corr.fidelity` runs every scenario in pysim and
   compares it with the RTL's cycles. The tests hold the result to 1%.

```bash
python -m examples.fft_corr.fft_corr_build --through rx_calib_phases     # rx alone: csynth, XSI, the fit
python -m examples.fft_corr.fft_corr_build --through mult_calib_phases
python -m examples.fft_corr.fft_corr_build --through tx_calib_phases
python -m examples.fft_corr.fidelity                                      # the correlator, pysim against RTL
```

## The phases

| stage | phase | spans (start → end) | fitted |
|---|---|---|---|
| `rx` | `enter` | `cmd`: `s_in` first → `m_x` first; `after`: `m_x` last → `m_x` first | 7, 9 |
| `mult` | `elem` | `lat_x`: `s_x` first → `m_z` first; `lat_y`: `s_y` first → `m_z` first; `fill`: `m_z` first → `m_z` last | 5, 5, 255 |
| `tx` | `resp` | `tag`: `s_tag` first → `m_out` first; `after`: `m_status` first → `m_out` first | 2, 2 |
| `tx` | `bad` | `m_out` first → `m_status` first | 2 |
| `tx` | `status` | `m_out` last → `m_status` first | 1 |

Every fitted value has a residual of 0 cycles over the calibration run. The data itself needs no phase:
`rx` sends a frame a word a cycle from the moment it enters, and `tx` forwards `z` as it comes, so the
links' own rate times those words.

How the phases are written, stage by stage:

- **`rx`** waits for a command's first `x` word on two things. One is the command itself (`cmd`). The
  other is the previous command's loop, which must drain first (`after`). Each of these is a *lead*: a
  lower bound on the event. The phase waits for whichever ends later.

  ```python
  self.enter_phase = _phase(self, "enter", cmd=(self.s_in.first, self.m_x.first),
                            after=(self.m_x.last, self.m_x.first))
  ...
  yield self.enter_phase.timeout()
  ```

- **`mult`** is a free-running element loop. It reads a word of each spectrum and writes a word of `z`.
  Its timing is a `pipeline` with two loads, each with its own latency to the first output word, plus
  the frame's fill. `overlap=2` lets it read the next frame while this frame's `z` leaves, as the RTL
  does ([Several inputs, free-running](../../guide/timing_model/streaming.md)).

  ```python
  yield from self.elem_phase.pipeline(compute, load=(self.s_x.get(nwords_max=NW),
                                                     self.s_y.get(nwords_max=NW)),
                                      store=self.m_z.write(), overlap=2)
  ```

- **`tx`** waits for a command's `Resp` on its first tag (`tag`) and on the previous command's `Status`
  (`after`), again two leads. Its `Status` follows the burst's last word (`status`), or the `Resp` alone
  for `BAD_N` (`bad`).

## The rule the harness taught: start a span at an event the body waits on

The first fit of `rx` and `tx` gave nonsense: `tx`'s `resp` came out anywhere from 2 to 522 cycles, and
another span came out negative. The phases were right; the spans started at the wrong events.

In its own harness a stage's ports are the top's AXI-Stream ports, and Vitis puts a register slice on
each. So an input word is accepted up to two words before the body reads it. A span that starts at an
input which was already waiting measures how long the word sat in the queue, not what the body did.

The fix is to start every span at an event the body actually waits on. Where the body waits on two
things, give the phase two spans that end at the same event, one per lead. The fit takes each lead's
*lower envelope*: the smallest values, which are the occurrences where that lead was the one the body
waited for. With that change every constant came out exact.

## The result

The correlator in pysim, timed only by these three records and the FFTs' platform latencies, against
the RTL. The cycle is the last status of each scenario:

| scenario | pysim − RTL (cycles) |
|---|---|
| `test` | −2 on every status |
| `long` | −6, −5 |
| `early` | −2, −2 |
| `bad_n` | −2, −4 |
| `stream` | −2 on every status; one answer every 264 cycles, exactly the RTL's interval |

At most 0.14% off, nearly all of it the same 2 cycles. The tests hold the result to 1%:

- `test_pysim_timing_is_within_tolerance_of_the_rtl` checks the 1% bound on every scenario;
- `test_pysim_streams_commands_at_the_rtl_interval` checks the interval;
- `test_each_stage_is_timed_by_its_own_calibration` checks that each stage's phases come from its own
  RTL record, not from a seed.

For comparison: when the stage constants were read off the correlator's own traces, the result was exact
except for −3 on `long`. That fit the whole and checked nothing. With the FFTs' analytic latencies it
was −6 (−15 on `long`), and with store-and-forward stages +36% to +161%.

## For your own composite

- Give each stage a timed phase for every step the body takes beyond a word a cycle, and nothing for the
  data: the links time the data.
- Calibrate each stage in its own harness, never from the composite's traces. Only then is the
  composite's match a test.
- Start each span at an event the body waits on. A wait on two things is two leads that end at one event.
- A library block, such as an FFT, is calibrated on the platform by its own library: look its timing up
  (`SsrFft(platform_dir=...)`) rather than measuring it again.

The general method is in [Composites](../../guide/timing_model/composites.md).
