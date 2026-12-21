module check (
    input logic [15:0] A,
    input logic [ 7:0] B
);
    logic [15:0] result;
    logic [15:0] odd;

    always_comb begin
        assume (B != 0);
    end

    div_16bit u_div_16bit (
        .A     (A),
        .B     (B),
        .result(result),
        .odd   (odd)
    );

    always_comb begin
        assert (result == A / 16'(B) && odd == A % 16'(B));
    end

endmodule
