package com.company.orderhub.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.company.common.api.ErrorCode;
import com.company.common.exception.BizException;
import com.company.orderhub.dto.CreateProductRequest;
import com.company.orderhub.dto.PageResult;
import com.company.orderhub.entity.Product;
import com.company.orderhub.mapper.ProductMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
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

    @Test
    @DisplayName("AC-1: 建品未传 perUserLimit 时默认落库 0，且列表与详情查询透出该字段")
    void createProduct_whenPerUserLimitOmitted_persistsZeroAndExposedInQueries() {
        Product saved = product("SKU-LIM-0", 10, 0, 0, "ON_SALE");
        when(productMapper.selectOne(any())).thenReturn(null, saved, saved);
        Page<Product> page = new Page<>(1, 10);
        page.setTotal(1);
        page.setRecords(List.of(saved));
        when(productMapper.selectPage(any(Page.class), any())).thenReturn(page);

        Product created = productService.createProduct(createRequest("SKU-LIM-0", null, null));

        ArgumentCaptor<Product> captor = ArgumentCaptor.forClass(Product.class);
        verify(productMapper).insert(captor.capture());
        assertThat(captor.getValue().getPerUserLimit()).isZero();
        assertThat(created.getPerUserLimit()).isZero();
        assertThat(productService.getBySku("SKU-LIM-0").getPerUserLimit()).isZero();
        PageResult<Product> listed = productService.listProducts("SKU-LIM-0", 1, 10);
        assertThat(listed.getItems()).singleElement().extracting(Product::getPerUserLimit).isEqualTo(0);
    }

    @Test
    @DisplayName("AC-1: 建品传入 perUserLimit=2 时原样落库并在查询响应返回")
    void createProduct_whenPerUserLimitProvided_persistsGivenValue() {
        Product saved = product("SKU-LIM-2", 10, 0, 2, "ON_SALE");
        when(productMapper.selectOne(any())).thenReturn(null, saved);

        Product created = productService.createProduct(createRequest("SKU-LIM-2", null, 2));

        ArgumentCaptor<Product> captor = ArgumentCaptor.forClass(Product.class);
        verify(productMapper).insert(captor.capture());
        assertThat(captor.getValue().getPerUserLimit()).isEqualTo(2);
        assertThat(captor.getValue().getStatus()).isEqualTo("ON_SALE");
        assertThat(created.getPerUserLimit()).isEqualTo(2);
    }

    @Test
    @DisplayName("AC-2: 商品状态支持 ON_SALE 与 OFF_SALE 互切并写库返回最新商品")
    void updateStatus_whenSwitchingBetweenOnSaleAndOffSale_updatesDbAndReturnsLatestProduct() {
        Product onSale = product("SKU-1001", 10, 0, 2, "ON_SALE");
        Product offSale = product("SKU-1001", 10, 0, 2, "OFF_SALE");
        when(productMapper.selectOne(any())).thenReturn(onSale, offSale, offSale, onSale);

        Product switchedOff = productService.updateStatus("SKU-1001", "  OFF_SALE  ");
        assertThat(switchedOff.getStatus()).isEqualTo("OFF_SALE");
        assertThat(switchedOff.getPerUserLimit()).isEqualTo(2);
        verify(productMapper).updateStatus("SKU-1001", "OFF_SALE");

        Product switchedOn = productService.updateStatus("SKU-1001", "ON_SALE");
        assertThat(switchedOn.getStatus()).isEqualTo("ON_SALE");
        verify(productMapper).updateStatus("SKU-1001", "ON_SALE");
    }

    @Test
    @DisplayName("AC-2: 重复设置相同商品状态时幂等返回当前商品且不执行写库")
    void updateStatus_whenAlreadyInTargetStatus_returnsExistingIdempotentlyWithoutUpdatingDb() {
        Product offSale = product("SKU-1001", 10, 0, 2, "OFF_SALE");
        when(productMapper.selectOne(any())).thenReturn(offSale);

        Product result = productService.updateStatus("SKU-1001", "OFF_SALE");

        assertThat(result).isSameAs(offSale);
        verify(productMapper, never()).updateStatus(anyString(), anyString());
    }

    @Test
    @DisplayName("AC-2: 更新不存在 SKU 的状态抛 PRODUCT_NOT_FOUND 且不写库")
    void updateStatus_whenSkuNotFound_throwsProductNotFoundWithoutUpdatingDb() {
        when(productMapper.selectOne(any())).thenReturn(null);

        assertThatThrownBy(() -> productService.updateStatus("SKU-404", "OFF_SALE"))
                .isInstanceOf(BizException.class)
                .hasMessage("商品不存在: SKU-404")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PRODUCT_NOT_FOUND);

        verify(productMapper, never()).updateStatus(anyString(), anyString());
    }

    @Test
    @DisplayName("AC-2: 非法状态或空状态在查库前抛 PARAM_INVALID 且零查库零写库")
    void updateStatus_whenStatusInvalidOrNull_throwsParamInvalidBeforeQueryingDb() {
        assertThatThrownBy(() -> productService.updateStatus("SKU-1001", "DELETED"))
                .isInstanceOf(BizException.class)
                .hasMessage("商品状态仅支持 ON_SALE 或 OFF_SALE")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);
        assertThatThrownBy(() -> productService.updateStatus("SKU-1001", null))
                .isInstanceOf(BizException.class)
                .hasMessage("商品状态仅支持 ON_SALE 或 OFF_SALE")
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);
        assertThatThrownBy(() -> productService.updateStatus("SKU-1001", "   "))
                .isInstanceOf(BizException.class)
                .extracting("errorCode")
                .isEqualTo(ErrorCode.PARAM_INVALID);

        verify(productMapper, never()).selectOne(any());
        verify(productMapper, never()).updateStatus(anyString(), anyString());
    }

    @Test
    @DisplayName("AC-2: updateStatus 必须标注 @Transactional(rollbackFor = Exception.class)")
    void updateStatus_hasTransactionalRollbackForException() throws Exception {
        Transactional tx = ProductService.class.getMethod("updateStatus", String.class, String.class)
                .getAnnotation(Transactional.class);
        assertThat(tx).isNotNull();
        assertThat(tx.rollbackFor()).containsExactly(Exception.class);
    }

    private static CreateProductRequest createRequest(String sku, Integer safetyStock) {
        return createRequest(sku, safetyStock, null);
    }

    private static CreateProductRequest createRequest(String sku, Integer safetyStock, Integer perUserLimit) {
        CreateProductRequest request = new CreateProductRequest();
        request.setSku(sku);
        request.setName("测试商品 " + sku);
        request.setPriceCents(1000L);
        request.setStock(10);
        request.setSafetyStock(safetyStock);
        request.setPerUserLimit(perUserLimit);
        return request;
    }

    private static Product product(String sku, int stock, int safetyStock) {
        return product(sku, stock, safetyStock, 0, "ON_SALE");
    }

    private static Product product(String sku, int stock, int safetyStock, Integer perUserLimit, String status) {
        Product product = new Product();
        product.setSku(sku);
        product.setName("测试商品 " + sku);
        product.setPriceCents(1000L);
        product.setStock(stock);
        product.setSafetyStock(safetyStock);
        product.setPerUserLimit(perUserLimit);
        product.setStatus(status);
        return product;
    }
}
