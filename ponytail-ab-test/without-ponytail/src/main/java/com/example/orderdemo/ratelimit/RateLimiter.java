package com.example.orderdemo.ratelimit;

import java.time.Duration;

/**
 * Stores rate-limit counters. A distributed implementation (for example Redis)
 * can replace the in-memory one without changing callers.
 */
public interface RateLimiter {

    /**
     * Attempts to consume one permit for {@code key}.
     *
     * @param key    identifies the limited subject, e.g. {@code "create-order:ORG_A"}
     * @param limit  maximum permits per window
     * @param window sliding window length
     */
    RateLimitDecision tryAcquire(String key, int limit, Duration window);
}
