package com.company.orderhub.controller;

import com.company.common.api.Result;
import com.company.orderhub.dto.AdjustStockRequest;
import com.company.orderhub.dto.CreateProductRequest;
import com.company.orderhub.dto.PageResult;
import com.company.orderhub.dto.UpdateProductStatusRequest;
import com.company.orderhub.entity.Product;
import com.company.orderhub.service.ProductService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/products")
@RequiredArgsConstructor
public class ProductController {

    private final ProductService productService;

    @GetMapping
    public Result<PageResult<Product>> listProducts(
            @RequestParam(required = false) String keyword,
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "10") int size) {
        return Result.ok(productService.listProducts(keyword, page, size));
    }

    @GetMapping("/{sku}")
    public Result<Product> getProduct(@PathVariable String sku) {
        return Result.ok(productService.getBySku(sku));
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Result<Product> createProduct(@Valid @RequestBody CreateProductRequest request) {
        return Result.ok(productService.createProduct(request));
    }

    @PutMapping("/{sku}/stock")
    public Result<Product> adjustStock(@PathVariable String sku,
                                       @Valid @RequestBody AdjustStockRequest request) {
        return Result.ok(productService.adjustStock(sku, request.getDelta()));
    }

    @PutMapping("/{sku}/status")
    public Result<Product> updateStatus(@PathVariable String sku,
                                        @Valid @RequestBody UpdateProductStatusRequest request) {
        return Result.ok(productService.updateStatus(sku, request.getStatus()));
    }
}
