# 执行契约（Spec）：<需求名称>

- **对应技术方案**：`design.md`（继承决策编号 `D-1..D-n`、行为变化 `B-1..B-k` 与核心验证用例 `AC-1..N`）
- **适用仓库宪章**：`CONSTITUTION.md`（及其他按路径自动命中的团队规范）

---

## 1. 精确代码契约

### 1.1 涉及模块、源码行号锚点与已盘点调用方

> **快速定位约定**：阶段 1 主会话在读代码时已定位的**精确行号区间、目标方法名与全仓调用方**必须填入本表；`java-coder` 按本表行号直达修改，避免重复全仓 grep。新增文件在“行号锚点”列注明同包参考类。

| 模块 | 文件路径与行号锚点 | 操作（新增 / 修改） | 关联决策 | 改动要点与已盘点调用方 |
| :--- | :--- | :--- | :--- | :--- |
| `<module>` | `<path/to/XxxService.java:L85-L130 (methodName)>` | `修改` | `D-1` | `<简述改动点>；调用方：<XxxController.java:L45, YyyService.java:L72>` |
| `<module>` | `<path/to/NewHelper.java>`（参考同包 `<Neighbor.java>`） | `新增` | `D-2` | `<新建组件职责>；调用方：<XxxService.java:L110>` |

### 1.2 接口 / 方法签名与 DTO 契约
- **对外接口**：`<Method> <Path>`（鉴权要求：`<例如：AuthInterceptor + UserContext.getUserId()>`）
- **请求 DTO**：`<包名.类名>`
  - `<fieldName>`：`<类型>`，校验注解 `<@NotBlank / @Size / @Min 等>`，说明 `<含义与归一化规则如 trim>`
- **响应结构**：`Result<<类型>>`（含完整字段表）
- **核心 Service 方法签名**：
  - `<ReturnType> <ClassName>.<methodName>(<参数列表>)`

### 1.3 错误码与异常契约
| 触发条件 | 抛出异常 / ErrorCode | HTTP 状态（如特殊） | 错误文案要求 |
| :--- | :--- | :--- | :--- |
| `<例如：订单不存在>` | `BizException(ErrorCode.ORDER_NOT_FOUND)` | `404` | `<简明中文>` |

### 1.4 数据层 / DDL / SQL 契约（如涉及）
- **DDL 变更（完整语句）**：`<ALTER / CREATE TABLE 语句及迁移脚本路径>`
- **Mapper 方法**：`<MapperClass.method(...)>`
- **SQL 约束**：`<条件更新 WHERE 语句、参数绑定均用 #{}，禁止 ${}>`

---

## 2. 业务规则与不变量（Invariants）

1. `<明确写清不可违背的状态流转规则、权限规则、金额精度或防重规则（标注对应 D-x / B-x）>`
2. `<每条规则必须是可判定对错的事实描述，避免“合理处理”“尽量优化”等模糊词>`

---

## 3. 可验证验收标准（Acceptance Criteria）

> 直接继承并细化 `design.md` §2 经人工确认的 `AC-1..N`（不新增未经确认的需求）。每条 AC 标注**来源决策（`D-x` / `B-x`）**，作为 **`java-coder` 生产代码实现对照与 `impl-summary.md` §0 映射基线**（编码期不新增单元测试）、**`java-reviewer` 逐条逻辑审计基准**与后续 `/gen-tests`、`/verify` 的输入。

- **AC-1（正常主流程）**｜来源：`D-1`
  - **Given**：`<前置数据与用户身份>`
  - **When**：`<调用动作与输入>`
  - **Then**：`<期望返回值、数据库变更与事件/参数约束>`
- **AC-2（权限 / 越权边界）**｜来源：`D-1`
  - **Given**：`<非归属用户或其他角色>`
  - **When**：`<调用动作>`
  - **Then**：`<期望抛出指定 ErrorCode，且不触发任何写操作或外部调用>`
- **AC-3（核心异常 / 状态与输入边界）**｜来源：`D-2, B-1`
  - **Given**：`<非法状态 / 特殊标记 / 参数越界>`
  - **When**：`<调用动作>`
  - **Then**：`<期望错误码与无副作用约束>`
- **AC-4（幂等 / 并发 / 故障补偿边界，如适用）**｜来源：`D-2`
  - **Given**：`<并发冲突 / 重复请求 / 外部依赖超时或宕机>`
  - **When**：`<条件更新影响行数为 0 / 重复调用 / 外部异常>`
  - **Then**：`<期望降级、幂等或补偿处理方式>`

---

## 4. 编码红线（来自 CONSTITUTION、Ponytail 与 Pitfalls）

- 严格遵守 `CONSTITUTION.md`、`java-anti-slop`（`SLOP-01..06`）与 `java-backend-pitfalls`（`TX/SQL/CONC/SEC/JAVA`）：不新增多余抽象接口、不引入新 Maven 依赖、不改动任务范围外文件。
- **不新增任何测试用例**：`java-coder` 仅实现生产代码，交付门禁仅执行受影响模块编译（`test-compile`）与直接关联的存量测试类（如有，**不跑全量 `mvn test`**；仅当改动既有方法签名导致存量单测编译失败时同步适配老单测）。
- 所有写操作遵循既定事务与副作用时机（如 MQ 在 `afterCommit` 发送）。
- 若实现中遇到 `ai/spec.md` 未写死的细节需要自行取舍，必须在 `ai/impl-summary.md` 的《实现决策日志》中如实记录。
