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
       │    基于已确认的 design.md 生成 spec.md（精确契约+AC）与 tasks.md（分层原子任务）
       │
       ├─ 阶段 3：独立编码（@java-coder 子 Agent）
       │    加载 java-spec-execution + java-anti-slop(Ponytail) + java-unit-testing
       │    按 tasks.md 逐块实现 → 过 Maven 编译与单测门禁 → 输出 impl-summary.md
       │
       └─ 阶段 4：独立代码评审 + CR 导读（@java-reviewer 只读子 Agent）
            全新上下文 + 禁止改代码；加载 java-code-review-core + java-backend-pitfalls + cr-brief-generator
            Checker 扫描 → Judge 上下文验真降噪
            ├─ 发现 P0/P1 且回环 < 2 次 ──▶ 打回 @java-coder 修复并重跑验证
            └─ 通过或达到熔断上限 ──▶ 输出 docs/specs/changes/<id>/cr-brief.md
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
    └── cr-brief-generator/              # 借鉴 ReviewDeck 的逻辑分组 CR 导读卡生成
```

### 2. 仓库配置与变更归档

```text
CONSTITUTION.md                          # 当前仓库的 Java 技术栈、约定与构建命令（各仓唯一需定制的文件）
docs/specs/
├── README.md                            # 本流程说明
├── changes/
│   └── <YYYYMMDD-slug>/                 # 每次需求的独立变更包
│       ├── design.md                    # 给人看的技术方案
│       ├── spec.md                      # 给 AI 与测试验收的精确契约
│       ├── tasks.md                     # 分层原子任务清单与完成状态
│       ├── impl-summary.md              # Coder 交付自述与确定性门禁结果
│       └── cr-brief.md                  # 给人快速 CR 的导读卡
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
3. 如团队已有自己的 `AGENTS.md`、`RULE.md`、`CLAUDE.md` 或 `.opencode/rules/*.md`，`java-coder` 与 `java-reviewer` 会自动发现并按改动路径筛选生效，评审阶段会在 `cr-brief.md` 中输出**《团队规范合规核对表》**逐条核验。推荐为关键硬规范加上 `[RULE-ID]`、生效路径、级别（`P0`/`P1`/`P2`）与 1 行反例以最大化检出率。
4. 无需修改任何 Skill 主体即可直接使用 `/spec-dev`。
