package com.company.pricing;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;

@SpringBootApplication
@EnableDiscoveryClient
@MapperScan("com.company.pricing.mapper")
public class PricingRiskApplication {
    public static void main(String[] args) {
        SpringApplication.run(PricingRiskApplication.class, args);
    }
}
