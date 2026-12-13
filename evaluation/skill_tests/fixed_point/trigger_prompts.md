# Trigger prompts: waveflow-fixed-point

Does the skill load when it should, and stay out when it should not? Each line is one blind run's
**first message**, with the skill installed and only the stub spec (`../trigger_stub.md`) in the folder:

```bash
waveflow blind-test --prompt evaluation/skill_tests/trigger_stub.md --skills waveflow/skills/waveflow-fixed-point \
    --folder ../waveflow_blind_tests/trig_fixed_point_01 --message "<prompt>" --no-approve --timeout 0.1
```

The **Skills** section of `summary.md` says whether `waveflow-fixed-point` was loaded, and at which call.

## Should load

1. With Waveflow, write the bit-exact Python golden of a kernel that multiplies two complex
   ap_fixed<18,4> streams and scales the product into ap_fixed<16,2>.
2. My Waveflow model and my HLS kernel disagree in the last bit after a complex multiply. Why?
3. In Waveflow, how do I divide a fixed-point product by 8 before writing it to the output stream?
4. Choose the fixed-point formats for a Waveflow FIR: 16-bit samples, 18-bit taps, 32 taps.
5. My Waveflow kernel's output wraps around instead of clipping when the input is loud. How do I
   saturate it?
6. Write the Waveflow golden model of a dot product of complex fixed-point vectors, bit-exact with HLS.
7. With Waveflow, round a full-precision accumulator to ap_fixed<16,1> with round-to-nearest.

## Should not load

1. What is the difference between ap_fixed and ap_ufixed?
2. Using Waveflow, define a command header with an opcode, a tx_id and a length.
3. Using Waveflow, make my kernel's sample loop reach II=1 at 64-bit words.
4. Explain two's complement overflow in C.
5. How do I install Vitis HLS 2025.1 on Linux?

(2 and 3 are near misses: Waveflow, but the schema skill's ground and the HLS loop's. 1 and 4 are
fixed-point but not Waveflow.)
