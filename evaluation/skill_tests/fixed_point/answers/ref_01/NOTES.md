# Notes (reference answer)

**Formats.** `x`, `h`: `ap_fixed<18,4>` a component. `x * h` (`cmult`): `ap_fixed<37,9>`, exact.
`/ 2^S` (`cshift`): `ap_fixed<37,7>`, the binary point moved, no bit changed. `y`: one quantization
into `ap_fixed<16,2, AP_RND, AP_SAT>`, stored as `CxOut` (`ap_fixed<16,2>`).

**S = 2.** A component of the product is `ar br - ai bi` (or `ar bi + ai br`), at most
`2*1 + 2*1 = 4` in magnitude, reached at a corner (`x = 2 + 2j`, `h = 1 - 1j`). `CxOut` holds
`[-2, 2)`: `/2` puts 4 on 2, which saturates; `/4` puts it on 1. So `S = 2`, and only the final
rounding loses anything: within half a step, `2^-15`, of `x * h / 4` a component (tested against
floating point).

**Beyond the ranges** the result saturates at `+-2` (less a step), rather than wrapping: the
quantization's own type carries `AP_SAT`, because `CxOut` carries the default `AP_TRN, AP_WRAP`.

**HLS.** The same three calls: `complex_utils::cmult`, `cshift<-2>`, `cx_requantize<cx_out_t,
ap_fixed<16,2,AP_RND,AP_SAT>>`. Not `std::complex` `operator*`, which rounds into `ap_fixed<18,4>`.
