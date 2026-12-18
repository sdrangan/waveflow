// LS stage for DMRS type 1, single CDM group (port 1000, w_f = w_t = 1), CRB 0 = first subcarrier.
// Pilot j sits on subcarrier k = 2j of DMRS symbol dmrs_l and carries
//   r(j) = ((1-2c(2j)) + j(1-2c(2j+1))) / sqrt(2),   c = 38.211 Gold sequence seeded by c_init.
// Output u = y * conj(s) with s = sqrt(2) r in {+-1 +-j}: adds/subtracts only, 1 extra bit.
// The 1/sqrt(2) is folded into the host taps. All NLINK antennas are handled in parallel.
// Gold generator: 2 bits per cycle; the 1600-bit warm-up (800 cycles) runs after slot_start.
module ls_stage #(
    parameter int NLINK = 4,
    parameter int NSC   = 3276,
    parameter int DW    = 16     // FFT output I/Q width
) (
    input  logic clk, rst,
    input  logic                     slot_start,   // pulse: load c_init and dmrs_l
    input  logic [30:0]              c_init,
    input  logic [3:0]               dmrs_l,
    // frequency-domain symbols, all antennas in parallel  {ant N-1..0}{re, im}
    input  logic                     y_vld,
    input  logic [3:0]               y_l,
    input  logic [$clog2(NSC)-1:0]   y_k,
    input  logic [NLINK*2*DW-1:0]    y,
    // LS pilots
    output logic                     pw_en,
    output logic [$clog2(NSC/2)-1:0] pw_addr,
    output logic [NLINK*2*(DW+1)-1:0] pw_data,
    output logic [$clog2(NSC/2):0]   pil_cnt,      // pilots written for this slot
    output logic                     gold_ready
);
    localparam int NC = 1600;
    logic [30:0] x1, x2;
    logic [10:0] warm;
    logic [3:0]  l_dm;

    // two LFSR steps per cycle (bit 0 = x(n)); x1: x(n+31)=x(n+3)+x(n), x2: +x(n+2)+x(n+1)
    wire [30:0] x1a = {x1[3] ^ x1[0], x1[30:1]};
    wire [30:0] x1b = {x1a[3] ^ x1a[0], x1a[30:1]};
    wire [30:0] x2a = {x2[3] ^ x2[2] ^ x2[1] ^ x2[0], x2[30:1]};
    wire [30:0] x2b = {x2a[3] ^ x2a[2] ^ x2a[1] ^ x2a[0], x2a[30:1]};
    wire c0 = x1[0] ^ x2[0];      // c(2j)
    wire c1 = x1a[0] ^ x2a[0];    // c(2j+1)

    wire pil = y_vld && gold_ready && (y_l == l_dm) && !y_k[0];

    always_ff @(posedge clk) begin
        if (rst) begin
            warm <= '0; gold_ready <= 1'b0;
        end else if (slot_start) begin
            x1 <= 31'd1; x2 <= c_init; l_dm <= dmrs_l; warm <= NC/2; gold_ready <= 1'b0;
        end else if (warm != 0) begin
            x1 <= x1b; x2 <= x2b; warm <= warm - 1'b1;
            if (warm == 1) gold_ready <= 1'b1;
        end else if (pil) begin
            x1 <= x1b; x2 <= x2b;
        end
    end

    // u = y * conj(s), s = sI + j sQ, sI = 1-2c0, sQ = 1-2c1
    //   uI = yI sI + yQ sQ,  uQ = yQ sI - yI sQ
    genvar ga;
    generate for (ga = 0; ga < NLINK; ga = ga + 1) begin : g_ant
        wire signed [DW-1:0] yi = y[ga*2*DW + DW +: DW];
        wire signed [DW-1:0] yq = y[ga*2*DW +: DW];
        wire signed [DW:0] yi_x = yi, yq_x = yq;                 // sign-extend
        wire signed [DW:0] ui = (c0 ? -yi_x : yi_x) + (c1 ? -yq_x : yq_x);   // yI sI + yQ sQ
        wire signed [DW:0] uq = (c0 ? -yq_x : yq_x) - (c1 ? -yi_x : yi_x);   // yQ sI - yI sQ
        always_ff @(posedge clk) pw_data[ga*2*(DW+1) +: 2*(DW+1)] <= {ui, uq};
    end endgenerate

    always_ff @(posedge clk) begin
        pw_en   <= pil;
        pw_addr <= y_k >> 1;
        if (rst || slot_start) pil_cnt <= '0;
        else if (pw_en)        pil_cnt <= pil_cnt + 1'b1;
    end
endmodule
