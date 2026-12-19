---
title: The sounder in pysim
parent: A channel sounder in a ray-traced street
nav_order: 6
snippets: run
---

# pysim

## The run

`run_sounder()` builds `RtSounderTB`, writes the load as the driver's bundle and runs both converter
grids to their horizon. The load is answered and played round and round
(`test_the_load_is_answered_and_played`). The loop must run clean: no RF edge refused a block, the DAC
was never starved, the channel dropped nothing, the receiver placed every word, and no sample sits at
the converter's rail (`test_the_loop_ran_clean`). The host then takes the last whole period of
contiguous samples past the settle point (`capture_window`,
`test_a_whole_settled_period_reaches_the_host`), and the strongest tap lands at −10 dBFS at the ADC
(`test_the_strongest_tap_sits_at_the_target_level`).

## The tap table

One period of the capture, deconvolved by the loaded sequence rotated to the DAC samples read 384
samples earlier, is the channel's circular response (`estimate_taps`), compared with Sionna's taps
(`compare_taps`, [golden](golden.md)):

```python
from examples.rt_sounder.rt_sounder import main
main()
```

```text
simple_street_canyon, 3.5 GHz, 122.88 MSa/s; gain_db 77.36; loop latency 384 samples; responses [(0, 0)]; words dropped 0
lag   Sionna    sounder   diff (dB, re Sionna's strongest tap)
 23   -29.90    -29.94   -0.047
 24   -28.45    -28.48   -0.034
 25   -26.72    -26.74   -0.021
 26   -24.58    -24.59   -0.011
 27   -21.77    -21.77   -0.004
 28   -17.66    -17.67   -0.001
 29    -9.99     -9.99   +0.001
 30    -0.16     -0.16   -0.001
 31     0.00     -0.00   -0.001
 32   -20.59    -20.60   -0.009
 33   -23.90    -23.92   -0.020
 34   -25.96    -26.00   -0.032
 35   -27.57    -27.62   -0.047
 36   -28.86    -28.93   -0.061
 37   -29.91    -29.99   -0.079
 43   -26.62    -26.71   -0.090
 44   -29.07    -28.94   +0.125
worst |diff| 0.125 dB; strongest lag Sionna 31, sounder 31; strongest tap off Sionna's set: lag 38 at -30.84 dB
```

Every tap within 30 dB of the strongest is recovered at the lag where Sionna puts it, within 0.5 dB,
and nothing else rises above that window (`test_the_sounder_recovers_the_ray_traced_taps`).

## The latency

The comparison has teeth: read at any other latency within a block either way, a sample early or late
or a whole converter hop, the same estimate fails. Only the declared latency passes
(`test_only_the_declared_latency_passes_ac7`).
