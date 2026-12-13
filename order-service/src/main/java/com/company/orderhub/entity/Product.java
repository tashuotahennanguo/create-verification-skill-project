package com.company.orderhub.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("t_product")
public class Product {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String sku;
    private String name;
    private Long priceCents;
    private Integer stock;
    private Integer safetyStock;
    private Integer perUserLimit;
    private String status;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
