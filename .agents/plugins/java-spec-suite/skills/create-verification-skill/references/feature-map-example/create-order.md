# 创建订单

创建订单允许已认证买家针对有库存的 SKU 下单，原子扣减可用库存，在重复提交时通过幂等键防止重复下单与重复扣库，并在未认证或库存不足时安全拒绝且不污染数据。

## 子功能

- `order-create-happy`：正常创建 `PENDING_PAYMENT` 状态订单，并正确扣减可用库存。
- `order-create-idempotent`：使用相同 `Idempotency-Key` 重试时返回同一订单 ID，不重复建单、不重复扣库。
- `order-create-insufficient-stock`：库存不足时返回 HTTP `409` 与错误码 `INSUFFICIENT_STOCK`，库存保持不变。
- `order-create-unauthenticated`：缺少 `Authorization` 请求头时返回 HTTP `401`，不插入订单记录。

## 调用入口（用户/调用方视角）

- 携带有效买家 Bearer Token、目标组织头（如适用）与 `Idempotency-Key`，调用 `POST /api/v1/orders`。
- 调用 `GET /api/v1/orders/{orderId}` 读回刚创建的订单详情。

## 使用 verify-ctl 驱动验证

前提条件：

- `verify-ctl.py doctor` 在 `http://127.0.0.1:18081` 全部通过，且使用干净的 `verify` 数据库。
- `SKU-1001` 存在，基线 `available_stock = 50`，`unit_price_cents = 1990`。
- 已通过 `verify-ctl.py login verify_buyer` 加载指定账号与组织的认证凭据。

- **未认证拦截检查**：不带 Token 提交下单请求。执行 `verify-ctl.py req --no-auth POST /api/v1/orders '{"sku":"SKU-1001","quantity":1}' --save .verify-evidence/$RUN_ID/create-order/unauthenticated.json`。响应状态码应为 `401`，且 `orders` 表未新增任何记录。
- **正常下单**：购买 2 件 `SKU-1001`。执行 `verify-ctl.py req POST /api/v1/orders '{"sku":"SKU-1001","quantity":2}' -H "Idempotency-Key: verify-$RUN_ID-001" --save .verify-evidence/$RUN_ID/create-order/create.json`。响应状态码为 `201`，响应体包含 `orderId`、`status: "PENDING_PAYMENT"` 且 `totalAmountCents: 3980`。
- **幂等重试校验**：使用完全相同的 `Idempotency-Key: verify-$RUN_ID-001` 再次提交。执行 `verify-ctl.py req POST /api/v1/orders '{"sku":"SKU-1001","quantity":2}' -H "Idempotency-Key: verify-$RUN_ID-001" --save .verify-evidence/$RUN_ID/create-order/retry.json`。响应返回与首次完全一致的 `orderId`，且不产生第二条订单。
- **读回接口确认持久化**：通过公开查询接口读取订单。执行 `verify-ctl.py req GET "/api/v1/orders/$ORDER_ID" --save .verify-evidence/$RUN_ID/create-order/readback.json`。响应状态码为 `200`，`sku` 为 `SKU-1001`，`quantity` 为 `2`，`status` 为 `PENDING_PAYMENT`。
- **数据库副作用核对**：只读查询数据库已提交记录。执行 `verify-ctl.py db-query "SELECT status, quantity, total_amount_cents FROM orders WHERE id='$ORDER_ID'; SELECT available_stock FROM inventory WHERE sku='SKU-1001';" --save .verify-evidence/$RUN_ID/create-order/db-check.txt`。订单行字段完全吻合，且 `available_stock` 为 `48`（不是被双扣后的 `46`）。
- **库存不足拒绝**：尝试下单 `999` 件。执行 `verify-ctl.py req POST /api/v1/orders '{"sku":"SKU-1001","quantity":999}' -H "Idempotency-Key: verify-$RUN_ID-002" --save .verify-evidence/$RUN_ID/create-order/insufficient.json`。响应状态码为 `409`，`error.code` 为 `INSUFFICIENT_STOCK`，且 `available_stock` 仍为 `48`。
- **日志洁净度取证**：截取本步执行窗口的应用日志。执行 `verify-ctl.py logs --since "$STEP_START" --save .verify-evidence/$RUN_ID/create-order/app.log`。期间无预期外 `ERROR` 或未捕获异常堆栈。

## 注意事项与避坑点

- `Idempotency-Key` 在 Redis 中缓存 24 小时；若未重置 Redis 而复用写死的 key，会命中历史缓存。务必在 key 中嵌入 `$RUN_ID`。
- 金额字段以整数“分”为单位序列化（`totalAmountCents`），不是小数字符串。
- 不能仅凭 `POST` 返回 `201` 就判定成功——错误的 `@Transactional` 边界可能导致接口返回 `201` 但库存扣减未提交，因此必须同时执行读回 `GET` 与只读查库。
- 若后续涉及支付回调且 `verify` Profile 下外部支付网关被 Stub 替代，必须在中文验收报告 `REPORT.md` 中如实披露该边界。
