package com.example.orderdemo.notification;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

@Component
public class LogOrderNotificationChannel implements OrderNotificationChannel {

    private static final Logger log = LoggerFactory.getLogger(LogOrderNotificationChannel.class);

    @Override
    public String name() {
        return "log";
    }

    @Override
    public void send(OrderNotification notification) {
        log.info("Order notification: event={} org={} orderNo={} customer={} amount={} at={}",
                notification.event(),
                notification.orgId(),
                notification.orderNo(),
                notification.customerName(),
                notification.amount(),
                notification.occurredAt());
    }
}
