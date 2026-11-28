package com.company.common.rpc;

import jakarta.validation.constraints.NotBlank;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class ReleaseCouponRequest {
    @NotBlank
    private String couponCode;

    @NotBlank
    private String orderNo;
}
