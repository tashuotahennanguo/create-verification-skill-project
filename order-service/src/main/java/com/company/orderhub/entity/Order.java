package com.company.orderhub.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("t_order")
public class Order {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String orderNo;
    private String idempotencyKey;
    private String userId;
    private String sku;
    private String productName;
    private Integer quantity;
    private Long unitPriceCents;
    private Long originalAmountCents;
    private Long discountAmountCents;
    private Long totalAmountCents;
    private String couponCode;
    private String status;
    private LocalDateTime expiresAt;
    private String remark;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
