package com.example.orderdemo.notification;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.util.List;
import java.util.Map;

@ConfigurationProperties(prefix = "notification")
public record NotificationProperties(
        List<String> defaultChannels,
        Map<String, List<String>> orgChannels
) {

    public NotificationProperties {
        defaultChannels = defaultChannels == null || defaultChannels.isEmpty() ? List.of("log") : List.copyOf(defaultChannels);
        orgChannels = orgChannels == null ? Map.of() : Map.copyOf(orgChannels);
    }

    public List<String> channelsFor(String orgId) {
        return orgChannels.getOrDefault(orgId, defaultChannels);
    }
}
