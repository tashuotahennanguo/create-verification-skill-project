package com.company.pricing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.pricing.entity.Coupon;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

public interface CouponMapper extends BaseMapper<Coupon> {

    @Update("UPDATE t_coupon SET remaining_count = remaining_count - 1 WHERE code = #{code} AND status = 'ACTIVE' AND remaining_count > 0")
    int consumeCoupon(@Param("code") String code);

    @Update("UPDATE t_coupon SET remaining_count = remaining_count + 1 WHERE code = #{code}")
    int releaseCoupon(@Param("code") String code);
}
