package com.company.orderhub.mq;

import com.company.orderhub.config.OrderHubProperties;
import com.company.orderhub.dto.OrderEventMessage;
import com.company.orderhub.entity.Order;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.apache.rocketmq.client.producer.SendResult;
import org.apache.rocketmq.spring.core.RocketMQTemplate;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.UUID;

@Slf4j
@Component
@RequiredArgsConstructor
public class OrderEventProducer {

    private final ObjectProvider<RocketMQTemplate> rocketMQTemplateProvider;
    private final OrderHubProperties properties;
    private final ObjectMapper objectMapper;

    public void publish(Order order, String eventType) {
        if (!properties.getMq().isEnabled()) {
            log.info("MQ disabled, skip publishing {} for orderNo={}", eventType, order.getOrderNo());
            return;
        }
        RocketMQTemplate template = rocketMQTemplateProvider.getIfAvailable();
        if (template == null) {
            log.warn("RocketMQTemplate unavailable, skip publishing {} for orderNo={}", eventType, order.getOrderNo());
            return;
        }

        OrderEventMessage message = OrderEventMessage.builder()
                .eventId(UUID.randomUUID().toString().replace("-", ""))
                .orderNo(order.getOrderNo())
                .userId(order.getUserId())
                .eventType(eventType)
                .sku(order.getSku())
                .quantity(order.getQuantity())
                .totalAmountCents(order.getTotalAmountCents())
                .occurredAt(Instant.now().toString())
                .build();

        String destination = properties.getMq().getOrderEventTopic() + ":" + eventType;
        try {
            String payload = objectMapper.writeValueAsString(message);
            SendResult sendResult = template.syncSend(destination, payload);
            log.info("Published RocketMQ order event: destination={}, orderNo={}, eventId={}, msgId={}",
                    destination, order.getOrderNo(), message.getEventId(),
                    sendResult != null ? sendResult.getMsgId() : "null");
        } catch (Exception ex) {
            log.error("Failed to publish RocketMQ order event: destination={}, orderNo={}",
                    destination, order.getOrderNo(), ex);
        }
    }
}
