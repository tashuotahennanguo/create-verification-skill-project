package com.company.common.api;

import lombok.Getter;

@Getter
public enum ErrorCode {
    SUCCESS("OK", 200, "成功"),
    PARAM_INVALID("PARAM_INVALID", 400, "请求参数不合法"),
    UNAUTHORIZED("UNAUTHORIZED", 401, "未认证或令牌无效"),
    FORBIDDEN("FORBIDDEN", 403, "无权访问该资源"),
    PRODUCT_NOT_FOUND("PRODUCT_NOT_FOUND", 404, "商品不存在"),
    PRODUCT_ALREADY_EXISTS("PRODUCT_ALREADY_EXISTS", 409, "商品 SKU 已存在"),
    PRODUCT_OFF_SALE("PRODUCT_OFF_SALE", 409, "商品已下架"),
    INSUFFICIENT_STOCK("INSUFFICIENT_STOCK", 409, "商品库存不足"),
    ORDER_NOT_FOUND("ORDER_NOT_FOUND", 404, "订单不存在"),
    INVALID_ORDER_STATUS("INVALID_ORDER_STATUS", 409, "当前订单状态不允许该操作"),
    ORDER_EXPIRED("ORDER_EXPIRED", 409, "订单已超时"),
    QUANTITY_LIMIT_EXCEEDED("QUANTITY_LIMIT_EXCEEDED", 400, "超过单笔最大购买数量限制"),
    PURCHASE_LIMIT_EXCEEDED("PURCHASE_LIMIT_EXCEEDED", 409, "超过该商品单用户累计限购数量"),
    RISK_REJECTED("RISK_REJECTED", 403, "触发风控规则，交易被拒绝"),
    COUPON_INVALID("COUPON_INVALID", 400, "优惠券不存在、已停用或未达使用门槛"),
    COUPON_EXHAUSTED("COUPON_EXHAUSTED", 409, "优惠券已领完或核销次数不足"),
    RPC_CALL_FAILED("RPC_CALL_FAILED", 502, "调用下游风控算价服务失败"),
    INTERNAL_ERROR("INTERNAL_ERROR", 500, "系统内部异常");

    private final String code;
    private final int httpStatus;
    private final String defaultMessage;

    ErrorCode(String code, int httpStatus, String defaultMessage) {
        this.code = code;
        this.httpStatus = httpStatus;
        this.defaultMessage = defaultMessage;
    }
}
