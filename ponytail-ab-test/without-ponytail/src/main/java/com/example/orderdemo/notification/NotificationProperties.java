package com.example.orderdemo.notification;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.util.Map;
import java.util.Set;

/**
 * Per-organization notification subscriptions. An organization without an
 * entry receives no notifications, which keeps new tenants quiet by default.
 */
@ConfigurationProperties(prefix = "app.notification")
public record NotificationProperties(
        @DefaultValue("true") boolean enabled,
        Map<String, Set<NotificationChannel>> subscriptions
) {

    public NotificationProperties {
        subscriptions = subscriptions == null ? Map.of() : Map.copyOf(subscriptions);
    }

    public Set<NotificationChannel> channelsFor(String orgId) {
        return subscriptions.getOrDefault(orgId, Set.of());
    }
}
