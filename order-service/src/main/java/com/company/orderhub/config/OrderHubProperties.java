package com.company.orderhub.config;

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.cloud.context.config.annotation.RefreshScope;
import org.springframework.stereotype.Component;

@Data
@RefreshScope
@Component
@ConfigurationProperties(prefix = "order-hub")
public class OrderHubProperties {

    private Rpc rpc = new Rpc();
    private Mq mq = new Mq();
    private Rules rules = new Rules();

    @Data
    public static class Rpc {
        private String pricingRiskUrl = "";
    }

    @Data
    public static class Mq {
        private boolean enabled = true;
        private String orderEventTopic = "order-events-topic";
        private String consumerGroup = "order-service-event-consumer-group";
    }

    @Data
    public static class Rules {
        private int maxQuantityPerOrder = 20;
        private int autoCancelMinutes = 30;
    }
}
