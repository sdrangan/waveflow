---
title: The sounder in pysim
parent: A channel sounder in a ray-traced street
nav_order: 5
snippets: run
---

# pysim

## Channel mode

`run_channel_mode()` builds `RtSounderTB`, writes the sequence as the driver's bundle and runs both
converter grids to their horizon. The loop must run clean: the ADC edge underruns only for the declared
converter hop, every grid block reaches the sink, and no sample sits at the converter's rail
(`test_channel_mode_the_loop_ran_clean`). The strongest tap lands at −10 dBFS at the ADC
(`test_channel_mode_the_strongest_tap_sits_at_the_target_level`).

## The tap table

One period of the capture, deconvolved by the same period of what the DAC sent and read 384 samples
earlier, is the channel's circular response (`estimate_taps`), compared with Sionna's taps
(`compare_taps`, [golden](golden.md)):

```python
from examples.rt_sounder.rt_sounder import main

main()
```

```text
simple_street_canyon, 3.5 GHz, 122.88 MSa/s; gain_db 77.36; loop latency 384 samples
lag   Sionna    sounder   diff (dB, re Sionna's strongest tap)
 23   -29.90    -29.94   -0.047
 24   -28.45    -28.48   -0.032
 25   -26.72    -26.74   -0.020
 26   -24.58    -24.59   -0.010
 27   -21.77    -21.77   -0.005
 28   -17.66    -17.66   -0.000
 29    -9.99     -9.99   +0.001
 30    -0.16     -0.16   -0.000
 31     0.00     -0.00   -0.001
 32   -20.59    -20.60   -0.009
 33   -23.90    -23.92   -0.021
 34   -25.96    -26.00   -0.033
 35   -27.57    -27.62   -0.046
 36   -28.86    -28.93   -0.061
 37   -29.91    -29.99   -0.079
 43   -26.62    -26.71   -0.089
 44   -29.07    -28.94   +0.124
worst |diff| 0.124 dB; strongest lag Sionna 31, sounder 31; strongest tap off Sionna's set: lag 38 at -30.84 dB
```

Every tap within 30 dB of the strongest is recovered at the lag where Sionna puts it, within 0.5 dB,
and nothing else rises above that window (`test_channel_mode_recovers_the_ray_traced_taps`).

## The latency

The comparison has teeth: read at any other latency within a block either way, a sample early or late
or a whole converter hop, the same estimate fails. Only the declared latency passes
(`test_channel_mode_only_the_declared_latency_passes_ac7`).

## Source mode

`run_source_mode()` builds `RtSourceTB` at the RF loopback's I/Q geometry, 128 MSa/s, 8 blocks of 256
samples. In pysim the DAC plays the ADC-quantized source, bit for bit, behind the declared startup
(`test_source_mode_runs_clean`,
`test_source_mode_the_capture_is_the_quantized_source_shifted_by_the_declared_latency`). The source's
rendered bundle reads back as the source's own blocks
(`test_source_mode_the_bundle_reads_back_as_the_sources_blocks`): that bundle is what the RTL replays.
