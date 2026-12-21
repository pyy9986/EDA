module div_16bit (
    input  logic [15:0] A,
    input  logic [ 7:0] B,
    output logic [15:0] result,
    output logic [15:0] odd
);
    logic [ 7:0] b_reg;
    logic        b_nonzero;
    logic [ 7:0] remainder [0:16];
    logic [ 8:0] candidate [0:15];
    logic [ 8:0] difference[0:15];
    logic [15:0] quotient;

    assign b_reg        = B;
    assign b_nonzero    = (b_reg != 8'd0);

    assign remainder[0] = 8'd0;

    genvar i;
    generate
        for (i = 0; i < 16; i = i + 1) begin : gen_restoring_div
            assign candidate[i]   = {remainder[i], A[15-i]};
            assign quotient[15-i] = (candidate[i] >= {1'b0, b_reg});
            assign difference[i]  = candidate[i] - {1'b0, b_reg};
            assign remainder[i+1] = quotient[15-i] ? difference[i][7:0] : candidate[i][7:0];
        end
    endgenerate

    assign result = b_nonzero ? quotient : 16'd0;
    assign odd    = b_nonzero ? {8'd0, remainder[16]} : 16'd0;
endmodule
