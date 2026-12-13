# 查询订单与越权隔离

查询订单允许已认证买家按分页和状态筛选查看当前账号及所属组织的订单，在无匹配数据时返回明确的空列表，并严格隔离其他用户及其他组织的订单，防止水平越权。

## 子功能

- `order-list-default`：按创建时间倒序分页返回当前买家/当前组织的订单列表。
- `order-list-filter-status`：按指定状态精确过滤订单。
- `order-list-empty`：无匹配数据时返回 HTTP `200` 及空列表 `items: []`、`total: 0`。
- `order-list-tenant-isolation`：阻止其他用户或其他组织（`verify_buyer_2`）通过列表查询、参数篡改或直接按 ID 查询访问 `verify_buyer` 的订单。

## 调用入口（用户/调用方视角）

- 携带买家 Bearer Token（及组织上下文）调用 `GET /api/v1/orders?page=1&size=10`（可选 `&status=<STATUS>`）。
- 携带买家 Bearer Token 调用 `GET /api/v1/orders/{orderId}`。

## 使用 verify-ctl 驱动验证

前提条件：

- `verify-ctl.py doctor` 在 `http://127.0.0.1:18081` 全部通过。
- 基线数据中 `verify_buyer`（组织 A）至少包含 1 条 `PAID` 订单与 1 条 `PENDING_PAYMENT` 订单；`verify_buyer_2`（组织 B）初始订单数为 `0`。

- **默认分页查询**：拉取 `verify_buyer` 第一页订单。执行 `verify-ctl.py req GET "/api/v1/orders?page=1&size=10" --save .verify-evidence/$RUN_ID/query-orders/list.json`。响应状态码为 `200`，`items` 包含两条基线订单且按 `createdAt` 降序排列，`total` 与条目数一致。
- **按状态筛选**：仅查询 `PAID` 状态订单。执行 `verify-ctl.py req GET "/api/v1/orders?page=1&size=10&status=PAID" --save .verify-evidence/$RUN_ID/query-orders/filter-paid.json`。`items` 中所有记录的 `status` 均为 `"PAID"`，不含 `PENDING_PAYMENT` 订单。
- **空结果集验证**：筛选不存在订单的状态（`CANCELLED`）。执行 `verify-ctl.py req GET "/api/v1/orders?page=1&size=10&status=CANCELLED" --save .verify-evidence/$RUN_ID/query-orders/empty.json`。响应状态码为 `200`，`items` 为 `[]`，`total` 为 `0`。
- **跨账号/跨组织越权验证**：切换为另一组织账号 `verify_buyer_2`，尝试通过列表和直接 ID 越权访问 `verify_buyer` 的订单。先执行 `verify-ctl.py login verify_buyer_2`，再依次执行 `verify-ctl.py req GET "/api/v1/orders?page=1&size=10" --save .verify-evidence/$RUN_ID/query-orders/buyer2-list.json` 与 `verify-ctl.py req GET "/api/v1/orders/$BUYER1_ORDER_ID" --save .verify-evidence/$RUN_ID/query-orders/buyer2-direct.json`。列表应返回 `items: []`（不泄露组织 A 订单）；直接按 ID 访问应返回 HTTP `403` 或 `404`（绝不能为 `200`）。

## 注意事项与避坑点

- `page` 参数从 `1` 开始计数（`page=1` 为第一页），不同于 Spring Data 默认的 0 基 `Pageable`；传入 `page=0` 会返回 HTTP `400`。
- `createdAt` 时间戳为 UTC ISO-8601 字符串，校验排序时应按 UTC 而非本机时区比对。
- 调用 `verify-ctl.py login` 切换测试账号/组织会覆盖 `.verify/token` 中的当前缓存；跑完越权用例后如需继续测原账号，记得切回原身份档案。
