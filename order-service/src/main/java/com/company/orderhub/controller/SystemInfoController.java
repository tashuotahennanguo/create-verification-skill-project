package com.company.orderhub.controller;

import com.company.common.api.Result;
import com.company.orderhub.config.OrderHubProperties;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

@RestController
@RequestMapping("/api/v1/system")
@RequiredArgsConstructor
public class SystemInfoController {

    private final OrderHubProperties properties;

    @GetMapping("/config")
    public Result<Map<String, Object>> getRuntimeConfig() {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("maxQuantityPerOrder", properties.getRules().getMaxQuantityPerOrder());
        data.put("autoCancelMinutes", properties.getRules().getAutoCancelMinutes());
        data.put("mqEnabled", properties.getMq().isEnabled());
        data.put("orderEventTopic", properties.getMq().getOrderEventTopic());
        data.put("pricingRiskRpcMode",
                properties.getRpc().getPricingRiskUrl().isBlank() ? "nacos-discovery" : "direct-url");
        return Result.ok(data);
    }
}
