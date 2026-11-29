package com.example.orderdemo.notification;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * Channel-neutral content of a business notification. Senders translate it into
 * the format their channel expects (email body, SMS text, webhook payload).
 */
public record OrderNotification(
        Event event,
        Long orderId,
        String orderNo,
        String orgId,
        String customerName,
        BigDecimal amount,
        String status,
        Instant occurredAt
) {

    public enum Event {
        ORDER_CREATED,
        ORDER_CANCELLED
    }
}
