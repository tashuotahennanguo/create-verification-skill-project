package com.example.orderdemo.ratelimit;

import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import static org.assertj.core.api.Assertions.assertThat;

class InMemoryRateLimiterTest {

    private static final Duration WINDOW = Duration.ofMinutes(1);

    private final MutableClock clock = new MutableClock(Instant.parse("2026-01-01T00:00:00Z"));
    private final InMemoryRateLimiter rateLimiter = new InMemoryRateLimiter(clock);

    @Test
    void allowsRequestsUpToTheLimit() {
        for (int i = 0; i < 10; i++) {
            RateLimitDecision decision = rateLimiter.tryAcquire("org:1", 10, WINDOW);

            assertThat(decision.allowed()).isTrue();
            assertThat(decision.remaining()).isEqualTo(9 - i);
        }
    }

    @Test
    void rejectsRequestsOverTheLimitUntilTheWindowSlides() {
        for (int i = 0; i < 10; i++) {
            rateLimiter.tryAcquire("org:1", 10, WINDOW);
        }

        RateLimitDecision rejected = rateLimiter.tryAcquire("org:1", 10, WINDOW);
        assertThat(rejected.allowed()).isFalse();
        assertThat(rejected.remaining()).isZero();
        assertThat(rejected.retryAfter()).isEqualTo(WINDOW);

        clock.advance(Duration.ofSeconds(30));
        rejected = rateLimiter.tryAcquire("org:1", 10, WINDOW);
        assertThat(rejected.allowed()).isFalse();
        assertThat(rejected.retryAfter()).isEqualTo(Duration.ofSeconds(30));

        clock.advance(Duration.ofSeconds(30));
        assertThat(rateLimiter.tryAcquire("org:1", 10, WINDOW).allowed()).isTrue();
    }

    @Test
    void keepsSeparateBucketsPerKey() {
        for (int i = 0; i < 10; i++) {
            rateLimiter.tryAcquire("org:1", 10, WINDOW);
        }

        assertThat(rateLimiter.tryAcquire("org:1", 10, WINDOW).allowed()).isFalse();
        assertThat(rateLimiter.tryAcquire("org:2", 10, WINDOW).allowed()).isTrue();
    }

    @Test
    void isThreadSafe() throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(16);
        CountDownLatch start = new CountDownLatch(1);
        try {
            List<Future<RateLimitDecision>> futures = new ArrayList<>();
            for (int i = 0; i < 100; i++) {
                futures.add(executor.submit(() -> {
                    start.await();
                    return rateLimiter.tryAcquire("org:concurrent", 10, WINDOW);
                }));
            }
            start.countDown();

            long allowed = 0;
            for (Future<RateLimitDecision> future : futures) {
                if (future.get().allowed()) {
                    allowed++;
                }
            }
            assertThat(allowed).isEqualTo(10);
        } finally {
            executor.shutdownNow();
        }
    }

    private static final class MutableClock extends Clock {

        private Instant instant;

        private MutableClock(Instant instant) {
            this.instant = instant;
        }

        private void advance(Duration duration) {
            instant = instant.plus(duration);
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            return instant;
        }
    }
}
