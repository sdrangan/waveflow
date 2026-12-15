# Trigger prompts: waveflow-performance

Does the skill load when it should, and stay out when it should not? Each line is one blind run's
**first message**, with the skill installed and only the stub spec (`../trigger_stub.md`) in the folder:

```bash
waveflow blind-test --prompt evaluation/skill_tests/trigger_stub.md --skills waveflow/skills/waveflow-performance \
    --folder ../waveflow_blind_tests/trig_performance_01 --message "<prompt>" --no-approve --timeout 0.1
```

The **Skills** section of `summary.md` says whether `waveflow-performance` was loaded, and at which call.

## Should load

1. Roughly what throughput could I get for a 1024-point FFT filter bank on 10% of an RFSoC, with Waveflow?
2. My Waveflow kernel's pysim cycle count is 8% short of the RTL. How do I fix its timing model?
3. How do I calibrate the timing of a Waveflow stage at RTL?
4. With Waveflow, how many copies of my kernel fit in an xczu48dr?
5. My Waveflow composite's pysim doesn't match its RTL: can I just add a delay to make it match?

## Should not load

1. With Waveflow, define the message schema for a radar detection report: range bin, Doppler bin,
   power.
2. Write the Vitis HLS body for my Waveflow kernel's sample loop at II=1.
3. With Waveflow, split my FIR kernel into two stages that run concurrently.
4. What is Amdahl's law?
5. How do I install Vivado 2025.1?

(1 to 3 are near misses: Waveflow, but the schema, HLS-body and pipeline skills' ground. Prompt 2 of
*should load* is a near miss the other way: it mentions RTL but is about the timing model.)
