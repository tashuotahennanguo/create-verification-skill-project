package com.example.orderdemo.ratelimit;

import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Process-local sliding-window rate limiter. Counters are not shared between
 * application instances.
 */
@Component
public class InMemoryRateLimiter implements RateLimiter {

    private static final int CLEANUP_INTERVAL = 1024;

    private final Clock clock;
    private final ConcurrentHashMap<String, Bucket> buckets = new ConcurrentHashMap<>();
    private final AtomicLong callCount = new AtomicLong();

    public InMemoryRateLimiter(Clock clock) {
        this.clock = clock;
    }

    @Override
    public RateLimitDecision tryAcquire(String key, int limit, Duration window) {
        long now = clock.millis();
        long windowMillis = window.toMillis();
        AtomicReference<RateLimitDecision> decision = new AtomicReference<>();

        // compute() serializes access to the bucket for this key, so hits and
        // cleanup can never observe a half-updated window.
        buckets.compute(key, (ignored, bucket) -> {
            Bucket current = bucket == null ? new Bucket() : bucket;
            decision.set(acquire(current, now, limit, windowMillis));
            return current;
        });

        if (callCount.incrementAndGet() % CLEANUP_INTERVAL == 0) {
            removeExpired(now);
        }
        return decision.get();
    }

    private RateLimitDecision acquire(Bucket bucket, long now, int limit, long windowMillis) {
        bucket.windowMillis = windowMillis;
        long cutoff = now - windowMillis;
        while (!bucket.hits.isEmpty() && bucket.hits.peekFirst() <= cutoff) {
            bucket.hits.removeFirst();
        }

        if (bucket.hits.size() >= limit) {
            long retryAfterMillis = Math.max(1L, bucket.hits.peekFirst() + windowMillis - now);
            return RateLimitDecision.rejected(Duration.ofMillis(retryAfterMillis));
        }

        bucket.hits.addLast(now);
        return RateLimitDecision.allowed(limit - bucket.hits.size());
    }

    private void removeExpired(long now) {
        buckets.keySet().forEach(key -> buckets.computeIfPresent(key, (ignored, bucket) ->
                bucket.hits.isEmpty() || bucket.hits.peekLast() + bucket.windowMillis <= now
                        ? null
                        : bucket));
    }

    private static final class Bucket {
        private final Deque<Long> hits = new ArrayDeque<>();
        private long windowMillis;
    }
}
