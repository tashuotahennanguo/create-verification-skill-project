package com.example.orderdemo.notification;

import com.example.orderdemo.model.Order;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class OrderNotifierTest {

    @Test
    void orderCreatedGoesToDefaultChannel() {
        RecordingChannel log = new RecordingChannel("log");
        OrderNotifier notifier = new OrderNotifier(List.of(log), new NotificationProperties(null, null));

        notifier.orderCreated(new Order("ORD-1", "ORG_A", "Alice", new BigDecimal("9.99"), "CREATED", Instant.now()));

        assertEquals(1, log.sent.size());
        OrderNotification notification = log.sent.get(0);
        assertEquals("CREATED", notification.event());
        assertEquals("ORG_A", notification.orgId());
        assertEquals("ORD-1", notification.orderNo());
    }

    @Test
    void orgOverrideRoutesOnlyToSubscribedChannelsAndKeepsGoingAfterFailure() {
        RecordingChannel log = new RecordingChannel("log");
        RecordingChannel email = new RecordingChannel("email");
        OrderNotificationChannel sms = new OrderNotificationChannel() {
            @Override
            public String name() {
                return "sms";
            }

            @Override
            public void send(OrderNotification notification) {
                throw new IllegalStateException("sms is down");
            }
        };
        OrderNotifier notifier = new OrderNotifier(List.of(log, email, sms),
                new NotificationProperties(List.of("log"), Map.of("ORG_B", List.of("sms", "email", "unknown"))));

        notifier.orderCancelled(new Order("ORD-2", "ORG_B", "Bob", BigDecimal.ONE, "CANCELLED", Instant.now()));

        assertTrue(log.sent.isEmpty());
        assertEquals(1, email.sent.size());
        assertEquals("CANCELLED", email.sent.get(0).event());
    }

    private static final class RecordingChannel implements OrderNotificationChannel {

        private final String name;
        private final List<OrderNotification> sent = new ArrayList<>();

        private RecordingChannel(String name) {
            this.name = name;
        }

        @Override
        public String name() {
            return name;
        }

        @Override
        public void send(OrderNotification notification) {
            sent.add(notification);
        }
    }
}
