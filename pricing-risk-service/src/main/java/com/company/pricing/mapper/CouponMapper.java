package com.company.pricing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.company.pricing.entity.Coupon;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.Update;

public interface CouponMapper extends BaseMapper<Coupon> {

    @Select("SELECT id, code, name, min_order_cents, discount_cents, remaining_count, per_user_limit, status, expires_at, created_at, updated_at FROM t_coupon WHERE code = #{code} FOR UPDATE")
    Coupon selectByCodeForUpdate(@Param("code") String code);

    @Update("UPDATE t_coupon SET remaining_count = remaining_count - 1 WHERE code = #{code} AND status = 'ACTIVE' AND remaining_count > 0")
    int consumeCoupon(@Param("code") String code);

    @Update("UPDATE t_coupon SET remaining_count = remaining_count + 1 WHERE code = #{code}")
    int releaseCoupon(@Param("code") String code);
}
