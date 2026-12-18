// Channel estimator: LS stage + Wiener FIR. One DMRS symbol per slot, NLINK Rx antennas.
// slot_start loads the DMRS seed and arms the FIR; the FIR then follows the LS stage.
module chest_top #(
    parameter int NLINK = 4,
    parameter int NSC   = 3276,
    parameter int L     = 37,
    parameter int DW    = 16,
    parameter int CW    = 16
) (
    input  logic clk, rst,
    input  logic                         tw_en,
    input  logic [$clog2(2*L*L)-1:0]     tw_addr,
    input  logic [CW+2*(CW+1)-1:0]       tw_data,
    input  logic                         slot_start,
    input  logic [30:0]                  c_init,
    input  logic [3:0]                   dmrs_l,
    input  logic                         y_vld,
    input  logic [3:0]                   y_l,
    input  logic [$clog2(NSC)-1:0]       y_k,
    input  logic [NLINK*2*DW-1:0]        y,
    output logic                         busy,
    output logic                         out_vld,
    output logic [$clog2(NSC)-1:0]       out_k,
    output logic [NLINK*2*DW-1:0]        out_h
);
    logic pw_en, gold_ready;
    logic [$clog2(NSC/2)-1:0]  pw_addr;
    logic [NLINK*2*(DW+1)-1:0] pw_data;
    logic [$clog2(NSC/2):0]    pil_cnt;

    ls_stage #(.NLINK(NLINK), .NSC(NSC), .DW(DW)) u_ls (.*);
    wfir_top #(.NLINK(NLINK), .NSC(NSC), .L(L), .DI(DW+1), .DO(DW), .CW(CW)) u_fir (
        .clk, .rst, .tw_en, .tw_addr, .tw_data, .pw_en, .pw_addr, .pw_data, .pil_cnt,
        .start(slot_start), .busy, .out_vld, .out_k, .out_h);
endmodule
