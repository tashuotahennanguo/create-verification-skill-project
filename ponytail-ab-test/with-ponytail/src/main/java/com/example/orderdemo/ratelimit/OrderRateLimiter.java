package com.example.orderdemo.ratelimit;

import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Sliding one-minute window per key, in process memory.
 * shortcut: single instance only, and an idle key stays in memory until it comes back;
 * swap the storage for Redis (e.g. Bucket4j) once more than one instance serves traffic.
 */
@Component
public class OrderRateLimiter {

    private static final long WINDOW_MILLIS = Duration.ofMinutes(1).toMillis();

    private final ConcurrentHashMap<String, Deque<Long>> hits = new ConcurrentHashMap<>();
    private final Clock clock;

    public OrderRateLimiter() {
        this(Clock.systemUTC());
    }

    OrderRateLimiter(Clock clock) {
        this.clock = clock;
    }

    public boolean tryAcquire(String key, int limit) {
        long now = clock.millis();
        boolean[] allowed = {false};
        hits.compute(key, (ignored, window) -> {
            Deque<Long> recent = window == null ? new ArrayDeque<>() : window;
            while (!recent.isEmpty() && now - recent.peekFirst() >= WINDOW_MILLIS) {
                recent.pollFirst();
            }
            if (recent.size() < limit) {
                recent.addLast(now);
                allowed[0] = true;
            }
            return recent.isEmpty() ? null : recent;
        });
        return allowed[0];
    }
}
