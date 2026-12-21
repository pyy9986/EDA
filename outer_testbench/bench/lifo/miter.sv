module miter (
    input [3:0] dataIn,
    input RW,
    input EN,
    input Rst,
    input clk
);
    logic gold_EMPTY;
    logic gold_FULL;
    logic [3:0] gold_dataOut;
    logic gate_EMPTY;
    logic gate_FULL;
    logic [3:0] gate_dataOut;

    gold u_gold (
        .dataIn (dataIn),
        .RW     (RW),
        .EN     (EN),
        .Rst    (Rst),
        .clk    (clk),
        .EMPTY  (gold_EMPTY),
        .FULL   (gold_FULL),
        .dataOut(gold_dataOut)
    );

    gate u_gate (
        .dataIn (dataIn),
        .RW     (RW),
        .EN     (EN),
        .Rst    (Rst),
        .clk    (clk),
        .EMPTY  (gate_EMPTY),
        .FULL   (gate_FULL),
        .dataOut(gate_dataOut)
    );

    initial begin
        // assume (gold_EMPTY == gate_EMPTY);
        // assume (gold_FULL == gate_FULL);
        // assume (gold_dataOut == gate_dataOut);
        assume (EN == 1);
        assume (Rst == 1);
    end

    logic check_dataOut = 0;
    logic reset_finish = 0;
    always_ff @(posedge clk) begin
        reset_finish  <= 1;
        check_dataOut <= EN && ((!Rst && !gold_EMPTY && RW) || Rst);
    end

    always_comb begin
        if (reset_finish) begin
            assert (gold_EMPTY == gate_EMPTY);
            assert (gold_FULL == gate_FULL);
            if (check_dataOut) assert (gold_dataOut == gate_dataOut);
        end
    end
endmodule
