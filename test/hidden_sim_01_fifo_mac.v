`timescale 1ns/1ps
// Unseen complex sequential blind-test module 1:
// 4-entry FIFO buffer coupled with a mutually-exclusive add/sub accumulator.
module fifo_mac_ctrl (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       en,
    input  wire       wr_en,
    input  wire       rd_en,
    input  wire       op_sub,
    input  wire [7:0] din_a,
    input  wire [7:0] din_b,
    output reg  [11:0] acc_out,
    output reg         acc_valid,
    output wire        fifo_full,
    output wire        fifo_empty,
    output wire [7:0]  fifo_dout
);

    // 4-entry FIFO storage and pointers
    reg [7:0] mem0;
    reg [7:0] mem1;
    reg [7:0] mem2;
    reg [7:0] mem3;
    reg [1:0] wr_ptr;
    reg [1:0] rd_ptr;
    reg [2:0] fifo_cnt;

    // Redundant full/empty comparators
    assign fifo_full  = (fifo_cnt == 3'd4);
    assign fifo_empty = (fifo_cnt == 3'd0);

    // FIFO write & read signals
    wire do_wr = en && wr_en && (fifo_cnt < 3'd4);
    wire do_rd = en && rd_en && (fifo_cnt > 3'd0);

    // Explicit read mux
    reg [7:0] rd_data;
    always @(*) begin
        case (rd_ptr)
            2'd0: rd_data = mem0;
            2'd1: rd_data = mem1;
            2'd2: rd_data = mem2;
            default: rd_data = mem3;
        endcase
    end
    assign fifo_dout = rd_data;

    // FIFO storage update
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            mem0 <= 8'd0;
            mem1 <= 8'd0;
            mem2 <= 8'd0;
            mem3 <= 8'd0;
            wr_ptr <= 2'd0;
            rd_ptr <= 2'd0;
            fifo_cnt <= 3'd0;
        end else begin
            if (do_wr) begin
                case (wr_ptr)
                    2'd0: mem0 <= din_a;
                    2'd1: mem1 <= din_a;
                    2'd2: mem2 <= din_a;
                    default: mem3 <= din_a;
                endcase
                wr_ptr <= wr_ptr + 2'd1;
            end
            if (do_rd) begin
                rd_ptr <= rd_ptr + 2'd1;
            end
            if (do_wr && !do_rd) begin
                fifo_cnt <= fifo_cnt + 3'd1;
            end else if (!do_wr && do_rd) begin
                fifo_cnt <= fifo_cnt - 3'd1;
            end
        end
    end

    // Mutually-exclusive wide add/sub datapath (intentional redundancy)
    reg [1:0]  count;
    reg [11:0] mac_shadow;
    wire       acc_en = en && (do_rd || wr_en);
    wire [8:0] sum_ab = {1'b0, rd_data} + {1'b0, din_b};
    wire [8:0] sub_ab = {1'b0, rd_data} - {1'b0, din_b};
    wire [8:0] sub_ba = {1'b0, din_b} - {1'b0, rd_data};
    wire       gt_ab  = (rd_data > din_b);

    reg [11:0] term;
    always @(*) begin
        if (!op_sub) begin
            term = {3'b000, sum_ab};
        end else if (gt_ab) begin
            term = {3'b000, sub_ab};
        end else begin
            term = {3'b000, sub_ba};
        end
    end

    // Counter and accumulator with loading mux
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            count      <= 2'd0;
            acc_out    <= 12'd0;
            mac_shadow <= 12'd0;
            acc_valid  <= 1'b0;
        end else if (acc_en) begin
            if (count == 2'd3) begin
                count     <= 2'd0;
                acc_valid <= 1'b1;
            end else begin
                count     <= count + 2'd1;
                acc_valid <= 1'b0;
            end

            if (acc_en && count == 2'd0) begin
                acc_out    <= term;
                mac_shadow <= term;
            end else begin
                acc_out    <= acc_out + term;
                mac_shadow <= mac_shadow + term;
            end
        end else begin
            acc_valid <= 1'b0;
        end
    end

endmodule
