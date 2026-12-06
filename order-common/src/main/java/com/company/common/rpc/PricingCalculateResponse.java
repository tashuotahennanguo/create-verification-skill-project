package com.company.common.rpc;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class PricingCalculateResponse {
    private Long originalAmountCents;
    private Long discountAmountCents;
    private Long payableAmountCents;
    private String appliedCouponCode;
    private Boolean couponValid;
    private String couponMessage;
}
