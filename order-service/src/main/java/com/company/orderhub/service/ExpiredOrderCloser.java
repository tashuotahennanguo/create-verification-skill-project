package com.company.orderhub.service;

import com.company.orderhub.entity.Order;
import com.company.orderhub.mapper.OrderMapper;
import com.company.orderhub.mapper.ProductMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

@Service
@RequiredArgsConstructor
public class ExpiredOrderCloser {

    private final OrderMapper orderMapper;
    private final ProductMapper productMapper;

    /**
     * 单笔关单独立事务：CAS 关单成功（影响行数 1）才回补库存，保证同一订单库存只回补一次。
     */
    @Transactional(rollbackFor = Exception.class)
    public boolean closeOne(Order order, LocalDateTime now) {
        int cancelled = orderMapper.cancelExpiredIfPending(order.getOrderNo(), now);
        if (cancelled == 0) {
            return false;
        }
        productMapper.restoreStock(order.getSku(), order.getQuantity());
        return true;
    }
}
