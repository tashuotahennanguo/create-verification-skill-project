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
import com.company.orderhub.dto.PageResult;
import com.company.orderhub.entity.Order;
import com.company.orderhub.entity.OrderEventLog;
import com.company.orderhub.entity.Product;
import com.company.orderhub.mapper.OrderEventLogMapper;
import com.company.orderhub.mapper.OrderMapper;
import com.company.orderhub.mapper.ProductMapper;
import com.company.orderhub.mq.OrderEventProducer;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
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

        long originalAmount = Math.multiplyExact(product.getPriceCents(), request.getQuantity().longValue());

        // 1. RPC 调用下游风控校验
        RiskCheckResponse risk = pricingRiskRpcGateway.checkRisk(RiskCheckRequest.builder()
                .userId(userId)
                .sku(sku)
                .quantity(request.getQuantity())
                .originalAmountCents(originalAmount)
                .build());
        if (!risk.isAllowed()) {
            throw new BizException(ErrorCode.RISK_REJECTED, risk.getReason());
        }

        // 2. RPC 调用下游算价与优惠券核销
        PricingCalculateResponse pricing = pricingRiskRpcGateway.calculatePrice(PricingCalculateRequest.builder()
                .userId(userId)
                .sku(sku)
                .unitPriceCents(product.getPriceCents())
                .quantity(request.getQuantity())
                .couponCode(request.getCouponCode())
                .build());

        // 3. 原子防超卖扣减本地 MySQL 库存；若失败则通过 RPC 补偿释放已核销的优惠券
        int updated = productMapper.deductStock(sku, request.getQuantity());
        if (updated == 0) {
            pricingRiskRpcGateway.releaseCouponSafely(pricing.getAppliedCouponCode(), "COMPENSATE-NO-STOCK");
            throw new BizException(ErrorCode.INSUFFICIENT_STOCK, "商品库存不足: " + sku);
        }

        String orderNo = generateOrderNo();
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
        int updated = orderMapper.updateStatusIfMatch(orderNo, "PENDING_PAYMENT", "PAID");
        if (updated == 0) {
            throw new BizException(ErrorCode.INVALID_ORDER_STATUS,
                    "只有 PENDING_PAYMENT 状态的订单可以支付，当前状态: " + order.getStatus());
        }
        order.setStatus("PAID");
        publishAfterCommit(order, "ORDER_PAID");
        return getOrder(userId, orderNo);
    }

    @Transactional(rollbackFor = Exception.class)
    public Order cancelOrder(String userId, String orderNo) {
        Order order = getOrder(userId, orderNo);
//        if (containsVipLock(order.getRemark())) {
//            throw new BizException(ErrorCode.INVALID_ORDER_STATUS,
//                    "订单备注包含 " + VIP_LOCKED_MARKER + "，不允许取消: " + orderNo);
//        }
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

    private String generateOrderNo() {
        String ts = LocalDateTime.now().format(ORDER_TIME_FMT);
        String suffix = UUID.randomUUID().toString().replace("-", "").substring(0, 6).toUpperCase();
        return "ORD-" + ts + "-" + suffix;
    }
}
