package com.company.orderhub.controller;

import com.company.common.api.Result;
import com.company.orderhub.config.UserContext;
import com.company.orderhub.dto.CreateOrderRequest;
import com.company.orderhub.dto.OrderPreviewResponse;
import com.company.orderhub.dto.OrderTimelineItem;
import com.company.orderhub.dto.PageResult;
import com.company.orderhub.dto.RefundOrderRequest;
import com.company.orderhub.entity.Order;
import com.company.orderhub.entity.OrderEventLog;
import com.company.orderhub.service.OrderService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/api/v1/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Result<Order> createOrder(
            @RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey,
            @Valid @RequestBody CreateOrderRequest request) {
        return Result.ok(orderService.createOrder(UserContext.getUserId(), idempotencyKey, request));
    }

    @PostMapping("/preview")
    public Result<OrderPreviewResponse> previewOrder(@Valid @RequestBody CreateOrderRequest request) {
        return Result.ok(orderService.previewOrder(UserContext.getUserId(), request));
    }

    @PostMapping("/close-expired")
    public Result<Integer> closeExpiredOrders(@RequestParam(defaultValue = "50") int limit) {
        return Result.ok(orderService.closeExpiredOrders(limit));
    }

    @GetMapping
    public Result<PageResult<Order>> listOrders(
            @RequestParam(required = false) String status,
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "10") int size) {
        return Result.ok(orderService.listOrders(UserContext.getUserId(), status, page, size));
    }

    @GetMapping("/{orderNo}")
    public Result<Order> getOrder(@PathVariable String orderNo) {
        return Result.ok(orderService.getOrder(UserContext.getUserId(), orderNo));
    }

    @PostMapping("/{orderNo}/pay")
    public Result<Order> payOrder(@PathVariable String orderNo) {
        return Result.ok(orderService.payOrder(UserContext.getUserId(), orderNo));
    }

    @PostMapping("/{orderNo}/cancel")
    public Result<Order> cancelOrder(@PathVariable String orderNo) {
        return Result.ok(orderService.cancelOrder(UserContext.getUserId(), orderNo));
    }

    @GetMapping("/{orderNo}/events")
    public Result<List<OrderEventLog>> listOrderEvents(@PathVariable String orderNo) {
        return Result.ok(orderService.listOrderEvents(UserContext.getUserId(), orderNo));
    }

    @PostMapping("/{orderNo}/refund")
    public Result<Order> refundOrder(@PathVariable String orderNo,
                                     @Valid @RequestBody RefundOrderRequest request) {
        return Result.ok(orderService.refundOrder(UserContext.getUserId(), orderNo, request));
    }

    @GetMapping("/{orderNo}/timeline")
    public Result<List<OrderTimelineItem>> getOrderTimeline(@PathVariable String orderNo) {
        return Result.ok(orderService.getOrderTimeline(UserContext.getUserId(), orderNo));
    }
}
