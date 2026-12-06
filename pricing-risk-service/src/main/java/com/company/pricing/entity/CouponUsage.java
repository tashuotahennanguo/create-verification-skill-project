package com.company.pricing.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("t_coupon_usage")
public class CouponUsage {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String couponCode;
    private String userId;
    private String orderNo;
    private String status;
    private LocalDateTime consumedAt;
    private LocalDateTime releasedAt;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
