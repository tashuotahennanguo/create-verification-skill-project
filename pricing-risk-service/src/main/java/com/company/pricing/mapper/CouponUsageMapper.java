package com.company.pricing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.pricing.entity.CouponUsage;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.Update;

public interface CouponUsageMapper extends BaseMapper<CouponUsage> {

    @Select("SELECT COUNT(*) FROM t_coupon_usage WHERE coupon_code = #{couponCode} AND user_id = #{userId} AND status = 'CONSUMED'")
    int countConsumed(@Param("couponCode") String couponCode, @Param("userId") String userId);

    @Update("UPDATE t_coupon_usage SET status = 'RELEASED', released_at = NOW() WHERE order_no = #{orderNo} AND coupon_code = #{couponCode} AND status = 'CONSUMED'")
    int releaseByOrderNo(@Param("couponCode") String couponCode, @Param("orderNo") String orderNo);
}
