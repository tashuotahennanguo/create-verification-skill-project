package com.example.orderdemo.notification;

import com.example.orderdemo.model.Order;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * Routes an order event to the channels the order's organization subscribes to.
 * A channel failure is logged and never fails the order itself.
 */
@Component
public class OrderNotifier {

    private static final Logger log = LoggerFactory.getLogger(OrderNotifier.class);

    private final Map<String, OrderNotificationChannel> channels;
    private final NotificationProperties properties;

    public OrderNotifier(List<OrderNotificationChannel> channels, NotificationProperties properties) {
        this.channels = channels.stream()
                .collect(Collectors.toUnmodifiableMap(OrderNotificationChannel::name, Function.identity()));
        this.properties = properties;
    }

    public void orderCreated(Order order) {
        publish("CREATED", order);
    }

    public void orderCancelled(Order order) {
        publish("CANCELLED", order);
    }

    private void publish(String event, Order order) {
        OrderNotification notification = new OrderNotification(
                event, order.getOrgId(), order.getOrderNo(), order.getCustomerName(), order.getAmount(), Instant.now());
        for (String channelName : properties.channelsFor(order.getOrgId())) {
            OrderNotificationChannel channel = channels.get(channelName);
            if (channel == null) {
                log.warn("Unknown notification channel '{}' configured for org {}", channelName, order.getOrgId());
                continue;
            }
            try {
                channel.send(notification);
            } catch (RuntimeException ex) {
                log.warn("Notification channel '{}' failed for order {}", channelName, order.getOrderNo(), ex);
            }
        }
    }
}
