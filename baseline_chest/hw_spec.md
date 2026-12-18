# Profile-aware Wiener FIR DMRS channel estimator: hardware spec (draft 1)

The target is one slot of latency. The tap weights are computed by the host. All figures come from
`wf_fixed.py` (bit-true model) and the budget calculation below.

## Reference configuration
- 100 MHz carrier, 273 PRB, 30 kHz subcarrier spacing (14 symbols in 0.5 ms), giving 3276 subcarriers.
- 4 Rx antennas × 4 layers = 16 links.
- DMRS Type 1, single symbol, up to 4 DMRS symbols per slot (positions 2/5/8/11).
- Wiener FIR with L = 37 pilot taps and complex coefficients. The FIR spans the whole allocation and
  restarts only at the allocation edges. It restarts at PRG edges only when the PDSCH uses per-PRG precoding.
- Clock: 491.52 MHz.

## Split of work
| Where | What | When |
|---|---|---|
| Host (firmware) | Takes the PDP and SNR bin per UE. Solves 74 Wiener systems of size 37×37 (2 interior phases + 72 edge sets) and writes a tap bank. | Off the critical path, whenever the profile changes. It costs about 1.3 Mflop per bank (Cholesky). |
| Hardware | LS → CDM despread → Wiener FIR → H buffer → time interpolation → equalizer | Streaming, per RE |

## Datapath
- **Input:** Ĥ_LS as 16-bit I/Q, with 4 bits of headroom.
- **Taps:** 16-bit complex, Q1.15. The largest tap seen in any Sionna environment was 0.78, so 1 integer bit is enough.
  The host must clip taps to |Re|, |Im| < 1.
- **Word lengths (from `wf_fixed.py`):** loss against floating point is ≤ 0.01 dB from 14 coefficient bits upward and
  ≤ 0.02 dB from 14 input bits upward. At 12 coefficient bits it reaches 0.05 dB (TDL-B, 30 dB SNR), and at 10 bits
  it reaches 0.45 dB. 16-bit taps and 16-bit inputs leave margin and fit the 18-bit DSP ports.
- **FIR:** 37 complex MACs per output, with no symmetry folding because the taps are complex. With 3-multiplier
  complex products that is 111 DSPs per lane; with 4 multipliers it is 148. Results go through an adder tree
  (depth 6) into a full-precision accumulator, then are rounded to 16 bits.
- **Address generator:** for each output k, it computes the start pilot of the window (clipped to the allocation)
  and a tap-set id. The id is the phase (0 or 1) in the interior, or the distance to the edge near the allocation
  ends. It needs no ROM.

## Throughput and latency (1 FIR lane, 1 output per cycle)
- **Throughput:**
  - One DMRS symbol needs 3276 × 16 = 52,416 outputs, which takes 106.6 µs.
  - A slot needs 4 × 52,416 = 209,664 outputs. A slot has 245,760 cycles, so utilisation is 85%.
  - That is 7.76 M complex MACs per slot, or 15.5 G per second.
- **Latency:**
  - Each DMRS symbol is processed as soon as it arrives. The work backs up, and the last DMRS symbol (number 11)
    finishes about 535 µs after the slot starts, which is about 35 µs (0.07 slot) after the slot ends.
  - Time interpolation and the equalizer then take the rest of the next slot.
  - The one-slot target is met with a 0.93-slot margin for downstream work.
- **Half-rate lane:** a lane producing one output every 2 cycles (19 MACs) would need 213 µs per DMRS symbol and
  853 µs per slot. That is more than a slot, so it fails throughput. Use 1 full lane at 491.52 MHz, or 2 lanes at
  about 250 MHz or more.

## Memories
| Buffer | Size | Notes |
|---|---|---|
| Ĥ_LS pilot buffer | 0.84 Mbit per DMRS symbol | Holds the backlog of up to 2 DMRS symbols, so about 1.7 Mbit of URAM. |
| Tap RAM | 87.6 kbit per (profile, SNR) bank | Split into 37 banks, one per tap position, so all 37 taps are read in one cycle. With 8 banks double-buffered (16 total), each tap bank needs 16 × 74 × 32 bits = 37.9 kbit, i.e. 37 BRAM36. |
| H buffer | 6.7 Mbit per slot | 4 DMRS symbols × 16 links × 3276 × 32 bit, in about 24 URAMs. This is needed for time interpolation. It could shrink to 2 DMRS symbols if interpolation runs between adjacent pairs. |

## Host interface
- AXI4-Lite control. A per-slot descriptor list gives, per link: UE/profile bank id, PRB start/len, DMRS symbols,
  CDM group/port, and the PRG-reset flag.
- An AXI4 memory-mapped port writes the tap banks. The descriptor's bank id switches banks at slot boundaries;
  writing to the inactive copy of a double-buffered bank is safe.

## Open items
1. RTL for the FIR lane, address generator and tap RAM, with a testbench driven by vectors from `wf_fixed.py`.
2. SNR-bin granularity: the loss when the host designs for the nearest 3 dB bin.
3. Time interpolation weights across DMRS symbols, using Doppler from the host.

---

# RFSoC configuration (draft 2): xczu48dr at 250 MHz, fewest DSPs

## Configuration
- 100 MHz carrier, 30 kHz subcarrier spacing, 273 PRB (3276 subcarriers, 1638 DMRS pilots).
- 4 Rx antennas, 1 layer, so 4 links.
- 1 DMRS symbol per slot (Type 1).
- Wiener FIR with L = 37 complex taps, computed by the host.

## Minimum DSP count
- **Work per slot:** 3276 × 4 × 37 = 484,848 complex MACs.
- **Multipliers:** with Karatsuba (3 real multiplies per complex MAC) that is 1,454,544 real multiplies per slot.
- **Cycles per slot:** 125,000 at 250 MHz.
- **Lower bound:** 1,454,544 / 125,000 = 11.6, so 12 DSP48E2 is the minimum. A 4-multiplier complex MAC would
  need 16.
- **Implementation:** 4 lanes of 3 DSPs, one lane per Rx antenna. The lanes run in lockstep on the same output k
  and share a single tap-RAM read port.
- **Karatsuba arrangement:** the host stores the taps as {c, d−c, c+d}. Then k1 = c(a+b) uses the DSP pre-adder,
  k2 = a(d−c), and k3 = b(c+d). Re = k1 − k3 and Im = k1 + k2.
- **Accumulation:** each DSP accumulates over 37 taps in its P register.

## Results
- **Simulation:** `rtl/tb_wfir.sv` (Icarus) is bit-exact against `rtl/gen_vectors.py`: 3276 outputs × 4 links,
  0 mismatches.
  - Test case: Sionna TDL-B, 100 ns, 30 km/h, 4 Rx, 20 dB SNR.
  - SNDR loss (course metric) is 0.22 dB, identical for float and integer.
- **Processing time:** 121,219 cycles from start to the last output, 484.9 µs (37 cycles per output, 7-cycle
  pipeline).
- **Synthesis:** Yosys `synth_xilinx -family xcup` gives 12 DSP48E2, 8 RAMB36E2, 9 RAMB18E2, about 2.4k LUTs and
  1.8k FFs.
  - Yosys leaves the reloadable accumulators in fabric. Vivado would normally fold them into the DSP P register
    (dynamic OPMODE).
  - Timing is not closed: there is no Vivado run yet.
  - Against the xczu48dr (4272 DSPs, 1080 BRAM36) this is below 0.3% of DSPs and 1% of BRAM.

## Latency against the one-slot target
| Start of FIR | Last H ready after DMRS symbol end | Margin |
|---|---|---|
| Streaming: start once about 37 pilots have arrived (≈ 200 cycles into the symbol) | ≈ 485 − 35.7 = 449 µs | 51 µs (10%) |
| Store-then-process: start after the whole symbol is in, plus FFT/LS (a few µs) | ≈ 490 µs | ≈ 10 µs (2%) |

- **Streaming is safe:** the FIR consumes pilots at 1 per 74 cycles, while LS delivers 1 per about 5.5 cycles, so
  the reads never overtake the writes.
- **Recommendation:** use the streaming start. With store-then-process, 12 DSPs leave almost no margin; use
  5 lanes (15 DSPs), or run at 300 MHz.

## Not done yet
- Ping-pong tap banks for live profile updates. The tap RAM is currently a single bank.
- A streaming-start testbench.
- A Vivado implementation run for timing at 250 MHz.
- The upstream LS/despreader and the downstream equalizer interface.

## Slot-level streaming verification (draft 2.1)
- **What it covers:** `rtl/chest_top.sv` = `ls_stage.sv` (DMRS Gold generator + LS) + `wfir_top.sv` (Wiener FIR,
  streaming start) + `wfir_lane.sv`.
- **LS stage:**
  - The 38.211 Gold generator produces 2 bits per cycle. Its 1600-bit warm-up (800 cycles) runs after slot_start.
  - For DMRS type 1, port 1000, pilot j sits on subcarrier 2j.
  - u = y·conj(s) with s ∈ {±1±j}, using adders only, 17-bit output. The 1/√2 is folded into the host taps,
    whose largest value was 0.18 on this test.
- **Streaming start:** the FIR is armed at slot_start. Output k starts only when its 37-pilot window is in RAM
  (start + 37 ≤ pil_cnt).
- **Test vectors:** `rtl/gen_slot.py` builds a Sionna TDL-B slot (100 ns, 30 km/h, time-varying, 4 Rx, 20 dB SNR)
  with 14 symbols × 3276 subcarriers × 4 antennas.
  - The DMRS is on l = 2, with c_init = 13762594 (N_ID = 17, slot 0). The Gold sequence is checked against Sionna's
    `generate_prng_seq`.
  - Expected outputs are bit-exact.
- **Testbench (`rtl/tb_chest.sv`, 250 MHz):** one subcarrier every 2 cycles, 8929-cycle symbol period.
  - All 3276 estimates on all 4 links match the model: 0 mismatches, PASS.
- **Latency:**
  | Interval | Time |
  |---|---|
  | Last LS pilot in → last estimate out | **114,814 cycles = 459.3 µs** (91.9% of a slot, 40.7 µs margin) |
  | Slot start → last estimate | 556.9 µs |
  | First estimate | 6361 cycles *before* the last pilot arrives |
- **Synthesis:** Yosys `synth_xilinx -family xcup` on chest_top gives 12 DSP48E2, 8 RAMB36E2 + 9 RAMB18E2,
  about 2.8k LUTs and 2.0k FFs. The LS stage uses no DSPs.
- **Estimate quality on this slot:** NMSE −31.9 dB, and 0.28 dB SNDR loss on the DMRS symbol's data REs.
