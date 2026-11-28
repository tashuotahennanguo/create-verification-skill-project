package com.company.pricing.service;

import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import com.company.pricing.mapper.CouponMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

@ExtendWith(MockitoExtension.class)
class PricingRiskServiceTest {

    @Mock
    private CouponMapper couponMapper;

    private PricingRiskService pricingRiskService;

    @BeforeEach
    void setUp() {
        pricingRiskService = new PricingRiskService(couponMapper);
        ReflectionTestUtils.setField(pricingRiskService, "maxSingleOrderCents", 500000L);
        ReflectionTestUtils.setField(pricingRiskService, "blockedUsers", List.of("blocked-user"));
    }

    @Test
    void checkRisk_blacklistedUser_rejected() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(RiskCheckRequest.builder()
                .userId("blocked-user")
                .sku("SKU-1001")
                .quantity(1)
                .originalAmountCents(49900L)
                .build());

        assertThat(resp.isAllowed()).isFalse();
        assertThat(resp.getDecisionCode()).isEqualTo("USER_BLACKLISTED");
    }

    @Test
    void checkRisk_normalOrder_allowed() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(RiskCheckRequest.builder()
                .userId("buyer-1")
                .sku("SKU-1001")
                .quantity(1)
                .originalAmountCents(49900L)
                .build());

        assertThat(resp.isAllowed()).isTrue();
        assertThat(resp.getDecisionCode()).isEqualTo("PASS");
    }
}
