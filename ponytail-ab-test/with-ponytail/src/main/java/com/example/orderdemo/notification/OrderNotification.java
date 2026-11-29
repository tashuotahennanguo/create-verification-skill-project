package com.example.orderdemo.notification;

import java.math.BigDecimal;
import java.time.Instant;

public record OrderNotification(
        String event,
        String orgId,
        String orderNo,
        String customerName,
        BigDecimal amount,
        Instant occurredAt
) {
}
