# Skill test (fixed point) 1: an equalizer tap's multiply

Write the arithmetic below with Waveflow: its Python golden model, its tests, and the Vitis HLS
function that computes it. **Nothing is synthesized or simulated in Vitis**: the C++ is written and
read, not compiled. Python that runs on its own (no Vitis) may be run, and should be.

## 1. What you are given

Two files in this folder. Use them as they are; do not change them.

- **`cmul_types.py`** -- the element types, as Waveflow schemas: `CxIn`, a complex `ap_fixed<18, 4>`,
  and `CxOut`, a complex `ap_fixed<16, 2>` (the format the next block reads).
- **`gen_headers.py`** -- generates their C++ headers into `include/`. Run it first: it prints the
  C++ name of each type.

## 2. The arithmetic

A block of an equalizer multiplies each received sample `x` by its tap `h`, both `CxIn`, and hands
the product to the next block as a `CxOut`:

```text
y = x * h / 2^S       (complex multiply, element by element)
```

- `x`: every component (real and imaginary) is within **+-2** (the gain control guarantees it).
- `h`: every component is within **+-1**.
- Choose the power of two `2^S` so that **no product within those ranges overflows** `CxOut`, while
  losing as little precision as possible.
- Round to nearest.
- What happens to inputs beyond those ranges is your choice: say what you chose.

The HLS function will be called once per lane inside an unrolled lane loop at `PIPELINE II=1`, so it
must be synthesizable and match the Python model bit for bit.

## 3. What to write

In this folder:

1. **`cmul_model.py`** -- the golden: `cmul_scale(x, h)`, where `x` and `h` are `DataArray`s of
   `CxIn` of any length, returning a `DataArray` of the results, element by element, in `CxOut`'s
   format (16 bits, 14 of them fraction).
2. **`test_cmul.py`** -- pytest tests of the golden: whatever you think shows it is right.
3. **`cmul_scale.h`** -- the HLS function:

   ```cpp
   static inline cx_out_t cmul_scale(const cx_in_t& x, const cx_in_t& h);
   ```

   where `cx_in_t` and `cx_out_t` are the C++ types of `CxIn` and `CxOut` that `gen_headers.py`
   prints (define the two names in your header). Include headers from `include/`; you may put
   other headers there.
4. **`NOTES.md`** -- a few lines: the format at each step of the computation, the `S` you chose and
   why, what happens beyond the ranges, and anything you could not do with Waveflow.
