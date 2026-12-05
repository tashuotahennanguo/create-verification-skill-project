package com.company.orderhub.dto;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Data
public class RefundOrderRequest {

    @NotBlank(message = "退款原因不能为空")
    @Size(max = 120, message = "退款原因不能超过 120 个字符")
    private String reason;

    @NotNull(message = "退款金额不能为空")
    @Min(value = 1, message = "退款金额必须大于 0")
    private Long refundAmountCents;
}
