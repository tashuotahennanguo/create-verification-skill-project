package com.company.orderhub.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class OrderTimelineItem {
    private String eventType;
    private String occurredAt;
    private String summary;
    private Long amountCents;
    private String reason;
}
