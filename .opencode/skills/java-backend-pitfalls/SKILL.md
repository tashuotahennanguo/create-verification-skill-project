---
name: java-backend-pitfalls
description: "Java 后端共享排雷规则库（同时供 java-coder 交付前自检与 java-reviewer 审查引用）。为每条高频线上故障源分配唯一规则 ID（TX/SQL/CONC/SEC/JAVA），覆盖 Spring 事务、MyBatis/SQL、并发幂等与第三方容错降级、接口安全及性能/基础正确性。"
license: MIT
compatibility: opencode
metadata:
  category: java-quality
---

# Java 后端共享排雷规则库

本规则库由 **`java-coder`（交付前自检）** 与 **`java-reviewer`（Checker/Judge 审计）** 共同使用。按本次代码改动实际触及的层级激活对应分区，未触及的分区直接跳过；Reviewer 产出问题时在 `ruleRef` 中引用精确规则 ID（如 `PITFALL-TX-02`）。

> 去 AI 味与过度设计审计统一参照 `java-anti-slop`（`SLOP-01..06`），此处不再重复罗列。

## 1. Spring 事务陷阱（触及 `@Transactional` 或写库 Service 时必查）

- **`PITFALL-TX-01` 代理失效**：同类内部 `this.method()` 调用导致 `@Transactional` 失效；或注解写在 `private` / `final` / `static` 方法上。
- **`PITFALL-TX-02` 回滚不全**：默认 `@Transactional` 仅对 `RuntimeException` 回滚，检查是否显式标注 `rollbackFor = Exception.class`；检查方法内是否 `catch` 异常后未重新抛出导致事务静默提交。
- **`PITFALL-TX-03` 长事务与连接池耗尽**：在事务内执行远程 OpenFeign RPC、HTTP 调用、发 RocketMQ 或大循环操作；检查是否可将只读调用移出事务或已明确记录为既有模式与补偿方案。
- **`PITFALL-TX-04` 事务提交前发事件**：在数据库事务尚未提交时发送 MQ 或异步通知，导致消费者查不到新数据或回滚产生幽灵消息（必须使用 `TransactionSynchronizationManager` 的 `afterCommit` 回调）。

## 2. MyBatis / SQL 与数据一致性（触及 Mapper / XML / DDL 时必查）

- **`PITFALL-SQL-01` SQL 注入**：XML 或注解 SQL 中使用 `${}` 拼接任何外部输入或排序字段（必须使用 `#{}` 或严格白名单映射）。
- **`PITFALL-SQL-02` 并发更新与超卖**：先 `select` 查库存/状态再在 Java 层判断后 `update`（存在并发竞态）；写状态流转、库存扣减或幂等退券必须采用带条件 `WHERE` 的原子更新或行锁 `FOR UPDATE` 并检查影响行数。
- **`PITFALL-SQL-03` 性能隐患**：循环内调用 Mapper 查询/更新（N+1 问题）；大表查询缺少命中索引的 `WHERE` 条件；未限制分页上限导致深分页/OOM；`SELECT *` 拉取无用大字段。
- **`PITFALL-SQL-04` 空集合 `IN ()` 语法炸弹**：动态 SQL `<foreach>` 前未判断集合非空，传入空集合导致 SQL 语法报错。

## 3. 并发、幂等与分布式/第三方容错（触及状态机 / RPC / 第三方调用 / MQ / 缓存时必查）

- **`PITFALL-CONC-01` 幂等缺失**：创建类写接口、退券/补偿接口、回调接口、MQ 消费者重复投递时是否会产生重复订单/重复扣款/重复回补（检查唯一索引或状态机条件更新幂等保护）。
- **`PITFALL-CONC-02` 部分成功缺补偿**：跨服务调用（如先调 RPC 核销券再扣本地库存/写库）在后一步抛异常或超时响应丢失时，前一步是否有可靠补偿；且确定性业务拒绝路径不得误触发补偿。
- **`PITFALL-CONC-03` 共享可变状态与内存态并发竞态**：Spring 默认单例 Bean（Controller / Service / Component）中声明可变成员变量导致跨请求串数据；非线程安全对象（如 `SimpleDateFormat`）被共享；并发容器（如 `ConcurrentHashMap`）上的 `check-then-act` 非原子复合操作（如先 `containsKey`/`get` 再 `put`，应改用 `computeIfAbsent`/`putIfAbsent`）；非线程安全的延迟初始化；多把锁嵌套获取顺序不一致导致死锁。
- **`PITFALL-CONC-04` 缓存一致性**：先更新 DB 还是先删缓存、事务未提交就删缓存、缓存穿透/空值处理不当。
- **`PITFALL-CONC-05` 第三方依赖超时、隔离与弱依赖降级**：调用外部/第三方系统（HTTP / OpenFeign / SDK）必须显式配置连接与读取超时（防止慢响应占满 Tomcat 线程拖垮存量接口）；必须明确强/弱依赖——非核心弱依赖（通知、埋点、营销、辅助校验等）故障时须 `try-catch` 兜底降级并记录告警日志，绝不阻断本系统现有主流程；非幂等写调用禁止自动重试，重试必须限次并考虑慢依赖熔断/线程池隔离。

## 4. 接口安全、权限与入参边界（触及 Controller / Interceptor 时必查）

- **`PITFALL-SEC-01` 水平越权（IDOR）**：按 `orderNo` / `id` 查询或操作资源时，是否强制校验 `record.getUserId().equals(currentUserId)`；是否信任了前端传入的 `userId` 而非 `UserContext`。
- **`PITFALL-SEC-02` 入参校验漏洞**：Controller 缺少 `@Valid` 导致 DTO 上的 JSR-303 注解未生效；字符串未 `trim` 导致空白字符绕过校验；数值未限制上下界（如负数、超大分页）。
- **`PITFALL-SEC-03` 敏感信息泄露**：日志中明文打印 Token、密码、密钥或完整敏感个人信息；异常堆栈直接透出到接口响应体。

## 5. Java 基础正确性与性能稳定性（所有 Java 改动必查）

- **`PITFALL-JAVA-01` 空指针、`Optional`/Stream 与数值溢出**：包装类型 `Long`/`Integer` 拆箱 NPE 或用 `==` 比较（超出 `-128~127` 失效，应使用 `Objects.equals`）；金额相乘/相加未使用 `Math.multiplyExact` / `Math.addExact` 或 `BigDecimal` 导致溢出/精度丢失；`SUM` 聚合未用 `COALESCE` 或 Java 未判 null；`Collectors.toMap` 未处理重复 key 或 null value；`Optional.get()` / `stream().findFirst().get()` 未判空直接取值（应使用 `orElse`/`orElseThrow`）；对可能为 `null` 的集合直接调用 `.stream()`。
- **`PITFALL-JAVA-02` 资源泄漏**：`InputStream` / `Connection` / `Cursor` 未使用 `try-with-resources`。
- **`PITFALL-JAVA-03` 异常吞噬、过宽捕获与 `finally` 掩盖异常**：捕获异常后静默返回 `null` / 默认值，或在转为 `BizException` 时未记录 `log.error(..., ex)` 也不保留 `cause` 导致线上无法排障（注：经明确设计的弱依赖降级必须记录 `log.warn/error` 与告警上下文，不得静默吞掉）；禁止无差别捕获 `Throwable`/`Error` 误吞 `OutOfMemoryError` 等 JVM 致命错误；禁止在 `finally` 块中 `return` 或抛出未包裹异常掩盖主流程原始异常。
- **`PITFALL-JAVA-04` 批量无界、线程池滥用与循环内重复构造（性能与稳定性）**：批量查询、导入、导出或批量写库必须显式限制单次条数上限或分批处理，严禁将无界大集合一次性加载进内存引发 OOM；严禁使用 `Executors.newFixedThreadPool` / `newCachedThreadPool`（无界队列或无界线程风险），异步/并发任务须使用显式有界队列与拒绝策略的隔离线程池（`@Async` 须指定独立 Executor，避免拖垮默认线程池）；禁止在循环体内重复执行 `Pattern.compile(...)` 或 `new ObjectMapper()` 等高开销对象构造（应提取为 `static final` 常量或复用注入单例）。
- **`PITFALL-JAVA-05` 布尔字段命名序列化陷阱**：DTO / VO / RPC 契约中使用基本类型 `boolean isXxx` 易导致 Lombok 与 Jackson 生成 getter 及 JSON 字段名丢失 `is` 前缀，引发跨服务或前后端字段错位（布尔契约字段统一使用包装类型 `Boolean` 且不带 `is` 前缀，或显式标注 `@JsonProperty` 锁定序列化名）。
