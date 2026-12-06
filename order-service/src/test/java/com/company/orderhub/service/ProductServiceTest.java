package com.company.orderhub.service;

import com.company.orderhub.dto.CreateProductRequest;
import com.company.orderhub.entity.Product;
import com.company.orderhub.mapper.ProductMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class ProductServiceTest {

    @Mock
    private ProductMapper productMapper;

    private ProductService productService;

    @BeforeEach
    void setUp() {
        productService = new ProductService(productMapper);
    }

    @Test
    @DisplayName("AC-18: 创建商品未传安全库存时落库 0 且状态 ON_SALE")
    void createProduct_whenSafetyStockOmitted_persistsZeroAndOnSale() {
        when(productMapper.selectOne(any())).thenReturn(null, product("SKU-NEW-1", 10, 0));

        productService.createProduct(createRequest("SKU-NEW-1", null));

        ArgumentCaptor<Product> captor = ArgumentCaptor.forClass(Product.class);
        verify(productMapper).insert(captor.capture());
        assertThat(captor.getValue().getSafetyStock()).isZero();
        assertThat(captor.getValue().getStatus()).isEqualTo("ON_SALE");
    }

    @Test
    @DisplayName("AC-18: 创建商品传入安全库存 5 时原样落库")
    void createProduct_whenSafetyStockProvided_persistsGivenValue() {
        when(productMapper.selectOne(any())).thenReturn(null, product("SKU-NEW-2", 10, 5));

        productService.createProduct(createRequest("SKU-NEW-2", 5));

        ArgumentCaptor<Product> captor = ArgumentCaptor.forClass(Product.class);
        verify(productMapper).insert(captor.capture());
        assertThat(captor.getValue().getSafetyStock()).isEqualTo(5);
        assertThat(captor.getValue().getStatus()).isEqualTo("ON_SALE");
    }

    @Test
    @DisplayName("AC-19: 人工调库扣减走 deductStock 且不受安全库存限制")
    void adjustStock_whenNegativeDelta_deductsViaPlainDeductStockNotSafetyAware() {
        when(productMapper.selectOne(any())).thenReturn(product("SKU-1003", 5, 5));
        when(productMapper.deductStock("SKU-1003", 5)).thenReturn(1);

        Product result = productService.adjustStock("SKU-1003", -5);

        assertThat(result.getSku()).isEqualTo("SKU-1003");
        assertThat(result.getStock()).isEqualTo(5);
        verify(productMapper).deductStock("SKU-1003", 5);
        verify(productMapper, never()).deductStockAboveSafety(anyString(), anyInt());
    }

    private static CreateProductRequest createRequest(String sku, Integer safetyStock) {
        CreateProductRequest request = new CreateProductRequest();
        request.setSku(sku);
        request.setName("测试商品 " + sku);
        request.setPriceCents(1000L);
        request.setStock(10);
        request.setSafetyStock(safetyStock);
        return request;
    }

    private static Product product(String sku, int stock, int safetyStock) {
        Product product = new Product();
        product.setSku(sku);
        product.setName("测试商品 " + sku);
        product.setPriceCents(1000L);
        product.setStock(stock);
        product.setSafetyStock(safetyStock);
        product.setStatus("ON_SALE");
        return product;
    }
}
