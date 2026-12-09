# Java Spec-Driven AI 编码流程规范

本目录沉淀了一套面向 Java 后端项目的 **Spec 驱动 AI 编码流程**（已接入 OpenCode），核心目标：**人类评审前移到技术方案期、编码期贯彻去“AI 味”克制原则、审查期采用独立上下文双阶段验真，并自动生成高密度 CR 导读卡**。

---

## 一、 流程总览

```text
用户输入需求（/spec-dev <需求描述>）
  │
  ├─ [快速分流] 单模块/低风险小改 ──▶ Fast Lane（落盘 fast-design.md ≤ 35 行 → Coder 实现 → Reviewer 轻量审查 → cr-review.md）
  │
  └─ [标准需求] 新功能/改表/核心链路 ──▶ Standard Lane（完整 4 阶段）：
       │
       ├─ 阶段 1：需求澄清 + 技术方案（主会话）
       │    读代码上下文 → 歧义 ≤ 3 个时合并进方案一次产出 docs/specs/changes/<id>/design.md
       │    （置顶：§0 拍板清单 ≤ 5 条 + 单测策略前置拍板、§1 行为变化与对外契约清单、§2 分级 AC ≤ 8 条、§3 可点击存量影响面）
       │    ⏸️【人工门禁】对话仅展示拍板清单 + 快捷回复语法（OK / Q2=B / AC-4 删除 / 并行补测）；修订时仅回复差异
       │
       ├─ 阶段 2：执行契约增量与契约锁（主会话）
       │    生成 ai/spec.md（只写 design 之外增量、不重抄 AC、方法签名锚点；常规需求直接内置 §5 任务，拆 Phase 时才建 ai/tasks.md）
       │    执行 reviewdeck_local.py init-base 写入 ai/base.txt 与 ai/contract-lock.json（0-Token 防篡改）
       │
       ├─ 阶段 3：独立编码（@java-coder 子 Agent，MODE: IMPLEMENT）
       │    按方法签名锚点直达（同文件从下往上改）→ 仅写生产代码不新增测试 → 整批统一编译 1 次 + 关联存量测试 → 写 ai/impl-summary.md
       │
       └─ 阶段 4：独立只读代码评审（可与 /gen-tests 并行）+ 自动生成 cr-review.md
            确定性脚本生成 ai/diff-index.json + PRECHECK（统一 ReviewRoute / ContractLock / 红线正则 / 存量测试删行监控）
            4.1 AUDIT（按 ReviewRoute 自适应：SINGLE / SPLIT 双视角并行 / INCREMENTAL_SINGLE → 返回结构化 JSON）
            │   └─ 若阶段 1 已拍板开启并行补测：同步派发 @java-tester（仅写 src/test/**，与只读 Reviewer 零冲突）
            ├─ 脚本 render-review 去重合并：发现 P0/P1 且回环 < 2 次 ──▶ 打回 @java-coder（MODE: FIX）定点修复 ──▶ 增量复验
            └─ 无 P0/P1 或达到熔断上限 ──▶ 4.2 脚本 render-review 自动生成 cr-review.md（含可点击必看 Hunk Top 3~5、区分验证强度的 AC 核验表、勾选式上线检查单）并归档 ai/metrics.json

       └─ 阶段 5（按需）：人工提修改意见（/spec-fix）→ @java-coder 定点修改 → 增量复验并刷新 cr-review.md
       └─ 阶段 6（按需）：未并行补测时运行 /gen-tests 补单测并自动回写 cr-review.md；按需 /cr-html 或 /verify 端到端实测
```

---

## 二、 目录结构

### 1. 工具与规范组件（跨团队可直接复用）

```text
.opencode/
├── commands/
│   ├── spec-dev.md                      # 一站式全流程入口：/spec-dev
│   ├── spec-design.md                   # 分阶段入口（仅阶段 1）：/spec-design
│   ├── spec-code.md                     # 分阶段入口（仅阶段 2~3）：/spec-code
│   ├── spec-review.md                   # 分阶段入口（独立审查/手写代码 CR）：/spec-review
│   ├── spec-fix.md                      # 分阶段入口（仅阶段 5 定点修订）：/spec-fix
│   ├── gen-tests.md                     # 独立补测与增量覆盖率回写：/gen-tests
│   └── cr-html.md                       # 按需生成离线交互式审阅台：/cr-html
├── agents/
│   ├── java-coder.md                    # 独立编码 Subagent（读写 + 执行测试）
│   └── java-reviewer.md                 # 独立评审 Subagent（严格只读，禁止改代码）
└── skills/
    ├── spec-dev/                        # 4 阶段主编排 Skill + design/spec/tasks 模板
    ├── java-spec-execution/             # Coder 执行协议与确定性 Maven 门禁
    ├── java-anti-slop/                  # 基于 Ponytail 的 Java 去 AI 味克制编码规范
    ├── java-unit-testing/               # JUnit 5 + Mockito + AssertJ 单测规范
    ├── java-code-review-core/           # Checker → Judge 两段式审查主流程
    ├── java-backend-pitfalls/           # Java 事务/SQL/并发/安全按需排雷规则库
    └── cr-brief-generator/              # 借鉴 ReviewDeck 的 CR 导读卡 + 离线 HTML 审阅台生成器
        ├── references/                  # cr-brief-template.md & review-data-schema.md
        └── scripts/reviewdeck_local.py  # Python 3 零依赖脚本：Hunk 索引 + 单文件 HTML 渲染
```

### 2. 仓库配置与变更归档

```text
CONSTITUTION.md                          # 当前仓库的 Java 技术栈、约定与构建命令（各仓唯一需定制的文件）
RULE.md / AGENTS.md                      # 团队硬规范与仓库入口指引（评审阶段自动扫描逐条审计）
docs/specs/
├── README.md                            # 本流程说明
├── changes/
│   └── <YYYYMMDD-slug>/                 # 每次需求的独立变更包（顶层仅放给人看的产物）
│       ├── design.md                    # 给人看的技术方案（阶段 1 人工拍板；Fast Lane 为 fast-design.md）
│       ├── cr-review.md                 # 1 分钟验收评审单（阶段 4.2 脚本自动生成，含必看 Hunk 与 AC 验证强度）
│       ├── cr-review.html               # 交互式 CR 审阅台（按需独立调用 /cr-html 生成）
│       └── ai/                          # AI 与脚本中间文件（人类日常无需关注）
│           ├── spec.md                  # 技术增量契约（不重抄 AC，常规需求内置 §5 任务）
│           ├── tasks.md                 # 仅超大需求拆 Phase 时生成的任务清单
│           ├── impl-summary.md          # Coder 精简交接单（§0 AC 落点 / 门禁实录 / 隐式决策 / 修复对照）
│           ├── base.txt                 # init-base 锁定的 Git Diff 基线 SHA
│           ├── contract-lock.json       # design.md / fast-design.md / ai/spec.md SHA-256 契约锁
│           ├── diff-index.json / .txt   # 确定性脚本生成的全量 Diff Hunk 索引与 PRECHECK（含统一 ReviewRoute）
│           ├── audit-r*.json            # Reviewer 结构化审计 JSON 与脚本去重合并结果
│           └── metrics.json             # 轻量过程度量（车道、路由、规模、轮次、问题数、覆盖率）
└── archive/                             # PR 合入后可归档到此处，防止文档腐烂
```

---

## 三、 立即在本项目试用

在仓库根目录启动 OpenCode，输入：

```text
/spec-dev 给订单增加一个「修改备注」接口 PUT /api/v1/orders/{orderNo}/remark，仅允许订单归属用户在 PENDING_PAYMENT 状态下修改，且不允许修改或清除包含 VIP_LOCKED 标记的订单备注
```

或测试一个更复杂的跨模块/并发场景：

```text
/spec-dev 新增按用户维度统计订单汇总接口 GET /api/v1/orders/summary，返回各状态订单数与已支付总金额（分），支持按时间范围筛选
```

编码与评审全部完成后，如需做真实环境端到端接口与 DB/MQ 验证，可直接接续运行 `/verify`。

---

## 四、 推广到公司其他 Java 团队的方法

1. 将 `.opencode/` 下的 `commands/spec-dev.md`、`agents/java-*.md` 及 `skills/` 中这 7 个 Skill 复制（或以内部插件分发）到目标仓库；
2. 仅需在目标仓库根目录编写 1~2 页的 `CONSTITUTION.md`（写清该仓的 JDK/Spring 版本、分层约定、构建/单测/静态检查命令与禁止项）；
3. 如团队已有自己的 `AGENTS.md`、`RULE.md`、`CLAUDE.md` 或 `.opencode/rules/*.md`，脚本与 Agent 会自动发现并按改动路径筛选生效，评审阶段会在 `cr-review.md` 中输出**《项目约定与规范核查》**逐条核验。推荐为关键硬规范加上 `[RULE-ID]`、生效路径、级别（`P0`/`P1`/`P2`）与 1 行反例；凡可用正则精确识别的硬红线，还可额外补充 `- **机检正则**：\`...\``，由 `reviewdeck_local.py index` 在 LLM 评审前 100% 确定性扫出。
4. 无需修改任何 Skill 主体即可直接使用 `/spec-dev` 或分阶段命令 `/spec-design`、`/spec-code`、`/spec-review`、`/spec-fix`。

---

## 五、 流程优化改动记录（2026-12）

本轮优化围绕**修复一致性与安全漏洞**、**让人确认更精准**、**加快编码与 Review 速度**及**提升团队工程体验**四个方向完成落地，累计 22 项改动：

### 1. 一致性与安全硬伤修复（4 项）
1. **恢复 `init-base` 基线与契约锁**：阶段 2 落盘后强制执行 `reviewdeck_local.py init-base` 写入 `ai/base.txt` 与 `ai/contract-lock.json`（覆盖 `design.md` / `fast-design.md` / `ai/spec.md` SHA-256）；阶段 4 `index` 自动读取 `base.txt` 并校验契约防篡改，解决未跟踪文件 `git status` 无法感知内容修改与中途 commit 漂移基线的问题。
2. **统一审查路由字段**：`reviewdeck_local.py index` 统一输出单一路由字段 `ReviewRoute: SINGLE | SPLIT | INCREMENTAL_SINGLE`，修复旧版 `AuditScope` / `Round1Scope` 标签反置与 `SKILL.md` 字段名不一致的问题；无新增测试时自动隐藏 `AcDisplayNameCoverage` 噪音。
3. **消除规则冲突与旧文档残留**：修正 `java-anti-slop` §3 第 5 条与“编码期不新增单测”的冲突；清理 `java-coder.md` 与 `impl-summary-template.md` 中残留的 `cr-review.html` 指向（统一指向 `cr-review.md §5.1`）；同步更新本 `README.md`。
4. **收紧 `java-coder` 的 Git 权限**：在 `.opencode/agents/java-coder.md` 中将 `git checkout*`、`git restore*`、`git switch*`、`git rm*`、`git apply*`、`git revert*`、`git cherry-pick*`、`git worktree*`、`git update-ref*` 全部设为 `deny`，杜绝误丢未提交改动。

### 2. 让人确认更精准（8 项）
5. **Fast Lane 摘要落盘**：新增 `.opencode/skills/spec-dev/references/fast-design-template.md`（≤ 35 行，含根因/改法/1~3 条分级 AC/是否并行补测），落盘为 `<CHANGE_DIR>/fast-design.md` 并纳入契约锁。
6. **门禁从“读全文”改为“回答拍板清单”**：`design-template.md` §0 新增「需要你拍板（≤ 5 条）」表（含推荐 A、备选 B、不确认后果）与快捷回复语法（`OK` / `Q2=B` / `AC-4 删除` / `并行补测`）；阶段 1 门禁对话仅展示 `design.md` 路径与 §0 拍板清单，不再原样复述 §0~§3。
7. **追问与出方案合并为一次交互**：`spec-dev/SKILL.md` 阶段 1 规定歧义 `<= 3` 个且不颠覆整体架构时，不单独发起追问轮，直接将问题以 `Q-n + 推荐默认` 写入 `design.md` §0 一次产出。
8. **对外契约清单前置确认**：`design-template.md` 新增 **§1.2 对外契约与数据结构变更清单**，将接口路径、字段名、错误码与 HTTP 状态、DDL 列名/类型、MQ 事件类型等上线后不可逆命名提前到编码前给人核对。
9. **AC 分级与数量上限**：`design-template.md` §2 为 AC 增加 `重要度（核心/一般）` 与 `验证方式（单测/verify/审计）` 列，建议合并控制在 `<= 8` 条，且仅用业务语言（方法/SQL 名下沉到 `ai/spec.md`）。
10. **方案修订只给差异**：用户提出修改意见后，AI 仅修改对应条目并在 `design.md` 附录追加 1 行修订记录（`v2+`），对话中仅回复本次改动差异，不再整篇重审。
11. **源码行号做成可点击链接**：`design.md` §3 与 `cr-review.md` §2 统一使用相对路径 Markdown 链接（`[File.java:Lxx](../../../../path/to/File.java#Lxx)`），IDE 中一点直达源码。
12. **AC 结论区分验证强度**：`cr-review-template.md` 与脚本统一区分 `🔎 审计符合（未实跑）`、`🧪 单测通过`、`🌐 verify 通过`、`❌ 缺漏/偏差`，避免将“静态审计通过”误认为“已跑通测试”。

### 3. 加快编码与 Review（7 项）
13. **`spec.md` 只写技术增量，不重抄 AC**：`spec-template.md` §3 直接引用 `design.md §2` 的 `AC-1..N`，仅在需要写死代码级细节时补充 1 行增量，消除双份同步与上下文浪费。
14. **小需求合并 `tasks.md`**：常规单批需求直接将勾选任务内联在 `ai/spec.md` §5，仅超大需求（生产文件 `> 8` 个或 `>= 2` 个独立业务微服务核心改动）拆 Phase 时才单独生成 `ai/tasks.md`。
15. **方法签名锚点 + 同文件从下往上改**：`spec.md` / `tasks.md` 锚点格式统一为 `File.java :: Class#method(Params)（≈Lxx）`，约定同一文件多处修改时从下往上改以防行号漂移。
16. **Coder 上下文瘦身**：重写 `java-coder.md` 与 `java-spec-execution/SKILL.md`，将反复重复的铁律收口为单一事实源，文本体积压缩 60%+。
17. **Reviewer 输出结构化 JSON + 脚本确定性合并与渲染**：`java-reviewer` 在 `MODE: AUDIT` 仅输出标准 JSON 代码块；`reviewdeck_local.py` 新增 `render-review` 子命令，确定性完成同文件 ±5 行内 findings 去重合并、计算 `VERDICT`/`COUNTS` 并直接生成 `cr-review.md` 骨架。
18. **增加「人工必看 Hunk 清单（Top 3~5）」**：`render-review` 按 findings、红线、事务、SQL/DDL、权限、删除行权重自动筛出 3~5 处高风险改动（附可点击链接与抽查要点），让人无需通读全量 Diff。
19. **补测前置拍板并与 Review 并行 + 自动回写**：`design.md` §0 前置拍板是否开启并行补测；开启后阶段 4 并行派发 `java-tester`（仅写 `src/test/**`）与只读 `java-reviewer`；`reviewdeck_local.py` 新增 `writeback-tests` 子命令（已接入 `java-test-generation`），补测完成后自动将 `cr-review.md` 中对应 AC 升级为 `🧪 单测通过` 并附加 JaCoCo Diff 增量覆盖率。

### 4. 工程体验与度量（3 项）
20. **上线检查单结构化**：`cr-review.md` §5.2 改为勾选式上线检查单（DDL 迁移、调用方联调、配置变更、回滚预案），由脚本根据 Diff 自动生成、不涉及项自动省略。
21. **按阶段提供 4 个独立入口命令**：新增 `/spec-design`、`/spec-code`、`/spec-review`（支持直接审查日常手写代码）、`/spec-fix`，无需每次都跑全流程。
22. **轻量度量与调参归档**：`render-review --metrics-out <CHANGE_DIR>/ai/metrics.json` 自动记录每单车道、路由、文件数、改动行数、审修轮次、问题数与增量覆盖率，供团队积累数据后按实测调优阈值。
