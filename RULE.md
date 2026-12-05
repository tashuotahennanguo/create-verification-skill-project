# 团队编码红线规则库（RULE）

本文件定义团队级强制编码规范，供 `java-coder` 编码遵守与 `java-reviewer` 在评审阶段逐条核验。所有规则均带唯一编号、生效范围、严重级别与正反例。

---

### [RULE-JSON-01] 严禁使用 Fastjson，统一使用 Jackson `ObjectMapper`（级别：P0）
- **生效路径**：`**/*.java`, `**/pom.xml`
- **要求**：所有 JSON 序列化与反序列化统一注入并使用 Spring Boot 内置的 Jackson `com.fasterxml.jackson.databind.ObjectMapper`。严禁在代码中引入或调用 `com.alibaba.fastjson.*` / `com.alibaba.fastjson2.*`，严禁向 `pom.xml` 添加 `fastjson` / `fastjson2` 依赖。
- **正例**：通过构造器注入 `ObjectMapper`，调用 `objectMapper.writeValueAsString(obj)` / `objectMapper.readValue(json, Target.class)`。
- **反例**：`import com.alibaba.fastjson.JSON; JSON.toJSONString(obj);` 或 `JSON.parseObject(payload, ...);`。

---

### [RULE-SEC-01] 用户态订单读写必须校验资源归属权（级别：P0）
- **生效路径**：`**/controller/**/*Order*.java`, `**/service/**/*Order*.java`
- **要求**：所有涉及单笔订单查询或写操作的接口，必须从 `UserContext.getUserId()` 获取当前用户并校验 `order.getUserId()` 一致（优先复用 `OrderService.getOrder(userId, orderNo)`），跨用户访问必须抛出 `BizException(ErrorCode.FORBIDDEN, ...)`；禁止信任前端请求体或路径传入的 `userId`。
- **正例**：先调用 `Order order = getOrder(userId, orderNo);` 再执行状态流转或查询轨迹。
- **反例**：仅凭 `orderNo` 查表直接更新状态或返回明细，未核对当前用户归属。

---

### [RULE-TX-01] 写事务必须声明 `rollbackFor` 且禁止在事务提交前发送 MQ（级别：P1）
- **生效路径**：`**/service/**/*.java`
- **要求**：所有写库 `@Transactional` 方法必须显式声明 `@Transactional(rollbackFor = Exception.class)`；涉及 RocketMQ 事件发布时，必须通过 `TransactionSynchronizationManager` 在 `afterCommit` 回调中发送（优先复用既有 `publishAfterCommit`），禁止在数据库事务提交前直接同步发 MQ。
- **正例**：`@Transactional(rollbackFor = Exception.class)` + 事务内更新库 + `publishAfterCommit(order, eventType)`。
- **反例**：仅写 `@Transactional` 不加 `rollbackFor`，或在 `orderMapper.update(...)` 后直接调用 `orderEventProducer.publish(...)`。
