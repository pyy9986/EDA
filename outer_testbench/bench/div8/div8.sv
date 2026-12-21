module div_8bit (
    input  logic [7:0] A,
    input  logic [7:0] B,
    output logic [7:0] result,
    output logic [7:0] odd
);
    logic [8:0] candidate7;
    logic gt7;
    logic [0:0] q7;
    logic [7:0] remainder7;
    logic [8:0] candidate6;
    logic gt6;
    logic [0:0] q6;
    logic [7:0] remainder6;
    logic [8:0] candidate5;
    logic gt5;
    logic [0:0] q5;
    logic [7:0] remainder5;
    logic [8:0] candidate4;
    logic gt4;
    logic [0:0] q4;
    logic [7:0] remainder4;
    logic [8:0] candidate3;
    logic gt3;
    logic [0:0] q3;
    logic [7:0] remainder3;
    logic [8:0] candidate2;
    logic gt2;
    logic [0:0] q2;
    logic [7:0] remainder2;
    logic [8:0] candidate1;
    logic gt1;
    logic [0:0] q1;
    logic [7:0] remainder1;
    logic [8:0] candidate0;
    logic gt0;
    logic [0:0] q0;
    logic [7:0] remainder0;
    logic b_nonzero;
    logic [7:0] quotient9;

    assign result = b_nonzero ? quotient9 : 8'd0;
    assign odd = b_nonzero ? remainder0 : 8'd0;

    assign candidate7 = {8'd0, A[7]};

    assign gt7 = 9'(B) <= candidate7;
    assign q7 = gt7 ? 1'd1 : 1'd0;
    assign remainder7 = gt7 ? 8'(candidate7 - 9'(B)) : candidate7[7:0];
    assign candidate6 = {remainder7, A[6]};

    assign gt6 = 9'(B) <= candidate6;
    assign q6 = gt6 ? 1'd1 : 1'd0;
    assign remainder6 = gt6 ? 8'(candidate6 - 9'(B)) : candidate6[7:0];
    assign candidate5 = {remainder6, A[5]};

    assign gt5 = 9'(B) <= candidate5;
    assign q5 = gt5 ? 1'd1 : 1'd0;
    assign remainder5 = gt5 ? 8'(candidate5 - 9'(B)) : candidate5[7:0];
    assign candidate4 = {remainder5, A[4]};

    assign gt4 = 9'(B) <= candidate4;
    assign q4 = gt4 ? 1'd1 : 1'd0;
    assign remainder4 = gt4 ? 8'(candidate4 - 9'(B)) : candidate4[7:0];
    assign candidate3 = {remainder4, A[3]};

    assign gt3 = 9'(B) <= candidate3;
    assign q3 = gt3 ? 1'd1 : 1'd0;
    assign remainder3 = gt3 ? 8'(candidate3 - 9'(B)) : candidate3[7:0];
    assign candidate2 = {remainder3, A[2]};

    assign gt2 = 9'(B) <= candidate2;
    assign q2 = gt2 ? 1'd1 : 1'd0;
    assign remainder2 = gt2 ? 8'(candidate2 - 9'(B)) : candidate2[7:0];
    assign candidate1 = {remainder2, A[1]};

    assign gt1 = 9'(B) <= candidate1;
    assign q1 = gt1 ? 1'd1 : 1'd0;
    assign remainder1 = gt1 ? 8'(candidate1 - 9'(B)) : candidate1[7:0];
    assign candidate0 = {remainder1, A[0]};

    assign gt0 = 9'(B) <= candidate0;
    assign q0 = gt0 ? 1'd1 : 1'd0;
    assign remainder0 = gt0 ? 8'((candidate0) - 9'(B)) : candidate0[7:0];

    assign b_nonzero = B != 8'd0;
    assign quotient9 = {q7, q6, q5, q4, q3, q2, q1, q0};
endmodule
