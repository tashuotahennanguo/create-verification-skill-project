package com.company.orderhub.mq;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.company.orderhub.dto.OrderEventMessage;
import com.company.orderhub.entity.OrderEventLog;
import com.company.orderhub.mapper.OrderEventLogMapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.apache.rocketmq.spring.annotation.RocketMQMessageListener;
import org.apache.rocketmq.spring.core.RocketMQListener;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;

@Slf4j
@Component
@RequiredArgsConstructor
@ConditionalOnProperty(name = "order-hub.mq.enabled", havingValue = "true", matchIfMissing = true)
@RocketMQMessageListener(
        topic = "${order-hub.mq.order-event-topic:order-events-topic}",
        consumerGroup = "${order-hub.mq.consumer-group:order-service-event-consumer-group}"
)
public class OrderEventConsumer implements RocketMQListener<String> {

    private final OrderEventLogMapper orderEventLogMapper;
    private final ObjectMapper objectMapper;

    @Override
    public void onMessage(String payload) {
        try {
            OrderEventMessage event = objectMapper.readValue(payload, OrderEventMessage.class);
            Long exists = orderEventLogMapper.selectCount(
                    new LambdaQueryWrapper<OrderEventLog>().eq(OrderEventLog::getEventId, event.getEventId()));
            if (exists != null && exists > 0) {
                log.info("Duplicate RocketMQ order event ignored: eventId={}", event.getEventId());
                return;
            }

            OrderEventLog logRow = new OrderEventLog();
            logRow.setEventId(event.getEventId());
            logRow.setOrderNo(event.getOrderNo());
            logRow.setEventType(event.getEventType());
            logRow.setPayload(payload);
            logRow.setConsumedAt(LocalDateTime.now());
            orderEventLogMapper.insert(logRow);

            log.info("Consumed RocketMQ order event and persisted audit log: orderNo={}, eventType={}, eventId={}",
                    event.getOrderNo(), event.getEventType(), event.getEventId());
        } catch (Exception ex) {
            log.error("Failed to consume RocketMQ order event payload={}", payload, ex);
            throw new IllegalStateException("RocketMQ order event consumption failed", ex);
        }
    }
}
