module miter (
    input       clk,
    input       rst_n,
    input [7:0] data_in,
    input       valid_in
);
    logic gold_valid_out;
    logic [9:0] gold_data_out;
    logic gate_valid_out;
    logic [9:0] gate_data_out;

    gold u_gold (
        .clk      (clk),
        .rst_n    (rst_n),
        .data_in  (data_in),
        .valid_in (valid_in),
        .valid_out(gold_valid_out),
        .data_out (gold_data_out)
    );

    gate u_gate (
        .clk      (clk),
        .rst_n    (rst_n),
        .data_in  (data_in),
        .valid_in (valid_in),
        .valid_out(gate_valid_out),
        .data_out (gate_data_out)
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
            if (!rst_n || (rst_n && gold_valid_out)) begin
                assert (gold_valid_out == gate_valid_out);
                assert (gold_data_out == gate_data_out);
            end
        end
    end
endmodule
