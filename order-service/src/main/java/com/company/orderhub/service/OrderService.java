package com.company.orderhub.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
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
import com.company.orderhub.dto.PageResult;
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
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.util.StringUtils;

import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.UUID;

@Slf4j
@Service
@RequiredArgsConstructor
public class OrderService {

    private static final DateTimeFormatter ORDER_TIME_FMT = DateTimeFormatter.ofPattern("yyyyMMddHHmmss");
    private static final String VIP_LOCKED_MARKER = "VIP_LOCKED";

    private final OrderMapper orderMapper;
    private final ProductMapper productMapper;
    private final OrderEventLogMapper orderEventLogMapper;
    private final PricingRiskRpcGateway pricingRiskRpcGateway;
    private final OrderEventProducer orderEventProducer;
    private final OrderHubProperties properties;
    private final ObjectMapper objectMapper;
    private final ExpiredOrderCloser expiredOrderCloser;

    @Transactional(rollbackFor = Exception.class)
    public Order createOrder(String userId, String idempotencyKey, CreateOrderRequest request) {
        String normalizedKey = StringUtils.hasText(idempotencyKey) ? idempotencyKey.trim() : null;
        if (normalizedKey != null) {
            Order existing = orderMapper.selectByUserAndIdempotencyKey(userId, normalizedKey);
            if (existing != null) {
                log.info("Idempotent order hit: userId={}, key={}, orderNo={}",
                        userId, normalizedKey, existing.getOrderNo());
                return existing;
            }
        }

        int maxQty = properties.getRules().getMaxQuantityPerOrder();
        if (request.getQuantity() > maxQty) {
            throw new BizException(ErrorCode.QUANTITY_LIMIT_EXCEEDED,
                    "单笔购买数量不能超过 " + maxQty);
        }

        String sku = request.getSku().trim();
        Product product = productMapper.selectOne(new LambdaQueryWrapper<Product>().eq(Product::getSku, sku));
        if (product == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在: " + sku);
        }
        if (!"ON_SALE".equals(product.getStatus())) {
            throw new BizException(ErrorCode.PRODUCT_OFF_SALE, "商品已下架: " + sku);
        }
        validatePurchaseLimit(userId, product, request.getQuantity());

        long originalAmount = Math.multiplyExact(product.getPriceCents(), request.getQuantity().longValue());
        long recent24hAmountCents = recentValidAmount(userId);
        // orderNo 前移：核销流水与库存/落库补偿都必须绑定同一个真实订单号
        String orderNo = generateOrderNo();

        // 1. RPC 调用下游风控校验
        RiskCheckResponse risk = pricingRiskRpcGateway.checkRisk(RiskCheckRequest.builder()
                .userId(userId)
                .sku(sku)
                .quantity(request.getQuantity())
                .originalAmountCents(originalAmount)
                .recent24hAmountCents(recent24hAmountCents)
                .build());
        if (!risk.isAllowed()) {
            throw new BizException(ErrorCode.RISK_REJECTED, risk.getReason());
        }

        // 2. RPC 调用下游算价与优惠券核销；3. 原子防超卖扣减本地 MySQL 库存
        PricingCalculateResponse pricing;
        int updated;
        try {
            pricing = pricingRiskRpcGateway.calculatePrice(PricingCalculateRequest.builder()
                    .userId(userId)
                    .sku(sku)
                    .unitPriceCents(product.getPriceCents())
                    .quantity(request.getQuantity())
                    .couponCode(request.getCouponCode())
                    .orderNo(orderNo)
                    .build());
            updated = productMapper.deductStockAboveSafety(sku, request.getQuantity());
        } catch (BizException ex) {
            // 只有 RPC 调用失败（读超时/响应丢失）才会出现下游已提交核销而本地回滚，需按同一订单号退券；
            // COUPON_INVALID / COUPON_EXHAUSTED 等确定性业务拒绝在下游已回滚，重复退券无意义
            if (ex.getErrorCode() == ErrorCode.RPC_CALL_FAILED) {
                pricingRiskRpcGateway.releaseCouponSafely(request.getCouponCode(), orderNo);
            }
            throw ex;
        } catch (RuntimeException ex) {
            // 扣库存 SQL 等运行时异常：本地回滚但下游核销已提交，同样按同一订单号退券
            pricingRiskRpcGateway.releaseCouponSafely(request.getCouponCode(), orderNo);
            throw ex;
        }

        // 库存条件更新未命中（并发下架或并发售罄）由下方补偿回补已核销的优惠券，再当前读区分原因
        if (updated == 0) {
            pricingRiskRpcGateway.releaseCouponSafely(pricing.getAppliedCouponCode(), orderNo);
            String currentStatus = productMapper.selectStatusCurrentRead(sku);
            if (currentStatus != null && !"ON_SALE".equals(currentStatus)) {
                throw new BizException(ErrorCode.PRODUCT_OFF_SALE, "商品已下架: " + sku);
            }
            throw new BizException(ErrorCode.INSUFFICIENT_STOCK, "商品库存不足: " + sku);
        }

        Order order = new Order();
        order.setOrderNo(orderNo);
        order.setIdempotencyKey(normalizedKey);
        order.setUserId(userId);
        order.setSku(sku);
        order.setProductName(product.getName());
        order.setQuantity(request.getQuantity());
        order.setUnitPriceCents(product.getPriceCents());
        order.setOriginalAmountCents(pricing.getOriginalAmountCents());
        order.setDiscountAmountCents(pricing.getDiscountAmountCents());
        order.setTotalAmountCents(pricing.getPayableAmountCents());
        order.setCouponCode(pricing.getAppliedCouponCode());
        order.setStatus("PENDING_PAYMENT");
        order.setExpiresAt(LocalDateTime.now().plusMinutes(properties.getRules().getAutoCancelMinutes()));
        order.setRemark(request.getRemark());

        try {
            orderMapper.insert(order);
        } catch (RuntimeException ex) {
            pricingRiskRpcGateway.releaseCouponSafely(pricing.getAppliedCouponCode(), orderNo);
            throw ex;
        }

        publishAfterCommit(order, "ORDER_CREATED");
        return orderMapper.selectOne(new LambdaQueryWrapper<Order>().eq(Order::getOrderNo, orderNo));
    }

    // 预览只读：即使风控拒绝或券不可用也返回 200 结论，不做任何写操作
    public OrderPreviewResponse previewOrder(String userId, CreateOrderRequest request) {
        int maxQty = properties.getRules().getMaxQuantityPerOrder();
        if (request.getQuantity() > maxQty) {
            throw new BizException(ErrorCode.QUANTITY_LIMIT_EXCEEDED,
                    "单笔购买数量不能超过 " + maxQty);
        }

        String sku = request.getSku().trim();
        Product product = productMapper.selectOne(new LambdaQueryWrapper<Product>().eq(Product::getSku, sku));
        if (product == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在: " + sku);
        }
        if (!"ON_SALE".equals(product.getStatus())) {
            throw new BizException(ErrorCode.PRODUCT_OFF_SALE, "商品已下架: " + sku);
        }
        validatePurchaseLimit(userId, product, request.getQuantity());
        // 下单可售量 = stock - safety_stock（未配置安全库存按 0 计），与扣减 SQL 口径一致
        long available = product.getStock() == null ? 0L
                : (long) product.getStock() - (product.getSafetyStock() == null ? 0 : product.getSafetyStock());
        if (available < request.getQuantity()) {
            throw new BizException(ErrorCode.INSUFFICIENT_STOCK, "商品库存不足: " + sku);
        }

        long originalAmount = Math.multiplyExact(product.getPriceCents(), request.getQuantity().longValue());
        RiskCheckResponse risk = pricingRiskRpcGateway.checkRisk(RiskCheckRequest.builder()
                .userId(userId)
                .sku(sku)
                .quantity(request.getQuantity())
                .originalAmountCents(originalAmount)
                .recent24hAmountCents(recentValidAmount(userId))
                .build());
        PricingCalculateResponse pricing = pricingRiskRpcGateway.calculatePrice(PricingCalculateRequest.builder()
                .userId(userId)
                .sku(sku)
                .unitPriceCents(product.getPriceCents())
                .quantity(request.getQuantity())
                .couponCode(request.getCouponCode())
                .dryRun(true)
                .build());

        return OrderPreviewResponse.builder()
                .sku(sku)
                .quantity(request.getQuantity())
                .originalAmountCents(pricing.getOriginalAmountCents())
                .discountAmountCents(pricing.getDiscountAmountCents())
                .payableAmountCents(pricing.getPayableAmountCents())
                .appliedCouponCode(pricing.getAppliedCouponCode())
                .riskAllowed(risk.isAllowed())
                .riskDecisionCode(risk.getDecisionCode())
                .riskReason(risk.getReason())
                // 旧版算价响应无 couponValid 字段，视为券有效
                .couponValid(!Boolean.FALSE.equals(pricing.getCouponValid()))
                .couponMessage(pricing.getCouponMessage())
                .build();
    }

    public PageResult<Order> listOrders(String userId, String status, int page, int size) {
        if (page < 1 || size < 1 || size > 100) {
            throw new BizException(ErrorCode.PARAM_INVALID, "page 必须 >= 1 且 size 在 1..100 之间");
        }
        LambdaQueryWrapper<Order> wrapper = new LambdaQueryWrapper<Order>()
                .eq(Order::getUserId, userId)
                .orderByDesc(Order::getCreatedAt)
                .orderByDesc(Order::getId);
        if (StringUtils.hasText(status)) {
            wrapper.eq(Order::getStatus, status.trim());
        }
        Page<Order> result = orderMapper.selectPage(new Page<>(page, size), wrapper);
        return PageResult.<Order>builder()
                .page(result.getCurrent())
                .size(result.getSize())
                .total(result.getTotal())
                .items(result.getRecords())
                .build();
    }

    public Order getOrder(String userId, String orderNo) {
        Order order = orderMapper.selectOne(new LambdaQueryWrapper<Order>().eq(Order::getOrderNo, orderNo));
        if (order == null) {
            throw new BizException(ErrorCode.ORDER_NOT_FOUND, "订单不存在: " + orderNo);
        }
        if (!userId.equals(order.getUserId())) {
            throw new BizException(ErrorCode.FORBIDDEN, "无权访问其他用户的订单");
        }
        return order;
    }

    @Transactional(rollbackFor = Exception.class)
    public Order payOrder(String userId, String orderNo) {
        Order order = getOrder(userId, orderNo);
        // 条件更新是唯一支付闸门：超时或非待支付均返回 0
        int updated = orderMapper.updateStatusToPaidIfNotExpired(orderNo, LocalDateTime.now());
        if (updated == 0) {
            LocalDateTime expiredCheck = LocalDateTime.now();
            if (order.getExpiresAt() != null && !expiredCheck.isBefore(order.getExpiresAt())) {
                throw new BizException(ErrorCode.ORDER_EXPIRED, "订单已超时，无法支付: " + orderNo);
            }
            throw new BizException(ErrorCode.INVALID_ORDER_STATUS,
                    "只有 PENDING_PAYMENT 状态的订单可以支付，当前状态: " + order.getStatus());
        }
        order.setStatus("PAID");
        publishAfterCommit(order, "ORDER_PAID");
        return getOrder(userId, orderNo);
    }

    /**
     * 批量关闭超时待支付订单。方法本身不得处于事务中：逐笔关单由 {@link ExpiredOrderCloser} 独立事务提交，
     * 提交成功后才退券与发事件，避免长事务与"事件先于关单提交"。
     */
    public int closeExpiredOrders(int limit) {
        if (limit < 1 || limit > 200) {
            throw new BizException(ErrorCode.PARAM_INVALID, "limit 必须在 1..200 之间");
        }
        LocalDateTime now = LocalDateTime.now();
        List<Order> candidates = orderMapper.selectExpiredPendingOrders(now, limit);
        int closed = 0;
        for (Order order : candidates) {
            try {
                if (!expiredOrderCloser.closeOne(order, now)) {
                    continue;
                }
            } catch (Exception ex) {
                // 单笔失败不阻断整批；CAS 未成功即未回补库存，留待下一轮扫描重试
                log.error("Failed to close expired order: orderNo={}", order.getOrderNo(), ex);
                continue;
            }
            order.setStatus("CANCELLED");
            pricingRiskRpcGateway.releaseCouponSafely(order.getCouponCode(), order.getOrderNo());
            publishAfterCommit(order, "ORDER_EXPIRED");
            closed++;
        }
        return closed;
    }

    @Transactional(rollbackFor = Exception.class)
    public Order cancelOrder(String userId, String orderNo) {
        Order order = getOrder(userId, orderNo);
        if (containsVipLock(order.getRemark())) {
            throw new BizException(ErrorCode.INVALID_ORDER_STATUS,
                    "订单备注包含 " + VIP_LOCKED_MARKER + "，不允许取消: " + orderNo);
        }
        int updated = orderMapper.updateStatusIfMatch(orderNo, "PENDING_PAYMENT", "CANCELLED");
        if (updated == 0) {
            throw new BizException(ErrorCode.INVALID_ORDER_STATUS,
                    "只有 PENDING_PAYMENT 状态的订单可以取消，当前状态: " + order.getStatus());
        }
        productMapper.restoreStock(order.getSku(), order.getQuantity());
        pricingRiskRpcGateway.releaseCouponSafely(order.getCouponCode(), orderNo);
        order.setStatus("CANCELLED");
        publishAfterCommit(order, "ORDER_CANCELLED");
        return getOrder(userId, orderNo);
    }

    public List<OrderEventLog> listOrderEvents(String userId, String orderNo) {
        getOrder(userId, orderNo);
        return orderEventLogMapper.selectList(new LambdaQueryWrapper<OrderEventLog>()
                .eq(OrderEventLog::getOrderNo, orderNo)
                .orderByAsc(OrderEventLog::getId));
    }

    @Transactional(rollbackFor = Exception.class)
    public Order refundOrder(String userId, String orderNo, RefundOrderRequest request) {
        Order order = getOrder(userId, orderNo);
        if (request.getRefundAmountCents() > order.getTotalAmountCents()) {
            throw new BizException(ErrorCode.PARAM_INVALID, "退款金额不能超过订单实付金额");
        }
        // 条件更新是唯一并发闸门：非 PAID 或已被并发退款时影响行数为 0，不再恢复库存/释放优惠券
        int updated = orderMapper.updateStatusIfMatch(orderNo, "PAID", "REFUNDED");
        if (updated == 0) {
            throw new BizException(ErrorCode.INVALID_ORDER_STATUS,
                    "只有 PAID 状态的订单可以退款，当前状态: " + order.getStatus());
        }

        String eventId = UUID.randomUUID().toString().replace("-", "");
        OrderEventMessage message = OrderEventMessage.builder()
                .eventId(eventId)
                .orderNo(order.getOrderNo())
                .userId(order.getUserId())
                .sku(order.getSku())
                .quantity(order.getQuantity())
                .eventType("ORDER_REFUNDED")
                .totalAmountCents(order.getTotalAmountCents())
                .refundReason(request.getReason().trim())
                .refundAmountCents(request.getRefundAmountCents())
                .occurredAt(Instant.now().toString())
                .build();

        String payload;
        try {
            payload = objectMapper.writeValueAsString(message);
        } catch (JsonProcessingException ex) {
            throw new BizException(ErrorCode.INTERNAL_ERROR, "退款审计序列化失败");
        }

        OrderEventLog audit = new OrderEventLog();
        audit.setEventId(eventId);
        audit.setOrderNo(orderNo);
        audit.setEventType("ORDER_REFUNDED");
        audit.setPayload(payload);
        audit.setConsumedAt(LocalDateTime.now());
        orderEventLogMapper.insert(audit);

        return getOrder(userId, orderNo);
    }

    public List<OrderTimelineItem> getOrderTimeline(String userId, String orderNo) {
        getOrder(userId, orderNo);
        return orderEventLogMapper.selectList(new LambdaQueryWrapper<OrderEventLog>()
                        .eq(OrderEventLog::getOrderNo, orderNo)
                        .orderByAsc(OrderEventLog::getId))
                .stream()
                .map(this::toTimelineItem)
                .toList();
    }

    private OrderTimelineItem toTimelineItem(OrderEventLog audit) {
        OrderEventMessage payload = parsePayload(audit.getPayload());
        String eventType = payload != null && StringUtils.hasText(payload.getEventType())
                ? payload.getEventType() : audit.getEventType();
        String occurredAt = payload != null && StringUtils.hasText(payload.getOccurredAt())
                ? payload.getOccurredAt()
                : (audit.getConsumedAt() == null ? null
                        : audit.getConsumedAt().atZone(ZoneId.systemDefault()).toInstant().toString());
        boolean refunded = "ORDER_REFUNDED".equals(eventType);
        Long amountCents = null;
        String reason = null;
        if (payload != null) {
            amountCents = refunded ? payload.getRefundAmountCents() : payload.getTotalAmountCents();
            reason = refunded ? payload.getRefundReason() : null;
        }
        return OrderTimelineItem.builder()
                .eventType(eventType)
                .occurredAt(occurredAt)
                // 脏 payload 降级行不回填中文摘要，直接回显事件类型，避免用列值猜测语义
                .summary(payload == null ? eventType : summarize(eventType))
                .amountCents(amountCents)
                .reason(reason)
                .build();
    }

    private OrderEventMessage parsePayload(String payload) {
        if (!StringUtils.hasText(payload)) {
            return null;
        }
        try {
            return objectMapper.readValue(payload, OrderEventMessage.class);
        } catch (JsonProcessingException ex) {
            log.warn("Malformed order event payload, fallback to log columns: {}", ex.getOriginalMessage());
            return null;
        }
    }

    private static String summarize(String eventType) {
        if (eventType == null) {
            return null;
        }
        return switch (eventType) {
            case "ORDER_CREATED" -> "订单已创建";
            case "ORDER_PAID" -> "订单已支付";
            case "ORDER_CANCELLED" -> "订单已取消";
            case "ORDER_REFUNDED" -> "订单已退款";
            case "ORDER_EXPIRED" -> "订单超时关闭";
            default -> eventType;
        };
    }

    private void publishAfterCommit(Order order, String eventType) {
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    orderEventProducer.publish(order, eventType);
                }
            });
        } else {
            orderEventProducer.publish(order, eventType);
        }
    }

    private static boolean containsVipLock(String remark) {
        return remark != null && remark.contains(VIP_LOCKED_MARKER);
    }

    private void validatePurchaseLimit(String userId, Product product, int quantity) {
        Integer perUserLimit = product.getPerUserLimit();
        if (perUserLimit == null || perUserLimit <= 0) {
            return;
        }
        Long purchased = orderMapper.sumUserValidSkuQuantity(userId, product.getSku(), LocalDateTime.now());
        long validPurchased = purchased == null ? 0L : purchased;
        long remaining = (long) perUserLimit - validPurchased;
        if (quantity > remaining) {
            throw new BizException(ErrorCode.PURCHASE_LIMIT_EXCEEDED,
                    "商品 " + product.getSku() + " 单用户累计限购 " + perUserLimit
                            + " 件，已有效购买 " + validPurchased + " 件，本次无法再购买 " + quantity + " 件");
        }
    }

    private long recentValidAmount(String userId) {
        // since 与 now 取同一时刻快照，避免聚合窗口随调用抖动
        LocalDateTime now = LocalDateTime.now();
        Long amount = orderMapper.sumRecentValidOrderAmountCents(userId, now.minusHours(24), now);
        return amount == null ? 0L : amount;
    }

    private String generateOrderNo() {
        String ts = LocalDateTime.now().format(ORDER_TIME_FMT);
        String suffix = UUID.randomUUID().toString().replace("-", "").substring(0, 6).toUpperCase();
        return "ORD-" + ts + "-" + suffix;
    }
}
