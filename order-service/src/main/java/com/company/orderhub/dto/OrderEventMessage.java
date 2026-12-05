package com.company.orderhub.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class OrderEventMessage {
    private String eventId;
    private String orderNo;
    private String userId;
    private String eventType;
    private String sku;
    private Integer quantity;
    private Long totalAmountCents;
    private String refundReason;
    private Long refundAmountCents;
    private String occurredAt;
}
