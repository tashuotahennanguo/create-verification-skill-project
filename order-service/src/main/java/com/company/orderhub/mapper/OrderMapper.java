package com.company.orderhub.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.orderhub.entity.Order;
import org.apache.ibatis.annotations.Param;

public interface OrderMapper extends BaseMapper<Order> {

    Order selectByUserAndIdempotencyKey(@Param("userId") String userId,
                                        @Param("idempotencyKey") String idempotencyKey);

    int updateStatusIfMatch(@Param("orderNo") String orderNo,
                            @Param("expectedStatus") String expectedStatus,
                            @Param("targetStatus") String targetStatus);
}
