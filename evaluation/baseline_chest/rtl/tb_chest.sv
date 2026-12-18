`timescale 1ns/1ps
// Slot-level streaming testbench for chest_top at 250 MHz.
//  * taps written through the host port, then slot_start (seed, DMRS symbol) at t = 0
//  * 14 frequency-domain symbols x 3276 subcarriers x 4 antennas stream in, one subcarrier
//    every 2 cycles, symbol period 8929 cycles (35.714 us)
//  * every estimate is checked bit-exactly; latency is measured from the last LS pilot
//    written to the last estimate out.
module tb_chest;
    localparam int NLINK = 4, NSC = 3276, L = 37, NP = NSC/2, NSYM = 14;
    localparam int SYM = 8929, SPC = 2;           // cycles per symbol / per subcarrier
    localparam real TCLK = 4.0;
    logic clk = 0, rst = 1;
    always #(TCLK/2) clk = ~clk;

    logic tw_en = 0; logic [$clog2(2*L*L)-1:0] tw_addr; logic [49:0] tw_data;
    logic slot_start = 0; logic [30:0] c_init; logic [3:0] dmrs_l;
    logic y_vld = 0; logic [3:0] y_l; logic [$clog2(NSC)-1:0] y_k; logic [NLINK*32-1:0] y;
    logic busy, out_vld; logic [$clog2(NSC)-1:0] out_k; logic [NLINK*32-1:0] out_h;

    chest_top #(.NLINK(NLINK), .NSC(NSC), .L(L)) dut (.*);

    logic [31:0]         prm  [0:1];
    logic [49:0]         taps [0:2*L*L-1];
    logic [NLINK*32-1:0] yin  [0:NSYM*NSC-1];
    logic [NLINK*32-1:0] expv [0:NSC-1];
    int errs = 0, nout = 0;
    longint cyc = 0, c_slot, c_dmrs_end, c_last_pil = -1, c_first_out = -1, c_last_out;

    always @(posedge clk) cyc <= cyc + 1;

    initial begin
        $readmemh("rtl/vec/params.hex", prm);
        $readmemh("rtl/vec/taps.hex", taps);
        $readmemh("rtl/vec/slot_in.hex", yin);
        $readmemh("rtl/vec/expected.hex", expv);
        repeat (4) @(posedge clk); rst <= 0;
        for (int a = 0; a < 2*L*L; a++) begin
            @(posedge clk); tw_en <= 1; tw_addr <= a; tw_data <= taps[a];
        end
        @(posedge clk); tw_en <= 0;
        // ---- slot
        @(posedge clk); slot_start <= 1; c_init <= prm[0][30:0]; dmrs_l <= prm[1][3:0]; c_slot = cyc + 1;
        @(posedge clk); slot_start <= 0;
        for (int l = 0; l < NSYM; l++) begin
            for (int kk = 0; kk < NSC; kk++) begin
                @(posedge clk); y_vld <= 1; y_l <= l; y_k <= kk; y <= yin[l*NSC + kk];
                repeat (SPC-1) begin @(posedge clk); y_vld <= 0; end
            end
            @(posedge clk); y_vld <= 0;
            if (l == prm[1]) c_dmrs_end = cyc;
            while (cyc < c_slot + (l+1)*SYM) @(posedge clk);
        end
        wait (nout == NSC);
        @(posedge clk);
        $display("estimates %0d x %0d links, mismatches %0d -> %s", nout, NLINK, errs,
                 errs == 0 ? "PASS" : "FAIL");
        $display("slot start -> last pilot in     : %0d cycles (%.2f us)", c_last_pil - c_slot, (c_last_pil - c_slot)*TCLK/1000);
        $display("last pilot in -> first estimate : %0d cycles", c_first_out - c_last_pil);
        $display("last pilot in -> last estimate  : %0d cycles = %.2f us  (one slot = 125000 cycles = 500 us)",
                 c_last_out - c_last_pil, (c_last_out - c_last_pil)*TCLK/1000);
        $display("DMRS symbol end -> last estimate: %.2f us; slot start -> last estimate: %.2f us",
                 (c_last_out - c_dmrs_end)*TCLK/1000, (c_last_out - c_slot)*TCLK/1000);
        $finish;
    end

    always @(posedge clk) begin
        if (dut.pw_en && dut.pw_addr == NP-1) c_last_pil = cyc;
        if (out_vld) begin
            if (c_first_out < 0) c_first_out = cyc;
            if (out_h !== expv[out_k]) begin
                errs++;
                if (errs <= 5) $display("k=%0d got %h exp %h", out_k, out_h, expv[out_k]);
            end
            nout++;
            if (out_k == NSC-1) c_last_out = cyc;
        end
    end
endmodule
