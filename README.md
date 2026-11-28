# Order Hub — Spring Boot 多模块微服务验证实验项目

本项目是一个贴近国内公司真实技术栈的 **Java 21 + Spring Boot 3.2.2** 多模块微服务示例，集成了 **MyBatis-Plus + MySQL + Nacos + RocketMQ + OpenFeign RPC**，并已内置 OpenCode 的 `create-verification-skill` 与 `maintain-verification-skill`，方便你直接体验“让 AI 自动为 Spring Boot 微服务生成端到端验证 Skill 并跑通自证”的完整闭环。

---

## 模块架构

```text
order-hub-parent
├── order-common/              # 公共模块：统一响应 Result<T>、ErrorCode、BizException、RPC 请求/响应 DTO
├── pricing-risk-service/      # 模拟第三方/下游微服务（端口 8082 / verify 18082）
│                              #   - 注册到 Nacos (pricing-risk-service)
│                              #   - 提供风控校验、优惠券核销算价、取消退券等内部 RPC 接口
└── order-service/             # 核心订单与库存微服务（端口 8080 / verify 18080）
                               #   - 经典 Controller -> Service -> Mapper(+XML) 三层结构
                               #   - OpenFeign + Nacos 服务发现调用 pricing-risk-service
                               #   - MySQL 乐观扣减库存 + 幂等下单 + 跨用户权限隔离
                               #   - RocketMQ Producer 发送订单事件，Consumer 消费并写入 t_order_event_log 审计表
                               #   - Nacos 配置中心动态读取规则参数（order-hub.rules.*）
```

### 核心业务链路（下单 `POST /api/v1/orders`）

1. 鉴权拦截器校验 `Authorization: Bearer demo-token-<userId>` 或 `X-User-Id`；
2. 幂等校验（`Idempotency-Key` + `userId`）；
3. 查商品表 `t_product` 校验上下架与单笔数量上限（支持 Nacos 动态配置）；
4. **RPC 调用 `pricing-risk-service`** (`POST /internal/rpc/risk/check`) 做黑名单与大额风控校验；
5. **RPC 调用 `pricing-risk-service`** (`POST /internal/rpc/pricing/calculate`) 校验并核销优惠券（扣减 `t_coupon.remaining_count`）；
6. MySQL 乐观锁扣减 `t_product.stock` 并插入 `t_order`（库存不足时自动 RPC 补偿退券）；
7. 事务提交后通过 **RocketMQ** 发送 `ORDER_CREATED` 消息至 `order-events-topic`；
8. `OrderEventConsumer` 异步消费消息并落库 `t_order_event_log`（可通过 `GET /api/v1/orders/{orderNo}/events` 查询轨迹）。

---

## 本地启动前准备

### 1. 初始化 MySQL 数据库

确保本机 MySQL 8 已启动，执行建表与种子数据脚本：

```bash
mysql -h 127.0.0.1 -P 3306 -u root -p < sql/init.sql
```

> 默认连接信息可在环境变量中覆盖：`MYSQL_HOST`（默认 `127.0.0.1`）、`MYSQL_PORT`（`3306`）、`MYSQL_DB`（`order_hub`）、`MYSQL_USER`（`root`）、`MYSQL_PASSWORD`（`root`）。

### 2. 确保 Nacos 与 RocketMQ 已启动

- **Nacos**：默认 `127.0.0.1:8848`（可通过 `NACOS_SERVER_ADDR`、`NACOS_USERNAME`、`NACOS_PASSWORD` 覆盖）
- **RocketMQ NameServer + Broker**：默认 `127.0.0.1:9876`（可通过 `ROCKETMQ_NAME_SERVER` 覆盖；需保证 Broker 开启自动创建 Topic 或提前创建 `order-events-topic`）

### 3. 编译打包

```bash
mvn clean package -DskipTests
```

### 4. 启动两个微服务

**模式 A：常规联调模式（通过 Nacos 服务发现互相调用）**

```bash
# 终端 1：启动下游风控算价服务 (8082)
java -jar pricing-risk-service/target/pricing-risk-service-1.0.0-SNAPSHOT.jar

# 终端 2：启动核心订单服务 (8080)
java -jar order-service/target/order-service-1.0.0-SNAPSHOT.jar
```

**模式 B：隔离验证模式（`verify` Profile：独立端口 18082/18080，不向 Nacos 注册，直连隔离 RPC）**

```bash
java -jar pricing-risk-service/target/pricing-risk-service-1.0.0-SNAPSHOT.jar --spring.profiles.active=verify
java -jar order-service/target/order-service-1.0.0-SNAPSHOT.jar --spring.profiles.active=verify
```

---

## 核心 API 一览

| 模块 | 接口 | 说明 |
| --- | --- | --- |
| 商品 | `GET /api/v1/products?keyword=&page=1&size=10` | 分页/关键字查商品 |
| 商品 | `GET /api/v1/products/{sku}` | 查商品详情与实时库存 |
| 商品 | `POST /api/v1/products` | 新增商品 |
| 商品 | `PUT /api/v1/products/{sku}/stock` | 调整库存 |
| 订单（需鉴权） | `POST /api/v1/orders` | 下单（支持 `Idempotency-Key`、`couponCode`、触发 RPC + MQ） |
| 订单（需鉴权） | `GET /api/v1/orders?status=&page=1&size=10` | 查本人订单列表（1-indexed） |
| 订单（需鉴权） | `GET /api/v1/orders/{orderNo}` | 查订单详情（跨用户返回 403） |
| 订单（需鉴权） | `POST /api/v1/orders/{orderNo}/pay` | 模拟支付（发 MQ `ORDER_PAID`） |
| 订单（需鉴权） | `POST /api/v1/orders/{orderNo}/cancel` | 取消订单（回补库存 + RPC 退券 + 发 MQ `ORDER_CANCELLED`） |
| 审计（需鉴权） | `GET /api/v1/orders/{orderNo}/events` | 查询 RocketMQ 消费落库审计记录 |
| 系统 | `GET /api/v1/system/config` | 查看 Nacos 动态配置与 RPC 路由模式 |
| 探针 | `GET /actuator/health` & `/actuator/info` | 服务与 MySQL 健康检查（8080 & 8082 均开放） |

---

## 立即用 OpenCode 试用 `/create-verification-skill`

本仓库的 `.opencode/` 目录下已经内置了迁移好的技能与斜杠命令。直接在本项目根目录启动 OpenCode：

```bash
cd "D:\Code Project\create-verification-skill-project"
opencode
```

在 OpenCode 中输入：

```text
/create-verification-skill
```

观察 OpenCode 如何：
1. 自动识别多模块 Spring Boot 结构、`pricing-risk-service` RPC 依赖、Nacos、RocketMQ 与 MySQL；
2. 生成 `.opencode/skills/verify-order-hub/`（含 `SKILL.md`、控制脚本和 `features/` 功能地图）；
3. 实际启动服务、执行 Doctor 检查、走通真实下单/RPC/DB/MQ 证据采集、按 PID 安全清理并保留证据！
