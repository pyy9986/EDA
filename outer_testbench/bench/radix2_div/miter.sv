module miter (
    input clk,
    input rst,
    input [7:0] dividend,
    input [7:0] divisor,
    input sign,
    input opn_valid,
    input res_ready
);
    logic gold_res_valid, gate_res_valid;
    logic [15:0] gold_result, gate_result;

    logic need_stable = 0;
    always_ff @(posedge clk) begin
        if (rst) need_stable <= 0;
        else if (opn_valid && !need_stable) need_stable <= 1;
        else if (gold_res_valid && need_stable) need_stable <= 0;
        else need_stable <= need_stable;
    end
    always_ff @(posedge clk) begin
        if (need_stable || gold_res_valid) assume ($stable(sign));
        assume (divisor != 0);
    end

    gold u_gold (
        .clk      (clk),
        .rst      (rst),
        .dividend (dividend),
        .divisor  (divisor),
        .sign     (sign),
        .opn_valid(opn_valid),
        .res_valid(gold_res_valid),
        .res_ready(res_ready),
        .result   (gold_result)
    );

    gate u_gate (
        .clk      (clk),
        .rst      (rst),
        .dividend (dividend),
        .divisor  (divisor),
        .sign     (sign),
        .opn_valid(opn_valid),
        .res_valid(gate_res_valid),
        .res_ready(res_ready),
        .result   (gate_result)
    );

    initial begin
        assume (rst == 1);
    end

    logic reset_finish = 0;
    always_ff @(posedge clk) begin
        reset_finish <= 1;
    end

    always_comb begin
        if (reset_finish && !rst) begin
            assert (gold_res_valid == gate_res_valid);
            if (gold_res_valid) assert (gold_result == gate_result);
        end
    end
endmodule
