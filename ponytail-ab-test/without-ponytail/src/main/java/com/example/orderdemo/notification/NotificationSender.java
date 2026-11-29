package com.example.orderdemo.notification;

/**
 * Delivers notifications over a single channel. Email, SMS and DingTalk
 * implementations plug in as Spring beans without changes to the dispatcher.
 */
public interface NotificationSender {

    NotificationChannel channel();

    /**
     * @throws RuntimeException when delivery fails. The dispatcher isolates
     *         failures so one channel cannot break the originating request.
     */
    void send(OrderNotification notification);
}
