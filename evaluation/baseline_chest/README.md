# baseline_chest: DMRS channel estimator baseline

This folder holds the reference models, simulations and RTL for a 5G NR DMRS channel estimator.
It starts from Gaussian kernel regression and ends at a profile-aware Wiener FIR, with RTL for an
RFSoC xczu48dr at 250 MHz.

## Setup
Python 3.13, plus `numpy` and `sionna-no-rt==2.2.1` (PyTorch backend) for the Sionna scripts:
```
python3 -m venv .venv && . .venv/bin/activate && pip install "sionna-no-rt==2.2.1"
```
RTL simulation uses Icarus Verilog 12. Synthesis estimates use Yosys 0.33:
```
apt-get install -y iverilog yosys
```
Run every command from this folder (`evaluation/baseline_chest/`). These files were written by an agent with no Waveflow, as the baseline in `docs/evaluation/agent_skills/without_waveflow.md`; they are kept unchanged and are not part of Waveflow.

## Files
| File | What it is |
|---|---|
| `dmrs_kernel_model.py` | Gaussian kernel (Nadaraya–Watson) estimator: coefficient-ROM generator, float and bit-true estimator, and a numpy-only TDL-like Monte-Carlo NMSE run. |
| `sionna_envs.py` | Runs the Gaussian estimator on 5 Sionna TR 38.901 TDL environments. Reports the MMSE-ρ² post-equalizer SNDR loss and the course-demo SNDR loss. |
| `compare_course.py` | numpy port of `randChan` and `kernelReg` from wirelesscomm Unit 7 (`demoKernelEstSoln`), compared side by side with this estimator. |
| `wiener_compare.py` | Profile-aware (genie PDP) Wiener vs the Gaussian, in three Wiener variants: per PRG, wideband, and uniform-over-CP. |
| `wiener_fir.py` | Sliding-window Wiener FIR (L = 21, 37) with a genie PDP and with a PDP estimated from 20 training slots, compared with the Gaussian and the wideband bound. |
| `wf_fixed.py` | Bit-true model of the Wiener FIR with taps loaded by the host. Sweeps coefficient and input word lengths. Also provides `build_tap_ram()`. |
| `hw_spec.md` | Hardware spec. Draft 1 is the generic budget (16 links, 491.52 MHz). Draft 2 / 2.1 cover the RFSoC 250 MHz, 12-DSP design and its verification. |
| `dmrs-estimator.html` | Block diagram of the original Gaussian-kernel architecture. |
| `rtl/wfir_lane.sv` | One complex-MAC lane: 3 DSP48E2 (Karatsuba), accumulation over 37 taps, round and saturate. |
| `rtl/wfir_top.sv` | Wiener FIR core: tap RAM, pilot RAMs, a multiplier-free address generator and streaming start. It drives 4 lanes in lockstep. |
| `rtl/ls_stage.sv` | DMRS type 1 Gold generator (2 bits per cycle) and LS demodulation, u = y·conj(s), using adders only. |
| `rtl/chest_top.sv` | Top level: LS stage + Wiener FIR. |
| `rtl/tb_chest.sv` | Slot-level streaming testbench at 250 MHz. It checks outputs bit-exactly and measures latency. |
| `rtl/gen_slot.py` | Generates the slot test vectors (Sionna TDL-B, 4 Rx, 20 dB SNR) and the bit-exact expected output. |
| `rtl/vec/{params,taps,expected}.hex` | Generated vectors (<1 MB). `slot_in.hex` (1.5 MB) is not included; `rtl/gen_slot.py` regenerates all four files. |

## Reproducing the reported results
| Result | Command |
|---|---|
| Coefficient ROM size and Gaussian NMSE on the numpy TDL-like channel | `python3 dmrs_kernel_model.py` |
| Gaussian on 5 Sionna TDL environments: SNDR loss (both metrics), with/without derotation, bit-true | `python sionna_envs.py` |
| Same, wideband (no PRG reset) | `python -c "import dmrs_kernel_model as m; m.PRG_PRB=m.N_PRB; import sionna_envs as se; se.run()"` |
| Course-demo reproduction (loss 0.47/0.52/0.43/0.39 dB at −5/0/5/10 dB, ~27.9 dB ceiling) | `python compare_course.py` |
| Profile-aware Wiener vs Gaussian (per-PRG, wideband, uniform) | `python wiener_compare.py` |
| Sliding-window Wiener FIR, genie vs estimated PDP | `python wiener_fir.py` |
| Fixed-point word-length sweep for the Wiener FIR | `python wf_fixed.py` |
| Slot vectors (also prints Gold check vs Sionna, NMSE −31.9 dB, 0.28 dB loss) | `python rtl/gen_slot.py` |
| RTL slot test: bit-exact PASS, last pilot → last estimate 114,814 cycles = 459.3 µs | `iverilog -g2012 -o tb.vvp rtl/wfir_lane.sv rtl/ls_stage.sv rtl/wfir_top.sv rtl/chest_top.sv rtl/tb_chest.sv && vvp -n tb.vvp` |
| Synthesis estimate: 12 DSP48E2, 8 RAMB36E2 + 9 RAMB18E2 | `yosys -p "read_verilog -sv rtl/wfir_lane.sv rtl/ls_stage.sv rtl/wfir_top.sv rtl/chest_top.sv; synth_xilinx -family xcup -top chest_top; stat"` |

## Notes
- The first Gaussian results reported during development used a fixed 9-tap window, and an early `sionna_envs.py`
  printed NMSE only. Both were superseded: the scripts now use a ±3σ window and print SNDR loss. The commands above
  reproduce the current numbers.
- Monte-Carlo numbers vary by a few hundredths of a dB with seeds and library versions.
- Not done: double-buffered pilot and tap RAMs for back-to-back slots, a Vivado timing run at 250 MHz, and the
  equalizer interface.
