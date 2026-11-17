# S0b lab calibration: NOTE

`plans/toy_shared_memory.md`, step S0b, tasks L1-L5, run unattended on the lab machine
(nyu-wirelesslab914, Ubuntu 24.04, 8 cores) on 2026-11-16/17, 23:40-01:03 EST.  Vitis HLS / Vivado
**2025.1** (`/tools/Xilinx/2025.1`), part **xczu48dr-ffvg1517-2-e**, 250 MHz (4 ns).  Code on branch
`lab/toy_s0b` (from `plan/toy_shared_memory_review`, base `26da7ae8`) in `examples/toy_s0b_lab/`,
commits `374afc45` (L1), `c55aa3f7` (L2), `a23b4bb1` (L3), `841aad93` (L4, L5) and the one carrying
this note (also `calibration.py`: L5's charge as Python, as `examples/dse_cg/calibration.py`).  Results: `~/sundeep/toy/lab/L1.json` ... `L5.json` (each with tool, part, commit, date
and a load snapshot per run), logs in `~/sundeep/toy/lab/logs/`, builds in `~/sundeep/toy/b/`.
Nothing under `waveflow/` was changed.  Every table below is rendered from the JSON by
`python -m examples.toy_s0b_lab.note_tables`.

## The answers, in short (to copy into the plan)

| Question | Answer (2025.1, xczu48dr) | Plan's assumption |
|---|---|---|
| RTL rate at the toy's size (L1, S0 Q3 / §3) | **50,000-280,000 cycles/s** (mem_copy 50k, 2x1 crossbar 55k, sample buffer 278k); build 6-8 s; ~1 s start-up a run | 1,800 cycles/s, ~160 s build |
| pysim rate at the same workloads (L1) | **1.2-1.25 x 10^6 cycles/s**: only **4.5x** (sample buffer) and **24x** (mem_copy) the RTL | ~300x (CG) |
| Load: beside one other RTL run (L1) | within 4 % of alone (all three designs) | up to 1.8x (G1) |
| Crossbar arbitration (L2, Ali's Q2) | **round robin**, pointer kept across idle periods; SAMD accepts one address ahead per master | pysim: request order |
| Gap at a switch of master (L2) | SAMD: 2 idle cycles (write), 1 (read), the same as between one pipelined master's bursts; SASD: 4 | -- |
| Read burst, back to back (L3) | **2n + 2** at the BRAM leaf for n = 4, 8, 16, 32 (n + 2 at the one-cycle leaf); turnaround **1** | dse_cg: 2n + 2, turnaround 1: **holds** |
| Write burst, writer waits for B (L3) | yes, always; **n + 3** a burst (**19** for 16 beats) | dse_cg: 21 for 16 beats: **does not hold for MemWStream** |
| Banks / address mapping (L3) | 1, 2, 4 banks identical; reader and writer on one bank: 3n + 4 (BRAM leaf), 2n + 4 (one-cycle) a read-write pair | -- |
| Resources (L4) | sample buffer 231 LUT / 352 FF + BRAM18 1-8 by depth; crossbar 296-866 LUT; mem_copy ~3,000 LUT / 5,200 FF / 2-4 BRAM18 | -- |
| Tool times (L5) | csynth 15-17 s; Vivado OOC synthesis 34-52 s (78-95 s a run); crossbar synth 40 s + impl 65 s | HLS est. ~1 min, synthesis ~6 min |
| Calibration charge (L5) | **1,666 tool-s (0.46 h)**; 3,566 s (0.99 h) charging all of L4 | 1-2 h guess |

**Two of S0 Q3's rules fire.**  (1) The pysim/RTL ratio at the toy's size is 4.5-24x, below the
"about 30x" under which "speed alone won't separate the arms; the S6 note says so and the user
decides whether to go on".  (2) RTL is fast enough that a tail estimate fits easily in the budget:
if a toy assembled from these parts costs the sum of their per-cycle costs (an estimate, not a
measurement), it runs at about 1/(1/278k + 1/50k + 1/55k) = 24,000 cycles/s, so a 3 x 10^7-cycle
estimate at eps = 1e-4 takes about 21 min of RTL, under a quarter of the 8-h budget: "make eps
smaller or the blocks longer".  Keeping the CG rates (1,800 cycles/s, 300x) in the harness would
then be a choice the plan states, not a measurement.

## What ran, what failed

- **L1** (23:40-00:07): three designs built through the system flow (rf_samp_buf_rx, mem_copy) or
  `XsiWorkspace` (the crossbar), each measured alone and beside one companion RTL run; then pysim at
  10^6 cycles (01:00, machine idle).  The mem_copy rows were measured twice: the first scenario
  (12,000 jobs) ran dry at ~8 x 10^6 cycles, so its 10^7-cycle rate was 40 % high (an idle tail);
  dropped and re-measured with 20,000 jobs.  The mem_copy pysim run's golden check fails by
  construction (my jobs reuse source regions, the check assumes one per job); its timing is unaffected.
- **L2** (00:07-00:08): 4 traced runs (SAMD/SASD x two kinds of master), 13 probes each.  Beside my
  L3 csynth runs.
- **L3** (00:07-00:22): 4 csynths, 40 traced points, the memory's own harness at both leaves.  The
  first harness run failed: at my bank span (2^14 words) dse_cg's `calib` script wraps, and its
  256-word read and write started together hit one address, an order RTL and pysim settle
  differently ("RTL traces differ from pysim's: rdata").  Rerun at dse_cg's span (2^17); the turnaround
  of every point re-derived from its kept VCD.  Beside my L4 crossbar syntheses.
- **L4** (00:12-01:00): 12 crossbar syntheses + implementations, 6 sample-buffer depths, 4 mem_copy
  burst lengths.  The sample buffer's first attempt failed in `system_synth` (a framework bug, below);
  worked around in `l4_res.py` by synthesizing the flow's system top myself (same OOC settings).
- **L5**: aggregation only.
- **Load**: no tool job other than mine ran during the whole session (every run's snapshot lists
  every tool process on the machine; the account is shared with the student, whose work lives in
  `~/ali`: none appeared).  L1's timed runs were alone or beside exactly the
  companion; L2-L4 ran as two streams of my own (each run's snapshot names the other).
- **Disk**: 63 GB free at the end; the builds' bulk (snapshots, IP caches, checkpoints) deleted;
  `~/sundeep/toy/b` keeps ~120 MB (VCDs, reports, logs the JSON cites).
- Not done: L2 on the behavioural memory (L2 uses `xbar_profile`'s memory BFM, as the plan says; L3
  covers the behavioural memory behind the crossbar with a reader and a writer); a timing probe of
  the 3 x 1 crossbar (L4 has its area; L3 shows 2x1 / 2x2 / 2x4 add no cycle).

### Framework issues found (not changed; for the user)

1. **`SystemSynthStep.run` fails on a system with no crossbar** (`waveflow/build/system_dag.py:1086`):
   it calls `generate_axi_xbar(dataclasses.replace(spec.xbar, part=part), ...)` unconditionally, and
   `spec.xbar` is `None` for rf_samp_buf_rx -> "replace() should be called on dataclass instances";
   `synth_system` also always reads an IP (`synth_tcl`'s `read_ip`).  Fix: skip the IP when
   `spec.xbar is None`.  Worked around in `l4_res.py` (`cmd_rf`).
2. **`run.sh` needs `VIV` or `vivado` on PATH**, though waveflow's toolchain detection finds Vivado
   for everything else: on this machine (nothing on PATH) every XSI step of the system flow failed
   with "run.sh: cannot locate Vivado" until `VIV=/tools/Xilinx/2025.1/Vivado` was exported (the setup
   probe in `logs/probe_rf_system.log` hit it).  Fix: `XsiSnapshot._env` could set `VIV` from
   `find_vivado_path()`; or add the export to `CLAUDE.local.md`.
3. The license covers 2025.1 synthesis and implementation on the xczu48dr (the auto-memory note saying
   it covers 2024.1 only is stale).

## L1. RTL simulation speed at the toy's size

Three designs, each built once (a forced `run.sh build`: xvlog, xelab, g++) and run at 10^6, 3x10^6
and 10^7 cycles (the run length is `vectors/run.json`'s `n_cycles`, so one build serves the three);
`simulate s` is run.sh's simulate phase (load the snapshot, run, dump).  `run_s = start-up + n / rate`
fitted over the three lengths.  Alone = no other tool process on the machine (checked before each
design, every user's process: none was running); beside = one companion RTL run (the mc design's
10^7-cycle run in its own workspace, looped for the whole condition).

- **rf**: `examples/rf_samp_buf_rx` through the system flow, the RFDC model streaming 64 MSPS into the
  250 MHz fabric for the whole run (10,500 blocks of 256 samples), a 256-sample capture every 8192
  samples (312 captures in 10^7 cycles, all OK, no ADC drop).
- **mc**: `examples/mem_copy` through the system flow, 20,000 back-to-back 512-word copies (16 source
  and 16 destination regions reused).  The first scenario (12,000 jobs) ran dry at about 8x10^6 cycles
  and its 10^7 rate came out 40 % high (an idle tail); those rows were dropped and re-measured.
- **xb**: the 2 x 1 `axi_crossbar` of `xbar_profile` (SAMD, 64 bits, IP generated for the xczu48dr)
  between two `AxiMmMaster` BFMs and one memory BFM, each master alternating 16-beat writes and reads
  for the whole run (a free-running TB in `l1_speed.py`; the stock latency TB runs ~3,000 cycles).

| design | condition | build s | rtl / elab / tb s | run start-up s | cycles/s (fit) | cycles/s at 1e6 / 3e6 / 1e7 |
|---|---|---|---|---|---|---|
| rf | alone | 6.2 | 1.4 / 2.5 / 2.4 | 1.08 | 277,987 | 216,638 / 250,857 / 269,993 |
| rf | beside | 6.2 | 1.4 / 2.5 / 2.4 | 0.84 | 268,056 | 213,995 / 252,164 / 261,958 |
| mc | alone | 7.7 | 1.4 / 4.7 / 1.6 | 0.72 | 50,492 | 48,344 / 50,060 / 50,298 |
| mc | beside | 7.8 | 1.4 / 4.8 / 1.7 | 0.91 | 50,263 | 48,501 / 49,306 / 50,047 |
| xb | alone | 7.8 | 1.6 / 4.7 / 1.5 | 1.88 | 55,285 | 52,072 / 52,519 / 54,782 |
| xb | beside | 7.8 | 1.6 / 4.7 / 1.5 | 1.16 | 54,497 | 51,677 / 53,171 / 54,167 |

| design | pysim cycles | pysim s | pysim cycles/s | golden ok |
|---|---|---|---|---|
| rf | 1,005,257 | 0.8 | 1,254,823 | True |
| mc | 863,415 | 0.71 | 1,222,178 | False |

What it means for the harness (section 3):

- **The toy's parts simulate 28-150x faster than the CG system** (1,800 cycles/s).  The build is 6-8 s
  (CG: about 160 s).  If a toy assembled from these parts costs the sum of their per-cycle costs, it
  runs at about 1/(1/278k + 1/50k + 1/55k) = 24,000 cycles/s (an estimate, not a measurement): a
  3x10^7-cycle tail estimate at eps = 1e-4 takes about 21 min of RTL, under a quarter of the 8-h
  budget.  **Q3's rule applies**: make eps smaller or the blocks longer, or keep the CG rate and say
  the harness models a larger design.
- **Beside one other RTL run costs nothing measurable here** (within 4 %, all three designs, 8 cores):
  the 1.8x of G1 came from heavier loads.  The harness's 2 slots need no load factor at this size.
- Start-up is about 1 s a run (0.7-1.9 s).
- **pysim** on the same scenarios sized to 10^6 cycles (the second table; uncalibrated, the machine
  idle): 1.25 x 10^6 cycles/s (rf) and 1.22 x 10^6 (mc) -- **4.5x and 24x the RTL**, not CG's 300x.

## L2. The crossbar's arbitration under sustained contention

The 2 x 1 crossbar (64 bits, xczu48dr IP), SAMD and SASD, between two masters and the memory BFM
(independent read and write channels, each one transaction at a time).  13 probes a run, 1,000
cycles apart; two kinds of master: **blk** = `AxiMmMaster` (one transaction at a time: its next
address only after the last response, as xbar_profile's hosts), **pipe** = `PipeMaster`
(`pipe_master.h`, new: up to 4 in flight per direction, the next address as soon as the last one is
accepted, as an HLS `m_axi` reader does).  Everything read from the VCD of the top (`VALID && READY`
sampled 1 ps before each rising edge).  Grant = the order of the memory-side (MI) bursts, master
named by its address.  "contested grants": grants at which both masters had a request visible to
the arbiter (presented >= 2 cycles before; a lone request is accepted 2 cycles after it is
presented), and how many of those round robin (the master not granted last) and oldest-first explain.

| probe | SAMD blk: grant; span RTL / pysim | SAMD pipe: grant; span RTL / pysim | SASD blk: grant; span RTL / pysim | SASD pipe: grant; span RTL / pysim |
|---|---|---|---|---|
| w1 | W 0; 21 / 21 (+0 %) | W 0; 21 / 21 (+0 %) | W 0; 20 / 20 (+0 %) | W 0; 20 / 20 (+0 %) |
| r1 | R 0; 20 / 20 (+0 %) | R 0; 20 / 20 (+0 %) | R 0; 20 / 20 (+0 %) | R 0; 20 / 20 (+0 %) |
| w8a | W 00000000; 168 / 168 (+0 %) | W 00000000; 147 / 154 (+4.76 %) | W 00000000; 160 / 160 (+0 %) | W 00000000; 160 / 146 (-8.75 %) |
| r8a | R 00000000; 160 / 160 (+0 %) | R 00000000; 139 / 146 (+5.04 %) | R 00000000; 160 / 160 (+0 %) | R 00000000; 160 / 146 (-8.75 %) |
| w8_d0 | W 1010101010101010; 291 / 306 (+5.15 %) | W 1010101010101010; 291 / 306 (+5.15 %) | W 1010101010101010; 320 / 290 (-9.38 %) | W 1010101010101010; 320 / 290 (-9.38 %) |
| w8_d1 | W 0101010101010101; 291 / 306 (+5.15 %) | W 0101010101010101; 291 / 306 (+5.15 %) | W 0101010101010101; 320 / 290 (-9.38 %) | W 0101010101010101; 320 / 290 (-9.38 %) |
| w8_d5 | W 0101010101010101; 291 / 306 (+5.15 %) | W 0010101010101011; 291 / 306 (+5.15 %) | W 0101010101010101; 320 / 290 (-9.38 %) | W 0101010101010101; 320 / 290 (-9.38 %) |
| w8_d17 | W 0101010101010101; 291 / 306 (+5.15 %) | W 0010101010101011; 291 / 306 (+5.15 %) | W 0101010101010101; 320 / 290 (-9.38 %) | W 0101010101010101; 320 / 290 (-9.38 %) |
| r8_d0 | R 1010101010101010; 275 / 290 (+5.45 %) | R 1010101010101010; 275 / 290 (+5.45 %) | R 0101010101010101; 320 / 290 (-9.38 %) | R 0101010101010101; 320 / 290 (-9.38 %) |
| r8_d5 | R 0101010101010101; 275 / 290 (+5.45 %) | R 0010101010101011; 275 / 290 (+5.45 %) | R 0101010101010101; 320 / 290 (-9.38 %) | R 0101010101010101; 320 / 290 (-9.38 %) |
| mix_d0 | W 00000000 R 11111111; 168 / 168 (+0 %) | W 00000000 R 11111111; 147 / 154 (+4.76 %) | W 00000000 R 11111111; 320 / 160 (-50 %) | W 00000000 R 11111111; 320 / 146 (-54.37 %) |
| mix_d5 | W 00000000 R 11111111; 168 / 168 (+0 %) | W 00000000 R 11111111; 147 / 154 (+4.76 %) | W 00000000 R 11111111; 320 / 165 (-48.44 %) | W 00000000 R 11111111; 320 / 151 (-52.81 %) |
| alt_d0 | W 10101010 R 10101010; 182 / 183 (+0.55 %) | W 10101010 R 01010101; 147 / 154 (+4.76 %) | W 01010101 R 01010101; 320 / 178 (-44.37 %) | W 01010101 R 01010101; 320 / 146 (-54.37 %) |

| mode | master | idle cycles at a switch of master | idle between one master's bursts | contested grants | round robin explains (of those with a previous grant in the probe) | oldest-first explains | explained by round robin only |
|---|---|---|---|---|---|---|---|
| SAMD | blk | 1,2,7 | 4,5 | 3 | 0 of 0 | 3 | 0 |
| SAMD | pipe | 1,2 | 1,2 | 94 | 90 of 90 | 93 | 1 |
| SASD | blk | 4,44 | 4,24 | 94 | 90 of 90 | 94 | 0 |
| SASD | pipe | 4 | 4,24 | 100 | 96 of 96 | 97 | 3 |

The full per-probe table (gaps, periods, pysim's per-burst errors, each contested grant) is `L2.json`'s `summary`; the bursts themselves its `rows`.

Findings:

- **The IP arbitrates round robin, not in request order.**  Every contested grant after a probe's
  first is the master not granted last (SAMD and SASD, writes and reads).  Four grants are explained
  by round robin only (the granted request was younger than the waiting one); none by oldest-first
  only.  The round-robin pointer persists across probes: at a tie (both masters at cycle 0) the grant
  goes to the master not granted last in the previous probe (SAMD: writes and reads have separate
  pointers; SASD: one pointer for both).
- **SAMD accepts one address ahead per master**: a lone pipelined master gets its second address
  accepted while the first burst is still on the bus, so a master 1 arriving 5 or 17 cycles late
  waits two of master 0's bursts (`0010101...1011`), then strict alternation.
- **Gaps at a switch of master** (idle data-channel cycles between two bursts at the memory):
  SAMD 2 (writes) and 1 (reads), the same as between two bursts of one pipelined master; so a 16-beat
  burst costs 18 cycles (write) and 17 (read) at the memory whether or not the master changes.  A blk
  master alone: 21 (write: 5 idle, the B wait) and 20 (read).  SASD: 20 a burst in every case (4 idle),
  no gain from pipelining, and reads and writes never overlap (mixed traffic: 40 a write-read pair).
- **pysim (`AXIMMCrossBarIF`, request order)**, with the slave's cost fitted so a lone 16-beat burst
  is exact: SAMD spans +5 % (pysim charges 19 a back-to-back burst where the IP needs 18 / 17); SASD
  -9 % (contended: 18 against 20) and -44 to -54 % for mixed reads and writes (pysim's slave has
  independent channels; SASD serializes them).  The order: with masters that hold at most one request
  at the slave (blk; and an HLS master as pysim models it, one burst after another) request order and
  round robin give the same alternation, but pysim breaks the tie at cycle 0 the other way (every
  burst then ends one burst early or late: 17-21 cycles mean error).  **With masters that queue
  several requests (pipe, 4 in flight), request order serves runs of 4 per master
  (`0000111100001111`) where the IP alternates**: per-burst end errors up to 48-82 cycles, on
  spans within 5-9 % of the RTL's.  That is the arbitration effect a 10^-4 tail would see: under round robin a burst
  waits at most one of the other master's per own burst; under request order with k in flight, up to k.

## L3. Memory burst timing at the toy's options

Real HLS masters on the framework's behavioural memory: `examples/mem_copy`'s `MemCopy` (`MemRStream`
reading on `gmem0`, `MemWStream` writing on `gmem1`), csynth'd for the xczu48dr at 4 ns with
`max_read_burst_length` / `max_write_burst_length` = n (checked in the RTL: the `m_axi` adapters'
`MAX_*_BURST_LENGTH` parameters), on 1, 2 or 4 banks (each a `MemoryMod` on its own crossbar port,
inside the cut, so at RTL `axi_slave_front.v` + its leaf) at the BRAM leaf (rate 2, `mm_bram_port.v`)
and the one-cycle leaf (rate 1, `PipelinedMemoryMod`, `mm_bram_port_p1.v`); `split` = reader in bank 0,
writer in bank 1; `same` = both in bank 0.  Per point: one lone n-word job, then three 256-word
copies back to back, traced; every number below from the VCD of the kernel's two bundles.  The
turnaround is `fit_turnaround` (dse_cg step 1f) on the back-to-back read bursts against the memory's
own harness (`memory_harness` + `MemCalibStep`, dse_cg's `calib` script, once per leaf).  Cycles,
inclusive (AR handshake to RLAST, AW handshake to B); "period" = first beat to the next burst's
first beat.

Bank count makes no difference at any point: True.

| rate | burst n | map | banks | read AR-RLAST lone | read period b2b | write AW-B lone | write AW-B | write period | B to next AW | writer waits for B | read turnaround |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 4 | same | 1,2,4 | 11 | 16 (10-16) | 7 | 16 (7-16) | 16 (7-51) | 1 (1-41) | True | (contended) |
| 2 | 4 | split | 2,4 | 11 | 10 | 7 | 7 | 10 (7-47) | 4 (1-41) | True | 1 |
| 2 | 8 | same | 1,2,4 | 19 | 28 (18-28) | 11 | 13 (11-13) | 28 (12-61) | 16 (2-49) | True | (contended) |
| 2 | 8 | split | 2,4 | 19 | 18 | 11 | 11 | 18 (14-59) | 8 (4-49) | True | 1 |
| 2 | 16 | same | 1,2,4 | 35 | 52 (34-52) | 19 | 37 (19-37) | 52 (19-101) | 16 (1-65) | True | (contended) |
| 2 | 16 | split | 2,4 | 35 | 34 | 19 | 19 | 34 (30-83) | 16 (12-65) | True | 1 |
| 2 | 32 | same | 1,2,4 | 67 | 100 (66-100) | 35 | 85 (35-85) | 100 (35-181) | 16 (1-97) | True | (contended) |
| 2 | 32 | split | 2,4 | 67 | 66 | 35 | 35 | 66 (62-131) | 32 (28-97) | True | 1 |
| 1 | 4 | same | 1,2,4 | 7 | 12 (6-12) | 7 | 12 (7-12) | 12 (7-45) | 1 (1-35) | True | (contended) |
| 1 | 4 | split | 2,4 | 7 | 6 | 7 | 7 | 7 (7-41) | 1 (1-35) | True | 1 |
| 1 | 8 | same | 1,2,4 | 11 | 20 (10-20) | 11 | 20 (11-20) | 20 (11-55) | 1 (1-39) | True | (contended) |
| 1 | 8 | split | 2,4 | 11 | 10 | 11 | 11 | 11 (11-49) | 1 (1-39) | True | 1 |
| 1 | 16 | same | 1,2,4 | 19 | 36 (18-36) | 19 | 23 (19-23) | 36 (19-69) | 14 (1-47) | True | (contended) |
| 1 | 16 | split | 2,4 | 19 | 18 | 19 | 19 | 19 (19-65) | 1 (1-47) | True | 1 |
| 1 | 32 | same | 1,2,4 | 35 | 68 (34-68) | 35 | 55 (35-55) | 68 (35-117) | 14 (1-63) | True | (contended) |
| 1 | 32 | split | 2,4 | 35 | 34 | 35 | 35 | 35 (35-97) | 1 (1-63) | True | 1 |

| rate | read init | read per word | write init | write per word | serialize | s |
|---|---|---|---|---|---|---|
| 2 | 1.00 | 1.00 | 1.00 | -0.00 | True | 6.24 |
| 1 | 1.00 | -0.00 | 1.00 | -0.00 | True | 6.55 |

Findings:

- **dse_cg's read law holds at every burst length**: at the BRAM leaf a back-to-back read burst
  (the next address accepted before the last beat: HLS requests ahead) costs **2n + 2** cycles
  (n = 4, 8, 16, 32: 10, 18, 34, 66); alone it is 2n + 3 from its address.  At the one-cycle leaf
  **n + 2** (dse_cg: 18 a 16-beat burst).  The fitted **turnaround is 1 cycle** at every n and both
  leaves (dse_cg: 1), against the harness's timing (read 1 + 1 a word at the BRAM leaf, 1 at the
  one-cycle leaf; writes 1).
- **The writer waits for each burst's response, always**: `MemWStream`'s next address comes at the
  earliest one cycle after the last burst's B (`B to next AW` >= 1 at all 40 points).  A write burst
  is **n + 3** cycles from its address to its B at either leaf, so a writer that has its data writes
  one burst every n + 3 cycles: **19 for 16 beats, not dse_cg's 21**.  dse_cg's 21 was the vector
  unit's writer (its next address two cycles later than `MemWStream`'s); the effect is the same, the
  number is the writer's own.  At the BRAM leaf the copy is read-limited, so the writer's period is
  the reader's (2n + 2) and its waits are for data.
- **The bank count changes nothing; the mapping does.**  1, 2 and 4 banks give identical cycles for
  the same mapping (all 40 points; the crossbar's shape, 2x1 / 2x2 / 2x4, adds no cycle).  Reader and
  writer on one bank alternate a read burst and a write burst on it: a period of **(2n + 2) + (n + 2)
  = 3n + 4** at the BRAM leaf (16 beats: 52 against 34 split) and **2n + 4** at the one-cycle leaf
  (36 against 19).  So a bank conflict costs 53 % (BRAM leaf) to 89 % (one-cycle leaf) at 16 beats:
  the toy's address-mapping knob is real, and the number of banks alone is not the knob.
- **Burst length**: the per-burst overhead is fixed (2 cycles a read, 3 a write, from the address),
  so short bursts are expensive: at the one-cycle leaf a split copy runs at n/(n + 3) = 57 % (n = 4)
  to 91 % (n = 32) of a word a cycle.
- A point's flow (system_rtl, XSI build, traced run) takes about 13 s (csynth 16-17 s per burst
  length, shared by the 10 points of that length; the crossbar IP once per shape).

## L4. Resources per option (out of context, xczu48dr, 4 ns, Vivado 2025.1)

**The sample buffer** (`RfSampBufRx`: the HLS kernel and its `bram_t2p`) at each depth: generated
and csynth'd per depth, the system flow through `system_rtl`, the system top synthesized out of
context with a hierarchical report (the kernel has its own row; `bram_t2p` is flattened into its
wrapper, so its BRAM is the wrapper's less the kernel's).

| depth (words) | LUT | FF | BRAM18 | DSP | kernel LUT / FF / BRAM18 | bram_t2p BRAM18 | WNS synth ns | csynth s | synth s |
|---|---|---|---|---|---|---|---|---|---|
| 256 | 231 | 352 | 1 | 0 | 231 / 352 / 0 | 1 | 2.307 |  | 35 |
| 512 | 231 | 352 | 1 | 0 | 231 / 352 / 0 | 1 | 2.307 | 15.35 | 34 |
| 1024 | 231 | 352 | 1 | 0 | 231 / 352 / 0 | 1 | 2.307 | 15.34 | 34 |
| 2048 | 231 | 352 | 2 | 0 | 231 / 352 / 0 | 2 | 2.342 | 15.4 | 35 |
| 4096 | 231 | 352 | 4 | 0 | 231 / 352 / 0 | 4 | 2.34 | 15.36 | 34 |
| 8192 | 235 | 352 | 8 | 0 | 235 / 352 / 0 | 8 | 2.341 | 15.34 | 34 |

The kernel's logic does not depend on the depth (231-235 LUT, 352 FF); the BRAM is the buffer's
16-bit words: one BRAM18 up to 1,024 words, then one per 1,024.  Post-synthesis slack +2.3 ns.
(Depth 256's csynth, 15.3 s, ran in the first attempt, whose `system_synth` then failed; its row
reused it.)

**The crossbar** (`synth_axi_xbar`, synthesis then place and route, the IP generated for the
xczu48dr):

| shape | mode | bits | LUT synth | FF synth | LUT impl | FF impl | BRAM18 | WNS ns (impl) | synth + impl s |
|---|---|---|---|---|---|---|---|---|---|
| 2x1 | SAMD | 64 | 415 | 378 | 404 | 377 | 0 | 2.167 | 40 + 75 |
| 2x1 | SASD | 64 | 299 | 235 | 296 | 235 | 0 | 2.325 | 39 + 79 |
| 2x1 | SAMD | 128 | 547 | 506 | 534 | 505 | 0 | 1.677 | 40 + 83 |
| 2x1 | SASD | 128 | 399 | 363 | 396 | 363 | 0 | 1.435 | 40 + 68 |
| 2x2 | SAMD | 64 | 614 | 545 | 604 | 545 | 0 | 1.974 | 40 + 65 |
| 2x2 | SASD | 64 | 371 | 237 | 367 | 237 | 0 | 2.353 | 38 + 64 |
| 2x2 | SAMD | 128 | 878 | 802 | 866 | 801 | 0 | 1.529 | 41 + 66 |
| 2x2 | SASD | 128 | 477 | 367 | 472 | 367 | 0 | 1.64 | 38 + 64 |
| 3x1 | SAMD | 64 | 630 | 415 | 618 | 415 | 0 | 2.019 | 40 + 65 |
| 3x1 | SASD | 64 | 459 | 240 | 455 | 240 | 0 | 1.581 | 38 + 64 |
| 3x1 | SAMD | 128 | 826 | 544 | 813 | 543 | 0 | 1.288 | 41 + 66 |
| 3x1 | SASD | 128 | 544 | 368 | 539 | 368 | 0 | 2.128 | 38 + 64 |

Every shape closes at 250 MHz (worst +1.29 ns).  The numbers equal `xbar_profile`'s stand-in
`xczu7ev` records where both exist (2x1 and 2x2 at 64 bits: identical LUT and FF after
implementation, within 3 LUTs), so the stand-in was right.

**`MemRStream` / `MemWStream`** at the L3 burst lengths (`mem_copy` from L3's csynth roots,
synthesized out of context; its children separated by the hierarchical report: the reader is its
task plus the `gmem0` adapter, the writer its task plus `gmem1`; the sequencer and two FIFOs, ~260 LUT,
are the rest):

| max burst | LUT | FF | BRAM18 | DSP | MemRStream (task + gmem0 adapter) LUT/FF/BRAM18 | MemWStream (task + gmem1 adapter) LUT/FF/BRAM18 | csynth estimate LUT/FF/BRAM18 | WNS synth ns | synth s |
|---|---|---|---|---|---|---|---|---|---|
| 4 | 2984 | 5254 | 2 | 0 | 869/1245/2 | 1853/3470/0 | 4640/4361/4 | 1.64 | 51 |
| 8 | 3001 | 5271 | 2 | 0 | 875/1251/2 | 1864/3481/0 | 4644/4363/4 | 1.676 | 52 |
| 16 | 3008 | 5288 | 2 | 0 | 876/1257/2 | 1870/3492/0 | 4668/4365/4 | 1.676 | 52 |
| 32 | 2952 | 5171 | 4 | 0 | 880/1263/2 | 1360/3365/2 | 4630/4423/8 | 1.676 | 52 |

The burst length barely moves the logic; at 32 beats the writer's adapter buffer becomes a block RAM
(BRAM18 2 -> 4) and its LUTs fall.  The csynth estimate is 55 % high on LUT and 2x on BRAM.  The
memory's block RAM is the formula's (dse_cg decision 2), not synthesized here.

## L5. Tool times and the calibration charge

**Tool times at the toy's size** (medians; `L5.json` `harness` and `tool_times`), which replace the
section 3 placeholders:

| tool | seconds | condition |
|---|---|---|
| HLS estimate (csynth, `vitis-run`) | 15.4 (15.3-17.2) | sample buffer, mem_copy; beside one other job |
| Synthesis, out of context (`synth_design` alone) | 34.7 kernels (34-52); crossbar 40 | beside <= 1 other job |
| A synthesis run (Vivado launched to its reports) | 78 (sample buffer), 95 (mem_copy); crossbar synthesis + implementation 115-125, + 26 for its IP | |
| Place and route (crossbar) | 65.5 (64-83) | |
| XSI build (xvlog + xelab + g++) | 7.8 (6.2-7.8) untraced; 8.6 traced (L3 points: elaborate 7.5) | alone |
| XSI run start-up | 1.0 (0.7-1.9) | alone |
| RTL simulation | 50k (mem_copy), 55k (crossbar), 278k (sample buffer) cycles/s | alone; beside one: -0.4 to -3.6 % |
| pysim | 1.22-1.25 x 10^6 cycles/s | alone |

**The calibration charge**: the runs a real PySim of the toy's parts would need, run by run, as
`examples/dse_cg/calibration.py` lists them.  Headline: L2's probes, L3's harness, csynths and
traces, and the subset of L4 a resource model is fitted on (three depths, the three shapes at the
toy's 64-bit SAMD, two burst lengths); the conservative variant also charges the rest of L4.

| unit | run | tool-seconds | source |
|---|---|---|---|
| crossbar | IP generation (create_ip), 2x1 SAMD 64-bit (L1; the L2 SAMD probes reuse it) | 26.3 | logs/l1_events.jsonl: vivado gen_xbar.tcl span |
| crossbar | IP generation (create_ip), 2x1 SASD 64-bit (L2) | 26.7 | logs/l2_events.jsonl: vivado gen_xbar.tcl span |
| crossbar | IP generation (create_ip), 2x1 SAMD 64-bit, the L3 system's (L3) | 26.4 | logs/l3test_events.jsonl: vivado gen_xbar.tcl span |
| crossbar | arbitration probes, SAMD/blk (13 probes, traced): XSI build + run | 10.8 | L2.json rows/SAMD/blk: build.wall_s + run.wall_s |
| crossbar | arbitration probes, SAMD/pipe (13 probes, traced): XSI build + run | 10.5 | L2.json rows/SAMD/pipe: build.wall_s + run.wall_s |
| crossbar | arbitration probes, SASD/blk (13 probes, traced): XSI build + run | 9.2 | L2.json rows/SASD/blk: build.wall_s + run.wall_s |
| crossbar | arbitration probes, SASD/pipe (13 probes, traced): XSI build + run | 9.0 | L2.json rows/SASD/pipe: build.wall_s + run.wall_s |
| memory | its own harness at rate 2 (dse_cg's calib script): RTL + pysim + fit | 6.24 | L3.json rows/memcal/r2: wall_s |
| memory | its own harness at rate 1 (dse_cg's calib script): RTL + pysim + fit | 6.55 | L3.json rows/memcal/r1: wall_s |
| memory | mem_copy csynth at max burst 4 (the traced masters) | 16.72 | L3.json rows/hls/b4: vitis_run_s |
| memory | mem_copy csynth at max burst 8 (the traced masters) | 17.21 | L3.json rows/hls/b8: vitis_run_s |
| memory | mem_copy csynth at max burst 16 (the traced masters) | 16.37 | L3.json rows/hls/b16: vitis_run_s |
| memory | mem_copy csynth at max burst 32 (the traced masters) | 16.54 | L3.json rows/hls/b32: vitis_run_s |
| memory | burst timing traced at 40 points (banks x rate x burst x mapping): system flow through system_xsi (2x2 and 2x4 crossbar IPs included) | 536.9 | L3.json rows/point/*: flow.wall_s |
| crossbar | resources 2x1 SAMD 64-bit: IP + synth + impl | 143.1 | L4.json rows/xbar/2x1/SAMD/d64: wall_s |
| crossbar | resources 2x2 SAMD 64-bit: IP + synth + impl | 158.5 | L4.json rows/xbar/2x2/SAMD/d64: wall_s |
| crossbar | resources 3x1 SAMD 64-bit: IP + synth + impl | 158.5 | L4.json rows/xbar/3x1/SAMD/d64: wall_s |
| sample buffer | resources at depth 256: codegen + csynth + system_rtl + OOC synthesis | 93.9 | L4.json rows/rf/d256: wall_s + 15.34 s csynth in the first attempt (logs/l4_events.jsonl) |
| sample buffer | resources at depth 1024: codegen + csynth + system_rtl + OOC synthesis | 93.2 | L4.json rows/rf/d1024: wall_s |
| sample buffer | resources at depth 8192: codegen + csynth + system_rtl + OOC synthesis | 93.3 | L4.json rows/rf/d8192: wall_s |
| MemRStream/MemWStream | resources at burst 4: OOC synthesis | 94.7 | L4.json rows/mc/b4: wall_s (its csynth is charged under memory) |
| MemRStream/MemWStream | resources at burst 32: OOC synthesis | 95.7 | L4.json rows/mc/b32: wall_s (its csynth is charged under memory) |
| **total** |  | **1666.3** (0.46 h) |  |

The rest of L4 (charged only in the conservative variant):

| unit | run | tool-seconds | source |
|---|---|---|---|
| crossbar | resources 2x1 SASD 64-bit: IP + synth + impl | 144.6 | L4.json rows/xbar/2x1/SASD/d64: wall_s |
| crossbar | resources 2x1 SAMD 128-bit: IP + synth + impl | 177.9 | L4.json rows/xbar/2x1/SAMD/d128: wall_s |
| crossbar | resources 2x1 SASD 128-bit: IP + synth + impl | 162.6 | L4.json rows/xbar/2x1/SASD/d128: wall_s |
| crossbar | resources 2x2 SASD 64-bit: IP + synth + impl | 154.9 | L4.json rows/xbar/2x2/SASD/d64: wall_s |
| crossbar | resources 2x2 SAMD 128-bit: IP + synth + impl | 159.9 | L4.json rows/xbar/2x2/SAMD/d128: wall_s |
| crossbar | resources 2x2 SASD 128-bit: IP + synth + impl | 156.1 | L4.json rows/xbar/2x2/SASD/d128: wall_s |
| crossbar | resources 3x1 SASD 64-bit: IP + synth + impl | 155.0 | L4.json rows/xbar/3x1/SASD/d64: wall_s |
| crossbar | resources 3x1 SAMD 128-bit: IP + synth + impl | 160.8 | L4.json rows/xbar/3x1/SAMD/d128: wall_s |
| crossbar | resources 3x1 SASD 128-bit: IP + synth + impl | 155.9 | L4.json rows/xbar/3x1/SASD/d128: wall_s |
| sample buffer | resources at depth 512: codegen + csynth + system_rtl + OOC synthesis | 93.0 | L4.json rows/rf/d512: wall_s |
| sample buffer | resources at depth 2048: codegen + csynth + system_rtl + OOC synthesis | 93.4 | L4.json rows/rf/d2048: wall_s |
| sample buffer | resources at depth 4096: codegen + csynth + system_rtl + OOC synthesis | 93.3 | L4.json rows/rf/d4096: wall_s |
| MemRStream/MemWStream | resources at burst 8: OOC synthesis | 95.9 | L4.json rows/mc/b8: wall_s (its csynth is charged under memory) |
| MemRStream/MemWStream | resources at burst 16: OOC synthesis | 96.0 | L4.json rows/mc/b16: wall_s (its csynth is charged under memory) |
| **conservative total** |  | **3565.6** (0.99 h) |  |

Not charged:

| unit | what | seconds | source |
|---|---|---|---|
| traffic generator | not hardware: made up in S1, nothing to measure |  |  |
| data-dependent stage | not hardware: made up in S1 (a sweep of the DUT stage would go here) |  |  |
| tool rates | L1's speed runs: they set the harness's charges, not a model's input | 1232.0 | L1.json rows/*/run/*, */build: wall_s |
| development | the first memcal (failed: span too small), the L3 test point, the probes of the system flows before VIV was set |  | logs/l3.out, l3test.out, probe_*.log |

The charge is a quarter to a half of the plan's 1-2 h guess (and 1/23 of dse_cg's 10.6 h): the parts are
small and fast to build and simulate.  It does not include the traffic generator or the
data-dependent stage (not hardware).

## Surprises

1. **The ratio.**  pysim is only 4.5-24x faster than XSI at the toy's size (CG: 300x), and XSI is
   28-150x faster than on the CG system.  Speed alone may not separate the arms (S0 Q3).
2. **Round robin, and it matters with pipelined masters.**  The AMD crossbar arbitrates round robin
   (with its pointer kept from the last grant, so a tie goes to the master not served last), not in
   request order as pysim does.  With masters that hold at most one request at the slave (the BFM
   hosts; an HLS master as pysim models it, burst after burst) the two orders coincide.  With masters
   that queue several (an HLS reader requesting ahead: PipeMaster, 4 in flight), pysim's request order
   serves runs of 4 per master where the IP alternates: per-burst errors of 48-82 cycles on spans
   that agree within 5 %.  That is exactly the "effect left out" a 10^-4 tail would see.
3. **SASD serializes reads with writes**: mixed traffic takes twice pysim's prediction (pysim's slave
   has independent read and write channels).  The toy should use SAMD (the system flow's default) or
   model SASD as half duplex.
4. **dse_cg's 21-cycle write is the vector unit's, not a law**: `MemWStream` writes a 16-beat burst
   every 19 cycles (n + 3), waiting for each B.  The read law (2n + 2, turnaround 1) holds exactly.
5. **The bank count is not the knob; the mapping is.**  1, 2 and 4 banks give identical cycles; what
   costs is a reader and a writer on one bank (+53 % at the BRAM leaf, +89 % at the one-cycle leaf,
   16 beats).  The toy's "not monotone" requirement (section 2) can rest on the address mapping.
6. `system_synth` cannot synthesize a system with no crossbar (above).

## Files

In `examples/toy_s0b_lab/` (branch `lab/toy_s0b`): `common.py` (results files, load snapshots, the
run.sh wrapper), `l1_speed.py`, `pipe_master.h` + `l2_xbar.py`, `l3_mem.py`, `l4_res.py`,
`l5_charge.py`, `note_tables.py` (this note's tables from the JSON), `calibration.py` (L5's charge),
this `NOTE.md`.  Re-run any task with `~/sundeep/toy/b/lab.sh <log> <module> <command>` (setsid it):
each skips what its JSON already records.  On this machine export `VIV=/tools/Xilinx/2025.1/Vivado`
first (`~/sundeep/toy/b/env.sh` does).
