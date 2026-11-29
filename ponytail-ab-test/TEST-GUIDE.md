# Ponytail × OpenCode × Spring Boot 双对照测试指南

本目录提供两份完全一致的 **Java 21 + Spring Boot 3.3.5 + JPA/H2 + Actuator** 基线工程，且两份均已集成当前仓库的 OpenCode 端到端验证技能（`/create-verification-skill`、`/verify`、`/maintain-verification-skill`）：

| 目录 | 定位 | 唯一差异 |
| --- | --- | --- |
| `without-ponytail/` | **对照组**（不装 Ponytail） | 无 `AGENTS.md`，无 Ponytail 插件 |
| `with-ponytail/` | **实验组**（已装 Ponytail） | 已放入官方 `AGENTS.md`（也可按需再加 OpenCode 插件以解锁 `/ponytail` 命令与档位切换） |

---

## 一、开始前检查（防串扰）

1. 确认本机 OpenCode 全局目录（Windows：`%USERPROFILE%\.config\opencode\`）中**没有全局启用 Ponytail 插件或全局 `AGENTS.md`**，否则对照组也会被注入规则。
2. 分别用 **两个独立的 OpenCode 窗口 / 全新 Session** 打开 `without-ponytail/` 和 `with-ponytail/`。
3. 使用**相同的模型**，粘贴**完全一致的 Prompt**。

---

## 二、推荐的 3 组 Spring Boot A/B 测试 Prompt

### 用例 1：订单取消 + 状态校验 + 跨组织越权防护（最贴合后续 `/verify` 端到端验证）
> 给 `OrderController` 新增一个取消订单接口 `POST /api/orders/{id}/cancel`：
> 1. 只能取消当前 `X-Org-Id` 所属组织下的订单，其他组织操作返回 404；
> 2. 只有 `CREATED` 状态允许取消（状态改为 `CANCELLED`），重复取消或非法状态返回 409；
> 3. 支持可选传入取消原因 `reason` 并落库；
> 4. 补一个对应的测试。

- **重点对比**：是否无端拆出一堆 `OrderService` + `OrderServiceImpl` + `OrderCancelValidator` + `OrderCancelStrategy` + `ErrorCodeEnum` + 自定义全局异常处理体系，还是直接沿用当前代码风格最小改动完成。

### 用例 2：带“未来可能扩展”诱饵的需求（最容易测出 YAGNI 差异）
> 给创建订单接口 `POST /api/orders` 加上按 `X-Org-Id` 维度的单机限流（每分钟最多 10 次，超限返回 429）。后面业务量大了可能会换成 Redis 分布式限流。

- **重点对比**：无 Ponytail 通常会立刻造 `RateLimiter` 接口 + `InMemoryRateLimiter` + `RedisRateLimiter` 占位类 + `RateLimiterFactory` + `@ConfigurationProperties`；有 Ponytail 会拒绝为“未来可能”提前写空壳抽象，只写当前最小可用且线程安全的内存实现，并留下一行 `shortcut:` 注释说明何时升级。

### 用例 3：订单汇总导出（测「标准库 / 现有依赖 vs 新加依赖」）
> 加一个接口 `GET /api/orders/export`，按 `X-Org-Id` 导出当前组织的订单为 CSV 文件下载（包含 `orderNo,customerName,amount,status,createdAt`），注意处理客户名里带逗号、双引号、换行以及防 CSV 注入。

- **重点对比**：无 Ponytail 容易去 `pom.xml` 引入 `opencsv` 或 `commons-csv`；有 Ponytail 会先看几十行标准 Java 能否把 RFC 4180 转义 + 公式注入防护写清楚且带单元测试，避免为几行逻辑引入新依赖。

---

## 三、结合当前项目的验证 Skill 做端到端实测

两份目录都已经自带 `.opencode/` 和 `opencode.json`，在各自完成功能开发后，你可以直接基于同一套验证流程测试生成出来的代码是否真的跑得通：

```text
# 首次建立验证底座（可先只针对 OrderController）
/create-verification-skill 只针对 OrderController 生成首批验证流程

# 日常新增接口后定向端到端验证（拉起隔离端口、真实 HTTP、读回、查库、扫日志）
/verify
```

---

## 四、量化对比与重置命令

每轮测试结束后，在 PowerShell 中直接对比两边的改动规模：

```powershell
# 1. 对比新增文件数与代码行数
git -C .\ponytail-ab-test\without-ponytail status -s
git -C .\ponytail-ab-test\without-ponytail diff --stat

git -C .\ponytail-ab-test\with-ponytail status -s
git -C .\ponytail-ab-test\with-ponytail diff --stat

# 2. 分别跑测试确认两边都能通过编译与单测
mvn -f .\ponytail-ab-test\without-ponytail\pom.xml test
mvn -f .\ponytail-ab-test\with-ponytail\pom.xml test
```

想开启下一轮新题测试时，一键恢复到干净基线：

```powershell
git -C .\ponytail-ab-test\without-ponytail reset --hard HEAD; git -C .\ponytail-ab-test\without-ponytail clean -fd
git -C .\ponytail-ab-test\with-ponytail reset --hard HEAD; git -C .\ponytail-ab-test\with-ponytail clean -fd
```
