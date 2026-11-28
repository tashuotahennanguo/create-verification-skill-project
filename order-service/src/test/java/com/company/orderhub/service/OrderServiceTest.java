package com.company.orderhub.service;

import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.RiskCheckResponse;
import com.company.orderhub.client.PricingRiskRpcGateway;
import com.company.orderhub.config.OrderHubProperties;
import com.company.orderhub.dto.CreateOrderRequest;
import com.company.orderhub.entity.Order;
import com.company.orderhub.entity.Product;
import com.company.orderhub.mapper.OrderEventLogMapper;
import com.company.orderhub.mapper.OrderMapper;
import com.company.orderhub.mapper.ProductMapper;
import com.company.orderhub.mq.OrderEventProducer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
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
                props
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
    void createOrder_whenInsufficientStock_compensatesCouponAndThrows() {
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

        verify(pricingRiskRpcGateway).releaseCouponSafely("SAVE20", "COMPENSATE-NO-STOCK");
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
}
