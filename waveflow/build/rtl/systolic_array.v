// systolic_array.v -- the systolic engine's processing-element array as hand-written RTL: an R x C
// output-stationary array of complex multiply-accumulate elements, behind two streams, with no
// broadcast control.  plans/systolic_core_v2.md, candidate (e).
//
// The engine's control, its feeding and its output stay in HLS (systolic_engine_core_task.h): the
// feeder (systolic_engine_array_feed_task) sends one EDGE WORD a step, the collector
// (systolic_engine_collect_acc_task) rounds what comes back.  This module holds only what grows with
// R x C, and nothing in it is driven to the whole array:
//
//   * NO STALL.  The array steps every cycle.  A step without an accepted edge word is a bubble: its
//     values are marked invalid by a valid bit that travels with them (xv), and an element adds 0 for
//     an invalid value (the multiplier's output register is reset by the element's own copy of the
//     bit).  Back-pressure stops at the input: s_in_TREADY is a register, low when the output FIFOs
//     could not hold one more tile's results (a credit per tile, NT of them).
//   * NO CLEAR.  The array has no reset.  A tile starts when its FLAG reaches an element (it rides
//     with the row's values): the element latches its sum into its shadow and restarts from the
//     tile's first product.  After a reset the input is held off for FLUSH cycles, so the flags in
//     flight leave the array before anything is accepted; the FIFOs drop what drains meanwhile.
//   * NO MUX.  The drain is a shift chain: when a tile's DRAIN flag reaches the last element of a
//     group of L lanes, the row loads those L shadows into its chain register, which moves TWO rows
//     a step toward the bottom (two interleaved chains, even and odd rows).  Moving two rows a step
//     it never meets the loads of the rows below (the flags reach row i one step after row i - 1),
//     so one register a row drains a group a step per chain without holding anything back.  The two
//     chains end in two small FIFOs, read in turn: the groups leave in the order the HLS core's
//     central drain produced them (dn = i + cg R: per column group cg, the rows), one a word.
//   * Every enable is local and registered: the shadow's load is the element's own flag, the
//     chain's load the group's last element's.
//
// THE EDGE WORD (s_in, EW bits, from bit 0): the X lane group -- R lanes of 2 AW bits, lane i row i's
// value (real low, imaginary high, the wf_lanes order); the B lane group -- C lanes of 2 BW bits, lane
// j column j's value (conj(B) already applied); FLAG (a tile starts with this step's values); DRAIN
// (the tile that ends here goes out); zeros to EW.  Row i's values are delayed i steps and column j's
// j steps inside, so element (i, j) multiplies the values of one edge word.
//
// THE OUTPUT WORD (m_out, OW bits): a lane group of L lanes of 2 ACCW bits -- one group's exact sums,
// unrounded (the collector rounds once, as the model does).
//
// An element (form 4): the four products in DSP48E2s (A, B, M and P registers), the accumulator in a
// P register, restarted by the flag; the latency from its inputs to its sum is 4 cycles, the same in
// every element, so the array's timing is the HLS core's shifted by a constant.
`timescale 1ns/1ps

// A delay of N cycles (N = 0: a wire).  No reset, no enable: a shift register (SRL).
module systolic_delay #(
    parameter integer W = 1,
    parameter integer N = 0
) (
    input  wire         clk,
    input  wire [W-1:0] d,
    output wire [W-1:0] q
);
    generate
        if (N == 0) begin : g_wire
            assign q = d;
        end else begin : g_srl
            reg [W-1:0] sr [0:N-1];
            integer k;
            always @(posedge clk) begin
                sr[0] <= d;
                for (k = 1; k < N; k = k + 1) sr[k] <= sr[k - 1];
            end
            assign q = sr[N - 1];
        end
    endgenerate
endmodule

// N transport registers (N = 0: a wire).  No reset, no enable, and kept as flip-flops (not an SRL):
// the point is that the placer can put each stage somewhere else.
module systolic_pipe #(
    parameter integer W = 1,
    parameter integer N = 0
) (
    input  wire         clk,
    input  wire [W-1:0] d,
    output wire [W-1:0] q
);
    generate
        if (N == 0) begin : g_wire
            assign q = d;
        end else begin : g_ff
            (* shreg_extract = "no" *) reg [W-1:0] sr [0:N-1];
            integer k;
            always @(posedge clk) begin
                sr[0] <= d;
                for (k = 1; k < N; k = k + 1) sr[k] <= sr[k - 1];
            end
            assign q = sr[N - 1];
        end
    endgenerate
endmodule

// One processing element: x moves right, b moves down, a register each; the four products, the
// accumulator and the shadow.
module systolic_pe #(
    parameter integer AW   = 12,
    parameter integer BW   = 13,
    parameter integer ACCW = 34
) (
    input  wire                   clk,
    input  wire signed [AW-1:0]   xr_i,
    input  wire signed [AW-1:0]   xi_i,
    input  wire                   xv_i,     // the value is real (not a bubble)
    input  wire                   f_i,      // a tile starts with it
    input  wire                   d_i,      // and the tile that ends goes out
    input  wire signed [BW-1:0]   br_i,
    input  wire signed [BW-1:0]   bi_i,
    output reg  signed [AW-1:0]   xr_o,
    output reg  signed [AW-1:0]   xi_o,
    // The control registers are kept, each element its own: the bits are EQUAL along an
    // anti-diagonal (every element of one sees a bubble or a flag at the same step), so synthesis
    // would merge them into one register a diagonal driving up to min(R, C) elements across the
    // array -- the broadcast this design exists to avoid (Vivado 2025.1 did, at 16 x 16: fanouts of 55
    // and 421, the worst paths).  dont_touch keeps every control net one element wide.
    (* dont_touch = "true" *) output reg xv_o,
    (* dont_touch = "true" *) output reg f_o,
    (* dont_touch = "true" *) output reg d_o,
    output reg  signed [BW-1:0]   br_o,
    output reg  signed [BW-1:0]   bi_o,
    output reg  signed [ACCW-1:0] shr,      // the shadow: the sums of the tile that ended
    output reg  signed [ACCW-1:0] shi,
    // the shadow just took a tile bound for the output (a group's last lane: its row's chain load
    // select, one bit to every bit of the group -- replicated by synthesis)
    (* max_fanout = 64 *) output reg ld_o
);
    localparam integer PW = AW + BW;
    // signed zeros: an unsigned operand would make the whole expression unsigned
    localparam signed [PW-1:0]   ZP = 0;
    localparam signed [ACCW-1:0] ZA = 0;
    // the neighbours' copies
    always @(posedge clk) begin
        xr_o <= xr_i; xi_o <= xi_i; xv_o <= xv_i; f_o <= f_i; d_o <= d_i;
        br_o <= br_i; bi_o <= bi_i;
    end
    // The real part is acc + ar br - ai bi: ai bi goes first, into its own DSP (A, B, M, P registers),
    // and cascades into the accumulating DSP, which adds ar br and subtracts it (Vivado 2025.1 maps
    // this order to two DSP48E2s and no fabric; acc + ar br - ai bi in the other order took a third).
    // The imaginary part, acc + ar bi + ai br, the same way.  4 DSPs an element.
    // t1: the first products' input registers; the flag and its companions
    reg signed [AW-1:0] ar1, ai1, ar2, ai2;
    reg signed [BW-1:0] br1, bi1, br2, bi2;
    (* dont_touch = "true" *) reg v1, v2, f1, f2, f3, d1, d2, d3;
    always @(posedge clk) begin
        ar1 <= xr_i; ai1 <= xi_i; br1 <= br_i; bi1 <= bi_i;
        v1 <= xv_i; f1 <= f_i; d1 <= d_i;
    end
    // t2: ai*bi and ai*br in their M registers (0 for a bubble); ar and b one register more
    reg signed [PW-1:0] m_ii, m_ir;
    always @(posedge clk) begin
        m_ii <= v1 ? ai1 * bi1 : ZP;
        m_ir <= v1 ? ai1 * br1 : ZP;
        ar2 <= ar1; br2 <= br1; bi2 <= bi1;
        v2 <= v1; f2 <= f1; d2 <= d1;
    end
    // t3: those two in their P registers (cascaded); ar*br and ar*bi in the accumulating DSPs' M
    reg signed [PW-1:0] p_ii, p_ir, m_rr, m_ri;
    always @(posedge clk) begin
        p_ii <= m_ii; p_ir <= m_ir;
        m_rr <= v2 ? ar2 * br2 : ZP;
        m_ri <= v2 ? ar2 * bi2 : ZP;
        f3 <= f2; d3 <= d2;
    end
    // t4: the accumulators; on a flag the shadow takes the sums and the tile restarts from its
    // first products
    reg signed [ACCW-1:0] accr, acci;
    wire signed [ACCW-1:0] base_r = f3 ? ZA : accr;
    wire signed [ACCW-1:0] base_i = f3 ? ZA : acci;
    always @(posedge clk) begin
        accr <= base_r + m_rr - p_ii;
        acci <= base_i + m_ri + p_ir;
        if (f3) begin
            shr <= accr;
            shi <= acci;
        end
        ld_o <= f3 & d3;
    end
endmodule

// A first-word-fall-through FIFO of distributed RAM: dout is the head whenever !empty.
module systolic_fifo #(
    parameter integer W     = 8,
    parameter integer DEPTH = 16       // a power of two
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         push,
    input  wire [W-1:0] din,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         empty
);
    localparam integer PW = (DEPTH <= 2) ? 1 : $clog2(DEPTH);
    (* ram_style = "distributed" *) reg [W-1:0] mem [0:DEPTH-1];
    // the pointers address every LUTRAM of a word up to 2 ACCW L bits wide: replicated by synthesis
    (* max_fanout = 32 *) reg [PW-1:0] wp, rp;
    reg [PW:0]   n;
    assign empty = (n == 0);
    assign dout  = mem[rp];
    always @(posedge clk) begin
        if (push) mem[wp] <= din;
    end
    always @(posedge clk) begin
        if (!rst_n) begin
            wp <= 0; rp <= 0; n <= 0;
        end else begin
            if (push) wp <= wp + 1'b1;
            if (pop && n != 0) rp <= rp + 1'b1;
            n <= n + (push ? 1'b1 : 1'b0) - ((pop && n != 0) ? 1'b1 : 1'b0);
        end
    end
endmodule

module systolic_array #(
    parameter integer R    = 4,
    parameter integer C    = 4,
    parameter integer L    = 4,
    parameter integer AW   = 12,       // a_t (the X values)
    parameter integer BW   = 13,       // ba_t (the B values, one bit wider for conj)
    parameter integer ACCW = 34,       // acc_t (the exact sums)
    parameter integer EW   = 208,      // the edge word: 2 AW R + 2 BW C + 2 bits, to a whole byte
    parameter integer OW   = 272,      // the group word: 2 ACCW L bits, to a whole byte
    parameter integer NT   = 4,        // tiles of results the output FIFOs hold (the credits)
    // Transport stages: free-running registers (no enable, no reset) between the HLS side and the
    // array, IPIPE after the input register and OPIPE between the chains' ends and the FIFOs.  The
    // words are wide and the array's edges far apart, while what drives them on the HLS side (Vitis's
    // register slice, the feeder's block RAM addresses) is control with an enable: the stages let the
    // placer keep that compact and cover the distance with registers that have none.  (At 16 x 16 with
    // none, the slice's 792-bit select and a B bank's address were the worst paths, 3.4 to 3.7 ns of
    // route.)  Each adds a cycle of latency, nothing to the throughput.
    parameter integer IPIPE = 2,
    parameter integer OPIPE = 2
) (
    input  wire          ap_clk,
    input  wire          ap_rst_n,
    input  wire [EW-1:0] s_in_TDATA,
    input  wire          s_in_TVALID,
    output wire          s_in_TREADY,
    output wire [OW-1:0] m_out_TDATA,
    output wire          m_out_TVALID,
    input  wire          m_out_TREADY
);
    localparam integer CG    = C / L;                  // column groups a row
    localparam integer G     = R * CG;                 // groups a tile
    localparam integer XB    = 2 * AW * R;             // the B lane group's first bit
    localparam integer FB    = XB + 2 * BW * C;        // FLAG; DRAIN is FB + 1
    localparam integer GW    = 2 * ACCW * L;           // a group's bits
    localparam integer RE    = R / 2;                  // rows on the odd chain
    localparam integer RV    = R - RE;                 // rows on the even chain
    localparam integer DE    = (NT * RV * CG <= 2) ? 2 : (1 << $clog2(NT * RV * CG));
    localparam integer DO    = (NT * (RE > 0 ? RE : 1) * CG <= 2) ? 2
                               : (1 << $clog2(NT * (RE > 0 ? RE : 1) * CG));
    localparam integer FLUSH = 2 * (R + C) + 16;       // cycles after a reset before any input
    localparam integer FCW   = $clog2(FLUSH + 1);
    localparam integer KW    = (NT <= 1) ? 1 : $clog2(NT + 1);
    localparam integer GCW   = (G <= 1) ? 1 : $clog2(G);

    wire clk = ap_clk;

    // ---- the input: a register, and the credit that gates it -----------------------------------
    reg            in_rdy;
    reg  [KW-1:0]  cred;
    reg  [FCW-1:0] flush;
    wire           acc_w = s_in_TVALID & in_rdy;
    wire           take  = acc_w & s_in_TDATA[FB] & s_in_TDATA[FB + 1];
    wire           give;
    assign s_in_TREADY = in_rdy;

    reg [EW-1:0] e_q0;                 // the edge word, every cycle (no enable)
    reg          v_q0, f_q0;           // it was accepted; and it starts a tile
    always @(posedge clk) begin
        e_q0 <= s_in_TDATA;
        v_q0 <= acc_w;
        f_q0 <= acc_w & s_in_TDATA[FB];
    end
    // the input's transport stages
    wire [EW-1:0] e_q;
    wire          v_q, f_q;
    systolic_pipe #(.W(EW + 2), .N(IPIPE)) u_ipipe (
        .clk(clk), .d({f_q0, v_q0, e_q0}), .q({f_q, v_q, e_q}));

    wire [KW-1:0] cred_n = cred - (take ? 1'b1 : 1'b0) + (give ? 1'b1 : 1'b0);
    always @(posedge clk) begin
        if (!ap_rst_n) begin
            cred   <= NT;
            flush  <= FLUSH;
            in_rdy <= 1'b0;
        end else begin
            cred   <= cred_n;
            if (flush != 0) flush <= flush - 1'b1;
            in_rdy <= (flush <= 1) && (cred_n != 0);
        end
    end

    // ---- the skew: row i's values i steps late, column j's j steps -----------------------------
    wire signed [AW-1:0] rx_r [0:R-1];
    wire signed [AW-1:0] rx_i [0:R-1];
    wire                 rx_v [0:R-1];
    wire                 rx_f [0:R-1];
    wire                 rx_d [0:R-1];
    wire signed [BW-1:0] cb_r [0:C-1];
    wire signed [BW-1:0] cb_i [0:C-1];
    genvar i, j, g;
    generate
        for (i = 0; i < R; i = i + 1) begin : g_rowdl
            wire [2 * AW + 2:0] q;
            systolic_delay #(.W(2 * AW + 3), .N(i)) u_dl (
                .clk(clk),
                .d({e_q[FB + 1], f_q, v_q, e_q[2 * AW * i +: 2 * AW]}),
                .q(q));
            assign rx_r[i] = q[AW - 1:0];
            assign rx_i[i] = q[2 * AW - 1:AW];
            assign rx_v[i] = q[2 * AW];
            assign rx_f[i] = q[2 * AW + 1];
            assign rx_d[i] = q[2 * AW + 2];
        end
        for (j = 0; j < C; j = j + 1) begin : g_coldl
            wire [2 * BW - 1:0] q;
            systolic_delay #(.W(2 * BW), .N(j)) u_dl (
                .clk(clk), .d(e_q[XB + 2 * BW * j +: 2 * BW]), .q(q));
            assign cb_r[j] = q[BW - 1:0];
            assign cb_i[j] = q[2 * BW - 1:BW];
        end
    endgenerate

    // ---- the elements ----------------------------------------------------------------------------
    wire signed [AW-1:0]   xr [0:R-1][0:C-1];
    wire signed [AW-1:0]   xi [0:R-1][0:C-1];
    wire                   xv [0:R-1][0:C-1];
    wire                   xf [0:R-1][0:C-1];
    wire                   xd [0:R-1][0:C-1];
    wire signed [BW-1:0]   br [0:R-1][0:C-1];
    wire signed [BW-1:0]   bi [0:R-1][0:C-1];
    wire signed [ACCW-1:0] sr [0:R-1][0:C-1];
    wire signed [ACCW-1:0] si [0:R-1][0:C-1];
    wire                   ld [0:R-1][0:C-1];
    generate
        for (i = 0; i < R; i = i + 1) begin : g_row
            for (j = 0; j < C; j = j + 1) begin : g_col
                systolic_pe #(.AW(AW), .BW(BW), .ACCW(ACCW)) u_pe (
                    .clk(clk),
                    .xr_i(j == 0 ? rx_r[i] : xr[i][j - 1]),
                    .xi_i(j == 0 ? rx_i[i] : xi[i][j - 1]),
                    .xv_i(j == 0 ? rx_v[i] : xv[i][j - 1]),
                    .f_i (j == 0 ? rx_f[i] : xf[i][j - 1]),
                    .d_i (j == 0 ? rx_d[i] : xd[i][j - 1]),
                    .br_i(i == 0 ? cb_r[j] : br[i - 1][j]),
                    .bi_i(i == 0 ? cb_i[j] : bi[i - 1][j]),
                    .xr_o(xr[i][j]), .xi_o(xi[i][j]), .xv_o(xv[i][j]), .f_o(xf[i][j]),
                    .d_o(xd[i][j]), .br_o(br[i][j]), .bi_o(bi[i][j]),
                    .shr(sr[i][j]), .shi(si[i][j]), .ld_o(ld[i][j]));
            end
        end
    endgenerate

    // ---- the drain: a chain register a row, moving two rows a step -------------------------------
    // Row i loads group cg the step after its last lane's shadow took a tile bound for the output.
    generate
        for (i = 0; i < R; i = i + 1) begin : g_chain
            wire [GW * CG - 1:0] grp;      // the row's groups, cg at [GW cg, GW cg + GW)
            for (g = 0; g < CG; g = g + 1) begin : g_grp
                for (j = 0; j < L; j = j + 1) begin : g_lane
                    assign grp[GW * g + 2 * ACCW * j +: 2 * ACCW] = {si[i][g * L + j], sr[i][g * L + j]};
                end
            end
            // the group whose last lane loaded (one at a time: they are L steps apart)
            reg [GW-1:0] pick;
            reg          any;
            integer k;
            always @(*) begin
                pick = {GW{1'b0}};
                any  = 1'b0;
                for (k = 0; k < CG; k = k + 1) begin
                    if (ld[i][k * L + L - 1]) begin
                        pick = grp[GW * k +: GW];
                        any  = 1'b1;
                    end
                end
            end
            reg [GW-1:0] h;                // the chain register
            reg          hv;
            if (i >= 2) begin : g_link
                always @(posedge clk) begin
                    h  <= any ? pick : g_chain[i - 2].h;
                    hv <= any | g_chain[i - 2].hv;
                end
                // synthesis translate_off
                always @(posedge clk) begin
                    if (any && g_chain[i - 2].hv === 1'b1)
                        $error("systolic_array: drain chain collision at row %0d", i);
                end
                // synthesis translate_on
            end else begin : g_head
                always @(posedge clk) begin
                    h  <= pick;
                    hv <= any;
                end
            end
        end
    endgenerate

    // ---- the chains' ends: two FIFOs, read in the drain order -------------------------------------
    localparam integer LE = ((R - 1) % 2 == 0) ? R - 1 : R - 2;   // the even chain's last row
    localparam integer LO = ((R - 1) % 2 == 1) ? R - 1 : R - 2;   // the odd chain's (R >= 2)
    localparam integer RCW = (R <= 1) ? 1 : $clog2(R);
    wire          live = (flush == 0);
    reg  [GCW-1:0] pos;                // the group to send next, dn = i + cg R (0 .. G - 1)
    (* max_fanout = 64 *) reg [RCW-1:0] prow;   // its row i (its parity selects the FIFO: wide)
    wire [GW-1:0] e_dout, o_dout;
    wire          e_empty, o_empty;
    wire          odd   = (R >= 2) && prow[0];
    wire          ovld  = odd ? !o_empty : !e_empty;
    wire          pop   = ovld & m_out_TREADY;
    // the chains' ends through the output's transport stages
    wire [GW-1:0] te_h, to_h;
    wire          te_v, to_v;
    systolic_pipe #(.W(GW + 1), .N(OPIPE)) u_opipe_e (
        .clk(clk), .d({g_chain[LE].hv, g_chain[LE].h}), .q({te_v, te_h}));
    systolic_fifo #(.W(GW), .DEPTH(DE)) u_fe (
        .clk(clk), .rst_n(ap_rst_n), .push(te_v & live), .din(te_h),
        .pop(pop & !odd), .dout(e_dout), .empty(e_empty));
    generate
        if (R >= 2) begin : g_odd
            systolic_pipe #(.W(GW + 1), .N(OPIPE)) u_opipe_o (
                .clk(clk), .d({g_chain[LO].hv, g_chain[LO].h}), .q({to_v, to_h}));
            systolic_fifo #(.W(GW), .DEPTH(DO)) u_fo (
                .clk(clk), .rst_n(ap_rst_n), .push(to_v & live), .din(to_h),
                .pop(pop & odd), .dout(o_dout), .empty(o_empty));
        end else begin : g_noodd
            assign o_dout  = {GW{1'b0}};
            assign o_empty = 1'b1;
        end
    endgenerate
    assign m_out_TDATA  = {{(OW - GW){1'b0}}, odd ? o_dout : e_dout};
    assign m_out_TVALID = ovld;
    // a tile's G groups sent: its credit back
    assign give = pop && (pos == G - 1);
    always @(posedge clk) begin
        if (!ap_rst_n) begin
            pos  <= 0;
            prow <= 0;
        end else if (pop) begin
            pos  <= (pos == G - 1) ? {GCW{1'b0}} : pos + 1'b1;
            prow <= (prow == R - 1) ? {RCW{1'b0}} : prow + 1'b1;
        end
    end
endmodule
