# Runs for the lab machine

**Status:** 2026-12-19. Runs that need a licensed Vivado (the RFSoC's `xczu48dr`) or the toolchain, for
the work in `plans/guide_example_map.md`. Each says what to run, what it writes and what to send back.
Run from the repository root, in the project's virtual environment, on branch `main`. Vitis / Vivado
2025.1.

After each run: commit what it says to commit on a branch and push, or zip the named folder and send it.

## 1. The crossbar on the RFSoC (`xbar_profile`)

The crossbar census today is on `xczu7ev`, the closest part the no-cost Vivado synthesizes. The lab
licence covers `xczu48dr`, so measure it there.

```bash
python -m examples.xbar_profile.xbar_profile_sweep --part xczu48dr-ffvg1517-2-e --dry-run
```

The dry run only creates the IP for each point (no licence, about 20 s a point): check it passes. Then
the whole grid (5 shapes x 2 modes x 2 widths = 20 points, about 5 min a point, cached):

```bash
python -m examples.xbar_profile.xbar_profile_sweep --part xczu48dr-ffvg1517-2-e
```

- **Writes:** records into the work-tier platform `examples/xbar_profile/calib/work/zu48dr_xbar_250mhz/`
  (untracked), and the summary `examples/xbar_profile/results/sweep.json`.
- **Check:** every point `ok` in the summary; routed WNS positive at 4 ns (or note which do not close).
- **Send back:** the platform folder `examples/xbar_profile/calib/work/zu48dr_xbar_250mhz/` and
  `results/sweep.json`. I fold the records into the tracked platform
  `waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/` (`waveflow_calib publish`), add the default
  test that renders the page's tables from them, and replace the page's `xczu7ev` tables.
- **Note:** the `--part` option on the sweep is new (it existed only on the single-point build); the
  dry run is its first check.

## 2. The memory adaptors' records (`memcpy`)

`MemRStream` and `MemWStream` are library blocks with no records in the platform ledger. To follow
(I will add a calibration harness for them first, as `ssr_fft` has, and give the command here).

## 3. A trace of `stream_kernel` at RTL

The guide's basic timing pages (a VCD of a stream, activity from pysim and RTL) move from the legacy
`stream_inband` to `stream_kernel`. To follow, once those pages are rewritten: the trace steps on
`stream_kernel` (`--through extract_bursts`) and the figures they render.

## 4. `rt_sounder` at RTL, the two shot buffers as one system

Rebuilt on 2026-12-19 on `RfShotTx` and `RfShotRx` (no longer on `rf_loopback`'s pass-through; its
source-mode replay and `test_rt_sounder_xsi.py` are retired). It runs in pysim only; each buffer is
gated at RTL alone (`rf_shot_tx`, `rf_shot_rx`, Vitis / Vivado 2025.1). The system run is new work
before it is a lab run: lower `RtSounderTB` to an XSI harness with `RtChannel`'s output replayed as a
bundle on the ADC edge (the channel is the air, never RTL), the two buffers' RTL between the host and
the converter models, and the windows compared with pysim's by sample index after the startup
transient. To follow, with the exact command, once that harness exists.
