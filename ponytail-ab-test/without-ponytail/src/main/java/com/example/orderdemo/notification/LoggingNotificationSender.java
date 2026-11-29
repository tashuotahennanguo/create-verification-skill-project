package com.example.orderdemo.notification;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Placeholder sender that writes notification content to the log instead of
 * calling an external provider. Replaced per channel once the email, SMS and
 * DingTalk integrations are available.
 */
public class LoggingNotificationSender implements NotificationSender {

    private static final Logger log = LoggerFactory.getLogger(LoggingNotificationSender.class);

    private final NotificationChannel channel;

    public LoggingNotificationSender(NotificationChannel channel) {
        this.channel = channel;
    }

    @Override
    public NotificationChannel channel() {
        return channel;
    }

    @Override
    public void send(OrderNotification notification) {
        log.info("Notification -> channel={} event={} orgId={} orderId={} orderNo={} customerName={} amount={} status={} occurredAt={}",
                channel,
                notification.event(),
                notification.orgId(),
                notification.orderId(),
                notification.orderNo(),
                notification.customerName(),
                notification.amount(),
                notification.status(),
                notification.occurredAt());
    }
}
