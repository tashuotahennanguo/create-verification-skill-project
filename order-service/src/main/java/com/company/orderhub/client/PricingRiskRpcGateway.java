package com.company.orderhub.client;

import com.company.common.api.ErrorCode;
import com.company.common.api.Result;
import com.company.common.exception.BizException;
import com.company.common.rpc.PricingCalculateRequest;
import com.company.common.rpc.PricingCalculateResponse;
import com.company.common.rpc.ReleaseCouponRequest;
import com.company.common.rpc.RiskCheckRequest;
import com.company.common.rpc.RiskCheckResponse;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import feign.FeignException;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

import java.util.Arrays;

@Slf4j
@Component
@RequiredArgsConstructor
public class PricingRiskRpcGateway {

    private final PricingRiskRpcClient rpcClient;
    private final ObjectMapper objectMapper;

    public RiskCheckResponse checkRisk(RiskCheckRequest request) {
        try {
            Result<RiskCheckResponse> result = rpcClient.checkRisk(request);
            return unwrapOrThrow(result, "risk/check");
        } catch (FeignException ex) {
            throw translateFeignException(ex, "risk/check");
        }
    }

    public PricingCalculateResponse calculatePrice(PricingCalculateRequest request) {
        try {
            Result<PricingCalculateResponse> result = rpcClient.calculatePrice(request);
            return unwrapOrThrow(result, "pricing/calculate");
        } catch (FeignException ex) {
            throw translateFeignException(ex, "pricing/calculate");
        }
    }

    public void releaseCouponSafely(String couponCode, String orderNo) {
        if (couponCode == null || couponCode.isBlank()) {
            return;
        }
        try {
            rpcClient.releaseCoupon(ReleaseCouponRequest.builder()
                    .couponCode(couponCode)
                    .orderNo(orderNo)
                    .build());
        } catch (Exception ex) {
            log.error("Failed to release coupon via RPC: couponCode={}, orderNo={}", couponCode, orderNo, ex);
        }
    }

    private <T> T unwrapOrThrow(Result<T> result, String operation) {
        if (result == null) {
            throw new BizException(ErrorCode.RPC_CALL_FAILED, "下游 RPC(" + operation + ")返回空响应");
        }
        if (!result.isSuccess()) {
            ErrorCode mapped = findByCode(result.getCode());
            throw new BizException(mapped, result.getMessage());
        }
        return result.getData();
    }

    private BizException translateFeignException(FeignException ex, String operation) {
        String body = ex.contentUTF8();
        if (body != null && !body.isBlank()) {
            try {
                JsonNode node = objectMapper.readTree(body);
                String code = node.path("code").asText("");
                String message = node.path("message").asText(ex.getMessage());
                if (!code.isBlank()) {
                    return new BizException(findByCode(code), message);
                }
            } catch (Exception parseErr) {
                log.debug("Could not parse downstream Feign error body: {}", body, parseErr);
            }
        }
        log.error("Downstream RPC({}) failed with status {}", operation, ex.status(), ex);
        return new BizException(ErrorCode.RPC_CALL_FAILED,
                "调用下游服务 pricing-risk-service(" + operation + ") 失败: status=" + ex.status());
    }

    private ErrorCode findByCode(String code) {
        return Arrays.stream(ErrorCode.values())
                .filter(ec -> ec.getCode().equals(code))
                .findFirst()
                .orElse(ErrorCode.RPC_CALL_FAILED);
    }
}
