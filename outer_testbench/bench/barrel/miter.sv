module miter (
    input [7:0] in,
    input [2:0] ctrl
);
    logic [7:0] gold_out;
    logic [7:0] gate_out;

    gold u_gold (
        .in  (in),
        .ctrl(ctrl),
        .out (gold_out)
    );

    gate u_gate (
        .in  (in),
        .ctrl(ctrl),
        .out (gate_out)
    );

    always_comb begin
        assert (gold_out == gate_out);
    end
endmodule
