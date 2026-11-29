package com.example.orderdemo.ratelimit;

import org.springframework.stereotype.Service;

/**
 * Applies the configured rule for a named operation to one subject (for an
 * order API, the subject is the organization id).
 */
@Service
public class RateLimitService {

    private final RateLimiter rateLimiter;
    private final RateLimitProperties properties;

    public RateLimitService(RateLimiter rateLimiter, RateLimitProperties properties) {
        this.rateLimiter = rateLimiter;
        this.properties = properties;
    }

    /**
     * @throws RateLimitExceededException when the subject has exhausted its permits
     */
    public void check(String ruleName, String subject) {
        if (!properties.enabled()) {
            return;
        }

        RateLimitProperties.Rule rule = properties.rule(ruleName);
        RateLimitDecision decision = rateLimiter.tryAcquire(
                ruleName + ":" + subject,
                rule.limit(),
                rule.window()
        );

        if (!decision.allowed()) {
            throw new RateLimitExceededException(
                    "Rate limit exceeded for " + ruleName,
                    decision.retryAfter()
            );
        }
    }
}
