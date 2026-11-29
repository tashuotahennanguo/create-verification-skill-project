package com.example.orderdemo;

import com.jayway.jsonpath.JsonPath;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.hasSize;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@AutoConfigureMockMvc
@ExtendWith(OutputCaptureExtension.class)
class OrderControllerTest {

    @Autowired
    private MockMvc mockMvc;

    @Test
    void createAndListOrderWithinOrg() throws Exception {
        String orgId = "ORG_" + UUID.randomUUID();

        mockMvc.perform(post("/api/orders")
                        .header("X-Org-Id", orgId)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"customerName":"Alice","amount":99.50}
                                """))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.orgId").value(orgId))
                .andExpect(jsonPath("$.status").value("CREATED"));

        mockMvc.perform(get("/api/orders").header("X-Org-Id", orgId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].customerName").value("Alice"));
    }

    @Test
    void createOrderIsRateLimitedPerOrg() throws Exception {
        String orgId = "ORG_RATE_LIMIT_" + UUID.randomUUID();

        for (int i = 0; i < 10; i++) {
            createOrder(orgId).andExpect(status().isCreated());
        }

        createOrder(orgId)
                .andExpect(status().isTooManyRequests())
                .andExpect(header().exists(HttpHeaders.RETRY_AFTER))
                .andExpect(jsonPath("$.status").value(429));

        mockMvc.perform(get("/api/orders").header("X-Org-Id", orgId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$", hasSize(10)));

        createOrder("ORG_RATE_LIMIT_OTHER_" + UUID.randomUUID()).andExpect(status().isCreated());
    }

    @Test
    void cancelOrderMarksItCancelledAndRejectsSecondCancel() throws Exception {
        String orgId = "ORG_CANCEL_" + UUID.randomUUID();
        Integer orderId = createOrder(orgId)
                .andExpect(status().isCreated())
                .andReturn()
                .getResponse()
                .getContentAsString()
                .transform(body -> JsonPath.read(body, "$.id"));

        mockMvc.perform(post("/api/orders/{id}/cancel", orderId).header("X-Org-Id", orgId))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CANCELLED"));

        mockMvc.perform(post("/api/orders/{id}/cancel", orderId).header("X-Org-Id", orgId))
                .andExpect(status().isConflict());
    }

    @Test
    void cancelOrderOfAnotherOrgIsNotFound() throws Exception {
        String ownerOrg = "ORG_CANCEL_OWNER_" + UUID.randomUUID();
        Integer orderId = createOrder(ownerOrg)
                .andExpect(status().isCreated())
                .andReturn()
                .getResponse()
                .getContentAsString()
                .transform(body -> JsonPath.read(body, "$.id"));

        mockMvc.perform(post("/api/orders/{id}/cancel", orderId)
                        .header("X-Org-Id", "ORG_CANCEL_INTRUDER_" + UUID.randomUUID()))
                .andExpect(status().isNotFound());

        mockMvc.perform(get("/api/orders/{id}", orderId).header("X-Org-Id", ownerOrg))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CREATED"));
    }

    @Test
    void createOrderLogsNotificationForSubscribedOrg(CapturedOutput output) throws Exception {
        createOrder("ORG_A").andExpect(status().isCreated());

        assertThat(output)
                .contains("channel=EMAIL event=ORDER_CREATED orgId=ORG_A")
                .contains("channel=SMS event=ORDER_CREATED orgId=ORG_A")
                .contains("channel=DINGTALK event=ORDER_CREATED orgId=ORG_A");
    }

    @Test
    void cancelOrderLogsNotificationForSubscribedOrg(CapturedOutput output) throws Exception {
        Integer orderId = createOrder("ORG_A")
                .andExpect(status().isCreated())
                .andReturn()
                .getResponse()
                .getContentAsString()
                .transform(body -> JsonPath.read(body, "$.id"));

        mockMvc.perform(post("/api/orders/{id}/cancel", orderId).header("X-Org-Id", "ORG_A"))
                .andExpect(status().isOk());

        assertThat(output).contains("event=ORDER_CANCELLED orgId=ORG_A");
    }

    private ResultActions createOrder(String orgId) throws Exception {
        return mockMvc.perform(post("/api/orders")
                .header("X-Org-Id", orgId)
                .contentType(MediaType.APPLICATION_JSON)
                .content("""
                        {"customerName":"Alice","amount":99.50}
                        """));
    }
}
