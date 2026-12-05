---
name: java-backend-pitfalls
description: "Java 后端专属排雷规则库（供 java-reviewer 在 Checker/Judge 阶段按改动层按需核查）。覆盖 Spring 事务、MyBatis/SQL、并发幂等与 RPC/MQ、接口鉴权安全、集合与异常处理五大高频线上故障源。"
license: MIT
compatibility: opencode
metadata:
  category: java-review
---

# Java 后端专属排雷规则库

按本次 `git diff` 实际触及的代码特征激活对应分区检查，不触及的分区跳过。

## 1. Spring 事务陷阱（触及 `@Transactional` 或写库 Service 时必查）

- **代理失效**：同类内部 `this.method()` 调用导致 `@Transactional` 失效；修饰在 `private` / `final` / `static` 方法上。
- **回滚不全**：默认 `@Transactional` 仅对 `RuntimeException` 回滚，检查是否标注 `rollbackFor = Exception.class`；检查方法内是否 `catch` 异常后未重新抛出导致事务静默提交。
- **长事务与连接池耗尽**：在事务内执行远程 OpenFeign RPC、HTTP 调用、发 RocketMQ 或大循环操作；检查是否可将只读 RPC 移出事务或做好补偿。
- **事务提交前发事件**：在数据库事务尚未提交时发送 MQ 或异步通知，导致消费者查不到新数据或回滚产生幽灵消息（应使用 `TransactionSynchronizationManager` 的 `afterCommit` 回调）。

## 2. MyBatis / SQL 与数据一致性（触及 Mapper / XML / DDL 时必查）

- **SQL 注入**：XML 中使用 `${}` 拼接任何外部输入或排序字段（必须使用 `#{}` 或白名单映射）。
- **并发更新与超卖**：先 `select` 查库存/状态再在 Java 层判断后 `update`（存在并发竞态），写状态流转或库存扣减应采用带条件 `WHERE` 的原子更新并检查影响行数 `updated > 0`。
- **性能隐患**：循环内调用 Mapper 查询/更新（N+1 问题）；大表查询缺少命中索引的 `WHERE` 条件；未限制分页上限导致深分页或内存溢出；`SELECT *` 拉取无用大字段。
- **空集合 `IN ()` 语法炸弹**：动态 SQL `<foreach>` 前未判断集合非空，传入空集合导致 SQL 报错。

## 3. 并发、幂等与分布式容错（触及状态机 / RPC / MQ / 缓存时必查）

- **幂等缺失**：创建类写接口、回调接口、MQ 消费者重复投递时是否会产生重复订单/重复扣款/重复审计记录（检查唯一索引冲突处理或幂等键检查）。
- **部分成功补偿**：跨服务调用（如先调 RPC 核销券再扣本地库存）在后一步失败时，前一步是否有可靠的补偿与异常日志。
- **共享可变状态**：Spring 默认单例 Bean（Controller / Service / Component）中声明了可变成员变量导致跨请求串数据；`SimpleDateFormat` 等非线程安全对象被共享。
- **缓存一致性**：先更新 DB 还是先删缓存、事务未提交就删缓存、缓存穿透/空值处理不当。

## 4. 接口安全、权限与入参边界（触及 Controller / Interceptor 时必查）

- **水平越权（IDOR）**：按 `orderNo` / `id` 查询或操作资源时，是否强制校验 `record.getUserId().equals(currentUserId)`；是否信任了前端传入的 `userId` 而非 `UserContext`。
- **入参校验漏洞**：Controller 缺少 `@Valid` 导致 DTO 上的 JSR-303 注解完全未生效；字符串未 `trim` 导致空白字符绕过校验；数值未限制上下界（如负数数量、超大分页 `size=100000`）。
- **敏感信息泄露**：日志中明文打印 Token、密码、密钥或完整敏感个人信息；异常堆栈直接透出到接口响应体。

## 5. Java 基础正确性与去 AI 味复核（所有 Java 改动必查）

- **空指针与溢出**：包装类型 `Long`/`Integer` 拆箱或用 `==` 比较（超出 `-128~127` 失效，应使用 `Objects.equals`）；金额相乘未使用 `Math.multiplyExact` 或 `BigDecimal` 导致溢出/精度丢失；`Collectors.toMap` 未处理重复 key 或 null value。
- **资源泄漏**：`InputStream` / `Connection` / `Cursor` 未使用 `try-with-resources`。
- **AI 味 / 过度设计（Slop）**：对照 `java-anti-slop` 排查多余单实现接口/工厂、重复造轮子、满屏复述型注释、无关文件顺手修改。
