package com.company.orderhub.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import com.company.orderhub.dto.CreateProductRequest;
import com.company.orderhub.dto.PageResult;
import com.company.orderhub.entity.Product;
import com.company.orderhub.mapper.ProductMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

@Service
@RequiredArgsConstructor
public class ProductService {

    private final ProductMapper productMapper;

    public PageResult<Product> listProducts(String keyword, int page, int size) {
        if (page < 1 || size < 1 || size > 100) {
            throw new BizException(ErrorCode.PARAM_INVALID, "page 必须 >= 1 且 size 在 1..100 之间");
        }
        LambdaQueryWrapper<Product> wrapper = new LambdaQueryWrapper<Product>()
                .orderByAsc(Product::getSku);
        if (StringUtils.hasText(keyword)) {
            String kw = keyword.trim();
            wrapper.and(w -> w.like(Product::getSku, kw).or().like(Product::getName, kw));
        }
        Page<Product> result = productMapper.selectPage(new Page<>(page, size), wrapper);
        return PageResult.<Product>builder()
                .page(result.getCurrent())
                .size(result.getSize())
                .total(result.getTotal())
                .items(result.getRecords())
                .build();
    }

    public Product getBySku(String sku) {
        Product product = productMapper.selectOne(new LambdaQueryWrapper<Product>().eq(Product::getSku, sku));
        if (product == null) {
            throw new BizException(ErrorCode.PRODUCT_NOT_FOUND, "商品不存在: " + sku);
        }
        return product;
    }

    @Transactional(rollbackFor = Exception.class)
    public Product createProduct(CreateProductRequest request) {
        String sku = request.getSku().trim();
        Product existing = productMapper.selectOne(new LambdaQueryWrapper<Product>().eq(Product::getSku, sku));
        if (existing != null) {
            throw new BizException(ErrorCode.PRODUCT_ALREADY_EXISTS, "SKU 已存在: " + sku);
        }
        Product product = new Product();
        product.setSku(sku);
        product.setName(request.getName().trim());
        product.setPriceCents(request.getPriceCents());
        product.setStock(request.getStock());
        // 安全库存可选，未传时按 0 落库（列 NOT NULL DEFAULT 0）
        product.setSafetyStock(request.getSafetyStock() == null ? 0 : request.getSafetyStock());
        // 单用户限购可选，未传时按 0 落库（0 表示不限购）
        product.setPerUserLimit(request.getPerUserLimit() == null ? 0 : request.getPerUserLimit());
        product.setStatus("ON_SALE");
        productMapper.insert(product);
        return getBySku(sku);
    }

    @Transactional(rollbackFor = Exception.class)
    public Product adjustStock(String sku, int delta) {
        Product product = getBySku(sku);
        if (delta == 0) {
            return product;
        }
        if (delta > 0) {
            productMapper.restoreStock(sku, delta);
        } else {
            int deducted = productMapper.deductStock(sku, Math.abs(delta));
            if (deducted == 0) {
                throw new BizException(ErrorCode.INSUFFICIENT_STOCK, "库存不足，无法扣减 " + Math.abs(delta));
            }
        }
        return getBySku(sku);
    }

    @Transactional(rollbackFor = Exception.class)
    public Product updateStatus(String sku, String status) {
        String targetStatus = status == null ? "" : status.trim();
        if (!"ON_SALE".equals(targetStatus) && !"OFF_SALE".equals(targetStatus)) {
            throw new BizException(ErrorCode.PARAM_INVALID, "商品状态仅支持 ON_SALE 或 OFF_SALE");
        }
        Product product = getBySku(sku);
        if (targetStatus.equals(product.getStatus())) {
            return product;
        }
        productMapper.updateStatus(sku, targetStatus);
        return getBySku(sku);
    }
}
