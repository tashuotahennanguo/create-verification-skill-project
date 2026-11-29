package com.example.orderdemo.controller;

import com.example.orderdemo.model.Order;
import com.example.orderdemo.notification.OrderNotificationService;
import com.example.orderdemo.ratelimit.RateLimitService;
import com.example.orderdemo.repository.OrderRepository;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

@RestController
@RequestMapping("/api/orders")
public class OrderController {

    private static final String CREATE_ORDER_RATE_LIMIT = "create-order";

    private final OrderRepository orderRepository;
    private final RateLimitService rateLimitService;
    private final OrderNotificationService notificationService;

    public OrderController(
            OrderRepository orderRepository,
            RateLimitService rateLimitService,
            OrderNotificationService notificationService
    ) {
        this.orderRepository = orderRepository;
        this.rateLimitService = rateLimitService;
        this.notificationService = notificationService;
    }

    public record CreateOrderRequest(
            @NotBlank String customerName,
            @NotNull @DecimalMin("0.01") BigDecimal amount
    ) {
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Order create(
            @RequestHeader(value = "X-Org-Id", defaultValue = "ORG_A") String orgId,
            @Valid @RequestBody CreateOrderRequest request
    ) {
        rateLimitService.check(CREATE_ORDER_RATE_LIMIT, orgId);

        String orderNo = "ORD-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
        Order order = new Order(orderNo, orgId, request.customerName().trim(), request.amount(),
                Order.STATUS_CREATED, Instant.now());
        Order saved = orderRepository.save(order);
        notificationService.orderCreated(saved);
        return saved;
    }

    @PostMapping("/{id}/cancel")
    public Order cancel(
            @RequestHeader(value = "X-Org-Id", defaultValue = "ORG_A") String orgId,
            @PathVariable Long id
    ) {
        Order order = orderRepository.findByIdAndOrgId(id, orgId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Order not found"));

        if (!Order.STATUS_CREATED.equals(order.getStatus())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Only CREATED orders can be cancelled");
        }

        order.setStatus(Order.STATUS_CANCELLED);
        Order saved = orderRepository.save(order);
        notificationService.orderCancelled(saved);
        return saved;
    }

    @GetMapping
    public List<Order> list(@RequestHeader(value = "X-Org-Id", defaultValue = "ORG_A") String orgId) {
        return orderRepository.findByOrgIdOrderByIdDesc(orgId);
    }

    @GetMapping("/{id}")
    public Order getById(
            @RequestHeader(value = "X-Org-Id", defaultValue = "ORG_A") String orgId,
            @PathVariable Long id
    ) {
        return orderRepository.findByIdAndOrgId(id, orgId)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "Order not found"));
    }
}
