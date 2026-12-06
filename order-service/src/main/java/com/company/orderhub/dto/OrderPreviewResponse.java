package com.company.orderhub.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class OrderPreviewResponse {
    private String sku;
    private Integer quantity;
    private Long originalAmountCents;
    private Long discountAmountCents;
    private Long payableAmountCents;
    private String appliedCouponCode;
    private boolean riskAllowed;
    private String riskDecisionCode;
    private String riskReason;
    private boolean couponValid;
    private String couponMessage;
}
