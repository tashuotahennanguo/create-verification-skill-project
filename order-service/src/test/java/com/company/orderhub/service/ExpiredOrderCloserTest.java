package com.company.orderhub.service;

import com.company.orderhub.entity.Order;
import com.company.orderhub.mapper.OrderMapper;
import com.company.orderhub.mapper.ProductMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class ExpiredOrderCloserTest {

    @Mock
    private OrderMapper orderMapper;
    @Mock
    private ProductMapper productMapper;

    private ExpiredOrderCloser expiredOrderCloser;

    @BeforeEach
    void setUp() {
        expiredOrderCloser = new ExpiredOrderCloser(orderMapper, productMapper);
    }

    @Test
    @DisplayName("AC-15: CAS 未命中时不回补库存且返回 false")
    void closeOne_whenCasMisses_returnsFalseWithoutRestoringStock() {
        Order order = order("ORD-EXP-001", "SKU-1001", 2);
        LocalDateTime now = LocalDateTime.now();
        when(orderMapper.cancelExpiredIfPending("ORD-EXP-001", now)).thenReturn(0);

        boolean closed = expiredOrderCloser.closeOne(order, now);

        assertThat(closed).isFalse();
        verify(productMapper, never()).restoreStock(anyString(), anyInt());
    }

    @Test
    @DisplayName("AC-16: CAS 命中时按订单数量回补库存并返回 true")
    void closeOne_whenCasHits_restoresStockAndReturnsTrue() {
        Order order = order("ORD-EXP-001", "SKU-1001", 2);
        LocalDateTime now = LocalDateTime.now();
        when(orderMapper.cancelExpiredIfPending("ORD-EXP-001", now)).thenReturn(1);

        boolean closed = expiredOrderCloser.closeOne(order, now);

        assertThat(closed).isTrue();
        verify(productMapper).restoreStock("SKU-1001", 2);
    }

    private static Order order(String orderNo, String sku, int quantity) {
        Order order = new Order();
        order.setOrderNo(orderNo);
        order.setUserId("buyer-1");
        order.setSku(sku);
        order.setQuantity(quantity);
        order.setStatus("PENDING_PAYMENT");
        return order;
    }
}
