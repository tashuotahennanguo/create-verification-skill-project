package com.example.orderdemo.notification;

/**
 * Delivery channels an organization can subscribe to. Adding a channel means
 * adding a constant here and wiring one {@link NotificationSender} for it.
 */
public enum NotificationChannel {

    EMAIL,
    SMS,
    DINGTALK
}
