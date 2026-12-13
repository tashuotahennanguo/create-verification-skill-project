package com.company.orderhub.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.orderhub.entity.Order;
import org.apache.ibatis.annotations.Param;

import java.time.LocalDateTime;
import java.util.List;

public interface OrderMapper extends BaseMapper<Order> {

    Order selectByUserAndIdempotencyKey(@Param("userId") String userId,
                                        @Param("idempotencyKey") String idempotencyKey);

    Long sumRecentValidOrderAmountCents(@Param("userId") String userId,
                                        @Param("since") LocalDateTime since,
                                        @Param("now") LocalDateTime now);

    Long sumUserValidSkuQuantity(@Param("userId") String userId,
                                 @Param("sku") String sku,
                                 @Param("now") LocalDateTime now);

    int updateStatusIfMatch(@Param("orderNo") String orderNo,
                            @Param("expectedStatus") String expectedStatus,
                            @Param("targetStatus") String targetStatus);

    int updateStatusToPaidIfNotExpired(@Param("orderNo") String orderNo,
                                       @Param("now") LocalDateTime now);

    List<Order> selectExpiredPendingOrders(@Param("now") LocalDateTime now,
                                           @Param("limit") int limit);

    int cancelExpiredIfPending(@Param("orderNo") String orderNo,
                               @Param("now") LocalDateTime now);
}
