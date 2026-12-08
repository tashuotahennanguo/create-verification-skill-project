# 原子任务清单（Tasks）：<需求名称>

> 按业务内聚与 Java 依赖顺序组织任务。`java-coder` 按 `ai/spec.md` §1.1 的行号锚点直达修改，连续完成本批（或本 Phase）全部任务并勾选 `[x]`；**不在每个 Task 中途重复跑 `mvn test-compile`**，全部写完后在下方「最终交付门禁」**统一编译 1 次**；**不新增任何测试用例**。
>
> **派发策略（默认单次派发，不预设固定 Phase）**：
> - **默认单次派发（`PHASE: ALL`）**：常规中小需求（包括常见的「`*-common` 改 1~2 个 DTO/错误码 + 单个业务微服务改 SQL/Service/Controller」）一律保持下方扁平列表，由 **1 个 `java-coder` 子会话一次性完成**，不再按层拆分空壳 Phase。
> - **仅超大需求按需动态拆 Phase**：仅当满足以下任一条件时，才按**完整业务子域 / 端到端功能块**动态插入 `### Phase 1 / Phase 2` 小节分批派发（每批结束统一编译 1 次、勾选任务并在 `ai/impl-summary.md` §3 写入《Phase 交接备忘》）：
>   1. 预计新增或修改的**生产文件数 `> 8` 个**；
>   2. 涉及 **`>= 2` 个独立业务微服务**（**排除 `*-common` 等纯契约模块**）且各自都有核心业务逻辑改动。
> - **禁止空壳拆分**：严禁仅为 1~2 个 DTO、错误码或单条 SQL 单独拆出独立 Phase；轻量契约/SQL 改动直接归入关联业务任务，或作为同一批的前置任务一并完成。

## 任务列表

<!-- 按实际需求裁剪并合并任务，不要机械照抄所有条目；轻量 DTO/错误码/SQL 可直接并入对应业务任务 -->

- [ ] **T1：<契约与数据层 / 或合并入首个完整业务功能块>**（若仅 1~2 个简单字段或单条 SQL，可直接合并进 T2，不必硬拆）
  - **对应决策 / AC**：`D-1` ｜ `AC-1, AC-4`
  - **涉及文件与锚点**：
    - `<path/to/DtoOrEnum.java:L20-L35>`
    - `<path/to/XxxMapper.java:L15-L30>`
    - `<path/to/XxxMapper.xml:L40-L60>`
  - **改动要点**：`<精确说明新增/修改字段、DDL/SQL 条件更新（严格参数化）>`

- [ ] **T2：<核心业务功能实现（Service + 关联契约/Mapper）>**
  - **对应决策 / AC**：`D-1, D-2, B-1` ｜ `AC-1, AC-2, AC-3, AC-4`
  - **涉及文件与锚点**：
    - `<path/to/XxxService.java:L80-L140 (coreMethod)>`
  - **改动要点**：`<核心校验、状态/权限保护、事务边界与故障降级补偿；逐条对照 AC-1..N 核验无遗漏，不新增测试文件>`

- [ ] **T3：<Controller 接口层适配与参数校验>**（若仅单方法透传且文件很少，也可并入 T2）
  - **对应决策 / AC**：`D-1` ｜ `AC-1, AC-2`
  - **涉及文件与锚点**：
    - `<path/to/XxxController.java:L30-L55>`
  - **改动要点**：`<路由、@Valid 校验、UserContext 透传、返回 Result<T>>`

## 最终交付门禁（本批所有任务写完后统一执行 1 次）

- [ ] 对照 `design.md` §2 / `ai/spec.md` §3 的每条 `AC-1..N` 与 `java-backend-pitfalls` 完成生产代码自检（事务/SQL/并发/安全/溢出；改表时核对 Entity/Mapper/init.sql/migration 四方一致）
- [ ] **统一编译 1 次**：受影响模块编译（`mvn -pl <受影响模块> -am test-compile`；改公共契约签名时跑 `mvn test-compile`）通过；**仅当本次修改的类已有对应存量测试类时**定向跑通受影响测试类（`mvn -pl <module> -am test "-Dtest=<ExistingTest>" "-Dsurefire.failIfNoSpecifiedTests=false"`，**不跑全量 `mvn test`**；不新增测试用例，仅因修改老签名导致存量单测编译失败时同步适配）
- [ ] 检查 `git status --short`（含新增 untracked 文件）与 `git diff --stat`，确认无范围外改动、无多余依赖、未新增测试文件、未修改 `design.md`/`ai/spec.md`
- [ ] 按 `impl-summary-template.md` 写入精简 `<CHANGE_DIR>/ai/impl-summary.md`（必填 **§0《AC 落地对照表》**、门禁实录、§1《实现决策日志》、§2 未验证项及按需的 §3/§4）
