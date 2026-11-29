package com.example.orderdemo.notification;

/**
 * One delivery channel (log, email, sms, dingtalk webhook...).
 * Implementations are discovered as Spring beans; the configured channel name must match {@link #name()}.
 */
public interface OrderNotificationChannel {

    String name();

    void send(OrderNotification notification);
}
