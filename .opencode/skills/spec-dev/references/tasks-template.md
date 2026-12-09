# 原子任务清单（Tasks — 仅超大需求分 Phase 时使用）：<需求名称>

> **按需生成原则**：常规单批需求直接把勾选任务内联在 `ai/spec.md` §5，**无需单独生成本文件**。仅当满足下方超大需求阈值、需要拆分为 `Phase 1 / Phase 2` 分批派发独立 `java-coder` 时，才使用本模板生成 `<CHANGE_DIR>/ai/tasks.md`。
>
> `java-coder` 按 `ai/spec.md` §1.1 的方法签名与参考行号直达修改（**同一文件多处修改时从下往上改**防行号漂移），连续完成本 Phase 全部任务并勾选 `[x]`；**不在每个 Task 中途重复跑 `mvn test-compile`**，本 Phase 全部写完后在下方门禁**统一编译 1 次**；**不新增任何测试用例**。
>
> **拆 Phase 触发阈值（满足任一）**：
> 1. 预计新增或修改的**生产文件数 `> 8` 个**；
> 2. 涉及 **`>= 2` 个独立业务微服务**（**排除 `*-common` 等纯契约模块**）且各自都有核心业务逻辑改动。
> - **禁止空壳拆分**：严禁仅为 1~2 个 DTO、错误码或单条 SQL 单独拆出独立 Phase；轻量契约/SQL 改动直接归入关联业务任务，或作为同一批的前置任务一并完成。

## Phase 1：<业务子域 1>

- [ ] **T1**：`<契约与数据层 / 或合并入首个完整业务功能块>`
  - **对应决策 / AC**：`D-1` ｜ `AC-1, AC-4`
  - **涉及文件与方法签名锚点**：
    - `<path/to/DtoOrEnum.java>` :: `DtoOrEnum`（`≈L20`）
    - `<path/to/XxxMapper.java>` :: `XxxMapper#method(...)`（`≈L15`）
    - `<path/to/XxxMapper.xml>` :: `<id="method">`（`≈L40`）
  - **改动要点**：`<精确说明新增/修改字段、DDL/SQL 条件更新（严格参数化）>`

- [ ] **T2**：`<核心业务功能实现（Service + Controller）>`
  - **对应决策 / AC**：`D-1, D-2, B-1` ｜ `AC-1, AC-2, AC-3, AC-4`
  - **涉及文件与方法签名锚点**：
    - `<path/to/XxxService.java>` :: `XxxService#coreMethod(...)`（`≈L80`）
    - `<path/to/XxxController.java>` :: `XxxController#endpoint(...)`（`≈L30`）
  - **改动要点**：`<核心校验、状态/权限保护、事务边界与故障降级补偿；同一文件多处改动从下往上改；逐条对照 design.md §2 AC-1..N 核验无遗漏，不新增测试文件>`

## 最终交付门禁（本批所有任务写完后统一执行 1 次）

- [ ] 对照 `design.md` §2 / `ai/spec.md` §3 的每条 `AC-1..N` 与 `java-backend-pitfalls` 完成生产代码自检（事务/SQL/并发/安全/溢出；改表时核对 Entity/Mapper/init.sql/migration 四方一致）
- [ ] **统一编译 1 次**：受影响模块编译（`mvn -pl <受影响模块> -am test-compile`；改公共契约签名时跑 `mvn test-compile`）通过；**仅当本次修改的类已有对应存量测试类时**定向跑通受影响测试类（`mvn -pl <module> -am test "-Dtest=<ExistingTest>" "-Dsurefire.failIfNoSpecifiedTests=false"`，**不跑全量 `mvn test`**；不新增测试用例，仅因修改老签名导致存量单测编译失败时同步适配）
- [ ] 检查 `git status --short`（含新增 untracked 文件）与 `git diff --stat`，确认无范围外改动、无多余依赖、未新增测试文件、未修改 `design.md`/`ai/spec.md`
- [ ] 按 `impl-summary-template.md` 写入精简 `<CHANGE_DIR>/ai/impl-summary.md`（必填 **§0《AC 落地对照表》**、门禁实录、§1《实现决策日志》、§2 未验证项及按需的 §3/§4）
