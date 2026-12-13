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
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.temporal.ChronoUnit;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.api.Assertions.within;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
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
    @Mock
    private ExpiredOrderCloser expiredOrderCloser;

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
                objectMapper,
                expiredOrderCloser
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

        verify(productMapper, never()).deductStockAboveSafety(any(), eq(1));
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    @DisplayName("AC-2: 安全库存扣减未命中时按同一订单号退券且不落库")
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
        when(productMapper.deductStockAboveSafety("SKU-1003", 2)).thenReturn(0);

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
        verify(orderMapper, never()).insert(any(Order.class));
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
        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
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
        when(productMapper.deductStockAboveSafety("SKU-1001", 1)).thenThrow(new RuntimeException("MySQL 连接重置"));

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
        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-10: 近 24h 聚合按 (userId, since, now) 三分量调用并原样进入风控请求")
    void createOrder_passesRecent24hAggregateAndRealOrderNoToRiskAndPricing() {
        Product product = new Product();
        product.setSku("SKU-1001");
        product.setName("机械键盘 Pro");
        product.setPriceCents(49900L);
        product.setStock(50);
        product.setStatus("ON_SALE");

        when(productMapper.selectOne(any())).thenReturn(product);
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any(LocalDateTime.class), any(LocalDateTime.class))).thenReturn(400000L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(99800L)
                        .discountAmountCents(2000L)
                        .payableAmountCents(97800L)
                        .appliedCouponCode("SAVE20")
                        .build());
        when(productMapper.deductStockAboveSafety("SKU-1001", 2)).thenReturn(1);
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

        ArgumentCaptor<LocalDateTime> sinceCaptor = ArgumentCaptor.forClass(LocalDateTime.class);
        ArgumentCaptor<LocalDateTime> nowCaptor = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(orderMapper).sumRecentValidOrderAmountCents(eq("buyer-1"), sinceCaptor.capture(), nowCaptor.capture());
        assertThat(sinceCaptor.getValue())
                .isCloseTo(nowCaptor.getValue().minusHours(24), within(1, ChronoUnit.SECONDS));
        assertThat(nowCaptor.getValue()).isCloseTo(LocalDateTime.now(), within(60, ChronoUnit.SECONDS));

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        assertThat(pricingCaptor.getValue().getOrderNo()).matches("ORD-\\d{14}-[0-9A-Z]{6}");
        assertThat(pricingCaptor.getValue().getDryRun()).isNotEqualTo(Boolean.TRUE);

        ArgumentCaptor<Order> orderCaptor = ArgumentCaptor.forClass(Order.class);
        verify(orderMapper).insert(orderCaptor.capture());
        assertThat(orderCaptor.getValue().getOrderNo()).isEqualTo(pricingCaptor.getValue().getOrderNo());
    }

    @Test
    @DisplayName("AC-1: 下单走安全库存扣减且不调用普通 deductStock")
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
        when(productMapper.deductStockAboveSafety("SKU-1001", 1)).thenReturn(1);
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
        verify(productMapper).deductStockAboveSafety("SKU-1001", 1);
        verify(productMapper, never()).deductStock(anyString(), anyInt());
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
                pricingRiskRpcGateway, orderEventProducer, new OrderHubProperties(), brokenMapper, expiredOrderCloser);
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
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any(LocalDateTime.class), any(LocalDateTime.class))).thenReturn(0L);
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

        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
    }

    @Test
    @DisplayName("AC-10: 预览同样使用 (userId, since, now) 聚合值进入风控请求")
    void previewOrder_whenRiskRejected_returnsDecisionWithAmountsWithoutSideEffects() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any(LocalDateTime.class), any(LocalDateTime.class))).thenReturn(950000L);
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

        ArgumentCaptor<RiskCheckRequest> riskCaptor = ArgumentCaptor.forClass(RiskCheckRequest.class);
        verify(pricingRiskRpcGateway).checkRisk(riskCaptor.capture());
        assertThat(riskCaptor.getValue().getRecent24hAmountCents()).isEqualTo(950000L);

        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
    }

    @Test
    void previewOrder_whenCouponInvalid_returnsZeroDiscountConclusionWithoutSideEffects() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(orderMapper.sumRecentValidOrderAmountCents(eq("buyer-1"), any(LocalDateTime.class), any(LocalDateTime.class))).thenReturn(0L);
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

        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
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

    @Test
    @DisplayName("AC-3: 预览按 stock - safetyStock 判定可售量不足且无 RPC 与写操作")
    void previewOrder_whenAvailableStockBelowQuantity_throwsInsufficientStockWithoutRpc() {
        Product product = product("SKU-1001", 49900L, 5, "ON_SALE");
        product.setSafetyStock(3);
        when(productMapper.selectOne(any())).thenReturn(product);

        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-1001", 3, null)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INSUFFICIENT_STOCK);

        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-4: 预览可售量边界放行，safetyStock 为空时按 0 计算")
    void previewOrder_whenQuantityEqualsAvailableStock_entersRpcOrchestration() {
        Product withSafety = product("SKU-1001", 49900L, 5, "ON_SALE");
        withSafety.setSafetyStock(3);
        Product withoutSafety = product("SKU-1002", 49900L, 5, "ON_SALE");
        when(productMapper.selectOne(any())).thenReturn(withSafety, withoutSafety);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(99800L)
                        .discountAmountCents(0L)
                        .payableAmountCents(99800L)
                        .build());

        orderService.previewOrder("buyer-1", createRequest("SKU-1001", 2, null));
        orderService.previewOrder("buyer-1", createRequest("SKU-1002", 5, null));

        verify(pricingRiskRpcGateway, times(2)).checkRisk(any());
        verify(pricingRiskRpcGateway, times(2)).calculatePrice(any());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-5: 创建订单写入 autoCancelMinutes 之后的过期时间")
    void createOrder_setsExpiresAtFromAutoCancelMinutesRule() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1001", 49900L, 50, "ON_SALE"));
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(0L)
                        .payableAmountCents(49900L)
                        .build());
        when(productMapper.deductStockAboveSafety("SKU-1001", 1)).thenReturn(1);
        when(orderMapper.selectOne(any())).thenReturn(new Order());

        LocalDateTime before = LocalDateTime.now();
        orderService.createOrder("buyer-1", null, createRequest("SKU-1001", 1, null));
        LocalDateTime after = LocalDateTime.now();

        ArgumentCaptor<Order> captor = ArgumentCaptor.forClass(Order.class);
        verify(orderMapper).insert(captor.capture());
        LocalDateTime expiresAt = captor.getValue().getExpiresAt();
        assertThat(expiresAt).isNotNull();
        assertThat(expiresAt).isAfterOrEqualTo(before.plusMinutes(30).minusSeconds(60));
        assertThat(expiresAt).isBeforeOrEqualTo(after.plusMinutes(30).plusSeconds(60));
    }

    @Test
    @DisplayName("AC-6: 已超时订单支付被拒绝且不产生任何事件")
    void payOrder_whenOrderAlreadyExpired_throwsOrderExpiredWithoutPublishing() {
        Order expired = pendingOrder();
        expired.setExpiresAt(LocalDateTime.now().minusMinutes(1));
        when(orderMapper.selectOne(any())).thenReturn(expired);
        when(orderMapper.updateStatusToPaidIfNotExpired(eq("ORD-PENDING-001"), any(LocalDateTime.class))).thenReturn(0);

        assertThatThrownBy(() -> orderService.payOrder("buyer-1", "ORD-PENDING-001"))
                .isInstanceOf(BizException.class)
                .hasMessage("订单已超时，无法支付: ORD-PENDING-001")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.ORDER_EXPIRED);

        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    @DisplayName("AC-7: 未超时待支付订单可支付并发布 ORDER_PAID")
    void payOrder_whenNotExpired_marksPaidAndPublishesOrderPaid() {
        Order pending = pendingOrder();
        pending.setExpiresAt(LocalDateTime.now().plusMinutes(10));
        Order paidSnapshot = pendingOrder();
        paidSnapshot.setStatus("PAID");
        when(orderMapper.selectOne(any())).thenReturn(pending, paidSnapshot);
        when(orderMapper.updateStatusToPaidIfNotExpired(eq("ORD-PENDING-001"), any(LocalDateTime.class))).thenReturn(1);

        Order result = orderService.payOrder("buyer-1", "ORD-PENDING-001");

        assertThat(result.getStatus()).isEqualTo("PAID");
        verify(orderEventProducer).publish(any(Order.class), eq("ORDER_PAID"));
    }

    @Test
    @DisplayName("AC-7: expiresAt 为 NULL 的历史待支付订单仍可支付")
    void payOrder_whenExpiresAtNull_marksPaidAndPublishesOrderPaid() {
        Order pending = pendingOrder();
        Order paidSnapshot = pendingOrder();
        paidSnapshot.setStatus("PAID");
        when(orderMapper.selectOne(any())).thenReturn(pending, paidSnapshot);
        when(orderMapper.updateStatusToPaidIfNotExpired(eq("ORD-PENDING-001"), any(LocalDateTime.class))).thenReturn(1);

        Order result = orderService.payOrder("buyer-1", "ORD-PENDING-001");

        assertThat(result.getStatus()).isEqualTo("PAID");
        verify(orderEventProducer).publish(any(Order.class), eq("ORDER_PAID"));
    }

    @Test
    @DisplayName("AC-8: 非待支付状态订单支付抛 INVALID_ORDER_STATUS 而非 ORDER_EXPIRED")
    void payOrder_whenStatusNotPendingPayment_throwsInvalidOrderStatus() {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());
        when(orderMapper.updateStatusToPaidIfNotExpired(eq("ORD-PAID-001"), any(LocalDateTime.class))).thenReturn(0);

        assertThatThrownBy(() -> orderService.payOrder("buyer-1", "ORD-PAID-001"))
                .isInstanceOf(BizException.class)
                .hasMessage("只有 PENDING_PAYMENT 状态的订单可以支付，当前状态: PAID")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INVALID_ORDER_STATUS);

        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    @DisplayName("AC-9: 支付成功闸门唯一为 updateStatusToPaidIfNotExpired 且不再调用旧条件更新")
    void payOrder_whenSucceeds_usesOnlyNotExpiredConditionalUpdateAsGate() {
        Order pending = pendingOrder();
        pending.setExpiresAt(LocalDateTime.now().plusMinutes(10));
        Order paidSnapshot = pendingOrder();
        paidSnapshot.setStatus("PAID");
        when(orderMapper.selectOne(any())).thenReturn(pending, paidSnapshot);
        when(orderMapper.updateStatusToPaidIfNotExpired(eq("ORD-PENDING-001"), any(LocalDateTime.class))).thenReturn(1);

        orderService.payOrder("buyer-1", "ORD-PENDING-001");

        verify(orderMapper, times(1)).updateStatusToPaidIfNotExpired(eq("ORD-PENDING-001"), any(LocalDateTime.class));
        verify(orderMapper, never()).updateStatusIfMatch(any(), any(), any());
    }

    @Test
    @DisplayName("AC-17: ORDER_EXPIRED 事件在时间线中展示为订单超时关闭")
    void getOrderTimeline_whenOrderExpiredEvent_presentsChineseSummary() throws Exception {
        when(orderMapper.selectOne(any())).thenReturn(paidOrder());
        when(orderEventLogMapper.selectList(any())).thenReturn(List.of(
                auditRow(1L, "ORDER_EXPIRED", objectMapper.writeValueAsString(OrderEventMessage.builder()
                        .eventId("evt-expired")
                        .orderNo("ORD-PAID-001")
                        .eventType("ORDER_EXPIRED")
                        .totalAmountCents(47900L)
                        .occurredAt("2026-12-05T03:00:00Z")
                        .build()))));

        List<OrderTimelineItem> timeline = orderService.getOrderTimeline("buyer-1", "ORD-PAID-001");

        assertThat(timeline).singleElement().satisfies(item -> {
            assertThat(item.getEventType()).isEqualTo("ORDER_EXPIRED");
            assertThat(item.getSummary()).isEqualTo("订单超时关闭");
            assertThat(item.getAmountCents()).isEqualTo(47900L);
        });
    }

    @Test
    @DisplayName("AC-11: 批量关单按 CAS 结果逐笔计数且只为成功关闭的订单退券发事件")
    void closeExpiredOrders_whenCloseOneReturnsTrueThenFalse_countsOnlyClosedOrders() {
        Order first = expiredOrder("ORD-EXP-001", "SAVE20");
        Order second = expiredOrder("ORD-EXP-002", "SAVE30");
        when(orderMapper.selectExpiredPendingOrders(any(LocalDateTime.class), eq(50)))
                .thenReturn(List.of(first, second));
        when(expiredOrderCloser.closeOne(any(Order.class), any(LocalDateTime.class))).thenReturn(true, false);

        int closed = orderService.closeExpiredOrders(50);

        assertThat(closed).isEqualTo(1);
        assertThat(first.getStatus()).isEqualTo("CANCELLED");
        assertThat(second.getStatus()).isEqualTo("PENDING_PAYMENT");
        verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), eq("ORD-EXP-001"));
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(eq("SAVE30"), anyString());
        ArgumentCaptor<Order> eventCaptor = ArgumentCaptor.forClass(Order.class);
        verify(orderEventProducer, times(1)).publish(eventCaptor.capture(), eq("ORDER_EXPIRED"));
        assertThat(eventCaptor.getValue().getOrderNo()).isEqualTo("ORD-EXP-001");
    }

    @Test
    @DisplayName("AC-12: 单笔关单异常被隔离，整批继续且后续订单正常退券发事件")
    void closeExpiredOrders_whenOneCloseThrows_continuesWithNextOrder() {
        Order broken = expiredOrder("ORD-EXP-001", "SAVE20");
        Order healthy = expiredOrder("ORD-EXP-002", "SAVE30");
        when(orderMapper.selectExpiredPendingOrders(any(LocalDateTime.class), eq(50)))
                .thenReturn(List.of(broken, healthy));
        when(expiredOrderCloser.closeOne(any(Order.class), any(LocalDateTime.class)))
                .thenThrow(new RuntimeException("DB connection reset"))
                .thenReturn(true);

        int closed = orderService.closeExpiredOrders(50);

        assertThat(closed).isEqualTo(1);
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(eq("SAVE20"), anyString());
        verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE30"), eq("ORD-EXP-002"));
        verify(orderEventProducer).publish(healthy, "ORDER_EXPIRED");
    }

    @Test
    @DisplayName("AC-13: 单笔关单提交后才退券并发布 ORDER_EXPIRED")
    void closeExpiredOrders_releasesCouponAndPublishesAfterCloseOne() {
        Order order = expiredOrder("ORD-EXP-001", "SAVE20");
        when(orderMapper.selectExpiredPendingOrders(any(LocalDateTime.class), eq(50))).thenReturn(List.of(order));
        when(expiredOrderCloser.closeOne(any(Order.class), any(LocalDateTime.class))).thenReturn(true);

        orderService.closeExpiredOrders(50);

        InOrder inOrder = inOrder(expiredOrderCloser, pricingRiskRpcGateway, orderEventProducer);
        inOrder.verify(expiredOrderCloser).closeOne(any(Order.class), any(LocalDateTime.class));
        inOrder.verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), eq("ORD-EXP-001"));
        inOrder.verify(orderEventProducer).publish(any(Order.class), eq("ORDER_EXPIRED"));
    }

    @Test
    @DisplayName("AC-13: closeExpiredOrders 不得标注 @Transactional")
    void closeExpiredOrders_hasNoTransactionalAnnotation() throws Exception {
        assertThat(OrderService.class.getMethod("closeExpiredOrders", int.class)
                .isAnnotationPresent(Transactional.class)).isFalse();
    }

    @Test
    @DisplayName("AC-14: limit 越界抛 PARAM_INVALID 且不执行扫描")
    void closeExpiredOrders_whenLimitOutOfRange_throwsParamInvalidWithoutScanning() {
        assertThatThrownBy(() -> orderService.closeExpiredOrders(0))
                .isInstanceOf(BizException.class)
                .hasMessage("limit 必须在 1..200 之间")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);
        assertThatThrownBy(() -> orderService.closeExpiredOrders(201))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);

        verify(orderMapper, never()).selectExpiredPendingOrders(any(), anyInt());
    }

    @Test
    @DisplayName("AC-3: 商品下架后新下单抛 PRODUCT_OFF_SALE 且零限购查询、零 RPC、零写库与零发 MQ")
    void createOrder_whenProductOffSale_throwsProductOffSaleWithoutLimitQueryRpcOrWrites() {
        Product offSale = product("SKU-1001", 49900L, 50, "OFF_SALE");
        offSale.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(offSale);

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-off-new", createRequest("SKU-1001", 1, "SAVE20")))
                .isInstanceOf(BizException.class)
                .hasMessage("商品已下架: SKU-1001")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PRODUCT_OFF_SALE);

        verify(orderMapper, never()).sumUserValidSkuQuantity(anyString(), anyString(), any());
        verify(orderMapper, never()).sumRecentValidOrderAmountCents(anyString(), any(), any());
        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    @DisplayName("AC-3: 商品下架后预览抛 PRODUCT_OFF_SALE 且零限购查询与零 RPC")
    void previewOrder_whenProductOffSaleWithPurchaseLimit_throwsProductOffSaleBeforeLimitCheckAndRpc() {
        Product offSale = product("SKU-1001", 49900L, 50, "OFF_SALE");
        offSale.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(offSale);

        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-1001", 1, null)))
                .isInstanceOf(BizException.class)
                .hasMessage("商品已下架: SKU-1001")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PRODUCT_OFF_SALE);

        verify(orderMapper, never()).sumUserValidSkuQuantity(anyString(), anyString(), any());
        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
    }

    @Test
    @DisplayName("AC-3: 商品下架后同幂等键重试直接返回原单且不查商品或调用下游 RPC")
    void createOrder_whenIdempotentHitAfterProductOffSale_returnsExistingOrderWithoutCheckingProduct() {
        Order existing = pendingOrder();
        existing.setIdempotencyKey("idem-before-offsale");
        when(orderMapper.selectByUserAndIdempotencyKey("buyer-1", "idem-before-offsale")).thenReturn(existing);

        Order result = orderService.createOrder("buyer-1", "  idem-before-offsale  ", createRequest("SKU-1001", 1, null));

        assertThat(result).isSameAs(existing);
        verify(productMapper, never()).selectOne(any());
        verify(orderMapper, never()).sumUserValidSkuQuantity(anyString(), anyString(), any());
        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-3: 商品下架后存量订单的支付、取消补库与退款均不受商品状态影响")
    void existingOrders_whenProductOffSale_payCancelAndRefundProceedWithoutCheckingProductStatus() {
        // 1. 存量待支付单支付
        Order pendingForPay = pendingOrder();
        pendingForPay.setExpiresAt(LocalDateTime.now().plusMinutes(15));
        Order paidSnapshot = pendingOrder();
        paidSnapshot.setStatus("PAID");
        when(orderMapper.selectOne(any())).thenReturn(pendingForPay, paidSnapshot);
        when(orderMapper.updateStatusToPaidIfNotExpired(eq("ORD-PENDING-001"), any(LocalDateTime.class))).thenReturn(1);

        Order paid = orderService.payOrder("buyer-1", "ORD-PENDING-001");
        assertThat(paid.getStatus()).isEqualTo("PAID");

        // 2. 存量待支付单取消（正常回补库存与退券）
        Order pendingForCancel = pendingOrder();
        pendingForCancel.setOrderNo("ORD-PENDING-002");
        pendingForCancel.setQuantity(2);
        pendingForCancel.setCouponCode("SAVE20");
        Order cancelledSnapshot = pendingOrder();
        cancelledSnapshot.setOrderNo("ORD-PENDING-002");
        cancelledSnapshot.setStatus("CANCELLED");
        when(orderMapper.selectOne(any())).thenReturn(pendingForCancel, cancelledSnapshot);
        when(orderMapper.updateStatusIfMatch("ORD-PENDING-002", "PENDING_PAYMENT", "CANCELLED")).thenReturn(1);

        Order cancelled = orderService.cancelOrder("buyer-1", "ORD-PENDING-002");
        assertThat(cancelled.getStatus()).isEqualTo("CANCELLED");
        verify(productMapper).restoreStock("SKU-1001", 2);
        verify(pricingRiskRpcGateway).releaseCouponSafely("SAVE20", "ORD-PENDING-002");

        // 3. 存量已支付单退款
        Order refundedSnapshot = paidOrder();
        refundedSnapshot.setStatus("REFUNDED");
        when(orderMapper.selectOne(any())).thenReturn(paidOrder(), refundedSnapshot);
        when(orderMapper.updateStatusIfMatch("ORD-PAID-001", "PAID", "REFUNDED")).thenReturn(1);

        Order refunded = orderService.refundOrder("buyer-1", "ORD-PAID-001", refundRequest("退货", 47900L));
        assertThat(refunded.getStatus()).isEqualTo("REFUNDED");

        verify(productMapper, never()).selectOne(any());
        verify(productMapper, never()).selectStatusCurrentRead(anyString());
    }

    @Test
    @DisplayName("AC-4: 下单累计购买恰好等于限购上限(1+2=3)时放行并先于 RPC 执行限购校验")
    void createOrder_whenPurchasedPlusQuantityEqualsPerUserLimit_allowsOrderAndChecksBeforeRpc() {
        Product limited = product("SKU-1001", 49900L, 50, "ON_SALE");
        limited.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(limited);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(1L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(99800L)
                        .discountAmountCents(0L)
                        .payableAmountCents(99800L)
                        .build());
        when(productMapper.deductStockAboveSafety("SKU-1001", 2)).thenReturn(1);
        Order persisted = pendingOrder();
        persisted.setQuantity(2);
        when(orderMapper.selectOne(any())).thenReturn(persisted);

        Order created = orderService.createOrder("buyer-1", "idem-lim-eq", createRequest("SKU-1001", 2, null));

        assertThat(created.getQuantity()).isEqualTo(2);
        InOrder inOrder = inOrder(orderMapper, pricingRiskRpcGateway, productMapper);
        inOrder.verify(orderMapper).sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class));
        inOrder.verify(pricingRiskRpcGateway).checkRisk(any());
        inOrder.verify(pricingRiskRpcGateway).calculatePrice(any());
        inOrder.verify(productMapper).deductStockAboveSafety("SKU-1001", 2);
        inOrder.verify(orderMapper).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-4: 下单累计购买超过限购上限(1+3>3)时抛 PURCHASE_LIMIT_EXCEEDED 且零 RPC、零扣库存、零写库、零发 MQ")
    void createOrder_whenPurchasedPlusQuantityExceedsPerUserLimit_throwsWithoutAnySideEffects() {
        Product limited = product("SKU-1001", 49900L, 50, "ON_SALE");
        limited.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(limited);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(1L);

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-lim-over",
                createRequest("SKU-1001", 3, "SAVE20")))
                .isInstanceOf(BizException.class)
                .hasMessage("商品 SKU-1001 单用户累计限购 3 件，已有效购买 1 件，本次无法再购买 3 件")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PURCHASE_LIMIT_EXCEEDED);

        verify(orderMapper, never()).sumRecentValidOrderAmountCents(anyString(), any(), any());
        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
        verify(pricingRiskRpcGateway, never()).releaseCouponSafely(any(), any());
        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    @DisplayName("AC-4: 预览累计购买恰好等于限购上限(1+2=3)时放行并调用下游试算")
    void previewOrder_whenPurchasedPlusQuantityEqualsPerUserLimit_allowsPreview() {
        Product limited = product("SKU-1001", 49900L, 10, "ON_SALE");
        limited.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(limited);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(1L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(99800L)
                        .discountAmountCents(0L)
                        .payableAmountCents(99800L)
                        .couponValid(true)
                        .build());

        OrderPreviewResponse resp = orderService.previewOrder("buyer-1", createRequest("SKU-1001", 2, null));

        assertThat(resp.getQuantity()).isEqualTo(2);
        assertThat(resp.getPayableAmountCents()).isEqualTo(99800L);
        verify(pricingRiskRpcGateway).checkRisk(any());
        verify(pricingRiskRpcGateway).calculatePrice(any());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-4: 预览累计购买超限(1+3>3)时优先于库存与 RPC 抛 PURCHASE_LIMIT_EXCEEDED 且零副作用")
    void previewOrder_whenPurchasedPlusQuantityExceedsPerUserLimit_throwsBeforeStockCheckAndRpc() {
        Product limitedLowStock = product("SKU-1001", 49900L, 1, "ON_SALE");
        limitedLowStock.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(limitedLowStock);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(1L);

        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("SKU-1001", 3, "SAVE20")))
                .isInstanceOf(BizException.class)
                .hasMessage("商品 SKU-1001 单用户累计限购 3 件，已有效购买 1 件，本次无法再购买 3 件")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PURCHASE_LIMIT_EXCEEDED);

        verify(orderMapper, never()).sumRecentValidOrderAmountCents(anyString(), any(), any());
        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(pricingRiskRpcGateway, never()).calculatePrice(any());
        verify(orderMapper, never()).insert(any(Order.class));
    }

    @Test
    @DisplayName("AC-4: 聚合返回 null 或超过 Integer.MAX_VALUE 时按 long 差值准确判限购不发生整型溢出")
    void createOrder_whenPurchasedIsNullOrExceedsIntMax_handlesWithoutOverflow() {
        Product limited = product("SKU-1001", 49900L, 50, "ON_SALE");
        limited.setPerUserLimit(2);
        when(productMapper.selectOne(any())).thenReturn(limited);

        // 1. 聚合返回 null 视作已购 0 件
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(null);
        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-null-sum", createRequest("SKU-1001", 3, null)))
                .isInstanceOf(BizException.class)
                .hasMessage("商品 SKU-1001 单用户累计限购 2 件，已有效购买 0 件，本次无法再购买 3 件")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PURCHASE_LIMIT_EXCEEDED);

        // 2. 历史已购超过 Integer.MAX_VALUE 时使用 long 计算 remaining 不会溢出绕回正数
        long hugePurchased = (long) Integer.MAX_VALUE + 10L;
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(hugePurchased);
        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-overflow", createRequest("SKU-1001", 1, null)))
                .isInstanceOf(BizException.class)
                .hasMessage("商品 SKU-1001 单用户累计限购 2 件，已有效购买 " + hugePurchased + " 件，本次无法再购买 1 件")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PURCHASE_LIMIT_EXCEEDED);

        verify(pricingRiskRpcGateway, never()).checkRisk(any());
        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
    }

    @Test
    @DisplayName("AC-5: 限购聚合按 (userId, trimmedSku, now) 精确传参，不同用户、不同 SKU 与释放额度后互不干扰")
    void previewOrder_whenDifferentUserOrSkuOrQuotaReleased_queriesIndependentlyWithCurrentTime() {
        Product sku1 = product("SKU-1001", 49900L, 50, "ON_SALE");
        sku1.setPerUserLimit(3);
        Product sku2 = product("SKU-2002", 19900L, 50, "ON_SALE");
        sku2.setPerUserLimit(3);
        when(productMapper.selectOne(any())).thenReturn(sku1, sku1, sku2, sku1);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(3L, 1L);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-2"), eq("SKU-1001"), any(LocalDateTime.class)))
                .thenReturn(0L);
        when(orderMapper.sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-2002"), any(LocalDateTime.class)))
                .thenReturn(0L);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(0L)
                        .payableAmountCents(49900L)
                        .couponValid(true)
                        .build());

        // buyer-1 买满 SKU-1001 被拒
        assertThatThrownBy(() -> orderService.previewOrder("buyer-1", createRequest("  SKU-1001  ", 1, null)))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PURCHASE_LIMIT_EXCEEDED);

        // buyer-2 买 SKU-1001 不受影响
        orderService.previewOrder("buyer-2", createRequest("SKU-1001", 2, null));
        // buyer-1 买 SKU-2002 不受影响
        orderService.previewOrder("buyer-1", createRequest("SKU-2002", 2, null));
        // buyer-1 取消/超时/退款释放额度后（有效已购降至 1），可再买 2 件
        orderService.previewOrder("buyer-1", createRequest("SKU-1001", 2, null));

        ArgumentCaptor<LocalDateTime> nowCaptor = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(orderMapper, times(2)).sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-1001"), nowCaptor.capture());
        assertThat(nowCaptor.getAllValues())
                .allSatisfy(ts -> assertThat(ts).isCloseTo(LocalDateTime.now(), within(60, ChronoUnit.SECONDS)));
        verify(orderMapper).sumUserValidSkuQuantity(eq("buyer-2"), eq("SKU-1001"), any(LocalDateTime.class));
        verify(orderMapper).sumUserValidSkuQuantity(eq("buyer-1"), eq("SKU-2002"), any(LocalDateTime.class));
    }

    @Test
    @DisplayName("AC-6: 商品 perUserLimit 为 null 或 0 时下单与预览均跳过历史购买聚合查询")
    void createOrderAndPreviewOrder_whenPerUserLimitNullOrZero_skipsPurchaseLimitAggregateQuery() {
        Product nullLimit = product("SKU-NULL", 49900L, 50, "ON_SALE");
        nullLimit.setPerUserLimit(null);
        Product zeroLimit = product("SKU-ZERO", 49900L, 50, "ON_SALE");
        zeroLimit.setPerUserLimit(0);
        when(productMapper.selectOne(any())).thenReturn(nullLimit, zeroLimit, nullLimit, zeroLimit);
        when(pricingRiskRpcGateway.checkRisk(any())).thenReturn(
                RiskCheckResponse.builder().allowed(true).decisionCode("PASS").build());
        when(pricingRiskRpcGateway.calculatePrice(any())).thenReturn(
                PricingCalculateResponse.builder()
                        .originalAmountCents(49900L)
                        .discountAmountCents(0L)
                        .payableAmountCents(49900L)
                        .couponValid(true)
                        .build());
        when(productMapper.deductStockAboveSafety(anyString(), eq(1))).thenReturn(1);
        when(orderMapper.selectOne(any())).thenReturn(pendingOrder());

        orderService.createOrder("buyer-1", "idem-unlim-1", createRequest("SKU-NULL", 1, null));
        orderService.createOrder("buyer-1", "idem-unlim-2", createRequest("SKU-ZERO", 1, null));
        orderService.previewOrder("buyer-1", createRequest("SKU-NULL", 1, null));
        orderService.previewOrder("buyer-1", createRequest("SKU-ZERO", 1, null));

        verify(orderMapper, never()).sumUserValidSkuQuantity(anyString(), anyString(), any());
    }

    @Test
    @DisplayName("AC-7: 扣库存返回 0 且当前读商品已下架时，先按同订单号退券再精准抛 PRODUCT_OFF_SALE 且不插单")
    void createOrder_whenDeductZeroAndCurrentStatusOffSale_releasesCouponThenThrowsProductOffSale() {
        Product product = product("SKU-1003", 29900L, 10, "ON_SALE");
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
        when(productMapper.deductStockAboveSafety("SKU-1003", 2)).thenReturn(0);
        when(productMapper.selectStatusCurrentRead("SKU-1003")).thenReturn("OFF_SALE");

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-race-off",
                createRequest("SKU-1003", 2, "SAVE20")))
                .isInstanceOf(BizException.class)
                .hasMessage("商品已下架: SKU-1003")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PRODUCT_OFF_SALE);

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        ArgumentCaptor<String> releasedOrderNoCaptor = ArgumentCaptor.forClass(String.class);
        InOrder inOrder = inOrder(pricingRiskRpcGateway, productMapper);
        inOrder.verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        inOrder.verify(productMapper).deductStockAboveSafety("SKU-1003", 2);
        inOrder.verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), releasedOrderNoCaptor.capture());
        inOrder.verify(productMapper).selectStatusCurrentRead("SKU-1003");
        assertThat(releasedOrderNoCaptor.getValue())
                .isEqualTo(pricingCaptor.getValue().getOrderNo())
                .matches("ORD-\\d{14}-[0-9A-Z]{6}");
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
    }

    @Test
    @DisplayName("AC-7: 扣库存返回 0 且当前读商品仍在售(ON_SALE)时，退券后精准抛 INSUFFICIENT_STOCK 且不插单")
    void createOrder_whenDeductZeroAndCurrentStatusOnSale_releasesCouponThenThrowsInsufficientStock() {
        Product product = product("SKU-1003", 29900L, 10, "ON_SALE");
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
        when(productMapper.deductStockAboveSafety("SKU-1003", 2)).thenReturn(0);
        when(productMapper.selectStatusCurrentRead("SKU-1003")).thenReturn("ON_SALE");

        assertThatThrownBy(() -> orderService.createOrder("buyer-1", "idem-race-stock",
                createRequest("SKU-1003", 2, "SAVE20")))
                .isInstanceOf(BizException.class)
                .hasMessage("商品库存不足: SKU-1003")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.INSUFFICIENT_STOCK);

        ArgumentCaptor<PricingCalculateRequest> pricingCaptor = ArgumentCaptor.forClass(PricingCalculateRequest.class);
        ArgumentCaptor<String> releasedOrderNoCaptor = ArgumentCaptor.forClass(String.class);
        InOrder inOrder = inOrder(pricingRiskRpcGateway, productMapper);
        inOrder.verify(pricingRiskRpcGateway).calculatePrice(pricingCaptor.capture());
        inOrder.verify(productMapper).deductStockAboveSafety("SKU-1003", 2);
        inOrder.verify(pricingRiskRpcGateway).releaseCouponSafely(eq("SAVE20"), releasedOrderNoCaptor.capture());
        inOrder.verify(productMapper).selectStatusCurrentRead("SKU-1003");
        assertThat(releasedOrderNoCaptor.getValue()).isEqualTo(pricingCaptor.getValue().getOrderNo());
        verify(orderMapper, never()).insert(any(Order.class));
        verify(orderEventProducer, never()).publish(any(), any());
    }

    private static Order expiredOrder(String orderNo, String couponCode) {
        Order order = new Order();
        order.setOrderNo(orderNo);
        order.setUserId("buyer-1");
        order.setSku("SKU-1001");
        order.setQuantity(1);
        order.setTotalAmountCents(47900L);
        order.setCouponCode(couponCode);
        order.setStatus("PENDING_PAYMENT");
        order.setExpiresAt(LocalDateTime.now().minusMinutes(5));
        return order;
    }

    private static Order pendingOrder() {
        Order order = new Order();
        order.setOrderNo("ORD-PENDING-001");
        order.setUserId("buyer-1");
        order.setSku("SKU-1001");
        order.setQuantity(1);
        order.setTotalAmountCents(47900L);
        order.setStatus("PENDING_PAYMENT");
        return order;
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
