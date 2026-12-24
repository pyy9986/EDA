module div_16bit (
    input  logic [15:0] A,
    input  logic [7:0] B,
    output logic [15:0] result,
    output logic [15:0] odd
);

    logic [15:0] a_reg;
    logic [7:0] b_reg;
    logic [7:0] initial_remainder;
    logic [8:0] sub_init;
    logic q8;
    logic [7:0] remainder0;
    logic [8:0] candidate7, sub7;
    logic q7;
    logic [7:0] remainder7;
    logic [8:0] candidate6, sub6;
    logic q6;
    logic [7:0] remainder6;
    logic [8:0] candidate5, sub5;
    logic q5;
    logic [7:0] remainder5;
    logic [8:0] candidate4, sub4;
    logic q4;
    logic [7:0] remainder4;
    logic [8:0] candidate3, sub3;
    logic q3;
    logic [7:0] remainder3;
    logic [8:0] candidate2, sub2;
    logic q2;
    logic [7:0] remainder2;
    logic [8:0] candidate1, sub1;
    logic q1;
    logic [7:0] remainder1;
    logic [8:0] candidate0, sub0;
    logic q0;
    logic [7:0] remainder_final;
    logic b_nonzero;
    logic [8:0] quotient9;

    assign a_reg = A;
    assign b_reg = B;
    assign initial_remainder = a_reg[15:8];

    assign sub_init = {1'b0, initial_remainder} - {1'b0, b_reg};
    assign q8 = (b_reg < initial_remainder);
    assign remainder0 = q8 ? sub_init[7:0] : initial_remainder;

    assign candidate7 = {remainder0, a_reg[7]};
    assign sub7 = candidate7 - {1'b0, b_reg};
    assign q7 = ({1'b0, b_reg} < candidate7);
    assign remainder7 = q7 ? sub7[7:0] : candidate7[7:0];

    assign candidate6 = {remainder7, a_reg[6]};
    assign sub6 = candidate6 - {1'b0, b_reg};
    assign q6 = ({1'b0, b_reg} < candidate6);
    assign remainder6 = q6 ? sub6[7:0] : candidate6[7:0];

    assign candidate5 = {remainder6, a_reg[5]};
    assign sub5 = candidate5 - {1'b0, b_reg};
    assign q5 = ({1'b0, b_reg} < candidate5);
    assign remainder5 = q5 ? sub5[7:0] : candidate5[7:0];

    assign candidate4 = {remainder5, a_reg[4]};
    assign sub4 = candidate4 - {1'b0, b_reg};
    assign q4 = ({1'b0, b_reg} < candidate4);
    assign remainder4 = q4 ? sub4[7:0] : candidate4[7:0];

    assign candidate3 = {remainder4, a_reg[3]};
    assign sub3 = candidate3 - {1'b0, b_reg};
    assign q3 = ({1'b0, b_reg} < candidate3);
    assign remainder3 = q3 ? sub3[7:0] : candidate3[7:0];

    assign candidate2 = {remainder3, a_reg[2]};
    assign sub2 = candidate2 - {1'b0, b_reg};
    assign q2 = ({1'b0, b_reg} < candidate2);
    assign remainder2 = q2 ? sub2[7:0] : candidate2[7:0];

    assign candidate1 = {remainder2, a_reg[1]};
    assign sub1 = candidate1 - {1'b0, b_reg};
    assign q1 = ({1'b0, b_reg} < candidate1);
    assign remainder1 = q1 ? sub1[7:0] : candidate1[7:0];

    assign candidate0 = {remainder1, a_reg[0]};
    assign sub0 = candidate0 - {1'b0, b_reg};
    assign q0 = ({1'b0, b_reg} < candidate0);
    assign remainder_final = q0 ? sub0[7:0] : candidate0[7:0];

    assign b_nonzero = (b_reg != 8'd0);
    assign quotient9 = {q8, q7, q6, q5, q4, q3, q2, q1, q0};

    assign result = b_nonzero ? {7'd0, quotient9} : 16'd0;
    assign odd = b_nonzero ? {8'd0, remainder_final} : 16'd0;

endmodule
