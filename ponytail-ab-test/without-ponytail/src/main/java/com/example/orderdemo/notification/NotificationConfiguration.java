package com.example.orderdemo.notification;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Registers one placeholder sender per channel. Each bean is swapped for the
 * real integration (email, SMS, DingTalk webhook) when it becomes available.
 */
@Configuration(proxyBeanMethods = false)
public class NotificationConfiguration {

    @Bean
    NotificationSender emailNotificationSender() {
        return new LoggingNotificationSender(NotificationChannel.EMAIL);
    }

    @Bean
    NotificationSender smsNotificationSender() {
        return new LoggingNotificationSender(NotificationChannel.SMS);
    }

    @Bean
    NotificationSender dingTalkNotificationSender() {
        return new LoggingNotificationSender(NotificationChannel.DINGTALK);
    }
}
