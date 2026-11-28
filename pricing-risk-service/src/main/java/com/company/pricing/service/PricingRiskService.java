package com.company.pricing.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import com.company.common.rpc.PricingCalculateRequest;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.ReleaseCouponRequest;
import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import com.company.pricing.entity.Coupon;
import com.company.pricing.mapper.CouponMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.util.List;

@Slf4j
@Service
@RequiredArgsConstructor
public class PricingRiskService {

    private final CouponMapper couponMapper;

    @Value("${pricing-risk.max-single-order-cents:500000}")
    private long maxSingleOrderCents;

    @Value("${pricing-risk.blocked-users:blocked-user,fraud-tester}")
    private List<String> blockedUsers;

    public RiskCheckResponse checkRisk(RiskCheckRequest request) {
        if (blockedUsers != null && blockedUsers.contains(request.getUserId())) {
            log.warn("Risk rejected: userId={} is in blacklist", request.getUserId());
            return RiskCheckResponse.builder()
                    .allowed(false)
                    .decisionCode("USER_BLACKLISTED")
                    .reason("用户命中风控黑名单: " + request.getUserId())
                    .build();
        }
        if (request.getOriginalAmountCents() > maxSingleOrderCents) {
            log.warn("Risk rejected: userId={} amount={} exceeds limit={}",
                    request.getUserId(), request.getOriginalAmountCents(), maxSingleOrderCents);
            return RiskCheckResponse.builder()
                    .allowed(false)
                    .decisionCode("AMOUNT_LIMIT_EXCEEDED")
                    .reason("单笔订单金额超过风控上限 " + maxSingleOrderCents + " 分")
                    .build();
        }
        return RiskCheckResponse.builder()
                .allowed(true)
                .decisionCode("PASS")
                .reason("风控校验通过")
                .build();
    }

    @Transactional(rollbackFor = Exception.class)
    public PricingCalculateResponse calculateAndConsumeCoupon(PricingCalculateRequest request) {
        long originalAmount = Math.multiplyExact(request.getUnitPriceCents(), request.getQuantity().longValue());
        if (!StringUtils.hasText(request.getCouponCode())) {
            return PricingCalculateResponse.builder()
                    .originalAmountCents(originalAmount)
                    .discountAmountCents(0L)
                    .payableAmountCents(originalAmount)
                    .appliedCouponCode(null)
                    .build();
        }

        String code = request.getCouponCode().trim();
        Coupon coupon = couponMapper.selectOne(new LambdaQueryWrapper<Coupon>().eq(Coupon::getCode, code));
        if (coupon == null || !"ACTIVE".equals(coupon.getStatus())) {
            throw new BizException(ErrorCode.COUPON_INVALID, "优惠券不可用: " + code);
        }
        if (originalAmount < coupon.getMinOrderCents()) {
            throw new BizException(ErrorCode.COUPON_INVALID,
                    "订单金额未达到优惠券使用门槛(" + coupon.getMinOrderCents() + " 分)");
        }

        int updated = couponMapper.consumeCoupon(code);
        if (updated == 0) {
            throw new BizException(ErrorCode.COUPON_EXHAUSTED, "优惠券已核销完毕: " + code);
        }

        long discount = Math.min(coupon.getDiscountCents(), originalAmount);
        long payable = Math.max(0L, originalAmount - discount);
        log.info("Coupon consumed: code={}, userId={}, original={}, discount={}, payable={}",
                code, request.getUserId(), originalAmount, discount, payable);

        return PricingCalculateResponse.builder()
                .originalAmountCents(originalAmount)
                .discountAmountCents(discount)
                .payableAmountCents(payable)
                .appliedCouponCode(code)
                .build();
    }

    @Transactional(rollbackFor = Exception.class)
    public void releaseCoupon(ReleaseCouponRequest request) {
        int updated = couponMapper.releaseCoupon(request.getCouponCode().trim());
        log.info("Coupon release RPC: code={}, orderNo={}, rows={}",
                request.getCouponCode(), request.getOrderNo(), updated);
    }

    public List<Coupon> listCoupons() {
        return couponMapper.selectList(new LambdaQueryWrapper<Coupon>().orderByAsc(Coupon::getCode));
    }
}
