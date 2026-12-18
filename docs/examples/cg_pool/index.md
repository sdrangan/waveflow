---
title: A pool of CG workers
parent: Reference examples
nav_order: 13.5
example_dir: examples/cg_pool
summary: "The library's pool blocks in a harness: CgPool puts n_workers CG workers behind a first-free StreamDispatch (one credit a worker), merges their answers with a round-robin StreamArbiter whose m_sel goes straight back as the dispatcher's credit, and splits the Status onto its own stream with CgSplit. Each job carries its sizes and matrices inline, so answers leave in completion order, matched by tx_id. Link depths follow the pool's rules (a worker's input holds a whole job). Bit-exact against the golden at 1, 2 and 4 workers; 12 mixed jobs finish 1.9x sooner at 2 workers than 1 and 1.7x sooner at 4 than 2 (pysim); at RTL the pool answers every job bit-exact and pysim's status cycles stay within 5% (Vitis HLS / xsim 2025.1, xc7z020 at 100 MHz). Dispatcher and arbiter records filed in xczu48dr_250mhz_vitis2025_1."
---

# A pool of CG workers

## Learning objectives

1. **Send each job to a free worker** with `StreamDispatch` and **merge the answers** with
   `StreamArbiter`, the arbiter's `m_sel` wired back as the dispatcher's credit
   ([a pool of workers](../../guide/systems/shared_kernels.md#a-pool-of-workers);
   `test_the_pool_answers_every_job_once_bit_exact`).
2. **Size the pool's links so it cannot stall mid-job**: a worker's input link holds a whole job, its
   result link its largest burst, the credit link every outstanding credit
   ([StreamDispatch](../../guide/streams/dispatch.md); `test_rtl_pool_answers_every_job_bit_exact`).
3. **Match answers that leave in completion order** by `tx_id`, not by position
   (`answers_by_tx`; `test_rtl_pool_answers_every_job_bit_exact`).
4. **Price the pool from the platform's records**: the blocks' timing and resources looked up on a
   calibrated platform (`platform_dir`), not measured again (`test_more_workers_finish_sooner`).

## What it computes

The [block diagram](diagram.html) is drawn from `CgPool`.

A batch of CG solves `(I + H Hᴴ) X = B` in fixed point, one job a system (`cg_golden.py`): `H` is
`N_RX = 64` by `m` (up to `M_MAX = 32`), `B` and `X` are 64 by `c` (up to `C_MAX = 8`), `t` iterations
(up to `T_MAX = 16`). The pool is the library part; the worker is the example's own.

| parameter | value | meaning |
|---|---|---|
| `n_workers` | 1 to 16 (gated at 1, 2, 4) | workers in the pool; at 1 there is no dispatcher or arbiter |
| dispatcher | `n_out = n_workers`, `bitwidth = 128`, `frame_bursts = 2`, `credits = 1`, `policy = "first_free"` | a job is `Job` then its payload |
| arbiter | `n_in = n_workers`, `bitwidth = 128`, `frame_bursts = 3`, `policy = "round_robin"` | an answer is `Resp`, `X`, `Status` as one frame |
| `JOB_DEPTH`, `RES_DEPTH` | 1,024, 256 words | a whole job; the largest burst |
| `platform_dir` | `None` or a calibrated platform | times the dispatcher and arbiter from its tables |

## Driving it

Every port is 128 bits, command-response ([the protocol](../../guide/systems/command_response.md)):

- `s_in`: `Job(tx_id, m, c, t)`, then `H` and `B` column by column, four samples a word;
- `m_out`: `Resp(tx_id, n)`, then `X` column by column;
- `m_status`: `Status(tx_id, status)`, one a job, after its `X`.

A job whose sizes are out of range (`BAD_ARGS`) or whose payload is the wrong length (`BAD_LEN`) is
answered with `Resp(tx_id, 0)` and the error, and that worker stops; behind the dispatcher that stops the
engine. `jobs(kind)` gives the scenarios (`test`, `mixed`, `bad_args`, `bad_len`), `stimulus` their
bursts, `CgPool.expected_answers` the answers by `tx_id`.

```python
from examples.cg_pool.cg_pool import CgPool
pool = CgPool(name="pool", sim=sim, n_workers=4, platform_dir=None)   # s_in, m_out, m_status
```

## Measured

| what | value | part, clock | tool | source |
|---|---|---|---|---|
| the worker alone, each job's `Status` | pysim within 2 cycles of the RTL | xc7z020, 100 MHz | Vitis HLS / xsim 2025.1 | `test_worker_pysim_cycles_are_the_rtls` |
| the pool at 2 and 4 workers, `mixed` | every job bit-exact; pysim's status cycles within 5% of the RTL | xc7z020, 100 MHz | Vitis HLS / xsim 2025.1 | `test_rtl_pool_answers_every_job_bit_exact` |
| speed-up, 12 `mixed` jobs | 1.9x from 1 to 2 workers, 1.7x from 2 to 4 | | pysim | `test_more_workers_finish_sooner` |
| `StreamDispatch`, 2 / 4 workers, first-free, 1 credit, 128 bits | 641 / 1,266 LUT, 396 / 820 FF, no DSP or BRAM | xczu48dr, 4 ns | csynth, Vitis HLS 2025.1 | [its resources](../../guide/streams/dispatch.md#its-resources) |
| `StreamArbiter`, 2 / 4 inputs, round-robin | 357 / 677 LUT (1 burst), no DSP or BRAM | xczu48dr, 4 ns | csynth, Vitis HLS 2025.1 | [its resources](../../guide/streams/arbiter.md#its-resources) |

The records are filed in `waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/`
(`stream_dispatch-*`, `stream_arbiter-*`): 2 and 4 ports, 32, 64 and 128 bits, 1- and 2-burst frames,
both policies.

<!-- records:begin -->
**Records:** [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules) (`stream_dispatch-*`); [`waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules/`](https://github.com/sdrangan/waveflow/tree/main/waveflow/calib/platforms/xczu48dr_250mhz_vitis2025_1/modules) (`stream_arbiter-*`).
<!-- records:end -->

## Estimating a configuration not measured

The blocks have no DSP or BRAM. The dispatcher's LUTs grow about one a bit a worker (each output has its
own copy pipeline); the arbiter's do not grow with the width. Round-robin costs the dispatcher about 190
LUT more than first-free at 2 workers and 480 at 4. 8 and 16 ports are not filed: at 16 workers and 128
bits the dispatcher routes at 6,611 LUT and 14,098 FF, the arbiter at 5,319 LUT and 9,252 FF, both
meeting 4 ns (Vivado 2025.1). Between jobs the dispatcher idles 3 to 5 cycles under first-free at 2 to 16
workers (100 MHz), so a pool of short jobs loses that share of its input rate; the worker itself is
priced by its own `CYC` table (`job_cycles(m, c, t)`).

## Using it

`from waveflow.streams.dispatch import StreamDispatch` and `from waveflow.streams.arbiter import StreamArbiter`,
and wire them as `CgPool.__post_init__` does: `dsp.m_out[k] -> worker k -> arb.s_in[k]`,
`arb.m_sel -> dsp.s_free`, the link depths from the rules above. Replace `CgWorker` with your worker;
keep its answer one frame on one port, so a single arbiter merges it and its `m_sel` is the credit.
`CgSplit` is needed only to put the `Status` on its own stream.

## Run it

```bash
python -m pytest tests/examples/test_cg_pool.py -m "not xsi and not vitis"     # pysim
python -m examples.cg_pool.cg_pool_build --through pool4_compare                # the pool at 4 workers, at RTL
python -m pytest tests/examples/test_cg_pool.py -m xsi
```
