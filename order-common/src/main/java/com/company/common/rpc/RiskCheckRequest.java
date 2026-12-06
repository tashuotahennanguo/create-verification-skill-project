package com.company.common.rpc;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class RiskCheckRequest {
    @NotBlank
    private String userId;

    @NotBlank
    private String sku;

    @Min(1)
    private Integer quantity;

    @Min(1)
    private Long originalAmountCents;

    @Min(0)
    private Long recent24hAmountCents;
}
