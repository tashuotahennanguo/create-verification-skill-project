package com.example.orderdemo.notification;

import com.example.orderdemo.model.Order;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.time.Clock;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Turns successful order state changes into notifications and routes each one
 * to the channels its organization subscribes to.
 */
@Service
public class OrderNotificationService {

    private static final Logger log = LoggerFactory.getLogger(OrderNotificationService.class);

    private final NotificationProperties properties;
    private final Map<NotificationChannel, NotificationSender> senders;
    private final Clock clock;

    public OrderNotificationService(
            NotificationProperties properties,
            List<NotificationSender> senders,
            Clock clock
    ) {
        this.properties = properties;
        this.senders = new EnumMap<>(NotificationChannel.class);
        this.clock = clock;

        for (NotificationSender sender : senders) {
            if (this.senders.put(sender.channel(), sender) != null) {
                throw new IllegalStateException(
                        "Multiple notification senders registered for channel " + sender.channel());
            }
        }
    }

    public void orderCreated(Order order) {
        publish(OrderNotification.Event.ORDER_CREATED, order);
    }

    public void orderCancelled(Order order) {
        publish(OrderNotification.Event.ORDER_CANCELLED, order);
    }

    private void publish(OrderNotification.Event event, Order order) {
        if (!properties.enabled()) {
            return;
        }

        Set<NotificationChannel> channels = properties.channelsFor(order.getOrgId());
        if (channels.isEmpty()) {
            log.debug("No notification subscription for org {}, skipping {}", order.getOrgId(), event);
            return;
        }

        OrderNotification notification = new OrderNotification(
                event,
                order.getId(),
                order.getOrderNo(),
                order.getOrgId(),
                order.getCustomerName(),
                order.getAmount(),
                order.getStatus(),
                clock.instant()
        );

        for (NotificationChannel channel : channels) {
            NotificationSender sender = senders.get(channel);
            if (sender == null) {
                log.warn("No sender registered for channel {}, skipping {} for order {}",
                        channel, event, order.getOrderNo());
                continue;
            }

            try {
                sender.send(notification);
            } catch (RuntimeException exception) {
                // A failing channel must not fail the business operation that triggered it.
                log.error("Failed to deliver {} for order {} via {}",
                        event, order.getOrderNo(), channel, exception);
            }
        }
    }
}
