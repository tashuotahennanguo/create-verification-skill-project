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
      "title": "下单链路：近 24h 风控聚合 + orderNo 前移与补偿闭环",
      "risk": "high",
      "description": "按执行顺序串讲下单链路的新增风控聚合、orderNo 前移与四处补偿闭环。",
      "flow": [
        { "label": "近24h聚合", "step": 1, "status": "new" },
        { "label": "orderNo前移", "step": 2, "status": "modified" },
        { "label": "算价+扣库异常补偿", "step": 3, "status": "modified" },
        { "label": "8条创建链路单测", "step": 4, "status": "new" }
      ],
      "steps": [
        {
          "title": "近 24 小时有效订单实付金额聚合",
          "narrative": "风控服务不跨库读订单表，因此在 order-service 侧通过私有辅助方法聚合近 24h PENDING_PAYMENT/PAID 实付金额，再随 RiskCheckRequest 下传。",
          "refs": ["D-4", "AC-1"],
          "hunks": [11, 8],
          "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
          "line": 87,
          "context": [
            {
              "label": "未改动上下文：PricingRiskRpcGateway#releaseCouponSafely（补偿网关如何短路空券码与吞异常）",
              "file": "order-service/src/main/java/com/company/orderhub/client/PricingRiskRpcGateway.java",
              "startLine": 46,
              "endLine": 58
            }
          ]
        }
      ],
      "fileRoles": {
        "order-service/src/main/java/com/company/orderhub/service/OrderService.java": { "role": "core", "label": "核心逻辑", "defaultCollapsed": false },
        "order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java": { "role": "test", "label": "单元测试", "defaultCollapsed": true }
      },
      "hunks": [7, 8, 9, 11, 13, 14, 15, 16, 17, 18, 19, 27, 28]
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

## v3 关键字段说明

- **`behaviorChanges[]` / `decisions[]` / `implicitDecisions[]`**：贯穿 `design.md` 与 `ai/impl-summary.md` 的核心追溯与决策数据；首页“需要你决定的事”与“设计决策落地核对”直接消费这些字段。
- **`architectureGraph`**：可选；传入 `nodes` (`col`, `row`, `status`: `new|modified|reuse`, `groupId`, `step`) 与 `edges` (`from`, `to`, `label`)，脚本渲染为可点击离线 SVG 全景调用图；若省略则脚本自动从 `groups` + `flow` 推导。
- **`groups[].steps[]`**：Walkthrough 导读步骤数组。`narrative` 限 1~3 句只写 **Why**；`context[]` 仅传文件路径与起止行号，由脚本实读仓库源码（绝不手抄代码）；`hunks[]` 列出该步骤关联的 `diff-index.txt` 编号。
- **`groups[].flow[]`**：推荐对象数组 `{ label, step, status }`（兼容旧版纯字符串数组），支持顶部 sticky 导览条点击跳转与当前步高亮。
- **`impactAnalysis[].symbol`**：传精确 Java 类名/方法名/表名，脚本自动运行 `git grep -n` 附带全仓真实调用点列表（生产/测试分离）。
- **`findings[].fixedInLoop` + `fixedInRound` + `fixNote`**：保留前序回环已修好的问题，页面以“已在上轮修复”可展开条呈现，方便人工抽查修复质量。
- **`failureModes[].tests` / `acMatrix[].test` / `decisions[].tests`**：写精确 `TestClass#testMethod` 名称，脚本自动与 `target/surefire-reports/TEST-*.xml` 比对并标示 `🔒 脚本核验` 或 `🤖 AI 声明`。
