package com.company.pricing.service;

import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import com.company.common.rpc.PricingCalculateRequest;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.ReleaseCouponRequest;
import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import com.company.pricing.entity.Coupon;
import com.company.pricing.entity.CouponUsage;
import com.company.pricing.mapper.CouponMapper;
import com.company.pricing.mapper.CouponUsageMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.LocalDateTime;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class PricingRiskServiceTest {

    @Mock
    private CouponMapper couponMapper;
    @Mock
    private CouponUsageMapper couponUsageMapper;

    private PricingRiskService pricingRiskService;

    @BeforeEach
    void setUp() {
        pricingRiskService = new PricingRiskService(couponMapper, couponUsageMapper);
        ReflectionTestUtils.setField(pricingRiskService, "maxSingleOrderCents", 500000L);
        ReflectionTestUtils.setField(pricingRiskService, "maxDailyOrderCents", 1000000L);
        ReflectionTestUtils.setField(pricingRiskService, "blockedUsers", List.of("blocked-user"));
    }

    @Test
    void checkRisk_whenDailyTotalExceedsLimit_rejectsWithDailyDecision() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(riskRequest("buyer-1", 100000L, 950000L));

        assertThat(resp.isAllowed()).isFalse();
        assertThat(resp.getDecisionCode()).isEqualTo("DAILY_AMOUNT_LIMIT_EXCEEDED");
        assertThat(resp.getReason()).contains("1000000");
    }

    @Test
    void checkRisk_whenDailyTotalEqualsLimit_allowsOrder() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(riskRequest("buyer-1", 100000L, 900000L));

        assertThat(resp.isAllowed()).isTrue();
        assertThat(resp.getDecisionCode()).isEqualTo("PASS");
    }

    @Test
    void checkRisk_whenRecent24hAmountNull_treatsAsZero() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(riskRequest("buyer-1", 49900L, null));

        assertThat(resp.isAllowed()).isTrue();
        assertThat(resp.getDecisionCode()).isEqualTo("PASS");
    }

    @Test
    void checkRisk_whenBlockedUser_hitsBlacklistBeforeDailyLimit() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(riskRequest("blocked-user", 500001L, 950000L));

        assertThat(resp.isAllowed()).isFalse();
        assertThat(resp.getDecisionCode()).isEqualTo("USER_BLACKLISTED");
    }

    @Test
    void checkRisk_whenSingleAmountExceedsLimit_hitsSingleLimitBeforeDailyLimit() {
        RiskCheckResponse resp = pricingRiskService.checkRisk(riskRequest("buyer-1", 500001L, 950000L));

        assertThat(resp.isAllowed()).isFalse();
        assertThat(resp.getDecisionCode()).isEqualTo("AMOUNT_LIMIT_EXCEEDED");
    }

    @Test
    void calculateAndConsumeCoupon_whenCouponExpired_throwsCouponInvalidWithoutConsumingOrWritingUsage() {
        when(couponMapper.selectByCodeForUpdate("SAVE20"))
                .thenReturn(coupon("SAVE20", 2000L, 10, 1, LocalDateTime.now().minusHours(1)));

        assertThatThrownBy(() -> pricingRiskService.calculateAndConsumeCoupon(realRequest("SAVE20", "ORD-1")))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.COUPON_INVALID);

        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenPerUserLimitReached_throwsCouponExhaustedWithoutConsumingOrWritingUsage() {
        when(couponMapper.selectByCodeForUpdate("SAVE20")).thenReturn(coupon("SAVE20", 2000L, 10, 1, null));
        when(couponUsageMapper.countConsumed("SAVE20", "buyer-1")).thenReturn(1);

        assertThatThrownBy(() -> pricingRiskService.calculateAndConsumeCoupon(realRequest("SAVE20", "ORD-1")))
                .isInstanceOf(BizException.class)
                .hasMessageContaining("单用户使用次数已达上限")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.COUPON_EXHAUSTED);

        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenCouponUsable_consumesCouponAndWritesConsumedUsage() {
        when(couponMapper.selectByCodeForUpdate("SAVE20")).thenReturn(coupon("SAVE20", 2000L, 10, 1, null));
        when(couponUsageMapper.countConsumed("SAVE20", "buyer-1")).thenReturn(0);
        when(couponMapper.consumeCoupon("SAVE20")).thenReturn(1);

        PricingCalculateResponse resp =
                pricingRiskService.calculateAndConsumeCoupon(realRequest("SAVE20", "ORD-1"));

        assertThat(resp.getOriginalAmountCents()).isEqualTo(49900L);
        assertThat(resp.getDiscountAmountCents()).isEqualTo(2000L);
        assertThat(resp.getPayableAmountCents()).isEqualTo(47900L);
        assertThat(resp.getAppliedCouponCode()).isEqualTo("SAVE20");
        assertThat(resp.getCouponValid()).isTrue();
        assertThat(resp.getCouponMessage()).isNull();

        ArgumentCaptor<CouponUsage> captor = ArgumentCaptor.forClass(CouponUsage.class);
        verify(couponUsageMapper).insert(captor.capture());
        CouponUsage usage = captor.getValue();
        assertThat(usage.getCouponCode()).isEqualTo("SAVE20");
        assertThat(usage.getUserId()).isEqualTo("buyer-1");
        assertThat(usage.getOrderNo()).isEqualTo("ORD-1");
        assertThat(usage.getStatus()).isEqualTo("CONSUMED");
        assertThat(usage.getConsumedAt()).isNotNull();
    }

    @Test
    void calculateAndConsumeCoupon_whenRealConsumptionMissingOrderNo_throwsParamInvalidWithoutConsumingOrWritingUsage() {
        when(couponMapper.selectByCodeForUpdate("SAVE20")).thenReturn(coupon("SAVE20", 2000L, 10, 1, null));
        when(couponUsageMapper.countConsumed("SAVE20", "buyer-1")).thenReturn(0);

        assertThatThrownBy(() -> pricingRiskService.calculateAndConsumeCoupon(realRequest("SAVE20", "   ")))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);

        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenDryRunWithUsableCoupon_returnsAmountsWithoutAnyWrite() {
        when(couponMapper.selectOne(any())).thenReturn(coupon("SAVE20", 2000L, 10, 1, null));
        when(couponUsageMapper.countConsumed("SAVE20", "buyer-1")).thenReturn(0);

        PricingCalculateResponse resp = pricingRiskService.calculateAndConsumeCoupon(dryRunRequest("SAVE20"));

        assertThat(resp.getDiscountAmountCents()).isEqualTo(2000L);
        assertThat(resp.getPayableAmountCents()).isEqualTo(47900L);
        assertThat(resp.getAppliedCouponCode()).isEqualTo("SAVE20");
        assertThat(resp.getCouponValid()).isTrue();
        verify(couponMapper, never()).selectByCodeForUpdate(anyString());
        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenDryRunWithExpiredCoupon_returnsInvalidConclusionWithoutException() {
        when(couponMapper.selectOne(any()))
                .thenReturn(coupon("EXPIRED20", 2000L, 10, 1, LocalDateTime.now().minusHours(1)));

        PricingCalculateResponse resp = pricingRiskService.calculateAndConsumeCoupon(dryRunRequest("EXPIRED20"));

        assertInvalidCouponConclusion(resp);
        assertThat(resp.getCouponMessage()).contains("已过期");
        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenDryRunWithPerUserLimitReached_returnsInvalidConclusionWithoutException() {
        when(couponMapper.selectOne(any())).thenReturn(coupon("SAVE20", 2000L, 10, 1, null));
        when(couponUsageMapper.countConsumed("SAVE20", "buyer-1")).thenReturn(1);

        PricingCalculateResponse resp = pricingRiskService.calculateAndConsumeCoupon(dryRunRequest("SAVE20"));

        assertInvalidCouponConclusion(resp);
        assertThat(resp.getCouponMessage()).contains("单用户使用次数已达上限");
        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenDryRunWithNoRemainingCount_returnsInvalidConclusionWithoutException() {
        when(couponMapper.selectOne(any())).thenReturn(coupon("SAVE20", 2000L, 0, 1, null));
        when(couponUsageMapper.countConsumed("SAVE20", "buyer-1")).thenReturn(0);

        PricingCalculateResponse resp = pricingRiskService.calculateAndConsumeCoupon(dryRunRequest("SAVE20"));

        assertInvalidCouponConclusion(resp);
        assertThat(resp.getCouponMessage()).contains("已核销完毕");
        verify(couponMapper, never()).consumeCoupon(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void calculateAndConsumeCoupon_whenNoCouponCode_returnsOriginalAmountWithoutTouchingCouponTables() {
        PricingCalculateResponse resp =
                pricingRiskService.calculateAndConsumeCoupon(PricingCalculateRequest.builder()
                        .userId("buyer-1")
                        .sku("SKU-1001")
                        .unitPriceCents(49900L)
                        .quantity(1)
                        .build());

        assertThat(resp.getOriginalAmountCents()).isEqualTo(49900L);
        assertThat(resp.getDiscountAmountCents()).isZero();
        assertThat(resp.getPayableAmountCents()).isEqualTo(49900L);
        assertThat(resp.getAppliedCouponCode()).isNull();
        assertThat(resp.getCouponValid()).isTrue();
        assertThat(resp.getCouponMessage()).isNull();
        verify(couponMapper, never()).selectOne(any());
        verify(couponMapper, never()).selectByCodeForUpdate(anyString());
        verify(couponUsageMapper, never()).insert(any(CouponUsage.class));
    }

    @Test
    void releaseCoupon_whenUsageReleased_restoresRemainingCountOnce() {
        when(couponUsageMapper.releaseByOrderNo("SAVE20", "ORD-1")).thenReturn(1);

        pricingRiskService.releaseCoupon(ReleaseCouponRequest.builder()
                .couponCode(" SAVE20 ")
                .orderNo(" ORD-1 ")
                .build());

        verify(couponMapper).releaseCoupon("SAVE20");
    }

    @Test
    void releaseCoupon_whenUsageAlreadyReleasedOrCodeMismatch_neverRestoresRemainingCount() {
        when(couponUsageMapper.releaseByOrderNo("SAVE20", "ORD-1")).thenReturn(0);

        pricingRiskService.releaseCoupon(ReleaseCouponRequest.builder()
                .couponCode("SAVE20")
                .orderNo("ORD-1")
                .build());

        verify(couponMapper, never()).releaseCoupon(anyString());
    }

    private static void assertInvalidCouponConclusion(PricingCalculateResponse resp) {
        assertThat(resp.getCouponValid()).isFalse();
        assertThat(resp.getCouponMessage()).isNotBlank();
        assertThat(resp.getDiscountAmountCents()).isZero();
        assertThat(resp.getPayableAmountCents()).isEqualTo(resp.getOriginalAmountCents());
        assertThat(resp.getAppliedCouponCode()).isNull();
    }

    private static RiskCheckRequest riskRequest(String userId, long originalAmountCents, Long recent24hAmountCents) {
        return RiskCheckRequest.builder()
                .userId(userId)
                .sku("SKU-1001")
                .quantity(1)
                .originalAmountCents(originalAmountCents)
                .recent24hAmountCents(recent24hAmountCents)
                .build();
    }

    private static PricingCalculateRequest realRequest(String couponCode, String orderNo) {
        return PricingCalculateRequest.builder()
                .userId("buyer-1")
                .sku("SKU-1001")
                .unitPriceCents(49900L)
                .quantity(1)
                .couponCode(couponCode)
                .orderNo(orderNo)
                .build();
    }

    private static PricingCalculateRequest dryRunRequest(String couponCode) {
        return PricingCalculateRequest.builder()
                .userId("buyer-1")
                .sku("SKU-1001")
                .unitPriceCents(49900L)
                .quantity(1)
                .couponCode(couponCode)
                .dryRun(true)
                .build();
    }

    private static Coupon coupon(String code, Long discountCents, int remainingCount,
                                 int perUserLimit, LocalDateTime expiresAt) {
        Coupon coupon = new Coupon();
        coupon.setCode(code);
        coupon.setName(code);
        coupon.setMinOrderCents(20000L);
        coupon.setDiscountCents(discountCents);
        coupon.setRemainingCount(remainingCount);
        coupon.setPerUserLimit(perUserLimit);
        coupon.setStatus("ACTIVE");
        coupon.setExpiresAt(expiresAt);
        return coupon;
    }
}
