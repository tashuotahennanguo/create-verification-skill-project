---
name: spec-dev
description: "Java Spec 驱动编码全流程编排入口（对应 /spec-dev）。当用户提出需要按规范完成的新需求、功能改动或复杂缺陷修复时触发：先读仓库宪章与现有代码完成 1~2 轮需求澄清并输出含核心验证用例的技术方案 design.md，待人工确认后在 ai/ 子目录生成 spec.md 与扁平 tasks.md，再派发独立上下文的 java-coder（仅写生产代码、不新增单测、整批统一编译 1 次）与只读 java-reviewer（AUDIT 逐条核验 AC 并收敛）；审计收敛后直接生成 1 分钟可读完的验收评审单 cr-review.md（HTML 可视化审阅台已独立至 /cr-html 按需调用）。"
license: MIT
metadata:
  category: spec-driven-development
---

# Java Spec 驱动编码全流程（`/spec-dev`）

本技能是面向 Java 后端团队的唯一 Spec 编码主编排器。全流程中文输出（仅保留类名、字段名、路径、SQL、命令等技术标识为英文）。

> **全流程追溯主线**：`design.md` 决策/行为变化/核心验证用例（`D-n` / `B-n` / `AC-n`，人工前置拍板）→ `ai/spec.md`（含源码行号锚点与调用方）→ `java-coder` 生产代码实现（不新增测试，整批统一编译 1 次）+ `ai/impl-summary.md`（§0 AC 落地对照表 + §1 实现决策日志） → `java-reviewer` 审计收敛（逐条核验 `AC-1..N`）→ **`<CHANGE_DIR>/cr-review.md`**（1 分钟验收与提交评审单）。

## 0. 启动初始化、产物分层与车道分流

1. 读取仓库根目录 `CONSTITUTION.md`（规范自动发现规则统一以 `java-spec-execution` §1 为准，不在此处重复罗列路径）。
2. 为本次需求确定变更目录：`docs/specs/changes/<YYYYMMDD-kebab-slug>/`（记为 `<CHANGE_DIR>`），并严格执行**人机产物分层**：
   - **顶层 `<CHANGE_DIR>/`（仅放给人看的产物，固定 2 个文件）**：`design.md`（或 Fast Lane 的 `fast-design.md`，编码前拍板）、`cr-review.md`（编码后验收与提交判断）；
   - **子目录 `<CHANGE_DIR>/ai/`（统一存放 AI 与脚本中间文件，人日常无需关注）**：`spec.md`、`tasks.md`（仅超大需求拆 Phase 时生成）、`base.txt`、`contract-lock.json`、`impl-summary.md`、`diff-index.json`、`diff-index.prev.json`、`diff-index.txt`、`audit-r*.json`、`metrics.json`。
3. **快慢车道判断**（先读相关源码再判断，不凭空猜测）：
   - **Fast Lane（轻量通道）**：仅涉及单模块、无表结构/RPC 契约变更、不涉及复杂并发或状态机的小改动或简单 Bug 修复。
     - 若符合，向用户确认是否走 Fast Lane；同意后读取 [`references/fast-design-template.md`](references/fast-design-template.md)，落盘极简 `<CHANGE_DIR>/fast-design.md`（≤ 35 行，含根因/改法/1~3 条分级 AC/是否并行补测）待用户回复 `OK` 后 → 写入精简 `<CHANGE_DIR>/ai/spec.md` 并执行 `init-base` → 进入阶段 3 和阶段 4。
   - **Standard Lane（标准通道，默认）**：新接口、改表、跨模块 RPC/MQ、核心业务链路或状态机改动。严格执行阶段 1 → 4。

---

## 阶段 1：需求澄清与技术方案（面向人类 3~5 分钟拍板）

**目标**：在不浪费用户时间的前提下消除需求歧义，产出一份让研发/TL 3~5 分钟读完就能拍板的《技术方案》（置顶只放需要人确认的存量变化与核心验证用例）。

1. **先读代码，后提问**：定位需求涉及的 Controller、Service、Mapper/XML、Entity、DTO、RPC/MQ 与数据库脚本，掌握现有调用链与同类实现。禁止询问代码里已经写明的事实。
2. **追问与出方案合并为一次交互（减少来回）**：
   - 仅当存在会**颠覆整体架构走向**的重大未知时，才先单独发 1 轮聚焦追问；
   - 若歧义 `<= 3` 个且存在明显推荐默认值，**不单独发追问轮**，直接把问题以 `Q-1..Q-3` + 推荐默认 A / 备选 B / 不确认后果写进 `design.md` §0 拍板清单，与技术方案一次性产出，让人一次回复定案。
3. **撰写高可读技术方案 `<CHANGE_DIR>/design.md`**：
   - 先读取 [`references/design-template.md`](references/design-template.md) 并严格遵循结构。
   - **可读性硬约束**：
     - **正文建议 ≤ 150 行**（不含文末折叠区；**信息完整优先，绝不为了机械压字数省略关键边界、存量影响面或调用点**），严禁把完整 DDL、完整接口字段表、SQL 原文塞进 `design.md`（全部下沉到 `ai/spec.md`）；
     - **置顶只放需要人确认的事**：开头依次给出 **§0 一屏结论与拍板清单（`Q-1..Q-5` + 前置单测策略 + 快捷回复语法）**、**§1.1 行为变化清单（Before → After，`B-1..B-k`）**、**§1.2 对外契约与数据结构变更清单**（接口路径、字段名、错误码与 HTTP 状态、DDL 列名/类型、MQ 事件类型）、**§2 核心验证用例与边界确认（`AC-1..N`，建议 ≤ 8 条，标明 `重要度：核心/一般` 与 `验证方式：单测/verify/审计`）**与 **§3 存量代码影响面与调用点分析**（源码检索实查，调用点统一写成**可点击相对路径链接** `[File.java:Lxx](../../../../path/to/File.java#Lxx)`）；
     - 附 **1 张着色变更全景图**（绿=新增 / 黄=修改 / 灰=复用）+ **最多 1 张最复杂链路的时序图**；
     - 风险核对表只列“涉及”的维度，不涉及项合并为一行说明；
     - 已对齐或默认推荐的技术选型决策卡（`D-1..D-n`，写清「选择 / 备选及放弃原因 / 代价」）默认收进文末 `<details>` 折叠区供按需展开与下游追溯。
   - **源头反过度设计（YAGNI）**：明确写出 `Out of Scope`，拒绝无真实复用场景的策略模式、多余抽象层和预留扩展点。
4. **【强制人工门禁 & 修订只给差异】**：
   - 首版：在对话中**仅展示 `design.md` 路径 + §0 拍板清单（一屏以内）+ 单测策略默认值 + 快捷回复语法（`OK` / `Q2=B` / `AC-4 删除` / `并行补测` / `跳过单测`）**，**不再将 §0~§3 全文表格原样复述到对话中**，立即停止等待用户回复；
   - 修订（v2+）：若用户提出修改意见，只修改 `design.md` 对应条目并在文末折叠区追加 1 行 `修订记录 v2`，**对话里只回复本次改动差异（Diff 摘要）**，不重贴全文。在用户确认前严禁进入阶段 2 或修改业务源码。

**完成标准**：`<CHANGE_DIR>/design.md` 已落盘（含 `AC-1..N` 验证用例与实查的存量影响面/调用点）且获得用户明确放行。

---

## 阶段 2：生成执行契约（`ai/spec.md`）与锁定契约基线

1. 读取 [`references/spec-template.md`](references/spec-template.md)，将已确认的 `design.md` 下沉的技术增量固化为 `<CHANGE_DIR>/ai/spec.md`：
   - **只写 `design.md` 之外的技术增量（不重复抄写 AC）**：§3 直接引用 `design.md` §2 的 `AC-1..N`，仅在需要补充代码级实现细节时写 1 行增量说明，严禁把每条 AC 整段重抄为 Given-When-Then；
   - 在 **§1.1 文件清单**中填入阶段 1 已盘点的**方法签名锚点 + 参考行号（`File.java :: Class#method(Params)（≈Lxx）`）与全仓调用方清单**（新增文件注明同包参考类），让 `java-coder` 按签名直达修改（同一文件多处修改时从下往上改防行号漂移）；
   - 补齐 `design.md` 中下沉的精确包路径、类名、方法签名、入参/出参 DTO 完整字段表及校验注解、错误码、完整 SQL/DDL；
   - **常规单批需求直接内联任务列表到 `ai/spec.md` §5（不再单独生成 `ai/tasks.md`）**。
2. **仅超大需求按需生成 `<CHANGE_DIR>/ai/tasks.md`**：
   - 仅当预计改动**生产文件 `> 8` 个**，或涉及 **`>= 2` 个独立业务微服务（不含 `*-common` 等纯契约模块）且各自都有核心业务逻辑改动**时，才读取 [`references/tasks-template.md`](references/tasks-template.md) 按**完整业务子域 / 端到端功能块**生成分 Phase 的 `<CHANGE_DIR>/ai/tasks.md`（每条任务绑定方法签名锚点与 `D-n`/`AC-n`，整批写完在最终交付门禁统一编译 1 次，不包含编写单元测试）。
3. **【强制】锁定 Diff 基线与契约哈希（0-Token 确定性防篡改）**：
   `design.md` 与 `ai/spec.md` 均落盘后、派发 `java-coder` 之前，立即在主会话执行：
   ```bash
   python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" init-base \
     --repo . \
     --out <CHANGE_DIR>/ai/base.txt
   ```
   > 该命令将当前 `HEAD` 写入 `ai/base.txt`，并计算 `design.md` 与 `ai/spec.md` 的 SHA-256 写入 `ai/contract-lock.json`；阶段 4 `index` 会自动核验契约是否被篡改，彻底解决未跟踪文件 `git status` 无法感知改动以及中途 commit 漂移基线的问题。
4. 向用户用 3 行通报 `ai/spec.md`（及如有 `ai/tasks.md`）已生成且契约锁已就绪，随即进入阶段 3（若用户在阶段 1 确认时要求先审 Spec，则在此暂停一次）。

**完成标准**：`<CHANGE_DIR>/ai/spec.md`（及拆 Phase 时的 `ai/tasks.md`）、`ai/base.txt` 与 `ai/contract-lock.json` 均已落盘。

---

## 阶段 3：派发独立 `java-coder` Subagent 编码

**目标**：让编码 Agent 在干净上下文中按行号锚点直达修改，严格按契约与已确认的 `AC-1..N` 边界完成生产代码实现（**不新增任何测试用例**），整批写完统一编译 1 次并通过定向存量回归门禁。

1. **派发 `java-coder` subagent（`MODE: IMPLEMENT`）**（独立子会话，不倾倒阶段 1 的冗长闲聊）：
   - **默认单次派发（`MODE: IMPLEMENT`，`PHASE: ALL`）**：只要未单独拆分多 Phase `ai/tasks.md`（常规需求任务内联在 `ai/spec.md` §5），一律单次派发完成全部任务；
   - **仅超大需求分批派发**：当满足超大需求阈值并生成了分 Phase 的 `ai/tasks.md` 时，按 Phase 分批派发独立 `java-coder` 子会话（每批声明 `MODE: IMPLEMENT`、`PHASE: Phase <k>` 与是否最终 Phase；`Phase >= 2` 同时传入 `<CHANGE_DIR>/ai/impl-summary.md` 承接上一批《Phase 交接备忘》与隐式决策）。
   - 提示词中传递：`MODE: IMPLEMENT`（及 `PHASE` 边界）、`<CHANGE_DIR>/design.md`（`AC-1..N` 唯一权威）、`<CHANGE_DIR>/ai/spec.md`（以及存在时的 `ai/tasks.md`；`Phase >= 2` 附 `ai/impl-summary.md`），要求按 `java-spec-execution` 执行：按 `ai/spec.md` §1.1 的**方法签名锚点 + 参考行号**直达修改（**同一文件多处修改从下往上改**）、**不新增任何测试用例**、本批代码全部写完后**统一执行 1 次**受影响模块 `test-compile` 与直接关联的存量测试类（如有，**不跑全量 `mvn test`**），按 `impl-summary-template.md` 写入精简 `<CHANGE_DIR>/ai/impl-summary.md`（必填 **§0《AC 落地对照表》** 与 §1《实现决策日志》）。
2. 收到 `java-coder` 回报后：
   - 若其上报 `STATUS: BLOCKED`：立即向用户汇报冲突/熔断原因并裁决，不强行继续；
   - 若为非最终 Phase（`STATUS: PHASE <k> DONE`）：确认本 Phase 任务已勾选且 `ai/impl-summary.md` 已写入交接备忘后，派发下一 Phase；
   - 全部 Phase 完成后，核对任务清单（`ai/spec.md` §5 或 `ai/tasks.md`）全勾选、`<CHANGE_DIR>/ai/impl-summary.md` 中 §0《AC 落地对照表》、定向编译与受影响存量测试及 §1《实现决策日志》均已填写后，进入阶段 4。

**完成标准**：任务清单全部勾选、`ai/impl-summary.md` 已落盘、定向编译与受影响存量测试（如有）门禁通过。

---

## 阶段 4：独立只读 `java-reviewer` 审计收敛 + 生成 `cr-review.md`

**目标**：让只读 `java-reviewer` 聚焦 **Spec/`AC-1..N` 逐条兑现核验 + 真实 Bug 排雷**，审计收敛后直接产出 **1 分钟可读完的 `<CHANGE_DIR>/cr-review.md`**，帮团队快速判断「代码是否符合约定」与「能否提交」。（交互式 `cr-review.html` 审阅台已独立为 `/cr-html` 按需触发，不再耦合在本流程内。）

设 `review_round = 1`，最大自动修复回环次数 `MAX_FIX_ROUNDS = 2`：

### 4.1 审计与自动修复回环（`MODE: AUDIT` + 按规模自适应拆分）

1. **生成确定性 Diff Hunk 索引与 0-Token 预检**（主会话执行，绑定 `ai/base.txt` 锁定的基线与 `contract-lock.json`）：
   ```bash
   # 第 1 轮：
   python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" index \
     --repo . \
     --base-file <CHANGE_DIR>/ai/base.txt \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt

   # 第 2 轮及以上（先备份上一轮 diff-index.json -> diff-index.prev.json，再传入 --prev-index）：
   python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" index \
     --repo . \
     --base-file <CHANGE_DIR>/ai/base.txt \
     --prev-index <CHANGE_DIR>/ai/diff-index.prev.json \
     --out <CHANGE_DIR>/ai/diff-index.json \
     --summary <CHANGE_DIR>/ai/diff-index.txt
   ```
   > 脚本自动在 `ai/diff-index.txt` 头部产出 `# === PRECHECK ===` 确定性事实块（统一路由字段 **`ReviewRoute: SINGLE | SPLIT | INCREMENTAL_SINGLE`**、`ContractLock` 契约防篡改校验、规范自动发现、红线正则预扫、存量测试删行监控、`pom.xml` 检查、Surefire 失败检查），第 2 轮起自动标注 `[CHANGED_THIS_ROUND]` 增量 Hunk。
2. **按脚本输出的 `precheck.reviewRoute`（及是否 Fast Lane）自适应派发全新的 `java-reviewer` subagent（`MODE: AUDIT`）**；**若阶段 1 已拍板开启并行补测（`autoTestParallel = true`）且 `round == 1`，同时并行派发 `java-tester` subagent（仅写 `src/test/**`，与只读 `java-reviewer` 零文件冲突，省掉串行等待）**：
   - **并行补测协调**：`java-tester` 完成后产物为新增单测与 `<CHANGE_DIR>/ai/diff-coverage.json`；若后续 `java-reviewer` 触发了 `MODE: FIX` 改动生产代码，则修复完成后重跑相关单测并刷新 `diff-coverage.json`。
   - **情形 1：`reviewRoute == SPLIT` 且非 Fast Lane** → **并行派发 2 个独立只读 `java-reviewer`**：
     - **视角 1（`MODE: AUDIT`, `FOCUS: CONTRACT`, `round = <review_round>`）**：仅加载 `java-code-review-core` + `java-anti-slop`，专注 **`AC-1..N` 逐条源码兑现核验**（对照 `design.md` §2 与 `impl-summary.md` §0 实读源码验证）、团队规范异常优先核查（只报 `❌ 违规`）、存量测试防删行削弱、隐式决策提示与去 AI 味（编号 `FC-*`）；
     - **视角 2（`MODE: AUDIT`, `FOCUS: DEFECT`, `round = <review_round>`）**：仅加载 `java-code-review-core` + `java-backend-pitfalls`，专注 Java 后端排雷（`TX/SQL/CONC/SEC/JAVA`）、SQL/DDL 四方一致性、删除行副作用、`git grep` 影响面、故障模式与跨版本灰度兼容（编号 `FD-*`）；
     - 两个视角均传入：`<CHANGE_DIR>/ai/diff-index.txt`、`ai/spec.md`、`ai/impl-summary.md`、`design.md`（若存在 `ai/tasks.md` 可选传入；`round >= 2` 附上一轮 `ai/audit-r<N-1>-merged.json`）。
   - **情形 2：`reviewRoute == SINGLE` 或 Fast Lane 首轮** → **派发 1 个 `java-reviewer`（`MODE: AUDIT`, `FOCUS: ALL`, `round = 1`）**：
     - 传入 `ai/diff-index.txt`、`ai/spec.md`、`ai/impl-summary.md`（Standard Lane 附 `design.md`，Fast Lane 省略 `design.md`）。
   - **情形 3：`reviewRoute == INCREMENTAL_SINGLE`（复审轮默认路径，增量 Hunk `<= 15`）**：
     - 仅派发 **1 个 `java-reviewer`（`MODE: AUDIT`, `FOCUS: ALL`, `round = <review_round>`）** 走极简增量复审路径，传入 `ai/diff-index.txt`（含 `[CHANGED_THIS_ROUND]` 与 `PRECHECK`）、`ai/spec.md`、`ai/impl-summary.md` 与上一轮合并后的 **`<CHANGE_DIR>/ai/audit-r<N-1>-merged.json`**（不重读 `design.md` 与无关规范）。
   - **结构化 JSON 返回与脚本确定性合并**：所有 `MODE: AUDIT` 均**返回严格符合 `java-reviewer.md` 定义的单个 JSON 代码块**；主会话将其分别落盘为 `<CHANGE_DIR>/ai/audit-r<N>-<focus>.json`，并调用 `reviewdeck_local.py render-review` 由脚本确定性去重合并（同文件 ±5 行内合并、保留较严级别）并产出 `audit-r<N>-merged.json` 与综合 `verdict`/`counts`：
     ```bash
     python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" render-review \
       --index <CHANGE_DIR>/ai/diff-index.json \
       --audit <CHANGE_DIR>/ai/audit-r<N>-all.json \
       --merged-json <CHANGE_DIR>/ai/audit-r<N>-merged.json \
       --round <N>
     # 双视角时传入两个 --audit：--audit .../audit-r<N>-contract.json --audit .../audit-r<N>-defect.json
     ```
3. **根据脚本输出的综合 `verdict` 流转**：
   - **存在 P0 或 P1（`verdict == BLOCKED`），且 `review_round <= MAX_FIX_ROUNDS`**：
     1. 派发新的 `java-coder` subagent（**`MODE: FIX`**），仅传入 `MODE: FIX`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md` 与 `<CHANGE_DIR>/ai/audit-r<N>-merged.json` 中的 P0/P1 问题清单，要求走极简上下文定点修复生产代码（**不新增测试用例**）、跑通受影响模块 `test-compile` 与直接关联的存量测试类（如有，不跑全量 `mvn test`），并在 `ai/impl-summary.md` 顶部更新门禁实录、在 §4《修复前后对照表》追加本轮记录。
     2. `review_round += 1`，备份上一轮 `ai/diff-index.json` → `ai/diff-index.prev.json`，回到步骤 4.1.1（加 `--prev-index`）复验。
   - **无 P0/P1（`PASS` / `PASS_WITH_COMMENTS`），或已达到 `MAX_FIX_ROUNDS` 熔断上限**：进入 **4.2 确定性生成验收评审单 `cr-review.md`**。

### 4.2 确定性生成验收评审单 `<CHANGE_DIR>/cr-review.md` 与度量归档（脚本出骨架 + 主会话补 3 句话速览）

审计收敛后，直接调用 `reviewdeck_local.py render-review`（附加 `--out`、`--impl-summary`、`--design`、`--metrics-out`，若并行补测已产出 `ai/diff-coverage.json` 一并传入 `--coverage` 自动升级对应 AC 状态为 `🧪 单测通过`）由脚本确定性生成 **`<CHANGE_DIR>/cr-review.md`** 与 **`<CHANGE_DIR>/ai/metrics.json`**（**不再由 LLM 手工合并去重，不再启动 `MODE: NARRATE`，不再生成 `cr-review.html` 与 `review-data.json`**）：
```bash
python ".agents/plugins/java-spec-suite/skills/cr-brief-generator/scripts/reviewdeck_local.py" render-review \
  --index <CHANGE_DIR>/ai/diff-index.json \
  --audit <CHANGE_DIR>/ai/audit-r<N>-<focus>.json \
  --merged-json <CHANGE_DIR>/ai/audit-r<N>-merged.json \
  --impl-summary <CHANGE_DIR>/ai/impl-summary.md \
  --design <CHANGE_DIR>/design.md \
  --coverage <CHANGE_DIR>/ai/diff-coverage.json \
  --metrics-out <CHANGE_DIR>/ai/metrics.json \
  --lane standard \
  --round <N> \
  --out <CHANGE_DIR>/cr-review.md
```
> `--coverage` 与 `--design` 文件不存在时脚本自动忽略。`ai/metrics.json` 轻量记录本单 `lane / reviewRoute / prodFiles / changedLines / fixRounds / counts / acCount / diffLineCov`，供团队积累数据回调阈值。

脚本自动完成以下确定性内容后，主会话仅需**补写/润色 §1「做了什么（3 句话速览）」与 §5.2 结构化上线检查单**（约 5 秒完成）：
- **首屏 3 行**：自动填好「能否提交」结论、评审轮次与 `P0/P1/P2` 统计、编译门禁实测与规模；
- **§2 人工必看 Hunk 清单（3~5 处，可点击链接）**：脚本按 findings、红线、事务、SQL/DDL、权限、删除行权重自动筛出 Top 3~5 处改动点及“建议重点看什么”，让人工 CR 无需通读全量 Diff；
- **§3 Spec / Design 验收核对**：自动输出 `AC-1..N` 代码落点并**区分验证强度**（`🔎 审计符合（未实跑）` / `🧪 单测通过` / `🌐 verify 通过` / `❌ 缺漏/偏差`），并展示 `ContractLock`、`pom.xml` 与存量测试删行核对结论；
- **§4 检出问题与项目规范核查**：去重后的全部 P0/P1/P2 问题与团队规范违规/例外；
- **§5 编码期隐式拍板、结构化上线检查单（勾选框）与待验证项** + **文末折叠区**（生产变更文件清单与修复轮次记录）。

**完成标准**：`<CHANGE_DIR>/cr-review.md` 与 `<CHANGE_DIR>/ai/metrics.json` 已落盘且 §1 速览与上线检查单已补全。

---

## 阶段 5：人工 CR 定点修订闭环（用户提出修改意见时触发）

当用户审阅 `<CHANGE_DIR>/cr-review.md` 后直接提出修改意见（或用户通过独立 `/cr-html` 打开审阅台复制修改指令粘贴回对话）时：

1. 解析用户的逐条修改意见（含 `文件:行号` 或采纳的 P2/隐式决策改法）。
2. 派发新的 **`java-coder` subagent（`MODE: FIX`）**，传入 `MODE: FIX`、`<CHANGE_DIR>/ai/spec.md`、`<CHANGE_DIR>/ai/impl-summary.md` 与本轮人工修改清单，按极简上下文逐条定点修改生产代码（不新增测试用例）、跑通受影响模块 `test-compile` 与直接关联的存量测试类（如有，不跑全量 `mvn test`），并在 `ai/impl-summary.md` 顶部更新门禁实录、在 §4《修复前后对照表》追加记录。
3. 备份 `ai/diff-index.json` → `ai/diff-index.prev.json`，重新执行 4.1 增量复验，复验通过后直接刷新 `<CHANGE_DIR>/cr-review.md`（若用户之前用 `/cr-html` 生成过 `cr-review.html`，提示其可按需重新执行 `/cr-html <CHANGE_DIR>` 刷新页面）。

---

## 6. 最终交付给用户与按需补测确认

用精炼的中文向用户汇报：
1. **最终状态**：`✅ 可直接提交` / `🟡 确认建议后提交` / `❌ 阻断（熔断）`，经历轮次、`AC-1..N` 逐条兑现汇总与定向编译/存量测试结果；
2. **产物路径**：优先给出 **`<CHANGE_DIR>/cr-review.md`**（验收与提交评审单）与 `<CHANGE_DIR>/design.md` 路径（AI 中间文件统一收纳在 `<CHANGE_DIR>/ai/`）；
3. **关键提示**：列出 1~3 个最需人工拍板、规范例外或上线留意的点（高影响 P2 / 隐式拍板 / DDL 迁移等）；
4. **【若尚未补测，主动询问是否顺手补测】**：若阶段 1 已开启并行补测且已回写 `cr-review.md`，直接汇报单测与增量覆盖率结果即可；若尚未补测，在汇报末尾询问一句：
   > 「是否需要顺手执行 `/gen-tests` 补齐单元测试（完成后自动回写 `cr-review.md` §3 将 AC 升级为 `🧪 单测通过` 并附 JaCoCo Diff 增量覆盖率）？（回复**需要/补测**则立即执行；回复**不需要/跳过**则结束）」
   - 若用户确认**需要**：加载 `java-test-generation` 技能，派发 `java-tester` 完成补测并自动回写 `<CHANGE_DIR>/cr-review.md`；
   - 若用户回复**不需要/跳过**：流程结束。
5. **其他按需命令**：
   - **可视化逐行 CR（个人按需）**：随时运行 **`/cr-html <CHANGE_DIR>`** 单独生成离线交互式 `cr-review.html`；
   - **端到端实测验证**：若仓库存在 `.agents/skills/verify-*/SKILL.md`（或 `.opencode/skills/verify-*/SKILL.md`），运行 **`/verify <目标功能>`** 做真实环境接口与 DB/MQ 验证；PR 合并后可将 `<CHANGE_DIR>` 移入 `docs/specs/archive/` 归档。
