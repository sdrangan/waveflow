// One complex-MAC lane of the Wiener FIR, built from 3 DSP48E2-style slices (Karatsuba).
//   (a + jb)(c + jd):  k1 = c(a+b), k2 = a(d-c), k3 = b(c+d);  Re = k1 - k3, Im = k1 + k2
// The host stores taps as {c, d-c, c+d}; the only pre-add is on the data (a+b), which maps to
// the DSP48E2 A/D pre-adder. Each DSP accumulates its partial product over the L taps of one
// output (first = reload). Final adds, round-half-up and saturation are in fabric.
// Pipeline: in-reg -> AD/A2 -> M -> P -> out : 5 cycles after the last tap.
module wfir_lane #(
    parameter int DI   = 17,   // input data I/Q width (LS pilots y*conj(s))
    parameter int DO   = 16,   // output I/Q width
    parameter int CW   = 16,   // tap width (Q1.15)
    parameter int FRAC = 15,   // tap fraction bits
    parameter int PW   = 48    // accumulator width
) (
    input  logic                 clk,
    input  logic                 vld_i,
    input  logic                 first_i,
    input  logic                 last_i,
    input  logic signed [DI-1:0] a_i, b_i,
    input  logic signed [CW-1:0] c_i,
    input  logic signed [CW:0]   dmc_i,
    input  logic signed [CW:0]   cpd_i,
    output logic                 vld_o,
    output logic signed [DO-1:0] re_o, im_o
);
    logic signed [DI-1:0] a1, b1, a2, b2;
    logic signed [CW-1:0] c1, c2;
    logic signed [CW:0]   dmc1, cpd1, dmc2, cpd2;
    logic signed [DI:0]   ad2;
    logic signed [DI+CW+1:0] m1, m2, m3;
    logic signed [PW-1:0] p1, p2, p3;
    logic [3:0] vld_d, first_d, last_d;
    wire signed [PW-1:0] m1x = m1, m2x = m2, m3x = m3;   // sign-extend

    always_ff @(posedge clk) begin
        a1 <= a_i; b1 <= b_i; c1 <= c_i; dmc1 <= dmc_i; cpd1 <= cpd_i;
        ad2 <= a1 + b1; a2 <= a1; b2 <= b1; c2 <= c1; dmc2 <= dmc1; cpd2 <= cpd1;
        m1 <= c2 * ad2;
        m2 <= a2 * dmc2;
        m3 <= b2 * cpd2;
        vld_d   <= {vld_d[2:0],   vld_i};
        first_d <= {first_d[2:0], first_i};
        last_d  <= {last_d[2:0],  last_i};
        if (vld_d[2]) begin
            p1 <= first_d[2] ? m1x : p1 + m1x;
            p2 <= first_d[2] ? m2x : p2 + m2x;
            p3 <= first_d[2] ? m3x : p3 + m3x;
        end
    end

    localparam logic signed [PW:0] RC   = 1 <<< (FRAC-1);
    localparam logic signed [PW:0] MAXV = (1 <<< (DO-1)) - 1;
    localparam logic signed [PW:0] MINV = -(1 <<< (DO-1));
    wire signed [PW:0] sre = {p1[PW-1], p1} - {p3[PW-1], p3};
    wire signed [PW:0] sim = {p1[PW-1], p1} + {p2[PW-1], p2};
    wire signed [PW:0] rre = (sre + RC) >>> FRAC;
    wire signed [PW:0] rim = (sim + RC) >>> FRAC;
    wire signed [DO-1:0] qre = (rre > MAXV) ? MAXV[DO-1:0] : (rre < MINV) ? MINV[DO-1:0] : rre[DO-1:0];
    wire signed [DO-1:0] qim = (rim > MAXV) ? MAXV[DO-1:0] : (rim < MINV) ? MINV[DO-1:0] : rim[DO-1:0];

    always_ff @(posedge clk) begin
        vld_o <= vld_d[3] & last_d[3] & vld_d[3];
        re_o  <= qre;
        im_o  <= qim;
    end
endmodule
