# Order Hub 验证流程与模块总览台账

> 本文件随 `.opencode/skills/verify-order-hub/` 提交到 Git，团队成员可在此一站式查看项目按模块划分的全部已沉淀测试流程、最近实测状态与一键重跑口令。
>
> - **想重跑某一个流程**：直接复制下方表格中的「一键重跑口令」（例如 `/verify create-order`）发送到 OpenCode；
> - **想重跑某一个模块**：输入 `/verify 重跑 订单核心模块 下的全部流程`；
> - **想全量回归并巡检漂移**：输入 `/maintain-verification-skill`。

最后更新：`2026-11-29 02:35` ｜ 已沉淀流程：`6` 个 ｜ 已实测通过：`2` 个 ｜ 部分覆盖：`1` 个 ｜ 待实测：`3` 个

---

## 一、按模块划分的验证流程总览

### 模块 1：订单核心模块（涉及服务：`order-service` + `pricing-risk-service`）

| 流程名称 | 配方文档 | 核心覆盖内容 / 接口 | 状态 | 最近实测（时间 / Commit / Run ID） | 一键重跑口令 |
| --- | --- | --- | --- | --- | --- |
| 创建订单（下单、算价风控、幂等） | [create-order.md](./features/create-order.md) | `POST /api/v1/orders`、`GET /api/v1/orders/{orderNo}`；认证拦截、SAVE20 优惠券 RPC 算价、幂等重试、风控/库存/限购/下架拒绝及 DB 核对 | ✅ 已实测通过 | `2026-11-29 01:15` / `73daeec` / `proof3` | `/verify create-order` |
| 取消订单拦截 `VIP_LOCKED` 备注 | [order-cancel-vip-locked.md](./features/order-cancel-vip-locked.md) | `POST /api/v1/orders/{orderNo}/cancel`；含 `VIP_LOCKED` 备注拒绝取消（409 `INVALID_ORDER_STATUS`）且无状态/库存/优惠券/事件副作用 + 正常取消对照组 | ✅ 已实测通过 | `2026-11-29 02:29` / `012673a` / `vip_locked_cancel_20261129` | `/verify order-cancel-vip-locked` |
| 查询订单与跨用户隔离 | [query-orders.md](./features/query-orders.md) | `GET /api/v1/orders`、`GET /api/v1/orders/{orderNo}`；1 基分页、状态筛选、空结果、分页校验、跨用户越权拦截（403）与 404 | 📋 已建配方待实测 | 尚无独立实测记录 | `/verify query-orders` |
| 订单生命周期（支付与取消） | [order-lifecycle.md](./features/order-lifecycle.md) | `POST /api/v1/orders/{orderNo}/pay`、`.../cancel`；待支付→已支付/已取消流转、库存回补、优惠券释放、重复状态拦截（409）与越权拦截 | 📋 已建配方待实测 | 尚无独立实测记录 | `/verify order-lifecycle` |

### 模块 2：商品与库存模块（涉及服务：`order-service`）

| 流程名称 | 配方文档 | 核心覆盖内容 / 接口 | 状态 | 最近实测（时间 / Commit / Run ID） | 一键重跑口令 |
| --- | --- | --- | --- | --- | --- |
| 商品管理与库存调整 | [product-inventory.md](./features/product-inventory.md) | `GET/POST /api/v1/products`、`GET /api/v1/products/{sku}`、`PUT /api/v1/products/{sku}/stock`；目录分页搜索、新建防重、库存增减/零值/超扣拦截与参数校验 | 📋 已建配方待实测 | 尚无独立实测记录 | `/verify product-inventory` |

### 模块 3：异步消息与事件审计模块（涉及服务：`order-service` + RocketMQ）

| 流程名称 | 配方文档 | 核心覆盖内容 / 接口 | 状态 | 最近实测（时间 / Commit / Run ID） | 一键重跑口令 |
| --- | --- | --- | --- | --- | --- |
| 订单事件审计（RocketMQ 闭环） | [order-events.md](./features/order-events.md) | `GET /api/v1/orders/{orderNo}/events` 与 `t_order_event_log`；`ORDER_CREATED`/`ORDER_PAID`/`ORDER_CANCELLED` 发布消费落库、顺序校验与跨用户隔离 | 🟡 部分覆盖 | `2026-11-29 02:29` / `012673a` / `vip_locked_cancel_20261129`（已覆盖创建/取消事件；支付事件与跨用户事件隔离待单独全跑） | `/verify order-events` |

---

## 二、历史实测执行记录（按时间倒序）

> 注：`.verify-evidence/` 默认在 `.gitignore` 中，详细原始证据与 `REPORT.md` 保存在执行该次测试的本机磁盘（或 Jenkins 归档产物）中；团队其他成员可直接点击上方「配方文档」查阅详情并复制口令一键复跑。

| 执行时间 | Run ID | 触发方式 | 涉及模块 | 实测流程与核心摘要 | 测试身份 | Git Commit | 结论 | 本地报告路径 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `2026-11-29 02:26` ~ `02:29` | `vip_locked_cancel_20261129` | `/verify` | 订单核心模块、异步消息与事件审计模块 | 实测 `order-cancel-vip-locked`（11 项用例全通过）：`VIP_LOCKED` 备注取消返回 409 且库存/优惠券/事件无副作用；对照组正常取消并回补库存且消费 `ORDER_CANCELLED` 事件 | `verify_buyer` | `012673a`（dirty） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/vip_locked_cancel_20261129/REPORT.md) |
| `2026-11-29 01:13` ~ `01:15` | `proof3` | `/create-verification-skill` | 订单核心模块、异步消息与事件审计模块 | 自证核心下单链路（7 项用例全通过）：未认证 401 拦截、带 `SAVE20` 优惠券跨服务 RPC 下单（47900 分）、幂等重试防双扣、读回查询、DB 库存/券扣减核对与 `ORDER_CREATED` MQ 消费闭环 | `verify_buyer`（体检 `buyer-1`） | `73daeec`（dirty） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/proof3/REPORT.md) |
