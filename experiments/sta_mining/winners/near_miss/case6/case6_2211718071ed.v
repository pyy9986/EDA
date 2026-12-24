module LIFObuffer (
    input [3:0] dataIn,
    input RW,
    input EN,
    input Rst,
    input clk,
    output reg EMPTY,
    output reg FULL,
    output reg [3:0] dataOut
);

    reg [3:0] stack_mem[0:3];
    reg [2:0] SP;
    integer i;

    wire [2:0] sp_dec = SP - 3'd1;
    wire [2:0] sp_inc = SP + 3'd1;
    wire sp_is_empty = SP[2];
    wire sp_is_full  = (SP == 3'd0);

    always @(posedge clk) begin
        if (EN) begin
            if (Rst) begin
                SP      = 3'd4;
                EMPTY   = 1'b1;
                dataOut = 4'h0;
                for (i = 0; i < 4; i = i + 1)
                    stack_mem[i] = 4'h0;
            end else begin
                FULL    = sp_is_full;
                EMPTY   = sp_is_empty;
                dataOut = 4'hx;

                if (!sp_is_full && !RW) begin
                    SP = sp_dec;
                    FULL  = (sp_dec == 3'd0);
                    EMPTY = sp_dec[2];
                    stack_mem[sp_dec] = dataIn;
                end else if (!sp_is_empty && RW) begin
                    dataOut = stack_mem[SP];
                    stack_mem[SP] = 4'h0;
                    SP = sp_inc;
                    FULL  = (sp_inc == 3'd0);
                    EMPTY = sp_inc[2];
                end
            end
        end
    end
endmodule
