# 取消订单时拦截 VIP_LOCKED 备注

买家取消一笔 `PENDING_PAYMENT` 订单时，如果订单备注 `remark` 中包含 `VIP_LOCKED`，接口必须拒绝取消并返回 HTTP `409` + 业务码 `INVALID_ORDER_STATUS`。被拦截后订单保持 `PENDING_PAYMENT`，库存不回补、优惠券不释放、也不会产生 `ORDER_CANCELLED` 事件；不含该标记的普通订单仍可正常取消。

## 子功能

- `order-cancel-vip-locked-block`：备注包含 `VIP_LOCKED` 时取消返回 HTTP `409` + `INVALID_ORDER_STATUS`，错误信息包含 `VIP_LOCKED`。
- `order-cancel-vip-locked-no-side-effects`：拦截后订单仍为 `PENDING_PAYMENT`，库存与优惠券数量保持创建后的值，事件日志中只有 `ORDER_CREATED`。
- `order-cancel-vip-locked-normal-control`：同一次运行中创建的不含标记订单仍可正常取消，库存回补、优惠券释放并产生 `ORDER_CANCELLED` 事件，证明新校验没有误伤正常路径。
- `order-cancel-vip-locked-readback`：通过订单详情与只读 SQL 双重读回，证明状态、备注、库存、优惠券与事件行均未被取消动作修改。

## 调用入口（用户/调用方视角）

- 创建订单：`POST /api/v1/orders`，请求体可带 `remark`（例如 `"客户要求保留 VIP_LOCKED 禁止取消"`）。
- 取消订单：`POST /api/v1/orders/{orderNo}/cancel`。
- 读回订单：`GET /api/v1/orders/{orderNo}`。
- 读取事件：`GET /api/v1/orders/{orderNo}/events`。

## 使用 verify-ctl 驱动验证

前提条件：

- 已针对全新 run 执行 `launch`，`order-service`（`127.0.0.1:18080`）与 `pricing-risk-service`（`127.0.0.1:18082`）就绪，`doctor` 全部通过。
- `SKU-1001` 库存为 `50`，`SAVE20` 剩余 `100`，且本次运行尚未消费库存或优惠券。
- 使用默认测试身份 `verify_buyer`。
- `$CTL` 指向 `.opencode/skills/verify-order-hub/scripts/verify-ctl.py`，且在仓库根目录执行。

- **记录基线。** 执行 `python $CTL db-query "SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20';" --save order-cancel-vip-locked/baseline-db.txt`。结果应为 `SKU-1001` 库存 `50`、`SAVE20` 剩余 `100`。
- **创建带锁定备注的订单。** 执行 `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-vip-locked-{run_id}" --save order-cancel-vip-locked/create-locked.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1 --field couponCode=SAVE20 --field "remark=客户要求保留 VIP_LOCKED 禁止取消"`。响应为 HTTP `201`，`data.status` 为 `PENDING_PAYMENT`，`data.remark` 包含 `VIP_LOCKED`；`SKU-1001` 库存降为 `49`，`SAVE20` 降为 `99`。创建响应中的 `data.orderNo` 会成为后续 `{order_no}`。
- **尝试取消，必须被拦截。** 执行 `python $CTL req --user verify_buyer --expect-status 409 --save order-cancel-vip-locked/cancel-blocked.json POST "/api/v1/orders/{order_no}/cancel"`。响应为 HTTP `409`，`code` 为 `INVALID_ORDER_STATUS`，`message` 包含 `VIP_LOCKED`。
- **读回订单详情。** 执行 `python $CTL req --user verify_buyer --expect-status 200 --save order-cancel-vip-locked/readback-locked.json GET "/api/v1/orders/{order_no}"`。`data.status` 仍为 `PENDING_PAYMENT`，`data.remark` 与创建时一致。
- **核对数据库与事件副作用。** 执行 `python $CTL db-query "SELECT order_no, status, remark FROM t_order WHERE order_no='{order_no}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT code, remaining_count FROM t_coupon WHERE code='SAVE20'; SELECT event_type, COUNT(*) AS cnt FROM t_order_event_log WHERE order_no='{order_no}' GROUP BY event_type;" --save order-cancel-vip-locked/locked-db.txt`。订单状态为 `PENDING_PAYMENT`，`SKU-1001` 库存仍为 `49`，`SAVE20` 仍为 `99`，事件只有 `ORDER_CREATED`（`cnt=1`），不存在 `ORDER_CANCELLED`。
- **核对事件接口。** 执行 `python $CTL req --user verify_buyer --expect-status 200 --save order-cancel-vip-locked/locked-events.json GET "/api/v1/orders/{order_no}/events"`。事件列表中只有 `ORDER_CREATED`，没有 `ORDER_CANCELLED`。
- **创建普通对照订单。** 执行 `python $CTL req --user verify_buyer --expect-status 201 -H "Idempotency-Key: verify-vip-control-{run_id}" --save order-cancel-vip-locked/create-control.json POST /api/v1/orders --field sku=SKU-1001 --field quantity=1`。响应为 HTTP `201`、`PENDING_PAYMENT`，`SKU-1001` 库存降为 `48`；该订单不带优惠券，`SAVE20` 保持 `99`。响应中的新 `data.orderNo` 覆盖 `{order_no}`。
- **正常取消对照订单。** 执行 `python $CTL req --user verify_buyer --expect-status 200 --save order-cancel-vip-locked/cancel-control.json POST "/api/v1/orders/{order_no}/cancel"`。响应为 HTTP `200`，`data.status` 为 `CANCELLED`。
- **核对对照订单副作用。** 执行 `python $CTL db-query "SELECT order_no, status FROM t_order WHERE order_no='{order_no}'; SELECT sku, stock FROM t_product WHERE sku='SKU-1001'; SELECT event_type, COUNT(*) AS cnt FROM t_order_event_log WHERE order_no='{order_no}' GROUP BY event_type;" --save order-cancel-vip-locked/control-db.txt`。状态为 `CANCELLED`，库存回补到 `49`，事件包含 `ORDER_CREATED` 与 `ORDER_CANCELLED`。
- **证明取消事件已投递。** 执行 `python $CTL wait-event --event-type ORDER_CANCELLED --timeout 20 --save order-cancel-vip-locked/cancelled-event.json`。匹配事件的 `orderNo` 为对照订单号（`VIP_LOCKED` 订单从未取消）。
- **采集干净日志。** 执行 `python $CTL logs --app order --tail 200 --check-clean --save order-cancel-vip-locked/app-log-clean.txt`。日志切片不得出现 `ERROR`、`Exception`、`Caused by:`。

## 注意事项与避坑点

- 校验发生在订单归属与存在性检查之后：非本人订单仍返回 `403 FORBIDDEN`，不存在的订单仍返回 `404 ORDER_NOT_FOUND`，不要把它们误判成 `409`。
- 判定规则是备注内容的**区分大小写的子串包含**，`VIP_LOCKED` 前后可以带其他文字；`vip_locked` 或 `VIP-LOCKED` 不触发拦截。
- 该校验只作用于取消；同一笔带标记的订单仍可按正常业务支付，本次配方不改变支付路径。
- `{order_no}` 会在每次 `POST /api/v1/orders` 成功后被覆盖。若需要同时引用锁定订单和对照订单，先执行 `python $CTL json-get order-cancel-vip-locked/create-locked.json response.body.data.orderNo` 记录锁定订单号。
- 被拦截的取消属于业务拒绝，不应在应用日志中留下 `ERROR` 堆栈；若 `--check-clean` 失败，先判断是否为业务异常被误打成 ERROR 的真实缺陷。
- 若本配方在其它功能之后执行，`SKU-1001` 与 `SAVE20` 的基线已经不是 `50`/`100`，必须以 `baseline-db.txt` 的实际值为准做增减断言，不要硬编码基线。
