# Java Spec-Driven AI 编码流程规范

本目录沉淀了一套面向 Java 后端项目的 **Spec 驱动 AI 编码流程**（已接入 OpenCode），核心目标：**人类评审前移到技术方案期、编码期贯彻去“AI 味”克制原则、审查期采用独立上下文双阶段验真，并自动生成高密度 CR 导读卡**。

---

## 一、 流程总览

```text
用户输入需求（/spec-dev <需求描述>）
  │
  ├─ [快速分流] 单文件/低风险小改 ──▶ Fast Lane（简版诊断 → Coder 修复+单测 → Reviewer 轻量审查）
  │
  └─ [标准需求] 新功能/改表/核心链路 ──▶ Standard Lane（完整 4 阶段）：
       │
       ├─ 阶段 1：需求澄清 + 技术方案（主会话）
       │    读代码上下文 → 1~2 轮精准追问 → 输出 docs/specs/changes/<id>/design.md
       │    ⏸️【人工门禁】用户确认技术方案后才放行
       │
       ├─ 阶段 2：契约与任务拆解（主会话）
       │    基于已确认的 design.md 在 ai/ 子目录生成 spec.md（精确契约+AC）与 tasks.md（分层原子任务）
       │
       ├─ 阶段 3：独立编码（@java-coder 子 Agent，MODE: IMPLEMENT）
       │    按阶段按需加载技能 → 故障预演 + 真 Red→Green → 过 Maven 门禁 → 写精简 ai/impl-summary.md
       │
       └─ 阶段 4：独立代码评审 + 按需 CR 审阅台（@java-reviewer 只读子 Agent）
            全新上下文 + 禁止改代码；确定性 Python 脚本先生成 ai/diff-index.json 并完成 0-Token 预检（Surefire 时效/契约锁/红线正则/规模分级）
            4.1 AUDIT（按规模自适应：常规单视角 FULL / 大变更双视角并行 CONTRACT + DEFECT → Checker 扫描 → Judge 反向验真）
            ├─ 发现 P0/P1 且回环 < 2 次 ──▶ 打回 @java-coder（MODE: FIX）定点修复 ──▶ 标 [CHANGED_THIS_ROUND] 极简增量复验
            └─ 无 P0/P1 或达到熔断上限 ──▶ ⏸️ 汇报审计结论并询问用户是否生成 cr-review.html
                 ├─ 用户确认需要 ──▶ 4.2 NARRATE + 确定性渲染 cr-review.html 与 cr-brief.md
                 └─ 用户跳过 ──▶ 直接结束本次流程

       └─ 阶段 5（按需）：人工在 cr-review.html 提修改意见 → 一键复制粘贴回 OpenCode
            主会话派发 @java-coder 定点修改 + 重跑单测 → @java-reviewer 复验并刷新 cr-review.html
```

---

## 二、 目录结构

### 1. 工具与规范组件（跨团队可直接复用）

```text
.opencode/
├── commands/
│   └── spec-dev.md                      # 唯一日常入口命令：/spec-dev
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
│       ├── design.md                    # 给人看的技术方案（阶段 1 人工拍板）
│       ├── cr-review.html               # 交互式 CR 审阅台（阶段 4.2 经用户确认后按需生成）
│       ├── cr-brief.md                  # Git 归档用精简 CR 导读卡（随审阅台同步渲染）
│       └── ai/                          # AI 与脚本中间文件（人类日常无需关注）
│           ├── spec.md                  # 给 AI 与测试验收的精确契约
│           ├── tasks.md                 # 分层原子任务清单与勾选状态
│           ├── impl-summary.md          # Coder 精简交接单（门禁实录 / 实现决策日志 / 修复对照）
│           ├── base.txt                 # 锁定的 Git Diff 基线 SHA
│           ├── contract-lock.json       # design.md / ai/spec.md SHA-256 契约锁（防编码期误改）
│           ├── diff-index.json / .txt   # 确定性脚本生成的全量 Diff Hunk 索引与 PRECHECK 预检报告
│           └── review-data.json         # Reviewer 输出的结构化导读 JSON（仅生成审阅台时产出）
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
3. 如团队已有自己的 `AGENTS.md`、`RULE.md`、`CLAUDE.md` 或 `.opencode/rules/*.md`，脚本与 Agent 会自动发现并按改动路径筛选生效，评审阶段会在 `cr-brief.md` 中输出**《团队规范合规核对表》**逐条核验。推荐为关键硬规范加上 `[RULE-ID]`、生效路径、级别（`P0`/`P1`/`P2`）与 1 行反例；凡可用正则精确识别的硬红线，还可额外补充 `- **机检正则**：\`...\``，由 `reviewdeck_local.py index` 在 LLM 评审前 100% 确定性扫出。
4. 无需修改任何 Skill 主体即可直接使用 `/spec-dev`。
