package com.company.orderhub.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.orderhub.entity.Order;
import org.apache.ibatis.annotations.Param;

import java.time.LocalDateTime;

public interface OrderMapper extends BaseMapper<Order> {

    Order selectByUserAndIdempotencyKey(@Param("userId") String userId,
                                        @Param("idempotencyKey") String idempotencyKey);

    Long sumRecentValidOrderAmountCents(@Param("userId") String userId,
                                        @Param("since") LocalDateTime since);

    int updateStatusIfMatch(@Param("orderNo") String orderNo,
                            @Param("expectedStatus") String expectedStatus,
                            @Param("targetStatus") String targetStatus);
}
