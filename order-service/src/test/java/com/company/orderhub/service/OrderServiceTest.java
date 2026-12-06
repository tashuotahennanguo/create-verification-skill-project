package com.company.orderhub.service;

import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import com.company.common.rpc.PricingCalculateRequest;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import com.company.orderhub.client.PricingRiskRpcGateway;
import com.company.orderhub.config.OrderHubProperties;
import com.company.orderhub.dto.CreateOrderRequest;
import com.company.orderhub.dto.OrderEventMessage;
import com.company.orderhub.dto.OrderPreviewResponse;
import com.company.orderhub.dto.OrderTimelineItem;
import com.company.orderhub.dto.RefundOrderRequest;
import com.company.orderhub.entity.Order;
import com.company.orderhub.entity.OrderEventLog;
import com.company.orderhub.entity.Product;
import com.company.orderhub.mapper.OrderEventLogMapper;
import com.company.orderhub.mapper.OrderMapper;
import com.company.orderhub.mapper.ProductMapper;
import com.company.orderhub.mq.OrderEventProducer;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class OrderServiceTest {

    @Mock
    private OrderMapper orderMapper;
    @Mock
    private ProductMapper productMapper;
    @Mock
    private OrderEventLogMapper orderEventLogMapper;
    @Mock
    private PricingRiskRpcGateway pricingRiskRpcGateway;
    @Mock
    private OrderEventProducer orderEventProducer;

    private final ObjectMapper objectMapper = new ObjectMapper();

    private OrderService orderService;

    @BeforeEach
    void setUp() {
        OrderHubProperties props = new OrderHubProperties();
        orderService = new OrderService(
                orderMapper,
                productMapper,
                orderEventLogMapper,
                pricingRiskRpcGateway,
                orderEventProducer,
                props,
                objectMapper
        );
    }

    @Test
    void cancelOrder_whenRemarkContainsVipLocked_throwsInvalidOrderStatusWithoutSideEffects() {
        Order locked = new Order();
        locked.setOrderNo("ORD-LOCKED-001");
        locked.setUserId("buyer-1");
        locked.setSku("SKU-1001");
        locked.setQuantity(1);
        locked.setStatus("PENDING_PAYMENT");
        locked.setRemark("客户要求保留，VIP_LOCKED 请勿取消");

        when(orderMapper.selectOne(any())).thenReturn(locked);

        assertThatThrownBy(() -> orderService.cancelOrder("buyer-1", "ORD-LOCKED-001"))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INVALID_ORDER_STATUS);

        verify(orderMapper, never()).updateStatusIfMatch(any(), any(), any());
        verify(productMapper, never()).restoreStock(anyString(), anyInt());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    void createOrder_whenRiskRejected_throwsRiskRejectedWithoutDeductingStock() {
        Product product = new Product();
        product.setSku("SKU-1001");
        product.setName("机械键盘 Pro");
        product.setPriceCents(49900L);
        product.setStock(50);
        product.setStatus("ON_SALE");

        when(productMapper.selectOne(any())).thenReturn(product);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(false).decisionCode("USER_BLACKLISTED").reason("黑名单").build());

        CreateOrderRequest req = new CreateOrderRequest();
        req.setSku("SKU-1001");
        req.setQuantity(1);

        assertThatThrownBy(() -> orderService.createOrder("blocked-user", "idem-1", req))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.RISK_REJECTED);

        verify(productMapper, never()).deductStock(any(), eq(1));
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    void createOrder_whenInsufficientStock_compensatesCouponWithRealOrderNoAndThrows() {
        Product product = new Product();
        product.setSku("SKU-1003");
        product.setName("限量版支架");
        product.setPriceCents(29900L);
        product.setStock(1);
        product.setStatus("ON_SALE");

        when(productMapper.selectOne(any())).thenReturn(product);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(59800L)
                        .discountAmountCents(2000L)
                        .payableAmountCents(57800L)
                        .appliedCouponCode("SAVE20")
                        .build());
        when(productMapper.deductStock("SKU-1003", 2)).thenReturn(0);

        CreateOrderRequest req = new CreateOrderRequest();
        req.setSku("SKU-1003");
        req.setQuantity(2);
        req.setCouponCode("SAVE20");

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-2", req))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INSUFFICIENT_STOCK);

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        ArgumentCaptor<String> orderNoCaptor = ArgumentCaptor.forClass(String.class);
        verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), orderNoCaptor.capture());
        assertThat(orderNoCaptor.getValue())
                .isEqualTo(pricingCaptor.getValue().getOrderNo())
                .matches("ORD-\\d{14}-[0-9A-Z]{6}");
    }

    @Test
    void createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenThrow(
                new BizException(ErrorCode.RPC_CALL_FAILED, "调用下游服务 pricing-risk-service(pricing/calculate) 失败: status=504"));

        CreateOrderRequest req = createRequest("SKU-1001", 1, "SAVE20");

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-rpc-timeout", req))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.RPC_CALL_FAILED);

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        ArgumentCaptor<String> orderNoCaptor = ArgumentCaptor.forClass(String.class);
        verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), orderNoCaptor.capture());
        assertThat(orderNoCaptor.getValue())
                .isEqualTo(pricingCaptor.getValue().getOrderNo())
                .matches("ORD-\\d{14}-[0-9A-Z]{6}");
        verify(productMapper, never()).deductStock(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    void createOrder_whenDeductStockThrows_compensatesCouponWithRealOrderNoAndRethrows() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(2000L)
                        .payableAmountCents(47900L)
                        .appliedCouponCode("SAVE20")
                        .build());
        when(productMapper.deductStock("SKU-1001", 1)).thenThrow(new RuntimeException("MySQL 连接重置"));

        CreateOrderRequest req = createRequest("SKU-1001", 1, "SAVE20");

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-stock-error", req))
                .isInstanceOf(RuntimeException.class)
                .hasMessage("MySQL 连接重置");

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        ArgumentCaptor<String> orderNoCaptor = ArgumentCaptor.forClass(String.class);
        verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), orderNoCaptor.capture());
        assertThat(orderNoCaptor.getValue())
                .isEqualTo(pricingCaptor.getValue().getOrderNo())
                .matches("ORD-\\d{14}-[0-9A-Z]{6}");
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    void createOrder_whenCouponInvalid_rejectsWithoutCompensationRpc() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenThrow(
                new BizException(ErrorCode.COUPON_INVALID, "优惠券不可用: SAVE20"));

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-coupon-invalid",
                createRequest("SKU-1001", 1, "SAVE20")))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.COUPON_INVALID);

        // 确定性业务拒绝在下游已回滚，退券反而会重复回补额度
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
        verify(productMapper, never()).deductStock(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    void createOrder_passesRecent24hAggregateAndRealOrderNoToRiskAndPricing() {
        Product product = new Product();
        product.setSku("SKU-1001");
        product.setName("机械键盘 Pro");
        product.setPriceCents(49900L);
        product.setStock(50);
        product.setStatus("ON_SALE");

        when(productMapper.selectOne(any())).thenReturn(product);
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any())).thenReturn(400000L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(99800L)
                        .discountAmountCents(2000L)
                        .payableAmountCents(97800L)
                        .appliedCouponCode("SAVE20")
                        .build());
        when(productMapper.deductStock("SKU-1001", 2)).thenReturn(1);
        when(orderMapper.selectOne(any())).thenAnswer(inv -> {
            Order saved = new Order();
            saved.setOrderNo("ORD-TEST-001");
            saved.setUserId("buyer-1");
            saved.setSku("SKU-1001");
            saved.setTotalAmountCents(97800L);
            saved.setStatus("PENDING_PAYMENT");
            return saved;
        });

        CreateOrderRequest req = new CreateOrderRequest();
        req.setSku("SKU-1001");
        req.setQuantity(2);
        req.setCouponCode("SAVE20");

        orderService.createOrder("buyer-1", "idem-1", req);

        ArgumentCaptor<RiskCheckRequest> riskCaptor = ArgumentCaptor.forClass(RiskCheckRequest.class);
        verify(pricingRiskRpcGateway).checkRisk(riskCaptor.capture());
        assertThat(riskCaptor.getValue().getRecent24hAmountCents()).isEqualTo(400000L);
        assertThat(riskCaptor.getValue().getOriginalAmountCents()).isEqualTo(99800L);

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        assertThat(pricingCaptor.getValue().getOrderNo()).matches("ORD-\\d{14}-[0-9A-Z]{6}");
        assertThat(pricingCaptor.getValue().getDryRun()).isNotEqualTo(Boolean.TRUE);

        ArgumentCaptor<Order> orderCaptor = ArgumentCaptor.forClass(Order.class);
        verify(orderMapper).insert(orderCaptor.capture());
        assertThat(orderCaptor.getValue().getOrderNo()).isEqualTo(pricingCaptor.getValue().getOrderNo());
    }

    @Test
    void createOrder_happyPath_persistsAndPublishesEvent() {
        Product product = new Product();
        product.setSku("SKU-1001");
        product.setName("机械键盘 Pro");
        product.setPriceCents(49900L);
        product.setStock(50);
        product.setStatus("ON_SALE");

        when(productMapper.selectOne(any())).thenReturn(product);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(2000L)
                        .payableAmountCents(47900L)
                        .appliedCouponCode("SAVE20")
                        .build());
        when(productMapper.deductStock("SKU-1001", 1)).thenReturn(1);
        when(orderMapper.selectOne(any())).thenAnswer(inv -> {
            Order saved = new Order();
            saved.setOrderNo("ORD-TEST-001");
            saved.setUserId("buyer-1");
            saved.setSku("SKU-1001");
            saved.setTotalAmountCents(47900L);
            saved.setStatus("PENDING_PAYMENT");
            return saved;
        });

        CreateOrderRequest req = new CreateOrderRequest();
        req.setSku("SKU-1001");
        req.setQuantity(1);
        req.setCouponCode("SAVE20");

        Order created = orderService.createOrder("buyer-1", "idem-3", req);
        assertThat(created.getTotalAmountCents()).isEqualTo(47900L);
        assertThat(created.getStatus()).isEqualTo("PENDING_PAYMENT");
        verify(orderMapper).insert(any(Order.class));
        verify(orderEventProducer).publish(any(Order.class), eq("ORDER_CREATED"));
    }

    @Test
    void refundOrder_whenPaidOrderOwnedByUser_transitsToRefundedAndWritesAudit() {
        Order refunded = paidOrder();
        refunded.setStatus("REFUNDED");
        when(orderMapper.selectOne(any())).thenReturn(paidOrder(), refunded);
        when(orderMapper.updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED")).thenReturn(1);

        Order result = orderService.refundOrder("buyer-1", "ORD-PAID-001", refundRequest("  商品破损  ", 47900L));

        assertThat(result.getStatus()).isEqualTo("REFUNDED");
        verify(orderMapper).updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED");
        verify(orderEventLogMapper).insert(any(OrderEventLog.class));
    }

    @Test
    void refundOrder_whenAmountExceedsTotalAmount_throwsParamInvalidWithoutAnyWrite() {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());

        assertThatThrownBy(() -> orderService.refundOrder("buyer-1", "ORD-PAID-001", refundRequest("商品破损", 47901L)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);

        verify(orderMapper, never()).updateStatusIfMatch(any(), any(), any());
        verify(orderEventLogMapper, never()).insert(any(OrderEventLog.class));
    }

    @Test
    void refundOrder_whenConditionalUpdateMatchesNothing_throwsInvalidOrderStatusWithoutAudit() {
        Order pending = paidOrder();
        pending.setStatus("PENDING_PAYMENT");
        when(orderMapper.selectOne(any())).thenReturn(pending);
        when(orderMapper.updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED")).thenReturn(0);

        assertThatThrownBy(() -> orderService.refundOrder("buyer-1", "ORD-PAID-001", refundRequest("商品破损", 47900L)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INVALID_ORDER_STATUS);

        verify(orderEventLogMapper, never()).insert(any(OrderEventLog.class));
    }

    @Test
    void refundOrder_whenOrderBelongsToOtherUser_throwsForbiddenWithoutAnyWrite() {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());

        assertThatThrownBy(() -> orderService.refundOrder("buyer-2", "ORD-PAID-001", refundRequest("商品破损", 47900L)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.FORBIDDEN);

        verify(orderMapper, never()).updateStatusIfMatch(any(), any(), any());
        verify(orderEventLogMapper, never()).insert(any(OrderEventLog.class));
    }

    @Test
    void refundOrder_whenSucceeded_persistsTrimmedRefundPayloadWithoutInventoryCouponOrMqSideEffects() throws Exception {
        Order refunded = paidOrder();
        refunded.setStatus("REFUNDED");
        when(orderMapper.selectOne(any())).thenReturn(paidOrder(), refunded);
        when(orderMapper.updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED")).thenReturn(1);

        orderService.refundOrder("buyer-1", "ORD-PAID-001", refundRequest("  商品破损  ", 47900L));

        ArgumentCaptor<OrderEventLog> captor = ArgumentCaptor.forClass(OrderEventLog.class);
        verify(orderEventLogMapper).insert(captor.capture());
        OrderEventLog audit = captor.getValue();
        assertThat(audit.getEventType()).isEqualTo("ORDER_REFUNDED");
        assertThat(audit.getEventId()).isNotBlank();
        assertThat(audit.getOrderNo()).isEqualTo("ORD-PAID-001");
        assertThat(audit.getConsumedAt()).isNotNull();

        OrderEventMessage payload = objectMapper.readValue(audit.getPayload(), OrderEventMessage.class);
        assertThat(payload.getEventId()).isEqualTo(audit.getEventId());
        assertThat(payload.getEventType()).isEqualTo("ORDER_REFUNDED");
        assertThat(payload.getOrderNo()).isEqualTo("ORD-PAID-001");
        assertThat(payload.getUserId()).isEqualTo("buyer-1");
        assertThat(payload.getRefundReason()).isEqualTo("商品破损");
        assertThat(payload.getRefundAmountCents()).isEqualTo(47900L);
        assertThat(payload.getTotalAmountCents()).isEqualTo(47900L);
        assertThat(payload.getOccurredAt()).isNotBlank();

        verify(productMapper, never()).restoreStock(anyString(), anyInt());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    void refundOrder_whenAuditSerializationFails_throwsInternalErrorWithoutInsertingAudit() throws Exception {
        ObjectMapper brokenMapper = mock(ObjectMapper.class);
        when(brokenMapper.writeValueAsString(any())).thenThrow(new JsonProcessingException("boom") { });
        OrderService service = new OrderService(orderMapper, productMapper, orderEventLogMapper,
                pricingRiskRpcGateway, orderEventProducer, new OrderHubProperties(), brokenMapper);
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());
        when(orderMapper.updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED")).thenReturn(1);

        assertThatThrownBy(() -> service.refundOrder("buyer-1", "ORD-PAID-001", refundRequest("商品破损", 47900L)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INTERNAL_ERROR);

        verify(orderEventLogMapper, never()).insert(any(OrderEventLog.class));
    }

    @Test
    void getOrderTimeline_whenEventsPresent_mapsStructuredItemsInIdOrder() throws Exception {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());
        when(orderEventLogMapper.selectList(any())).thenReturn(List.of(
                auditRow(1L, "ORDER_CREATED", objectMapper.writeValueAsString(OrderEventMessage.builder()
                        .eventId("evt-1")
                        .orderNo("ORD-PAID-001")
                        .eventType("ORDER_CREATED")
                        .totalAmountCents(47900L)
                        .occurredAt("2026-12-05T02:00:00Z")
                        .build())),
                auditRow(2L, "ORDER_PAID", objectMapper.writeValueAsString(OrderEventMessage.builder()
                        .eventId("evt-2")
                        .orderNo("ORD-PAID-001")
                        .eventType("ORDER_PAID")
                        .totalAmountCents(47900L)
                        .occurredAt("2026-12-05T02:05:00Z")
                        .build())),
                auditRow(3L, "ORDER_REFUNDED", objectMapper.writeValueAsString(OrderEventMessage.builder()
                        .eventId("evt-3")
                        .orderNo("ORD-PAID-001")
                        .eventType("ORDER_REFUNDED")
                        .totalAmountCents(47900L)
                        .refundReason("商品破损")
                        .refundAmountCents(47900L)
                        .occurredAt("2026-12-05T02:10:00Z")
                        .build()))));

        List<OrderTimelineItem> timeline = orderService.getOrderTimeline("buyer-1", "ORD-PAID-001");

        assertThat(timeline).hasSize(3);
        assertThat(timeline.get(0).getEventType()).isEqualTo("ORDER_CREATED");
        assertThat(timeline.get(0).getSummary()).isEqualTo("订单已创建");
        assertThat(timeline.get(0).getAmountCents()).isEqualTo(47900L);
        assertThat(timeline.get(0).getReason()).isNull();
        assertThat(timeline.get(1).getSummary()).isEqualTo("订单已支付");
        OrderTimelineItem latest = timeline.get(2);
        assertThat(latest.getEventType()).isEqualTo("ORDER_REFUNDED");
        assertThat(latest.getSummary()).isEqualTo("订单已退款");
        assertThat(latest.getReason()).isEqualTo("商品破损");
        assertThat(latest.getAmountCents()).isEqualTo(47900L);
        assertThat(latest.getOccurredAt()).isEqualTo("2026-12-05T02:10:00Z");
    }

    @Test
    void getOrderTimeline_whenPayloadMalformed_fallsBackToLogColumnsInsteadOfFailing() {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());
        OrderEventLog dirty = auditRow(1L, "ORDER_PAID", "{not-json");
        dirty.setConsumedAt(LocalDateTime.of(2026, 12, 5, 12, 0, 0));
        when(orderEventLogMapper.selectList(any())).thenReturn(List.of(dirty));

        List<OrderTimelineItem> timeline = orderService.getOrderTimeline("buyer-1", "ORD-PAID-001");

        assertThat(timeline).hasSize(1);
        OrderTimelineItem item = timeline.get(0);
        assertThat(item.getEventType()).isEqualTo("ORDER_PAID");
        assertThat(item.getSummary()).isEqualTo("ORDER_PAID");
        assertThat(item.getOccurredAt()).isEqualTo(
                LocalDateTime.of(2026, 12, 5, 12, 0, 0).atZone(ZoneId.systemDefault()).toInstant().toString());
        assertThat(item.getAmountCents()).isNull();
        assertThat(item.getReason()).isNull();
    }

    @Test
    void getOrderTimeline_whenOrderBelongsToOtherUser_throwsForbiddenWithoutQueryingEvents() {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());

        assertThatThrownBy(() -> orderService.getOrderTimeline("buyer-2", "ORD-PAID-001"))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.FORBIDDEN);

        verify(orderEventLogMapper, never()).selectList(any());
    }

    @Test
    void previewOrder_whenEverythingPasses_returnsAmountsAndConclusionsWithoutSideEffects() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any())).thenReturn(0L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").reason("风控校验通过").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(2000L)
                        .payableAmountCents(47900L)
                        .appliedCouponCode("SAVE20")
                        .couponValid(true)
                        .build());

        OrderPreviewResponse resp = orderService.previewOrder("buyer-1", createRequest("SKU-1001", 1, "SAVE20"));

        assertThat(resp.getSku()).isEqualTo("SKU-1001");
        assertThat(resp.getQuantity()).isEqualTo(1);
        assertThat(resp.getOriginalAmountCents()).isEqualTo(49900L);
        assertThat(resp.getDiscountAmountCents()).isEqualTo(2000L);
        assertThat(resp.getPayableAmountCents()).isEqualTo(47900L);
        assertThat(resp.getAppliedCouponCode()).isEqualTo("SAVE20");
        assertThat(resp.isRiskAllowed()).isTrue();
        assertThat(resp.getRiskDecisionCode()).isEqualTo("PASS");
        assertThat(resp.isCouponValid()).isTrue();
        assertThat(resp.getCouponMessage()).isNull();

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        assertThat(pricingCaptor.getValue().getDryRun()).isTrue();
        assertThat(pricingCaptor.getValue().getOrderNo()).isNull();

        verify(productMapper, never()).deductStock(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
    }

    @Test
    void previewOrder_whenRiskRejected_returnsDecisionWithAmountsWithoutSideEffects() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any())).thenReturn(950000L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder()
                        .allowed(false)
                        .decisionCode("DAILY_AMOUNT_LIMIT_EXCEEDED")
                        .reason("近24小时累计消费叠加本次订单超过单日风控上限 1000000 分")
                        .build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(0L)
                        .payableAmountCents(49900L)
                        .couponValid(true)
                        .build());

        OrderPreviewResponse resp = orderService.previewOrder("buyer-1", createRequest("SKU-1001", 1, null));

        assertThat(resp.isRiskAllowed()).isFalse();
        assertThat(resp.getRiskDecisionCode()).isEqualTo("DAILY_AMOUNT_LIMIT_EXCEEDED");
        assertThat(resp.getRiskReason()).contains("1000000");
        assertThat(resp.getOriginalAmountCents()).isEqualTo(49900L);
        assertThat(resp.getPayableAmountCents()).isEqualTo(49900L);

        verify(productMapper, never()).deductStock(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
    }

    @Test
    void previewOrder_whenCouponInvalid_returnsZeroDiscountConclusionWithoutSideEffects() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any())).thenReturn(0L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(0L)
                        .payableAmountCents(49900L)
                        .appliedCouponCode(null)
                        .couponValid(false)
                        .couponMessage("优惠券已过期: EXPIRED20")
                        .build());

        OrderPreviewResponse resp = orderService.previewOrder("buyer-1", createRequest("SKU-1001", 1, "EXPIRED20"));

        assertThat(resp.isCouponValid()).isFalse();
        assertThat(resp.getCouponMessage()).contains("已过期");
        assertThat(resp.getDiscountAmountCents()).isZero();
        assertThat(resp.getPayableAmountCents()).isEqualTo(resp.getOriginalAmountCents());
        assertThat(resp.getAppliedCouponCode()).isNull();

        verify(productMapper, never()).deductStock(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
    }

    @Test
    void previewOrder_whenQuantityExceedsLimit_throwsQuantityLimitWithoutAnyRpc() {
        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-1001", 21, null)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.QUANTITY_LIMIT_EXCEEDED);

        verify(productMapper, never()).selectOne(any());
        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
    }

    @Test
    void previewOrder_whenProductMissing_throwsProductNotFoundWithoutAnyRpc() {
        when(productMapper.selectOne(any())).thenReturn(null);

        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-404", 1, null)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PRODUCT_NOT_FOUND);

        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
    }

    @Test
    void previewOrder_whenProductOffSale_throwsProductOffSaleWithoutAnyRpc() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-9999", 9900L, 10, "OFF_SALE"));

        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-9999", 1, null)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PRODUCT_OFF_SALE);

        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
    }

    @Test
    void previewOrder_whenStockInsufficient_throwsInsufficientStockWithoutAnyRpc() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1003", 29900L, 1, "ON_SALE"));

        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-1003", 2, null)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INSUFFICIENT_STOCK);

        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
    }

    private static Order paidOrder() {
        Order order = new Order();
        order.setOrderNo("ORD-PAID-001");
        order.setUserId("buyer-1");
        order.setSku("SKU-1001");
        order.setQuantity(1);
        order.setTotalAmountCents(47900L);
        order.setStatus("PAID");
        return order;
    }

    private static Product product(String sku, long priceCents, int stock, String status) {
        Product product = new Product();
        product.setSku(sku);
        product.setName(sku);
        product.setPriceCents(priceCents);
        product.setStock(stock);
        product.setStatus(status);
        return product;
    }

    private static CreateOrderRequest createRequest(String sku, int quantity, String couponCode) {
        CreateOrderRequest request = new CreateOrderRequest();
        request.setSku(sku);
        request.setQuantity(quantity);
        request.setCouponCode(couponCode);
        return request;
    }

    private static RefundOrderRequest refundRequest(String reason, Long refundAmountCents) {
        RefundOrderRequest request = new RefundOrderRequest();
        request.setReason(reason);
        request.setRefundAmountCents(refundAmountCents);
        return request;
    }

    private static OrderEventLog auditRow(long id, String eventType, String payload) {
        OrderEventLog row = new OrderEventLog();
        row.setId(id);
        row.setEventId("evt-" + id);
        row.setOrderNo("ORD-PAID-001");
        row.setEventType(eventType);
        row.setPayload(payload);
        return row;
    }
}
