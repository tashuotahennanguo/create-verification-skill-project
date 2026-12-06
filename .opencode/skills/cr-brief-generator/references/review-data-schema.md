# `review-data.json` 结构契约（v3）

本文件定义 `java-reviewer`（`MODE: NARRATE`）输出、由 `reviewdeck_local.py render` 消费的 v3 JSON 契约（完全向后兼容 v2 字段）。**严禁在 JSON 中手抄大段代码 Diff 或上下文源码**——代码 Diff、完整方法体、未改动上下文片段、全仓 `git grep` 调用点与 Surefire 实测结果均由脚本确定性注入。

```json
{
  "title": "优惠券限次/有效期/防重退券 + 近24小时消费风控 + 下单试算预览",
  "changeDir": "docs/specs/changes/20261206-coupon-risk-preview",
  "round": 2,
  "verdict": "PASS_WITH_COMMENTS",
  "summary": "1~2 句话概括核心变更、关键质量结论与回环修复结果。",
  "slopAudit": "通过（无多余抽象、无私加依赖、贴合原仓风格）",
  "gates": {
    "compile": "✅",
    "tests": "✅ 40/40",
    "staticAnalysis": "未配置"
  },
  "loopHistory": "第 1 轮 P1=1（F-1 补偿缺失）打回 → 第 2 轮已修复并补 3 例单测，P0=0/P1=0/P2=4 通过。",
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
      "expected": "按同一真实 orderNo 退券一次后抛出 RPC_CALL_FAILED，订单不落库",
      "evidence": "OrderService.java:116-122 + OrderServiceTest#createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows",
      "tests": ["OrderServiceTest#createOrder_whenPricingRpcFails_compensatesCouponWithRealOrderNoAndRethrows"],
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 119,
      "status": "✅ 已验证"
    }
  ],
  "impactAnalysis": [
    {
      "component": "PricingRiskService#releaseCoupon（语义改为按流水幂等回补）",
      "symbol": "releaseCouponSafely",
      "file": "pricing-risk-service/src/main/java/com/company/pricing/service/PricingRiskService.java",
      "line": 149,
      "affectedCallers": "OrderService#cancelOrder 及 createOrder 四处补偿",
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
        { "label": "createOrder 聚合 & 单号前移", "step": 1, "status": "modified" },
        { "label": "checkRisk 单日风控", "step": 2, "status": "modified" },
        { "label": "FOR UPDATE 锁券核销", "step": 3, "status": "modified" },
        { "label": "算价/扣库异常补偿", "step": 4, "status": "modified" }
      ],
      "steps": [
        {
          "title": "入口编排：近 24h 消费聚合与 orderNo 前移",
          "narrative": "提前生成 orderNo 使核销流水、失败补偿与落库订单共用同一单号，同时聚合近 24h 有效订单实付下传风控。",
          "refs": ["D-3", "D-4"],
          "hunks": [8, 11, 6, 12],
          "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
          "line": 89,
          "context": [
            {
              "label": "未改动上下文：createOrder 前置幂等查重与商品校验",
              "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
              "startLine": 59,
              "endLine": 83
            }
          ]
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
      "fixedInLoop": true,
      "fixedInRound": 1,
      "fixNote": "已在第 2 轮核销：OrderService.java:106-127 已合并补偿并新增 3 条回归单测。"
    }
  ]
}
```

## v3 关键字段说明与精炼约束

- **`summary`**：限 1~2 句（≤ 80 字），概括核心机制变化与回环结论，不罗列接口/文件名清单。
- **`behaviorChanges[]` / `decisions[]` / `implicitDecisions[]`**：贯穿 `design.md` 与 `ai/impl-summary.md` 的核心追溯与决策数据；`behaviorChanges[].needsAck` 仅在确实影响存量用户/灰度/老数据时设 `true`，常规增强设 `false`（自动折叠）。
- **`focusPoints[]`（可选，推荐留空 `[]`）**：为杜绝信息重复，凡已在 `findings`、`implicitDecisions` 或 `behaviorChanges` 写清的事项，**严禁再重复填入 `focusPoints`**；留空即可。
- **`architectureGraph`**：可选；传入 `nodes` (`col`, `row`, `status`: `new|modified|reuse`, `groupId`, `step`) 与 `edges` (`from`, `to`, `label`)，脚本会同时在 `cr-review.html` 渲染可点击离线 SVG 全景图、在 `cr-brief.md` 渲染 Mermaid `flowchart LR`；若省略则脚本自动推导。
- **`groups[]` 分组与排序规则**：按**端到端业务场景**分组（核心高风险主链路排 `01, 02...`），**禁止按微服务模块或文件类型硬拆**；共享 DTO / 实体字段 / 配置 / DDL 归入**最后一个底座组**（`kind: "foundation"`，`flowType: "parallel"`）。每组填写 `entryPoint` 指明触发入口或按需查阅说明。
- **`groups[].steps[]`**：Walkthrough 导读步骤数组，**必须遵循 Top-Down 自顶向下调用顺序（入口 → 编排 → 跨服务/核心逻辑 → SQL 落点 → 异常补偿），严禁把 DTO/DDL 放第一步、严禁把单元测试写成独立步骤**（测试 Hunk 归入所属业务组的 `group.hunks` 即可，脚本会自动收纳到组底折叠测试区）。`narrative` 限 1~2 句（≤ 70 字）只写 **Why**；`refs` 仅填最核心的 2~4 个编号；跨场景共享方法通过 `context[]` 实读核心分支行（仅传路径与起止行号）。
- **`groups[].flowType` 与 `flow[]`**：`flowType` 为 `"sequence"`（业务调用链路，默认渲染 `→` 箭头）或 `"parallel"`（底座/并列目录，渲染 `·` 分隔，绝不误导成调用链）；`flow[]` 为对象数组 `{ label, step, status }`（仅含生产步骤，不含单测节点）。
- **`impactAnalysis[].symbol` & `risk`**：传精确 Java 类名/方法名/表名，脚本自动运行 `git grep -n` 附带全仓真实调用点列表；`high`/`medium` 风险组件置顶展示，`low` 风险向后兼容组件自动折叠。
- **`findings[].fixedInLoop` + `fixedInRound` + `fixNote`**：保留前序回环已修好的问题，收纳在「验证底账」页供抽查，不干扰首页未决清单。
- **`failureModes[].tests` / `acMatrix[].test` / `decisions[].tests`**：写精确 `TestClass#testMethod` 名称，脚本自动与 `target/surefire-reports/TEST-*.xml` 比对并标示 `🔒 脚本核验` 或 `🤖 AI 声明`。
