module fixed_point_subtractor #(
	parameter Q = 15,
	parameter N = 32
	)
	(
    input [N-1:0] a,
    input [N-1:0] b,
    output [N-1:0] c
    );

wire [N-2:0] a_m = a[N-2:0];
wire [N-2:0] b_m = b[N-2:0];
wire a_s = a[N-1];
wire b_s = b[N-1];

wire same_sign = (a_s == b_s);
wire a_gt_b = (a_m > b_m);

// 同号：减法，符号继承 a_s
wire [N-2:0] diff_m = a_m - b_m;

// 异号：加法，符号由 a_s 与比较结果及零检测决定
wire [N-2:0] sum_m = a_m + b_m;
wire sum_zero = (sum_m == {(N-1){1'b0}});
// 异号符号：a_s=0,b_s=1 时，a>b -> 0，否则 (sum==0?0:1)
//           a_s=1,b_s=0 时，a>b -> (sum==0?0:1)，否则 0
// 统一：sign = a_s ^ (a_gt_b ? 1'b0 : 1'b1) 当 sum!=0；sum==0 时 sign=0
// 即 sign = (~sum_zero) & (a_s ^ ~a_gt_b)
wire diff_sign = (~sum_zero) & (a_s ^ (~a_gt_b));

wire [N-2:0] mag = same_sign ? diff_m : sum_m;
wire sign = same_sign ? a_s : diff_sign;

assign c = {sign, mag};

endmodule
