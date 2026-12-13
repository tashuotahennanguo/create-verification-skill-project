package com.company.orderhub.dto;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

@Data
public class CreateProductRequest {
    @NotBlank(message = "SKU 不能为空")
    private String sku;

    @NotBlank(message = "商品名称不能为空")
    private String name;

    @NotNull(message = "单价不能为空")
    @Min(value = 1, message = "单价必须大于 0 分")
    private Long priceCents;

    @NotNull(message = "初始库存不能为空")
    @Min(value = 0, message = "初始库存不能为负数")
    private Integer stock;

    @Min(value = 0, message = "安全库存不能为负数")
    private Integer safetyStock;

    @Min(value = 0, message = "单用户限购件数不能为负数")
    private Integer perUserLimit;
}
