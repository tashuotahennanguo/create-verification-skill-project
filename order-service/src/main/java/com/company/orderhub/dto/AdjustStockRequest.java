package com.company.orderhub.dto;

import jakarta.validation.constraints.NotNull;
import lombok.Data;

@Data
public class AdjustStockRequest {
    @NotNull(message = "库存变动值 delta 不能为空")
    private Integer delta;
}
