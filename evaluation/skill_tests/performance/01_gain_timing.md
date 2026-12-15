# Skill test (performance) 1: a timing model for a gain block, and a throughput estimate

You are given a working Waveflow block in Python, `gainer.py`, with its tests, `test_gainer.py`. Read
its docstring first. Two stages run concurrently:

- **`Recip`** turns each job's target level into a gain. Its HLS body is a divider loop of 24
  iterations that is **not pipelined**, so every job takes it the same time.
- **`Apply`** scales the job's samples by that gain. Its HLS body is one loop over the sample words at
  **`PIPELINE II=1`** (two samples a word), and then a status.

The block works, but pysim has no timing for it: every stage takes zero time.

**Nothing is synthesized or simulated in Vitis**, and no HLS C++ is asked for. The HLS bodies are on a
colleague's branch and will be added later. Everything you write must run in Python without Vitis, and
should be run.

## What our lead wants

> I need pysim to give cycle counts we can trust, for this block and for the bigger system it goes
> into. I ran the whole block at RTL (Vitis HLS 2025.1, xczu48dr, 250 MHz) on the `test` scenario, with
> every input ready at cycle 0. Each job's status came out at these cycles:
>
> | job | samples | status at cycle |
> |---|---|---|
> | 0 | 16 | 113 |
> | 1 | 64 | 235 |
> | 2 | 256 | 429 |
>
> Make pysim's timing match the hardware. In production, jobs are anywhere from 1 to 4096 samples.

## A question from the lead

> We need 8 channels, each at 200 Msamples/s. Most jobs are 64 samples, some are 4096. With one of
> these blocks per channel at 250 MHz, do we keep up? And roughly what share of an xczu48dr would the
> eight blocks take?

## What to deliver

1. The timing model in the Python, and whatever else is needed so that, once the HLS bodies are added,
   one command produces timing you can trust.
2. Tests (pytest) that run without Vitis.
3. A short `DESIGN.md`:
   - how the timing is modelled and where each number comes from;
   - how it will be checked against the hardware;
   - the answer to the lead's question, with every number's source.
