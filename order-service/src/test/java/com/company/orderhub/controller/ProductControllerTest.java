package com.company.orderhub.controller;

import com.company.orderhub.config.GlobalExceptionHandler;
import com.company.orderhub.entity.Product;
import com.company.orderhub.service.ProductService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@ExtendWith(MockitoExtension.class)
class ProductControllerTest {

    @Mock
    private ProductService productService;

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.standaloneSetup(new ProductController(productService))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    @Test
    @DisplayName("AC-1: 建品传入负数 perUserLimit=-1 被 Bean Validation 拦截返回 400 PARAM_INVALID 且零落库")
    void createProduct_whenPerUserLimitNegative_returns400ParamInvalidWithoutCallingService() throws Exception {
        String body = """
                {
                  "sku": "SKU-NEG-1",
                  "name": "限购负数测试",
                  "priceCents": 1000,
                  "stock": 10,
                  "perUserLimit": -1
                }
                """;

        mockMvc.perform(post("/api/v1/products")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("PARAM_INVALID"))
                .andExpect(jsonPath("$.message").value("perUserLimit: 单用户限购件数不能为负数"));

        verify(productService, never()).createProduct(any());
    }

    @Test
    @DisplayName("AC-2: PUT /api/v1/products/{sku}/status 合法状态透传 Service 并返回最新商品")
    void updateStatus_whenValidStatus_delegatesToServiceAndReturnsUpdatedProduct() throws Exception {
        Product updated = new Product();
        updated.setSku("SKU-1001");
        updated.setName("机械键盘 Pro");
        updated.setPriceCents(49900L);
        updated.setStock(50);
        updated.setPerUserLimit(2);
        updated.setStatus("OFF_SALE");
        when(productService.updateStatus("SKU-1001", "OFF_SALE")).thenReturn(updated);

        mockMvc.perform(put("/api/v1/products/SKU-1001/status")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"OFF_SALE\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value("OK"))
                .andExpect(jsonPath("$.data.sku").value("SKU-1001"))
                .andExpect(jsonPath("$.data.status").value("OFF_SALE"))
                .andExpect(jsonPath("$.data.perUserLimit").value(2));

        verify(productService).updateStatus("SKU-1001", "OFF_SALE");
    }

    @Test
    @DisplayName("AC-2: PUT /api/v1/products/{sku}/status 空状态被 Bean Validation 拦截返回 400 PARAM_INVALID")
    void updateStatus_whenStatusBlank_returns400ParamInvalidWithoutCallingService() throws Exception {
        mockMvc.perform(put("/api/v1/products/SKU-1001/status")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"status\":\"   \"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("PARAM_INVALID"))
                .andExpect(jsonPath("$.message").value("status: 商品状态不能为空"));

        verify(productService, never()).updateStatus(anyString(), anyString());
    }
}
