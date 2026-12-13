# `review-data.json` 结构契约（v3）

本文件定义 `java-reviewer`（`MODE: NARRATE`）输出、由 `reviewdeck_local.py render` 消费的 v3 JSON 契约（完全向后兼容 v2 字段）。**严禁在 JSON 中手抄大段代码 Diff 或上下文源码**——代码 Diff、完整方法体、未改动上下文片段、全仓 `git grep` 调用点与 Surefire 实测结果均由脚本确定性注入。

```json
{
  "title": "优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览",
  "changeDir": "docs/specs/changes/20261206-coupon-risk-preview",
  "round": 2,
  "verdict": "PASS_WITH_COMMENTS",
  "summary": "1 句概括本次上线核心项数、测试通过情况与是否无阻断 Bug（具体能力拆到下方 summaryHighlights 逐条列出）。",
  "summaryHighlights": [
    "核心能力 1（用业务人话一句话说清）",
    "核心能力 2（用业务人话一句话说清）"
  ],
  "slopAudit": "通过（无新增第三方依赖、无多余抽象层、代码风格与原仓库一致）",
  "gates": {
    "compile": "✅",
    "tests": "✅ 40/40",
    "staticAnalysis": "未配置"
  },
  "loopHistory": "第 1 轮自动审查发现 1 处必改缺陷并已自动修复补测，第 2 轮复检通过，剩余 2 条可选优化供你决定。",
  "behaviorChanges": [
    {
      "id": "B-1",
      "scenario": "老券单用户使用次数",
      "before": "无限制，同一用户可重复核销同一券",
      "after": "默认 per_user_limit=1，超限返回 409 COUPON_EXHAUSTED",
      "who": "存量用户 / 既有种子券",
      "needsAck": true,
      "file": "pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java",
      "line": 109
    }
  ],
  "decisions": [
    {
      "id": "D-1",
      "title": "以 t_coupon_usage 流水作为退券幂等唯一事实源",
      "choice": "新增流水表，退券按 CONSUMED→RELEASED 影响行数=1 才回补 remaining_count",
      "impl": [
        { "file": "pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java", "line": 152, "label": "PricingRiskService#releaseCoupon" }
      ],
      "tests": [
        "PricingRiskServiceTest#releaseCoupon_whenUsageReleased_restoresRemainingCountOnce",
        "PricingRiskServiceTest#releaseCoupon_whenUsageAlreadyReleasedOrCodeMismatch_neverRestoresRemainingCount"
      ]
    }
  ],
  "implicitDecisions": [
    {
      "id": "ID-1",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 119,
      "decision": "算价抛 BizException 时仅对 RPC_CALL_FAILED 触发退券补偿，确定性业务拒绝不补偿",
      "why": "COUPON_INVALID/COUPON_EXHAUSTED 在下游已回滚，重复退券无意义且增 RPC 负担；读超时/响应丢失才可能下游已提交",
      "alternatives": "所有异常一律无条件调用幂等 releaseCouponSafely（更保守，但多一次无效 RPC）",
      "needsDecision": true,
      "source": "ai/impl-summary.md"
    }
  ],
  "architectureGraph": {
    "nodes": [
      { "id": "n-ctrl", "label": "OrderController", "sub": "createOrder / previewOrder", "status": "modified", "groupId": "group-preview", "step": 1, "col": 0, "row": 0 },
      { "id": "n-create", "label": "OrderService#createOrder", "sub": "聚合 + orderNo前移 + 补偿", "status": "modified", "groupId": "group-order-create", "step": 1, "col": 1, "row": 0 },
      { "id": "n-preview", "label": "OrderService#previewOrder", "sub": "只读试算 (dryRun=true)", "status": "new", "groupId": "group-preview", "step": 2, "col": 1, "row": 1 }
    ],
    "edges": [
      { "from": "n-ctrl", "to": "n-create", "label": "POST /orders" },
      { "from": "n-ctrl", "to": "n-preview", "label": "POST /preview" }
    ]
  },
  "failureModes": [
    {
      "scenario": "算价 RPC 读超时但下游已提交核销",
      "expected": "当前代码已捕获 RPC_CALL_FAILED，按同一真实 orderNo 触发幂等退券后再抛异常，订单不落库",
      "gap": "",
      "evidence": "OrderService.java:116-122 + OrderServiceTest#createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows",
      "tests": ["OrderServiceTest#createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows"],
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 119,
      "status": "✅ 已验证"
    }
  ],
  "impactAnalysis": [
    {
      "component": "PricingRiskService#releaseCoupon（老退券逻辑改为按流水幂等回补）",
      "changeType": "老逻辑替换",
      "symbol": "releaseCouponSafely",
      "file": "pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java",
      "line": 149,
      "affectedCallers": "订单取消（cancelOrder）及下单失败的 4 处补偿路径",
      "callerImpact": "调用方式不变，但历史上没有核销流水的老订单在取消时将不再回补剩余券数（避免重复退券）",
      "actionRequired": "📣 上线前确认运营/客服知晓「历史无流水老单取消不回补券」口径；若需兼容请改用备选方案",
      "compatibility": "⚠️ 行为变更：历史无流水订单取消不再回补（见 B-2）",
      "regressionCheck": "PricingRiskServiceTest 2 例 + OrderServiceTest cancel/refund 全绿",
      "risk": "medium"
    }
  ],
  "acMatrix": [
    {
      "id": "AC-1",
      "decisionRef": "D-3",
      "summary": "下单：近 24h 聚合下传 + orderNo 前移且落库号与算价号一致",
      "impl": "OrderService.java:createOrder",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 89,
      "test": "OrderServiceTest#createOrder_passesRecent24hAggregateAndRealOrderNoToRiskAndPricing",
      "status": "✅"
    }
  ],
  "ruleSources": ["CONSTITUTION.md", "RULE.md", "AGENTS.md"],
  "ruleLedger": [
    {
      "id": "RULE-TX-01",
      "summary": "写事务必须 rollbackFor=Exception.class 且 MQ 仅 afterCommit 发布",
      "source": "RULE.md",
      "severity": "P1",
      "status": "✅ 合规",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 59,
      "evidence": "createOrder / calculateAndConsumeCoupon / releaseCoupon 均标注 rollbackFor=Exception.class"
    }
  ],
  "focusPoints": [
    {
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 119,
      "topic": "补偿触发条件边界（关联 ID-1）",
      "reason": "确认仅 RPC_CALL_FAILED + RuntimeException 回补是否覆盖所有下游已提交场景。"
    }
  ],
  "groups": [
    {
      "id": "group-order-create",
      "kind": "feature",
      "flowType": "sequence",
      "title": "下单主链路：近 24h 风控 + 锁券限次核销 + 异常补偿",
      "entryPoint": "POST /api/v1/orders → OrderService#createOrder",
      "risk": "high",
      "description": "从下单入口出发，自顶向下串联近 24h 聚合、单日风控、FOR UPDATE 核销与失败补偿闭环。",
      "flow": [
        { "label": "createOrder 聚合 & 单号前移", "step": 1, "status": "modified", "relation": "call" },
        { "label": "checkRisk 单日风控", "step": 2, "status": "modified", "relation": "call" },
        { "label": "FOR UPDATE 锁券核销", "step": 3, "status": "modified", "relation": "call" },
        { "label": "本功能新增字段/契约", "step": 4, "status": "modified", "relation": "model" }
      ],
      "steps": [
        {
          "title": "入口编排：近 24h 消费聚合与 orderNo 前移",
          "relation": "call",
          "entryTag": "",
          "narrative": "接收下单请求后，提前生成真实 orderNo 并查询用户近 24 小时有效订单实付金额，随后将两者一并传给下游风控与算价服务。提前生成单号可确保核销流水、失败补偿与最终落库共用同一单号，避免失败后无法幂等退券。",
          "refs": ["D-3", "D-4"],
          "hunks": [8, 11, 6, 12],
          "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
          "line": 89,
          "callLinks": [
            { "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java", "line": 95, "match": "checkRisk", "targetStep": 2, "label": "调用步骤 2：checkRisk 单日风控" }
          ],
          "context": []
        }
      ],
      "fileRoles": {
        "order-service/src/main/java/com/company/orderhub/service/OrderService.java": { "role": "core", "label": "入口编排", "defaultCollapsed": false },
        "order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java": { "role": "test", "label": "单元测试", "defaultCollapsed": true }
      },
      "hunks": [6, 7, 8, 9, 11, 12, 13, 14]
    },
    {
      "id": "group-foundation",
      "kind": "foundation",
      "flowType": "parallel",
      "title": "底座与契约附录：共享 RPC DTO、实体配置与 DDL",
      "entryPoint": "按需查阅（读完业务主链路后再核对字段与迁移脚本）",
      "risk": "medium",
      "description": "跨服务可空字段扩展、实体字段、风控配置与新/存量库 DDL 脚本。",
      "flow": [
        { "label": "RPC DTO 扩展", "step": 1, "status": "modified" },
        { "label": "实体与风控配置", "step": 2, "status": "modified" },
        { "label": "DDL & 存量迁移", "step": 3, "status": "new" }
      ],
      "steps": [],
      "fileRoles": {},
      "hunks": [1, 2, 3, 63, 68]
    }
  ],
  "findings": [
    {
      "id": "F-1",
      "severity": "P1",
      "ruleRef": "PITFALL-CONC-02",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 119,
      "title": "券核销后算价超时或扣库存异常路径缺退券补偿",
      "reason": "第 1 轮仅在 deductStock==0 与 insert 异常时回补；算价超时或扣库存抛运行时异常会永久占用单用户限次额度。",
      "suggestion": "将 calculatePrice 与 deductStock 合并进 try 块，仅对 RPC_CALL_FAILED 与 RuntimeException 按真实 orderNo 回补。",
      "needsDecision": true,
      "fixedInLoop": true,
      "fixedInRound": 1,
      "fixNote": "已在第 2 轮核销：OrderService.java:106-127 已合并补偿并新增 3 条回归单测。"
    }
  ]
}
```

## v3 关键字段说明与质量约束

- **`summary` / `summaryHighlights[]` / `loopHistory` / `slopAudit`**：全部面向业务与研发评审者用自然中文撰写；`summary` 限 1 句总览结论，2 项及以上核心能力一律拆入 `summaryHighlights[]` 编号分条列出（不揉成一大段）；屏蔽 Agent 内部流水线名词（如 `FOCUS: CONTRACT/DEFECT`、`MODE: FIX`、`SLOP-01..06`）。
- **`findings[].needsDecision` & `implicitDecisions[].needsDecision`**：
  - `findings`：双视角同一问题必须去重合并；`P0`/`P1` 及涉及安全权限、事务/资金/库存一致性、弱依赖超时容错、配置边界的 `P2` 设 `needsDecision: true` 置顶首页；纯注释/单测微调设 `needsDecision: false`（自动折叠，不干扰拍板）；
  - `implicitDecisions`：仅影响运行行为、异常策略、数据一致性或兼容性的拍板设 `needsDecision: true`；常规判空、构造器参数位、反射单测等工程细节设 `needsDecision: false`（自动折叠备案）。
- **`behaviorChanges[]`**：`needsAck` 仅在确实改变老用户/老数据/老调用方既有预期时设 `true`，纯新增能力或向后兼容扩展设 `false`。
- **`focusPoints[]`**：推荐留空 `[]`，避免与 `findings`/`implicitDecisions`/`behaviorChanges` 重复。
- **`architectureGraph`**：可选；传入 `nodes` (`col`, `row`, `status`: `new|modified|reuse`, `groupId`, `step`) 与 `edges` (`from`, `to`, `label`)，同时渲染 HTML 离线 SVG 全景图与 MD Mermaid 图。
- **`groups[]` 分组与归属规则**：
  - 按**端到端业务场景**分组（核心主链路排 `01, 02...`）；
  - **归属明确的实体字段、入参 DTO、错误码、局部查询补列直接归入对应业务功能组**（使用 `relation: "model"` 步骤排在执行步骤之后，并说明是哪个功能新增的字段）；
  - 最后的 `foundation` 组（`kind: "foundation"`，`flowType: "parallel"`）仅保留跨多功能的数据库 DDL / 增量迁移脚本或全局公共配置。
- **`groups[].steps[]` 导读规范**：
  - **`relation`**：`"call"`（默认，渲染 `→` 同步调用）、`"lifecycle"`（跨请求后续时机，渲染 `⋯ 后续时机 ⋯▸`）、`"sibling"`（同主题下另一独立入口，渲染 `｜` 分隔并填 `entryTag` 说明与前几步的关系）、`"model"`（本功能配套新增的实体/DTO/错误码，渲染 `｜` 分隔）；
  - **`narrative`**：**2~3 句（80~160 字）**，自然中文说明「这个方法做什么（输入/动作/输出）+ 为什么这样设计 + 如何衔接下一步」；
  - **`callLinks[]`**：标注本步哪一行调用了后续步骤的方法（`{ file, line, match, targetStep, label }`），HTML 会高亮该行并附一键跳转胶囊（脚本也会自动补全方法与事件调用）；
  - **`context[]`（宁缺毋滥）**：同方法内未改动代码由「查看完整方法」按钮承接，本次 Diff 已包含的新代码也不重复贴入；仅在需要对照**另一个未改动文件/方法**时才填，且 `label` 说明对照目的；
  - 单元测试 Hunk 归入所属业务组的 `group.hunks`，不单独建 `steps[]` 或 `flow[]`。
- **`impactAnalysis[]`**：仅收录本次改动修改或波及的**存量老代码/老接口/老表**（纯新增接口/方法不收录）；每条须写清 `changeType`、`symbol`（供脚本 `git grep`）、`callerImpact`（受影响的调用方具体发生了什么变化）与 `actionRequired`（明确说明人/发布/联调后续要做什么，已在本 PR 同步处理完的写「✅ 无需你额外操作，…」）；`high`/`medium` 首页置顶，`low` 自动折叠。
- **`failureModes[]` / `acMatrix[]` / `decisions[].tests`**：`expected`（或 `implementedDefense`）只写当前代码中**已经实现**的防御逻辑；若存在尚未覆盖的风险缺口，单独填 `gap` 字段；因编码期不新增单测，对应 `tests` 字段按实际留空 `[]`（或仅填命中的存量回归测试名，严禁虚构不存在的测试名），`acMatrix[].test` 如实填写代码审计结果或待 `/verify` 项（如 `"代码审计确认，待 /verify 实测"`）。
- **`findings[].fixedInLoop` + `fixedInRound` + `fixNote`**：保留前序轮次已修复问题，收纳在「验证与规范底账」页。
