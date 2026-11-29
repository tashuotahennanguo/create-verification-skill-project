package com.example.orderdemo.ratelimit;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;
import java.util.Map;

/**
 * Per-rule rate-limit configuration, keyed by a caller-chosen rule name.
 */
@ConfigurationProperties(prefix = "app.rate-limit")
public record RateLimitProperties(
        @DefaultValue("true") boolean enabled,
        Map<String, Rule> rules
) {

    public RateLimitProperties {
        rules = rules == null ? Map.of() : Map.copyOf(rules);
    }

    public Rule rule(String name) {
        Rule rule = rules.get(name);
        if (rule == null) {
            throw new IllegalStateException("No rate-limit rule configured for '" + name + "'");
        }
        return rule;
    }

    public record Rule(int limit, Duration window) {

        public Rule {
            if (limit < 1) {
                throw new IllegalArgumentException("Rate-limit limit must be positive");
            }
            if (window == null || window.isZero() || window.isNegative()) {
                throw new IllegalArgumentException("Rate-limit window must be positive");
            }
        }
    }
}
