package com.example.orderdemo.notification;

import com.example.orderdemo.model.Order;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class OrderNotificationServiceTest {

    private static final Instant NOW = Instant.parse("2026-01-01T00:00:00Z");

    private final Clock clock = Clock.fixed(NOW, ZoneOffset.UTC);
    private final Order order = new Order(
            "ORD-1", "ORG_A", "Alice", new BigDecimal("99.50"), Order.STATUS_CREATED, NOW);

    @Test
    void orderCreatedIsDeliveredToSubscribedChannels() {
        CapturingSender email = new CapturingSender(NotificationChannel.EMAIL);
        CapturingSender sms = new CapturingSender(NotificationChannel.SMS);
        OrderNotificationService service = service(
                Map.of("ORG_A", Set.of(NotificationChannel.EMAIL, NotificationChannel.SMS)),
                email,
                sms
        );

        service.orderCreated(order);

        assertThat(email.notifications).hasSize(1);
        assertThat(sms.notifications).hasSize(1);

        OrderNotification notification = email.notifications.getFirst();
        assertThat(notification.event()).isEqualTo(OrderNotification.Event.ORDER_CREATED);
        assertThat(notification.orderNo()).isEqualTo("ORD-1");
        assertThat(notification.orgId()).isEqualTo("ORG_A");
        assertThat(notification.customerName()).isEqualTo("Alice");
        assertThat(notification.amount()).isEqualByComparingTo("99.50");
        assertThat(notification.status()).isEqualTo(Order.STATUS_CREATED);
        assertThat(notification.occurredAt()).isEqualTo(NOW);
    }

    @Test
    void orderCancelledUsesCancelledEvent() {
        CapturingSender email = new CapturingSender(NotificationChannel.EMAIL);
        OrderNotificationService service = service(Map.of("ORG_A", Set.of(NotificationChannel.EMAIL)), email);
        order.setStatus(Order.STATUS_CANCELLED);

        service.orderCancelled(order);

        assertThat(email.notifications).singleElement().satisfies(notification -> {
            assertThat(notification.event()).isEqualTo(OrderNotification.Event.ORDER_CANCELLED);
            assertThat(notification.status()).isEqualTo(Order.STATUS_CANCELLED);
        });
    }

    @Test
    void organizationWithoutSubscriptionReceivesNothing() {
        CapturingSender email = new CapturingSender(NotificationChannel.EMAIL);
        OrderNotificationService service = service(Map.of("ORG_B", Set.of(NotificationChannel.EMAIL)), email);

        service.orderCreated(order);

        assertThat(email.notifications).isEmpty();
    }

    @Test
    void disabledNotificationsSendNothing() {
        CapturingSender email = new CapturingSender(NotificationChannel.EMAIL);
        OrderNotificationService service = new OrderNotificationService(
                new NotificationProperties(false, Map.of("ORG_A", Set.of(NotificationChannel.EMAIL))),
                List.of(email),
                clock
        );

        service.orderCreated(order);

        assertThat(email.notifications).isEmpty();
    }

    @Test
    void failingChannelDoesNotBlockOtherChannels() {
        NotificationSender failing = new NotificationSender() {
            @Override
            public NotificationChannel channel() {
                return NotificationChannel.EMAIL;
            }

            @Override
            public void send(OrderNotification notification) {
                throw new IllegalStateException("provider unavailable");
            }
        };
        CapturingSender sms = new CapturingSender(NotificationChannel.SMS);
        OrderNotificationService service = service(
                Map.of("ORG_A", Set.of(NotificationChannel.EMAIL, NotificationChannel.SMS)),
                failing,
                sms
        );

        assertThatCode(() -> service.orderCreated(order)).doesNotThrowAnyException();
        assertThat(sms.notifications).hasSize(1);
    }

    @Test
    void duplicateSendersForOneChannelFailFast() {
        CapturingSender first = new CapturingSender(NotificationChannel.EMAIL);
        CapturingSender second = new CapturingSender(NotificationChannel.EMAIL);

        assertThatThrownBy(() -> service(Map.of(), first, second))
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("EMAIL");
    }

    private OrderNotificationService service(
            Map<String, Set<NotificationChannel>> subscriptions,
            NotificationSender... senders
    ) {
        return new OrderNotificationService(
                new NotificationProperties(true, subscriptions),
                List.of(senders),
                clock
        );
    }

    private static final class CapturingSender implements NotificationSender {

        private final NotificationChannel channel;
        private final List<OrderNotification> notifications = new ArrayList<>();

        private CapturingSender(NotificationChannel channel) {
            this.channel = channel;
        }

        @Override
        public NotificationChannel channel() {
            return channel;
        }

        @Override
        public void send(OrderNotification notification) {
            notifications.add(notification);
        }
    }
}
