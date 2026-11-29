package com.example.orderdemo.ratelimit;

import java.time.Duration;

/**
 * Result of one rate-limit acquisition.
 *
 * @param allowed    whether the request may proceed
 * @param remaining  permits left in the current window; 0 when rejected
 * @param retryAfter time until the next permit becomes available; zero when allowed
 */
public record RateLimitDecision(boolean allowed, int remaining, Duration retryAfter) {

    public static RateLimitDecision allowed(int remaining) {
        return new RateLimitDecision(true, remaining, Duration.ZERO);
    }

    public static RateLimitDecision rejected(Duration retryAfter) {
        return new RateLimitDecision(false, 0, retryAfter);
    }
}
