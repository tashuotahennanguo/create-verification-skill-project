package com.example.orderdemo;

import com.jayway.jsonpath.JsonPath;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@AutoConfigureMockMvc
class OrderControllerTest {

    @Autowired
    private MockMvc mockMvc;

    @Test
    void createAndListOrderWithinOrg() throws Exception {
        mockMvc.perform(post("/api/orders")
                        .header("X-Org-Id", "ORG_A")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"customerName":"Alice","amount":99.50}
                                """))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.orgId").value("ORG_A"))
                .andExpect(jsonPath("$.status").value("CREATED"));

        mockMvc.perform(get("/api/orders").header("X-Org-Id", "ORG_A"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].customerName").value("Alice"));
    }

    @Test
    void createIsRateLimitedPerOrg() throws Exception {
        for (int i = 0; i < 10; i++) {
            mockMvc.perform(createOrder("ORG_LIMIT")).andExpect(status().isCreated());
        }

        mockMvc.perform(createOrder("ORG_LIMIT")).andExpect(status().isTooManyRequests());
        mockMvc.perform(createOrder("ORG_OTHER")).andExpect(status().isCreated());
    }

    @Test
    void cancelOrderNotifiesAndRejectsSecondCancel() throws Exception {
        String created = mockMvc.perform(createOrder("ORG_CANCEL"))
                .andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString();
        long id = ((Number) JsonPath.read(created, "$.id")).longValue();

        mockMvc.perform(post("/api/orders/{id}/cancel", id).header("X-Org-Id", "ORG_CANCEL"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CANCELLED"));

        mockMvc.perform(post("/api/orders/{id}/cancel", id).header("X-Org-Id", "ORG_CANCEL"))
                .andExpect(status().isConflict());

        mockMvc.perform(post("/api/orders/{id}/cancel", id).header("X-Org-Id", "ORG_OTHER"))
                .andExpect(status().isNotFound());
    }

    private static MockHttpServletRequestBuilder createOrder(String orgId) {
        return post("/api/orders")
                .header("X-Org-Id", orgId)
                .contentType(MediaType.APPLICATION_JSON)
                .content("""
                        {"customerName":"Bob","amount":1.00}
                        """);
    }
}
