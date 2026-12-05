# 原子任务清单（Tasks）：<需求名称>

> 按 Java 依赖顺序自底向上执行。`java-coder` 每完成一个任务立即运行对应验证命令，通过后将 `[ ]` 更新为 `[x]`。

## 任务列表

- [ ] **T1：共享契约 / 错误码 / DTO / Entity 准备**
  - **对应 AC**：`AC-1, AC-2`
  - **涉及文件**：
    - `<path/to/DtoOrEnum.java>`
  - **改动要点**：`<精确说明新增/修改项>`
  - **验证命令**：`mvn test-compile`

- [ ] **T2：数据访问层（Mapper / XML / SQL）**（如不涉及可删去本项）
  - **对应 AC**：`AC-1, AC-4`
  - **涉及文件**：
    - `<path/to/XxxMapper.java>`
    - `<path/to/XxxMapper.xml>`
  - **改动要点**：`<条件更新或查询 SQL，严格参数化>`
  - **验证命令**：`mvn test-compile`

- [ ] **T3：核心 Service 业务逻辑与单元测试**
  - **对应 AC**：`AC-1, AC-2, AC-3, AC-4`
  - **涉及文件**：
    - `<path/to/XxxService.java>`
    - `<path/to/XxxServiceTest.java>`
  - **改动要点**：`<核心校验、状态/权限保护、事务边界；编写覆盖全部 AC 的单测>`
  - **验证命令**：`mvn -pl <module> -am test -Dtest=<XxxServiceTest>`

- [ ] **T4：Controller 接口层适配与参数校验**
  - **对应 AC**：`AC-1, AC-2`
  - **涉及文件**：
    - `<path/to/XxxController.java>`
  - **改动要点**：`<路由、@Valid 校验、UserContext 透传、返回 Result<T>>`
  - **验证命令**：`mvn test`

## 最终交付门禁（所有任务完成后必跑）

- [ ] 全量编译与单元测试通过（`mvn test`）
- [ ] 检查 `git diff --stat`，确认无任务范围外改动与多余依赖变更
- [ ] 生成 `<CHANGE_DIR>/impl-summary.md`
