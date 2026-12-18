// Profile-aware Wiener FIR core (streaming start).
// NLINK lanes (one per Rx antenna) run in lockstep on the same output subcarrier k and share
// one address generator and one tap-RAM read port.
//   start(k) = clamp(k/2 - (L-1)/2, 0, NP-L)    first pilot of the window
//   key(k)   = k - 2*start(k)                   tap-set id, 0 .. 2L-1
//   tap address = key*L + i,  pilot address = start + i
// Streaming: an output starts only when its whole window has been written (start + L <= pil_cnt),
// so the FIR can be kicked off at slot start and follows the LS stage.
module wfir_top #(
    parameter int NLINK = 4,
    parameter int NSC   = 3276,
    parameter int L     = 37,
    parameter int DI    = 17,
    parameter int DO    = 16,
    parameter int CW    = 16
) (
    input  logic clk, rst,
    input  logic                         tw_en,
    input  logic [$clog2(2*L*L)-1:0]     tw_addr,
    input  logic [CW+2*(CW+1)-1:0]       tw_data,      // {c, d-c, c+d}
    input  logic                         pw_en,
    input  logic [$clog2(NSC/2)-1:0]     pw_addr,
    input  logic [NLINK*2*DI-1:0]        pw_data,      // all links in parallel
    input  logic [$clog2(NSC/2):0]       pil_cnt,
    input  logic                         start,
    output logic                         busy,
    output logic                         out_vld,
    output logic [$clog2(NSC)-1:0]       out_k,
    output logic [NLINK*2*DO-1:0]        out_h
);
    localparam int NP  = NSC / 2;
    localparam int TW  = CW + 2*(CW+1);
    localparam int HL  = (L - 1) / 2;
    localparam int KW  = $clog2(NSC);
    localparam int PAW = $clog2(NP);
    localparam int TAW = $clog2(2*L*L);

    // ---------------- memories (1-cycle registered read)
    logic [TW-1:0]   tap_ram [0:2*L*L-1];
    logic [TW-1:0]   tap_q;
    logic [2*DI-1:0] pil_q [0:NLINK-1];
    logic [TAW-1:0]  tap_a;
    logic [PAW-1:0]  pil_a;

    always_ff @(posedge clk) begin
        if (tw_en) tap_ram[tw_addr] <= tw_data;
        tap_q <= tap_ram[tap_a];
    end
    genvar gl;
    generate for (gl = 0; gl < NLINK; gl = gl + 1) begin : g_pil
        logic [2*DI-1:0] ram [0:NP-1];
        always_ff @(posedge clk) begin
            if (pw_en) ram[pw_addr] <= pw_data[gl*2*DI +: 2*DI];
            pil_q[gl] <= ram[pil_a];
        end
    end endgenerate

    // ---------------- address generator (adders only)
    localparam logic [TAW-1:0] LT = L;
    logic [KW-1:0]        k;
    logic [$clog2(L)-1:0] i;
    logic [PAW-1:0]       st;
    logic [TAW-1:0]       base;
    logic                 run;

    wire [KW-1:0]  k1    = k + 1'b1;
    wire [KW-1:0]  half  = k1 >> 1;
    wire [PAW-1:0] st_nx = (half < HL) ? '0 :
                           (half - HL > NP - L) ? (NP - L) : (half - HL);
    // window ready?  (only checked at the first tap of an output)
    wire ready = (i != 0) || ({1'b0, st} + L <= pil_cnt);
    wire adv   = run && ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            run <= 1'b0; k <= '0; i <= '0; st <= '0; base <= '0;
        end else if (start && !run) begin
            run <= 1'b1; k <= '0; i <= '0; st <= '0; base <= '0;
        end else if (adv) begin
            if (i == L-1) begin
                i <= '0;
                if (k == NSC-1) run <= 1'b0;
                else begin
                    k    <= k1;
                    st   <= st_nx;
                    base <= (st_nx == st) ? base + LT : base - LT;
                end
            end else
                i <= i + 1'b1;
        end
    end

    assign tap_a = base + i;
    assign pil_a = st + i;

    logic vld_r, first_r, last_r;
    always_ff @(posedge clk) begin
        vld_r   <= adv;
        first_r <= adv && (i == 0);
        last_r  <= adv && (i == L-1);
    end

    // ---------------- lanes
    logic [NLINK-1:0] lane_vld;
    generate for (gl = 0; gl < NLINK; gl = gl + 1) begin : g_lane
        wfir_lane #(.DI(DI), .DO(DO), .CW(CW)) u_lane (
            .clk(clk), .vld_i(vld_r), .first_i(first_r), .last_i(last_r),
            .a_i(pil_q[gl][2*DI-1:DI]), .b_i(pil_q[gl][DI-1:0]),
            .c_i(tap_q[TW-1 -: CW]), .dmc_i(tap_q[2*(CW+1)-1 -: CW+1]), .cpd_i(tap_q[CW:0]),
            .vld_o(lane_vld[gl]),
            .re_o(out_h[gl*2*DO + DO +: DO]), .im_o(out_h[gl*2*DO +: DO])
        );
    end endgenerate

    assign out_vld = lane_vld[0];
    always_ff @(posedge clk) begin
        if (rst || (start && !run)) out_k <= '0;
        else if (out_vld)           out_k <= out_k + 1'b1;
    end
    assign busy = run | vld_r;
endmodule
