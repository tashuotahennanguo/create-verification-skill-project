# 执行契约（Spec）：<需求名称>

- **对应技术方案**：`design.md`（继承决策编号 `D-1..D-n`、行为变化 `B-1..B-k` 与核心验证用例 `AC-1..N`）
- **适用仓库宪章**：`CONSTITUTION.md`（及其他按路径自动命中的团队规范）

---

## 1. 精确代码契约

### 1.1 涉及模块、方法签名锚点与已盘点调用方

> **快速定位约定（防行号漂移）**：阶段 1 主会话在读代码时已定位的**方法签名 + 参考行号（`Class#method(Params)（≈Lxx）`）与全仓调用方**必须填入本表；`java-coder` 优先按方法签名定位、参考行号直达修改，**同一文件多处修改时从下往上改**，避免改完第一处导致后续行号漂移。新增文件注明同包参考类。

| 模块 | 文件路径与方法签名锚点 | 操作（新增 / 修改） | 关联决策 | 改动要点与已盘点调用方 |
| :--- | :--- | :--- | :--- | :--- |
| `<module>` | `<path/to/XxxService.java>` :: `XxxService#methodName(String, Long)`（`≈L85`） | `修改` | `D-1` | `<简述改动点>；调用方：<XxxController.java:L45, YyyService.java:L72>` |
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

## 3. 可验证验收标准（直接引用 `design.md` §2，仅写技术增量）

> **单一事实源原则（不重复抄写 AC）**：Standard Lane 下 **`AC-1..N` 的业务定义直接以 `design.md` §2 为唯一权威**，严禁把 `design.md` §2 整表重抄成冗长的 Given-When-Then 防止双份漂移。此处仅对需要在代码层写死的技术细节（如精确 SQL 方法名、校验顺序、异常参数）补充 1 行增量说明；无额外补充时写「全部 `AC-1..N` 直接继承 `design.md` §2，无额外技术增量」。（注：Fast Lane 无 `design.md` 时，在此直接列出 1~3 条精简 `AC-1..N`。）

| AC 编号 | 代码层技术补充（仅写 `design.md` §2 未展开的实现级约定，无则省略该行） |
| :--- | :--- |
| `AC-1` | `<如：扣库存调用 ProductMapper#deductStockAboveSafety，不可调用旧 deductStock>` |

---

## 4. 编码红线（来自 CONSTITUTION、Ponytail 与 Pitfalls）

- 严格遵守 `CONSTITUTION.md`、`java-anti-slop`（`SLOP-01..06`）与 `java-backend-pitfalls`（`TX/SQL/CONC/SEC/JAVA`）：不新增多余抽象接口、不引入新 Maven 依赖、不改动任务范围外文件。
- **不新增任何测试用例**：`java-coder` 仅实现生产代码，交付门禁仅执行受影响模块编译（`test-compile`）与直接关联的存量测试类（如有，**不跑全量 `mvn test`**；仅当改动既有方法签名导致存量单测编译失败时同步适配老单测）。
- 所有写操作遵循既定事务与副作用时机（如 MQ 在 `afterCommit` 发送）。
- 若实现中遇到 `ai/spec.md` 未写死的细节需要自行取舍，必须在 `ai/impl-summary.md` 的《实现决策日志》中如实记录。

---

## 5. 原子任务清单与交付门禁（常规单批需求内置；拆 Phase 时移至 `ai/tasks.md`）

> 常规需求（预计生产文件 `<= 8` 个且未涉及 `>= 2` 个独立业务微服务核心改动）**不单独创建 `ai/tasks.md`**，直接在此勾选任务；超大需求需拆 Phase 时，此处写「见 `ai/tasks.md`（分 Phase 派发）」。同一文件多处修改时**从下往上改**防行号漂移。

- [ ] **T1**：`<业务块 1>`（`D-1` ｜ `AC-1..`）— 锚点：`<File.java :: Class#method(Params)（≈Lxx）>`
- [ ] **T2**：`<业务块 2>`（`D-2` ｜ `AC-..`）— 锚点：`<File.java :: Class#method(Params)（≈Lxx）>`
- [ ] **交付门禁**：对照 `design.md` §2 `AC-1..N` 与 `java-backend-pitfalls` 自检 → 整批统一执行 1 次受影响模块 `test-compile` 与关联存量测试（不跑全量 `mvn test`、不新增测试）→ 核对 `git status --short` → 写入 `ai/impl-summary.md`（含 §0 AC 落地对照表）
