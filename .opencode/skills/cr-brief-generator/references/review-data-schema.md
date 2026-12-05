# `review-data.json` 结构契约（v2）

本文件定义 `java-reviewer` 输出、由 `reviewdeck_local.py render` 消费的结构化 JSON 契约。**严禁在 JSON 中复制大段代码 Diff 原文**——代码、行号与方法级子 Hunk 由 `diff-index.json` 确定性提供，本 JSON 负责垂直功能分组、执行调用链、存量影响面、失败模式表、AC 矩阵、团队规范台账与行内审查意见。

```json
{
  "title": "订单申请退款与事件时间线解析",
  "changeDir": "docs/specs/changes/20261205-order-refund",
  "round": 1,
  "verdict": "PASS_WITH_COMMENTS",
  "summary": "一句话概括本次业务变更、核心实现与整体质量评价。",
  "slopAudit": "通过（无多余抽象、无私加依赖、贴合原仓风格）",
  "gates": {
    "compile": "✅",
    "tests": "✅ 15/15",
    "staticAnalysis": "未配置"
  },
  "loopHistory": "第 1 轮首审通过（P0=0/P1=0/P2=3）",
  "failureModes": [
    {
      "scenario": "并发重复退款",
      "expected": "1 个 200，其余 409 INVALID_ORDER_STATUS，不写审计/不恢复库存",
      "evidence": "单测 + OrderMapper.updateStatusIfMatch 原子条件更新",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 218,
      "status": "✅ 已验证"
    },
    {
      "scenario": "DB 异常 / 审计写入失败",
      "expected": "整个退款事务原子回滚，订单保持 PAID",
      "evidence": "@Transactional(rollbackFor = Exception.class)",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 211,
      "status": "✅ 已验证"
    }
  ],
  "impactAnalysis": [
    {
      "component": "OrderEventMessage（新增 2 个可空字段）",
      "file": "order-service/src/main/java/com/company/orderhub/dto/OrderEventMessage.java",
      "line": 20,
      "affectedCallers": "OrderEventProducer（发 MQ）、OrderEventConsumer（消费落库）",
      "compatibility": "✅ 向后兼容（新增字段默认 null，旧消息反序列化不受影响）",
      "regressionCheck": "已有下单/支付/取消单测全绿",
      "risk": "low"
    }
  ],
  "acMatrix": [
    {
      "id": "AC-1",
      "summary": "已支付订单申请退款后状态变更为 REFUNDED 并记录审计快照",
      "impl": "OrderService.java:refundOrder",
      "test": "OrderServiceTest#refundOrder_whenPaidOrderOwnedByUser_transitsToRefundedAndWritesAudit",
      "status": "✅"
    }
  ],
  "ruleSources": ["CONSTITUTION.md", "RULE.md", "AGENTS.md"],
  "ruleLedger": [
    {
      "id": "RULE-JSON-01",
      "summary": "严禁使用 Fastjson，统一使用 Jackson ObjectMapper",
      "source": "RULE.md",
      "severity": "P0",
      "status": "✅ 合规",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 240,
      "evidence": "复用注入的 ObjectMapper 序列化与解析 payload"
    }
  ],
  "focusPoints": [
    {
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 218,
      "topic": "退款并发状态机与补偿边界",
      "reason": "请确认 PAID -> REFUNDED 原子更新失败时一律 409 且不恢复库存/不退券"
    }
  ],
  "groups": [
    {
      "id": "group-impact",
      "kind": "impact",
      "title": "存量影响面与共享基础设施",
      "risk": "medium",
      "description": "改动了既有共享事件消息与 Service/Test 公共依赖；先确认不破坏老链路。",
      "flow": ["OrderEventMessage (+2可空字段)", "OrderService 注入 ObjectMapper"],
      "fileRoles": {
        "order-service/src/main/java/com/company/orderhub/dto/OrderEventMessage.java": {
          "role": "impact",
          "label": "存量契约",
          "defaultCollapsed": false
        }
      },
      "hunks": [1, 4, 5, 6, 7, 8]
    },
    {
      "id": "group-refund",
      "kind": "feature",
      "title": "功能 A：已支付订单申请退款",
      "risk": "high",
      "description": "按执行链路从入口到核心事务与回归单测一条龙审阅。",
      "flow": [
        "POST /{orderNo}/refund",
        "OrderController#refundOrder [入口]",
        "RefundOrderRequest [校验]",
        "OrderService#refundOrder [核心·事务]",
        "OrderServiceTest [单测]"
      ],
      "fileRoles": {
        "order-service/src/main/java/com/company/orderhub/controller/OrderController.java": {
          "role": "entry",
          "label": "入口路由",
          "defaultCollapsed": false
        },
        "order-service/src/main/java/com/company/orderhub/dto/RefundOrderRequest.java": {
          "role": "dto",
          "label": "入参DTO",
          "defaultCollapsed": true
        },
        "order-service/src/main/java/com/company/orderhub/service/OrderService.java": {
          "role": "core",
          "label": "核心逻辑",
          "defaultCollapsed": false
        },
        "order-service/src/test/java/com/company/orderhub/service/OrderServiceTest.java": {
          "role": "test",
          "label": "单元测试",
          "defaultCollapsed": false
        }
      },
      "hunks": [2, 24, 9, 17, 18, 19, 20, 21]
    }
  ],
  "findings": [
    {
      "id": "F-1",
      "severity": "P2",
      "ruleRef": "java-backend-pitfalls #1 异常与可观测性",
      "file": "order-service/src/main/java/com/company/orderhub/service/OrderService.java",
      "line": 242,
      "title": "审计序列化失败丢失异常根因",
      "reason": "catch JsonProcessingException 未记录日志也未保留 cause。",
      "suggestion": "在 catch 中 log.error(..., ex) 后再抛出 BizException。",
      "fixedInLoop": false
    }
  ]
}
```

## 关键字段规则

- **`groups[].title`**：**不要自带 `1.`、`2.` 序号前缀**（前端侧边栏自动编号，生成器也会兜底清洗）。
- **`groups[].kind`**：取 `impact`（存量改动与共享影响面）、`feature`（业务功能垂直切片）、`shared`（纯公共基础）、`tests`（独立回归测试）。
- **`groups[].hunks`**：按**人类阅读的调用链顺序**排列 `diff-index.txt` 中的整数 Hunk 编号（由于 `index` 已对 Java 类按方法自动拆分子 Hunk，同一个类里属于不同功能的方法应拆分到对应的 `feature` 分组中！）。
- **`failureModes[]`**：必选。按老 Reviewer 视角列出 4~8 条核心故障/边界场景（并发、越权、参数越界、序列化/外部依赖失败、脏数据降级、DB 事务回滚）及对应证据与 `file:line`。
- **`impactAnalysis[]`**：凡修改了存量共享类、存量方法、存量表结构或公共错误码，必须逐条列出波及的现有调用方与兼容性评估；纯新增无存量改动时传 `[]`。
- **`findings[].line`**：必须是目标文件**新版本右侧的实际行号**。
