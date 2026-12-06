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
import com.company.pricing.entity.CouponUsage;
import com.company.pricing.mapper.CouponMapper;
import com.company.pricing.mapper.CouponUsageMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.util.List;

@Slf4j
@Service
@RequiredArgsConstructor
public class PricingRiskService {

    private final CouponMapper couponMapper;
    private final CouponUsageMapper couponUsageMapper;

    @Value("${pricing-risk.max-single-order-cents:500000}")
    private long maxSingleOrderCents;

    @Value("${pricing-risk.max-daily-order-cents:1000000}")
    private long maxDailyOrderCents;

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
        long recent = request.getRecent24hAmountCents() == null ? 0L : request.getRecent24hAmountCents();
        long dailyTotal = Math.addExact(recent, request.getOriginalAmountCents());
        if (dailyTotal > maxDailyOrderCents) {
            log.warn("Risk rejected: userId={} dailyTotal={} exceeds limit={}",
                    request.getUserId(), dailyTotal, maxDailyOrderCents);
            return RiskCheckResponse.builder()
                    .allowed(false)
                    .decisionCode("DAILY_AMOUNT_LIMIT_EXCEEDED")
                    .reason("近24小时累计消费叠加本次订单超过单日风控上限 " + maxDailyOrderCents + " 分")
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
                    .couponValid(true)
                    .couponMessage(null)
                    .build();
        }

        String code = request.getCouponCode().trim();
        boolean dryRun = Boolean.TRUE.equals(request.getDryRun());
        // 真实核销先锁券行，保证同一张券的核销串行，避免并发下都读到未超限
        Coupon coupon = dryRun
                ? couponMapper.selectOne(new LambdaQueryWrapper<Coupon>().eq(Coupon::getCode, code))
                : couponMapper.selectByCodeForUpdate(code);
        if (coupon == null || !"ACTIVE".equals(coupon.getStatus())) {
            return rejectCoupon(ErrorCode.COUPON_INVALID, originalAmount, dryRun, "优惠券不可用: " + code);
        }
        if (coupon.getExpiresAt() != null && !coupon.getExpiresAt().isAfter(LocalDateTime.now())) {
            return rejectCoupon(ErrorCode.COUPON_INVALID, originalAmount, dryRun, "优惠券已过期: " + code);
        }
        if (originalAmount < coupon.getMinOrderCents()) {
            return rejectCoupon(ErrorCode.COUPON_INVALID, originalAmount, dryRun,
                    "订单金额未达到优惠券使用门槛(" + coupon.getMinOrderCents() + " 分)");
        }

        int limit = coupon.getPerUserLimit() == null ? 1 : coupon.getPerUserLimit();
        int used = couponUsageMapper.countConsumed(code, request.getUserId());
        if (used >= limit) {
            return rejectCoupon(ErrorCode.COUPON_EXHAUSTED, originalAmount, dryRun,
                    "优惠券单用户使用次数已达上限: " + code);
        }

        long discount = Math.min(coupon.getDiscountCents(), originalAmount);
        long payable = Math.max(0L, originalAmount - discount);

        if (dryRun) {
            if (coupon.getRemainingCount() == null || coupon.getRemainingCount() <= 0) {
                return rejectCoupon(ErrorCode.COUPON_EXHAUSTED, originalAmount, true, "优惠券已核销完毕: " + code);
            }
            return calculated(originalAmount, discount, payable, code);
        }

        String orderNo = request.getOrderNo() == null ? null : request.getOrderNo().trim();
        if (!StringUtils.hasText(orderNo)) {
            throw new BizException(ErrorCode.PARAM_INVALID, "核销优惠券缺少订单号");
        }
        int updated = couponMapper.consumeCoupon(code);
        if (updated == 0) {
            throw new BizException(ErrorCode.COUPON_EXHAUSTED, "优惠券已核销完毕: " + code);
        }

        CouponUsage usage = new CouponUsage();
        usage.setCouponCode(code);
        usage.setUserId(request.getUserId());
        usage.setOrderNo(orderNo);
        usage.setStatus("CONSUMED");
        usage.setConsumedAt(LocalDateTime.now());
        couponUsageMapper.insert(usage);

        log.info("Coupon consumed: code={}, userId={}, orderNo={}, original={}, discount={}, payable={}",
                code, request.getUserId(), orderNo, originalAmount, discount, payable);
        return calculated(originalAmount, discount, payable, code);
    }

    @Transactional(rollbackFor = Exception.class)
    public void releaseCoupon(ReleaseCouponRequest request) {
        String couponCode = request.getCouponCode().trim();
        String orderNo = request.getOrderNo().trim();
        int released = couponUsageMapper.releaseByOrderNo(couponCode, orderNo);
        if (released == 0) {
            log.info("Coupon release skipped, no CONSUMED usage: code={}, orderNo={}", couponCode, orderNo);
            return;
        }
        couponMapper.releaseCoupon(couponCode);
        log.info("Coupon released: code={}, orderNo={}, rows={}", couponCode, orderNo, released);
    }

    public List<Coupon> listCoupons() {
        return couponMapper.selectList(new LambdaQueryWrapper<Coupon>().orderByAsc(Coupon::getCode));
    }

    // 试算只回券结论，真实核销按契约抛业务异常
    private PricingCalculateResponse rejectCoupon(ErrorCode errorCode, long originalAmount,
                                                 boolean dryRun, String message) {
        if (dryRun) {
            return PricingCalculateResponse.builder()
                    .originalAmountCents(originalAmount)
                    .discountAmountCents(0L)
                    .payableAmountCents(originalAmount)
                    .appliedCouponCode(null)
                    .couponValid(false)
                    .couponMessage(message)
                    .build();
        }
        throw new BizException(errorCode, message);
    }

    private PricingCalculateResponse calculated(long originalAmount, long discount, long payable, String code) {
        return PricingCalculateResponse.builder()
                .originalAmountCents(originalAmount)
                .discountAmountCents(discount)
                .payableAmountCents(payable)
                .appliedCouponCode(code)
                .couponValid(true)
                .couponMessage(null)
                .build();
    }
}
