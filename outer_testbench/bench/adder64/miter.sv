module miter (
    input clk,
    input rst_n,
    input i_en,
    input [63:0] adda,
    input [63:0] addb
);
    logic [64:0] gold_result;
    logic gold_o_en;
    logic [64:0] gate_result;
    logic gate_o_en;

    gold #(
        .DATA_WIDTH(64),
        .STG_WIDTH (16)
    ) u_gold (
        .clk   (clk),
        .rst_n (rst_n),
        .i_en  (i_en),
        .adda  (adda),
        .addb  (addb),
        .result(gold_result),
        .o_en  (gold_o_en)
    );

    gate #(
        .DATA_WIDTH(64),
        .STG_WIDTH (16)
    ) u_gate (
        .clk   (clk),
        .rst_n (rst_n),
        .i_en  (i_en),
        .adda  (adda),
        .addb  (addb),
        .result(gate_result),
        .o_en  (gate_o_en)
    );

    initial begin
        assume (rst_n == 0);
    end

    logic reset_finish = 0;
    always_ff @(posedge clk) begin
        reset_finish <= 1;
    end

    always_comb begin
        if (reset_finish) begin
            if (gold_o_en) begin
                assert (gold_result == gate_result);
                assert (gold_o_en == gate_o_en);
            end
        end
    end
endmodule
