---
name: java-test-generation
description: "CR 定稿后独立单元测试补齐与 JaCoCo Diff 增量覆盖率兜底协议（对应 /gen-tests，编排并驱动 java-tester 子 Agent）。以 design.md §2 已确认的 AC-1..N 与 git diff 为黑盒规格补写 JUnit 5 + Mockito + AssertJ 单测，无需改动 pom.xml，用 diff_jacoco_coverage.py 仅卡本次新增/修改业务代码行的增量覆盖率。"
license: MIT
metadata:
  category: java-testing
---

# 独立补测与 JaCoCo 增量覆盖率收口（`/gen-tests`）

本技能用于将单元测试从编码期解耦到 **CR 定稿之后**：在生产代码不再频繁返工时，按需一键补齐高信号单元测试，并用 **JaCoCo + Git Diff 增量覆盖率** 做确定性硬兜底（只统计本次新增/修改的业务代码行，不卷历史存量）。

## 1. 主会话定位补测目标（编排入口）

1. **确定变更目录 `<CHANGE_DIR>`（可选）**：
   - 若用户指定了 `<CHANGE_DIR>`，直接使用；
   - 若未指定，检查 `docs/specs/changes/` 下最近修改的变更目录（确认其与当前 `git diff HEAD` 涉及模块一致）；若本次改动无对应 spec 目录，则直接基于当前 `git diff HEAD` 补测。
2. **识别本次改动生产代码范围**：
   - 运行 `git status --short` 与 `git diff --name-only HEAD` 收集本次新增/修改的 `src/main/java/**/*.java` 文件与所属 Maven 模块（`-pl <module1>,<module2>`）；
   - 确认涉及的业务核心类（跳过纯 DTO/Entity/VO/Enum/Config/Mapper 接口等无业务逻辑壳类）。
3. **确认覆盖率阈值**：
   - 默认增量行覆盖率门禁：`80%`（`--min-line-cov 80`）；若用户在参数中指定了更高或更低阈值（如 `90%`）或指定了 `--base <SHA>`（例如改动已 commit），透传给 `java-tester`。

## 2. 派发独立 `java-tester` Subagent

在干净独立上下文中派发 `java-tester` subagent，传入：
- `<CHANGE_DIR>/design.md`（重点 §2 已确认的 `AC-1..N`，无 spec 目录时省略）与 `<CHANGE_DIR>/ai/spec.md`（如有）；
- 本次改动的业务生产文件清单与受影响 Maven 模块名；
- 增量覆盖率阈值（默认 `--min-line-cov 80`）与 Diff 基准（默认 `HEAD`，已提交场景传 `--base <SHA>`）。

要求 `java-tester` 加载 `java-unit-testing` 严格遵循以下铁律：
- **只动 `src/test/**`**，严禁修改 `src/main/**` 与 `pom.xml`；
- **黑盒对齐 `AC-1..N`**：先覆盖 `design.md` §2 确认的全部 `AC`（带 `@DisplayName("AC-x: ...")`），再按增量覆盖率缺口补齐高价值边界/异常/分支；
- **零改动 `pom.xml` 挂 JaCoCo 定向运行**：
  ```powershell
  mvn -pl <touched-modules> -am org.jacoco:jacoco-maven-plugin:0.8.12:prepare-agent test org.jacoco:jacoco-maven-plugin:0.8.12:report "-Dtest=<TestClass1>,<TestClass2>" "-Dsurefire.failIfNoSpecifiedTests=false"
  ```
  > 注：`-Dtest` 仅列本次新增/修改的测试类及受影响存量测试类，**不跑全仓全量 `mvn test`**；若仓库未缓存 JaCoCo 插件或处于离线无网环境导致插件解析失败，如实回报并退回纯 Surefire 定向单测通过，不私改 `pom.xml`。
- **确定性增量覆盖率核验**：
  ```powershell
  python ".agents/plugins/java-spec-suite/skills/java-test-generation/scripts/diff_jacoco_coverage.py" \
    --repo . \
    --min-line-cov 80
  ```
  > 若存在 `<CHANGE_DIR>`，可附加 `--json <CHANGE_DIR>/ai/diff-coverage.json` 归档实测数据；若改动已 commit，附加 `--base <起始SHA>`。
- **精准补洞（最多 2 轮）**：当退出码为 `2`（未达阈值）时，根据脚本打印的**精确未覆盖行号与部分覆盖分支**补充有效测试重跑；最多 2 轮，禁止为了凑百分比对不可测防御分支写假断言或无意义反射测试。

## 3. 处理 `java-tester` 回报并交付给用户

- 若返回 **`STATUS: BUG_FOUND`**：立即向用户高亮展示失败用例与复现根因，询问是否派发 `java-coder`（`MODE: FIX`）修复生产代码后再重跑 `/gen-tests`；
- 若返回 **`STATUS: DONE` / `STATUS: PARTIAL`**：
  1. **自动回写 `<CHANGE_DIR>/cr-review.md`**（若存在 `<CHANGE_DIR>/cr-review.md`）：执行确定性回写脚本，将 §3 中已跑通单测的 AC 从 `🔎 审计符合（未实跑）` 升级为 `🧪 单测通过`，并在首屏与 §3 补充 JaCoCo Diff 增量覆盖率：
     ```powershell
     python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" writeback-tests \
       --review-md <CHANGE_DIR>/cr-review.md \
       --coverage <CHANGE_DIR>/ai/diff-coverage.json \
       --repo .
     ```
  2. 用精炼中文汇报：
     - 新增/更新的测试文件路径与 Surefire 实测通过数；
     - `AC-1..N` 单测覆盖对照摘要（及 `cr-review.md` 回写状态）；
     - **JaCoCo Diff 增量覆盖率实测结果**（增量行覆盖率、增量分支覆盖率、是否达到 80% 门禁，以及客观未覆盖行说明）。
