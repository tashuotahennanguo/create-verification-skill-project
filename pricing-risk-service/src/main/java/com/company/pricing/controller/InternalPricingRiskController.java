package com.company.pricing.controller;

import com.company.common.api.Result;
import com.company.common.rpc.PricingCalculateRequest;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.ReleaseCouponRequest;
import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import com.company.pricing.entity.Coupon;
import com.company.pricing.service.PricingRiskService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/internal/rpc")
@RequiredArgsConstructor
public class InternalPricingRiskController {

    private final PricingRiskService pricingRiskService;

    @PostMapping("/risk/check")
    public Result<RiskCheckResponse> checkRisk(@Valid @RequestBody RiskCheckRequest request) {
        return Result.ok(pricingRiskService.checkRisk(request));
    }

    @PostMapping("/pricing/calculate")
    public Result<PricingCalculateResponse> calculate(@Valid @RequestBody PricingCalculateRequest request) {
        return Result.ok(pricingRiskService.calculateAndConsumeCoupon(request));
    }

    @PostMapping("/pricing/release-coupon")
    public Result<Void> releaseCoupon(@Valid @RequestBody ReleaseCouponRequest request) {
        pricingRiskService.releaseCoupon(request);
        return Result.ok(null);
    }

    @GetMapping("/coupons")
    public Result<List<Coupon>> listCoupons() {
        return Result.ok(pricingRiskService.listCoupons());
    }
}
