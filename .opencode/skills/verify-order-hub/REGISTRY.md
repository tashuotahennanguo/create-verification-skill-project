# Order Hub 验证流程与模块总览台账

> 本文件随 `.opencode/skills/verify-order-hub/` 提交到 Git，团队成员可在此一站式查看项目按模块划分的全部已沉淀测试流程、最近实测状态与一键重跑口令。
>
> - **想重跑某一个流程**：直接复制下方表格中的「一键重跑口令」（例如 `/verify create-order`）发送到 OpenCode；
> - **想重跑某一个模块**：输入 `/verify 重跑 订单核心模块 下的全部流程`；
> - **想全量回归并巡检漂移**：输入 `/maintain-verification-skill`。

最后更新：`2026-11-29 03:32` ｜ 已沉淀流程：`6` 个 ｜ 已实测通过：`5` 个 ｜ 业务回归：`1` 个 ｜ 部分覆盖：`0` 个 ｜ 待实测：`0` 个

---

## 一、按模块划分的验证流程总览

### 模块 1：订单核心模块（涉及服务：`order-service` + `pricing-risk-service`）

| 流程名称 | 配方文档 | 核心覆盖内容 / 接口 | 状态 | 最近实测（时间 / Commit / Run ID） | 一键重跑口令 |
| --- | --- | --- | --- | --- | --- |
| 创建订单（下单、算价风控、幂等） | [create-order.md](./features/create-order.md) | `POST /api/v1/orders`、`GET /api/v1/orders/{orderNo}`；认证拦截、SAVE20 优惠券 RPC 算价、幂等重试、风控/库存/限购/下架拒绝及 DB 核对 | ✅ 已实测通过 | `2026-11-29 03:32` / `0ad34c2` / `blueprint_20261129_v3` | `/verify create-order` |
| 取消订单拦截 `VIP_LOCKED` 备注 | [order-cancel-vip-locked.md](./features/order-cancel-vip-locked.md) | `POST /api/v1/orders/{orderNo}/cancel`；含 `VIP_LOCKED` 备注拒绝取消（409 `INVALID_ORDER_STATUS`）且无状态/库存/优惠券/事件副作用 + 正常取消对照组 | ❌ 业务回归 | `2026-11-29 03:32` / `0ad34c2` / `blueprint_20261129_v3`（`OrderService.java:180-183` 被注释，取消返回 `200 CANCELLED`） | `/verify order-cancel-vip-locked` |
| 查询订单与跨用户隔离 | [query-orders.md](./features/query-orders.md) | `GET /api/v1/orders`、`GET /api/v1/orders/{orderNo}`；1 基分页、状态筛选、空结果、分页校验、跨用户越权拦截（403）与 404 | ✅ 已实测通过 | `2026-11-29 03:32` / `0ad34c2` / `blueprint_20261129_v3` | `/verify query-orders` |
| 订单生命周期（支付与取消） | [order-lifecycle.md](./features/order-lifecycle.md) | `POST /api/v1/orders/{orderNo}/pay`、`.../cancel`；待支付→已支付/已取消流转、库存回补、优惠券释放、重复状态拦截（409）与越权拦截 | ✅ 已实测通过 | `2026-11-29 02:56` / `8ec439a` / `maint_20261129_life` | `/verify order-lifecycle` |

### 模块 2：商品与库存模块（涉及服务：`order-service`）

| 流程名称 | 配方文档 | 核心覆盖内容 / 接口 | 状态 | 最近实测（时间 / Commit / Run ID） | 一键重跑口令 |
| --- | --- | --- | --- | --- | --- |
| 商品管理与库存调整 | [product-inventory.md](./features/product-inventory.md) | `GET/POST /api/v1/products`、`GET /api/v1/products/{sku}`、`PUT /api/v1/products/{sku}/stock`；目录分页搜索、新建防重、库存增减/零值/超扣拦截与参数校验 | ✅ 已实测通过 | `2026-11-29 02:49` / `8ec439a` / `maint_20261129_qp` | `/verify product-inventory` |

### 模块 3：异步消息与事件审计模块（涉及服务：`order-service` + RocketMQ）

| 流程名称 | 配方文档 | 核心覆盖内容 / 接口 | 状态 | 最近实测（时间 / Commit / Run ID） | 一键重跑口令 |
| --- | --- | --- | --- | --- | --- |
| 订单事件审计（RocketMQ 闭环） | [order-events.md](./features/order-events.md) | `GET /api/v1/orders/{orderNo}/events` 与 `t_order_event_log`；`ORDER_CREATED`/`ORDER_PAID`/`ORDER_CANCELLED` 发布消费落库、顺序校验与跨用户隔离 | ✅ 已实测通过 | `2026-11-29 03:03` / `8ec439a` / `maint_20261129_ev` | `/verify order-events` |

---

## 二、历史实测执行记录（按时间倒序）

> 注：`.verify-evidence/` 默认在 `.gitignore` 中，详细原始证据与 `REPORT.md` 保存在执行该次测试的本机磁盘（或 Jenkins 归档产物）中；团队其他成员可直接点击上方「配方文档」查阅详情并复制口令一键复跑。

| 执行时间 | Run ID | 触发方式 | 涉及模块 | 实测流程与核心摘要 | 测试身份 | Git Commit | 结论 | 本地报告路径 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `2026-11-29 03:29` ~ `03:32` | `blueprint_20261129_v3` | 验证蓝图确认执行 | 订单核心模块、异步消息与事件审计模块 | 按已确认蓝图干净打包实测：`create-order`（12/12 + `ORDER_CREATED` MQ 消费）与 `query-orders`（4/4）全通过；`order-cancel-vip-locked` 捕获真实回归（预期 `409`，实际返回 `200 CANCELLED`，根因 `OrderService.java:180-183` 被注释）；同时修复 `verify-ctl.py` 改为 `mvn clean package` 防旧字节码 | `verify_buyer` / `buyer-1` / `verify_buyer_2` / `blocked-user` | `0ad34c2`（dirty，仅 `.opencode/` 改动） | ❌ 业务回归（16/17 通过，1 项真实回归） | [REPORT.md](../../../.verify-evidence/blueprint_20261129_v3/REPORT.md) |
| `2026-11-29 03:17` ~ `03:21` | `maint_vip_locked_20261129` | `/maintain-verification-skill` | 订单核心模块、异步消息与事件审计模块 | 限定范围巡检 `order-cancel-vip-locked`（37 项断言中 13 项失败）：带 `VIP_LOCKED` 备注订单取消返回 `200 CANCELLED` 而非 `409`，库存回补 `50`、券释放 `100`、产生 `ORDER_CANCELLED`；根因为 `OrderService.java:180-183` 校验被注释（`0ad34c2`） | `verify_buyer` | `0ad34c2`（dirty，其他 Skill 目录未提交） | ❌ 业务回归 | [REPORT.md](../../../.verify-evidence/maint_vip_locked_20261129/REPORT.md) |
| `2026-11-29 03:10` ~ `03:14` | `maint_query_20261129` | `/maintain-verification-skill` | 订单核心模块 | 限定范围巡检：补齐 `features/README.md` 缺失的 `order-cancel-vip-locked.md` 链接；修正 `query-orders.md` 中 `page=0` 命令 `--expect-status 200` → `400`；全新 Schema 实测 `query-orders`（29 项断言全通过） | `buyer-1` + `verify_buyer` | `120f49b`（dirty，仅验证文档修正） | ✅ 通过（文档漂移已修正并复测） | [REPORT.md](../../../.verify-evidence/maint_query_20261129/REPORT.md) |
| `2026-11-29 03:00` ~ `03:03` | `maint_20261129_ev` | `/maintain-verification-skill` | 异步消息与事件审计模块 | 全新 Schema 独立全跑 `order-events`（27 项断言全通过）：创建/支付/取消三类事件均消费落库，事件接口按 `id` 升序且字段完整，跨用户 `403`、未知订单 `404`，日志无错误 | `verify_buyer`（事件越权 `verify_buyer_2`） | `8ec439a`（clean） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/maint_20261129_ev/REPORT.md) |
| `2026-11-29 02:56` ~ `02:59` | `maint_20261129_vip` | `/maintain-verification-skill` | 订单核心模块、异步消息与事件审计模块 | 全新 Schema 独立全跑 `order-cancel-vip-locked`（36 项断言全通过）：`VIP_LOCKED` 备注取消 409 且订单/库存/优惠券/事件无副作用；普通对照单正常取消并消费 `ORDER_CANCELLED` | `verify_buyer` | `8ec439a`（clean） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/maint_20261129_vip/REPORT.md) |
| `2026-11-29 02:53` ~ `02:56` | `maint_20261129_life` | `/maintain-verification-skill` | 订单核心模块、异步消息与事件审计模块 | 全新 Schema 独立全跑 `order-lifecycle`（42 项断言全通过）：支付保持库存/券不变；取消回补库存并释放券；重复/越权/未知订单拦截；`ORDER_PAID`/`ORDER_CANCELLED` 落库 | `verify_buyer` | `8ec439a`（clean） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/maint_20261129_life/REPORT.md) |
| `2026-11-29 02:49` ~ `02:53` | `maint_20261129_ce` | `/maintain-verification-skill` | 订单核心模块、异步消息与事件审计模块 | 全跑 `create-order`（认证/幂等/风控/优惠券/库存/限购/下架/日志）并组合验证 `order-events`；所有下单与事件断言通过（临时驱动脚本 6 项表格解析误报已复核原始证据修正） | `verify_buyer`（风控对照 `blocked-user`，事件越权 `verify_buyer_2`） | `8ec439a`（clean） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/maint_20261129_ce/REPORT.md) |
| `2026-11-29 02:46` ~ `02:49` | `maint_20261129_qp` | `/maintain-verification-skill` | 订单核心模块、商品与库存模块 | 全跑 `query-orders`（分页/筛选/空结果/越权/404）与 `product-inventory`（目录/搜索/详情/新建/防重/库存增减/校验）；全部通过（1 项 DB 表格格式断言复核修正） | `buyer-1` + `verify_buyer`（商品接口 `--no-auth`） | `8ec439a`（clean） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/maint_20261129_qp/REPORT.md) |
| `2026-11-29 02:26` ~ `02:29` | `vip_locked_cancel_20261129` | `/verify` | 订单核心模块、异步消息与事件审计模块 | 实测 `order-cancel-vip-locked`（11 项用例全通过）：`VIP_LOCKED` 备注取消返回 409 且库存/优惠券/事件无副作用；对照组正常取消并回补库存且消费 `ORDER_CANCELLED` 事件 | `verify_buyer` | `012673a`（dirty） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/vip_locked_cancel_20261129/REPORT.md) |
| `2026-11-29 01:13` ~ `01:15` | `proof3` | `/create-verification-skill` | 订单核心模块、异步消息与事件审计模块 | 自证核心下单链路（7 项用例全通过）：未认证 401 拦截、带 `SAVE20` 优惠券跨服务 RPC 下单（47900 分）、幂等重试防双扣、读回查询、DB 库存/券扣减核对与 `ORDER_CREATED` MQ 消费闭环 | `verify_buyer`（体检 `buyer-1`） | `73daeec`（dirty） | ✅ 通过 | [REPORT.md](../../../.verify-evidence/proof3/REPORT.md) |
