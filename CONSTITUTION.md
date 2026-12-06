# 仓库工程宪章（CONSTITUTION）

本文件是 `order-hub-parent` 仓库的工程基准。所有 Spec 设计、编码（`java-coder`）与审查（`java-reviewer`）均以本文件为准，优先级高于通用偏好。

## 1. 技术栈与模块边界

- **语言与框架**：Java 21 + Spring Boot 3.2.2 + Spring Cloud 2023.0.2 + Spring Cloud Alibaba 2023.0.1.2
- **数据与中间件**：MyBatis-Plus 3.5.7（MySQL 8）+ Nacos（服务发现/动态配置）+ RocketMQ 5.3.1 + OpenFeign + Lombok
- **多模块职责**：
  - `order-common`：仅放跨服务共享契约（`Result<T>`、`ErrorCode`、`BizException`、RPC DTO）；禁止引入 Web / MyBatis / MQ 等重依赖。
  - `order-service`：核心订单与商品库存服务（端口 `8080`，隔离验证端口 `18080`），经典 `controller -> service -> mapper(+xml)` 三层结构，无额外 `Service` 接口层（直接写具体 `@Service` 类）。
  - `pricing-risk-service`：风控与优惠券算价内部 RPC 服务（端口 `8082`，隔离验证端口 `18082`）。

## 2. 既有代码约定（必须贴合原仓风格）

- **统一响应与异常**：对外接口统一返回 `Result<T>`；业务校验失败抛出 `BizException(ErrorCode.XXX, "中文提示")`，由各模块 `GlobalExceptionHandler` 统一处理，禁止在 Controller/Service 捕获异常后吞掉返回 `null`。
- **金额与时间**：金额字段统一使用 `Long` 单位分（后缀 `_cents` / `Cents`），乘法运算使用 `Math.multiplyExact` 防溢出；时间使用 `java.time.LocalDateTime`。
- **鉴权与用户隔离**：用户态接口通过 `AuthInterceptor` + `UserContext` 获取当前 `userId`；订单查询/操作必须校验归属权，跨用户访问返回 `403`（`ErrorCode.FORBIDDEN` 或既有错误码）。
- **事务与外部副作用**：
  - 写事务标注 `@Transactional(rollbackFor = Exception.class)`。
  - RocketMQ 事件发布放在事务提交后（参考 `OrderService` 中 `TransactionSynchronizationManager.registerSynchronization` 的 `afterCommit` 写法）。
  - 扣减库存/核销优惠券采用数据库条件更新乐观防超卖（如 `WHERE stock >= #{qty}`），失败时执行显式补偿。
- **数据访问**：简单查询使用 `LambdaQueryWrapper`，涉及条件原子更新或复杂 SQL 写在 `resources/mapper/*.xml`，严禁在 XML 中使用 `${}` 拼接用户输入。
- **依赖控制**：禁止私自向 `pom.xml` 新增第三方依赖；优先复用 JDK 21、Spring、MyBatis-Plus、Lombok 与现有公共类。

## 3. 确定性构建与验证命令

- 全量编译并运行单元测试：
  ```bash
  mvn test
  ```
- 仅编译检查（跳过测试）：
  ```bash
  mvn test-compile
  ```
- 定向运行指定模块/指定单测（推荐在单 Task 闭环时使用；因 `-am` 会连带构建无测试类的 `order-common`，必须附加 `-Dsurefire.failIfNoSpecifiedTests=false`，Windows PowerShell 下 `-D` 参数需加双引号）：
  ```bash
  mvn -pl order-service -am test "-Dtest=OrderServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"
  mvn -pl pricing-risk-service -am test "-Dtest=PricingRiskServiceTest" "-Dsurefire.failIfNoSpecifiedTests=false"
  ```
- 端到端实测（可选，在 CR 通过后按需触发）：在 OpenCode 中执行 `/verify <目标功能或Controller>`，复用仓库已有的 `verify-order-hub` 底座。

## 4. 单元测试约定

- 技术栈：JUnit 5 + Mockito（`@ExtendWith(MockitoExtension.class)`）+ AssertJ（`assertThat` / `assertThatThrownBy`）。
- 参考样式：`order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java`（构造器注入被测 Service，测试命名采用 `method_whenCondition_expectedOutcome`）。
- 测试覆盖核心业务逻辑、异常分支、幂等/并发边界与无副作用断言（`verify(..., never())`），不为纯 Lombok POJO 的 getter/setter 写凑数测试。
