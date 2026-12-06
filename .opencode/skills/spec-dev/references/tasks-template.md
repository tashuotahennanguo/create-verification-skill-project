# 原子任务清单（Tasks）：<需求名称>

> 按 Java 依赖顺序自底向上执行。`java-coder` 每完成一个任务立即运行对应验证命令，通过后将 `[ ]` 更新为 `[x]`。
>
> **分批派发规则**：当总任务数 `> 5` 或跨 2 个及以上微服务模块时，按下方 `Phase` 分批派发独立的 `java-coder` 子会话（每批结束跑通定向编译/单测、更新勾选状态并在 `ai/impl-summary.md` §3 写入《Phase 交接备忘》供下一批承接），防止单会话上下文过载导致后半程质量下降。

## 任务列表

### Phase 1：契约、数据层与基础服务

- [ ] **T1：共享契约 / 错误码 / DTO / Entity 准备**
  - **对应决策 / AC**：`D-1` ｜ `AC-1, AC-2`
  - **涉及文件**：
    - `<path/to/DtoOrEnum.java>`
  - **改动要点**：`<精确说明新增/修改项>`
  - **验证命令**：`mvn test-compile`

- [ ] **T2：数据访问层（DDL / Mapper / XML / SQL）**（如不涉及可删去本项）
  - **对应决策 / AC**：`D-1, D-2` ｜ `AC-1, AC-4`
  - **涉及文件**：
    - `<path/to/XxxMapper.java>`
    - `<path/to/XxxMapper.xml>`
  - **改动要点**：`<条件更新或查询 SQL，严格参数化>`
  - **验证命令**：`mvn test-compile`

### Phase 2：核心业务、接口与回归测试

- [ ] **T3：核心 Service 业务逻辑与 AC 单测（先测后写）**
  - **对应决策 / AC**：`D-1, D-2, B-1` ｜ `AC-1, AC-2, AC-3, AC-4`
  - **涉及文件**：
    - `<path/to/XxxService.java>`
    - `<path/to/XxxServiceTest.java>`
  - **改动要点**：`<核心校验、状态/权限保护、事务边界；先写覆盖全部 AC 且带 @DisplayName("AC-x: ...") 的单测再实现业务>`
  - **验证命令**：`mvn -pl <module> -am test -Dtest=<XxxServiceTest> -Dsurefire.failIfNoSpecifiedTests=false`

- [ ] **T4：Controller 接口层适配与参数校验**
  - **对应决策 / AC**：`D-1` ｜ `AC-1, AC-2`
  - **涉及文件**：
    - `<path/to/XxxController.java>`
  - **改动要点**：`<路由、@Valid 校验、UserContext 透传、返回 Result<T>>`
  - **验证命令**：`mvn test`

## 最终交付门禁（所有任务完成后必跑）

- [ ] 对照 `java-backend-pitfalls` 完成交付前自检（事务/SQL/并发/安全/溢出；改表时核对 Entity/Mapper/init.sql/migration 四方一致）
- [ ] 全量编译与单元测试通过（`mvn test`，0 失败 0 错误 0 跳过，保留 `target/surefire-reports/TEST-*.xml` 供 CR 审阅台实证核验）
- [ ] 检查 `git status --short`（含新增 untracked 文件）与 `git diff --stat`，确认无范围外改动、无多余依赖、未修改 `design.md`/`ai/spec.md`/`ai/base.txt`
- [ ] 按 `impl-summary-template.md` 写入精简 `<CHANGE_DIR>/ai/impl-summary.md`（门禁实录、《实现决策日志》、未验证项及按需的 Phase/Fix 记录）
