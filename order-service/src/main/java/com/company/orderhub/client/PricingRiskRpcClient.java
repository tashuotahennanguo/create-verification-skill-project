package com.company.orderhub.client;

import com.company.common.api.Result;
import com.company.common.rpc.PricingCalculateRequest;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.ReleaseCouponRequest;
import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;

/**
 * 调用下游 pricing-risk-service 的 OpenFeign RPC 客户端。
 * 当 order-hub.rpc.pricing-risk-url 为空时，通过 Nacos 服务发现自动负载均衡调用；
 * 在 verify Profile 下可通过该配置直连隔离启动的验证实例。
 */
@FeignClient(name = "pricing-risk-service", url = "${order-hub.rpc.pricing-risk-url:}")
public interface PricingRiskRpcClient {

    @PostMapping("/internal/rpc/risk/check")
    Result<RiskCheckResponse> checkRisk(@RequestBody RiskCheckRequest request);

    @PostMapping("/internal/rpc/pricing/calculate")
    Result<PricingCalculateResponse> calculatePrice(@RequestBody PricingCalculateRequest request);

    @PostMapping("/internal/rpc/pricing/release-coupon")
    Result<Void> releaseCoupon(@RequestBody ReleaseCouponRequest request);
}
