`timescale 1ns/1ps
// Unseen complex sequential blind-test module 2:
// Multi-cycle handshaked signed shift-add/sub iterative ALU with active-high sync reset.
module iter_signed_alu (
    input  wire        clk,
    input  wire        rst,
    input  wire        start,
    input  wire        res_ready,
    input  wire        sign_mode,
    input  wire        op_mode,
    input  wire [7:0]  op_a,
    input  wire [7:0]  op_b,
    output reg         res_valid,
    output wire [15:0] result_out,
    output wire        busy
);

    localparam ST_IDLE = 2'd0;
    localparam ST_RUN  = 2'd1;
    localparam ST_DONE = 2'd2;

    reg [1:0] state;
    reg [2:0] step_cnt;
    reg [7:0] a_save;      // Only sign bit a_save[7] is read after capture
    reg [7:0] b_save;      // Only sign bit b_save[7] is read after capture
    reg [7:0] acc_hi;
    reg [7:0] acc_lo;
    reg [8:0] neg_b_reg;

    // Multiple independent two's complement units active in mutually-exclusive cycles
    wire [7:0] abs_a = (sign_mode & op_a[7]) ? (~op_a + 8'd1) : op_a;
    wire [7:0] abs_b = (sign_mode & op_b[7]) ? (~op_b + 8'd1) : op_b;
    wire [8:0] neg_b_init = ~{1'b0, abs_b} + 9'd1;

    wire [7:0] rem_reg = acc_hi;
    wire [7:0] quo_reg = acc_lo;
    wire [7:0] final_rem = (sign_mode & a_save[7]) ? (~rem_reg + 8'd1) : rem_reg;
    wire [7:0] final_quo = (sign_mode & (a_save[7] ^ b_save[7])) ? (~quo_reg + 8'd1) : quo_reg;

    assign result_out = {final_rem, final_quo};
    assign busy = (state == ST_RUN);

    // Iterative step arithmetic
    wire       add_carry;
    wire [8:0] add_res;
    wire [8:0] sub_res;
    wire       take_sub;

    assign {add_carry, add_res} = {1'b0, acc_hi} + {1'b0, neg_b_reg[7:0]};
    assign sub_res = {1'b0, acc_hi} + neg_b_reg;
    assign take_sub = op_mode ? add_carry : (~sub_res[8]);

    wire [7:0] next_hi_raw = take_sub ? sub_res[7:0] : acc_hi;
    wire       next_bit    = take_sub;

    always @(posedge clk) begin
        if (rst) begin
            state     <= ST_IDLE;
            step_cnt  <= 3'd0;
            a_save    <= 8'd0;
            b_save    <= 8'd0;
            acc_hi    <= 8'd0;
            acc_lo    <= 8'd0;
            neg_b_reg <= 9'd0;
            res_valid <= 1'b0;
        end else begin
            case (state)
                ST_IDLE: begin
                    if (start && !res_valid) begin
                        a_save    <= op_a;
                        b_save    <= op_b;
                        acc_hi    <= 8'd0;
                        acc_lo    <= abs_a;
                        neg_b_reg <= neg_b_init;
                        step_cnt  <= 3'd0;
                        state     <= ST_RUN;
                    end
                end
                ST_RUN: begin
                    if (step_cnt == 3'd7) begin
                        acc_hi    <= next_hi_raw;
                        acc_lo    <= {acc_lo[6:0], next_bit};
                        step_cnt  <= 3'd0;
                        res_valid <= 1'b1;
                        state     <= ST_DONE;
                    end else begin
                        acc_hi    <= {next_hi_raw[6:0], acc_lo[7]};
                        acc_lo    <= {acc_lo[6:0], next_bit};
                        step_cnt  <= step_cnt + 3'd1;
                    end
                end
                ST_DONE: begin
                    if (res_valid && res_ready) begin
                        res_valid <= 1'b0;
                        state     <= ST_IDLE;
                    end
                end
                default: begin
                    state     <= ST_IDLE;
                    res_valid <= 1'b0;
                end
            endcase
        end
    end

endmodule
