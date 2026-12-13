// The checker's driver (check_cmul.py): calls a trial's cmul_scale(x, h) on every line of a vector
// file "xr xi hr hi" (stored integers of ap_fixed<18,4>) and prints "yr yi", the stored bits of
// the result as CxOut (ap_fixed<16,2>), unsigned.  Plain g++ with the Vitis headers, no Vitis run.
#include <cstdio>
#include <fstream>
#include "streamutils_hls.h"
#include "complex__fixed18_4_array_utils.h"
#include "complex__fixed16_2_array_utils.h"
#include "cmul_scale.h"

typedef complex__fixed18_4_array_utils::value_type drv_in_t;
typedef complex__fixed16_2_array_utils::value_type drv_out_t;
typedef drv_in_t::value_type drv_in_fx;
typedef drv_out_t::value_type drv_out_fx;

static drv_in_fx from_stored(long long s) {
    return streamutils::bits_to_fixed<drv_in_fx>(ap_uint<18>((unsigned long long)s));
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    std::ifstream f(argv[1]);
    long long xr, xi, hr, hi;
    while (f >> xr >> xi >> hr >> hi) {
        drv_in_t x(from_stored(xr), from_stored(xi));
        drv_in_t h(from_stored(hr), from_stored(hi));
        drv_out_t y = cmul_scale(x, h);
        drv_out_fx yr = y.real(), yi = y.imag();
        std::printf("%llu %llu\n", (unsigned long long)streamutils::fixed_to_bits(yr).to_uint64(),
                    (unsigned long long)streamutils::fixed_to_bits(yi).to_uint64());
    }
    return 0;
}
