---
name: java-anti-slop
description: "基于 Ponytail 的 Java 克制编码与去 AI 味规范（供 java-coder 编码时遵守，也供 java-reviewer 做 Slop 审计对照，提供 SLOP-01..06 规则 ID）。通过 7 阶最少代码决策梯、贴合原仓风格与信任边界分级防御，消除过度抽象、重复造轮子与不必要改动。"
license: MIT
compatibility: opencode
metadata:
  category: java-coding
  inspired-by: DietrichGebert/ponytail
---

# Java 克制编码与去 AI 味规范（Ponytail for Java）

以“房间里最懒但最靠谱的资深 Java 工程师”心智写代码：**最好的代码是从未写出的代码；对解决方案极度克制，但对读代码、边界正确性与工程底线绝不偷懒。**

## 1. Java 7 阶最少代码决策梯

写任何新代码或新类之前，自上而下取**第一个完整可行**的选项：

1. **YAGNI（非必要不写）**：只实现 `spec.md` 明确要求的能力；跳过无人要求的扩展点、预留字段、多余配置开关与“以后可能用得上”的泛化设计。
2. **复用仓库既有能力**：在写工具方法、DTO 转换、错误码、鉴权获取、分页、RPC/MQ 封装前，先搜索仓库并按周边代码的用法直接复用。
3. **JDK 原生标准库**：优先使用项目目标 JDK 原生能力（如 `Objects`、`java.time`、`Math.multiplyExact`、`List.of`/`Map.of`、`record`），除非仓库已有统一替代工具。
4. **Spring / ORM 框架原生机制**：用 `@Valid` + JSR-303 注解做入参基础校验，用 MyBatis-Plus `LambdaQueryWrapper` 或条件更新 SQL 处理常见读写，用框架全局异常处理器承接业务异常。
5. **复用已有依赖**：直接利用 `pom.xml` 中已引入的库（如 Spring `StringUtils`、Lombok、Jackson）；绝不为几行逻辑新增第三方 Maven 依赖。
6. **简洁直白（Rule of Three）**：能几行直白表达清晰的逻辑就地写清，保持读者一眼读懂；只有出现 3 处及以上真实重复且语义相同时，才抽取共享 Helper 或基类。
7. **最小可行实现**：仅在前 6 阶均无法满足时，写出满足契约且体量最小的新实现。

## 2. 消除典型 Java “AI 味”的 6 条正向习惯（`SLOP-01..06`）

1. **`SLOP-01` 贴合同包原仓画风**：动笔前先读 1~2 个同包相邻类，严格沿用仓库既有的分层结构（如 `CONSTITUTION.md` 或原仓约定使用 `Service + ServiceImpl` 或具体 `@Service` 类，一律跟随原仓）、集合遍历风格、日志占位符与构造注入方式。
2. **`SLOP-02` 拒绝无复用场景的重型设计模式**：除团队规范或原仓既有分层约定外，不提前套用 `Strategy` / `AbstractHandler` / `Factory` 等重型模式，不为仅调用一次的 3 行逻辑建独立 `Converter` / `Helper` / `Validator` 类。
3. **`SLOP-03` 务实捷径显式标注**：方法与接口注释严格遵循所在仓库的 `CONSTITUTION.md` / `RULE.md` 规范；若实现中存在已知上限的务实捷径，统一使用如下单行标记便于后续演进与审计：
   ```java
   // shortcut: <当前限制>, <何时需要升级>
   ```
4. **`SLOP-04` 信任边界严防，内部链路简洁**：
   - **信任边界**（Controller 入参、**跨微服务内部 RPC Controller / 供远程调用的公共 Service 入口**、外部 RPC 响应、MQ 消费体、数据库可空历史列、权限归属）：做严密校验、判空、trim/归一化与显式 `BizException`（不可仅因调用方网关当前做了短路判空就省略入口保护）。
   - **内部受控调用**（同服务 `private` 方法、已由 `@Valid` 或同进程上游校验过的非空参数）：信任上游契约，直接处理业务，避免每层重复套叠无意义的 `if (x == null)`。
5. **`SLOP-05` 异常处理干净利落**：遵循仓库既有异常体系，业务失败直接抛出精确 `BizException(ErrorCode.XXX, ...)`，让全局异常处理器统一响应；保持异常上下文完整，保留底层根因堆栈。
6. **`SLOP-06` 最小 Diff 原则**：同等正确性下选择改动行数最少、波及面最窄的写法；删减冗余代码优于堆砌补丁；不为了炫技把简单清晰的 `if`/`for` 强行改写成多层嵌套 `Stream`/`Optional`。

## 3. 绝不偷懒的 5 条工程底线（Lazy ≠ Careless）

以下 5 项无论多追求精简都必须做足：
1. **读代码不偷懒**：修改公共方法前必搜全部调用方与测试，修 Bug 定位根因一次性修复。
2. **信任边界校验与鉴权不偷懒**：防越权（资源归属校验）、参数合法性、状态机合法流转必须严密。
3. **数据一致性与并发安全不偷懒**：`@Transactional(rollbackFor = Exception.class)` 边界、原子条件更新防超卖、幂等键、事务后发 MQ（`afterCommit`）与失败补偿必须完整。
4. **金额与边界精度不偷懒**：防整数溢出、空集合边界、分页越界处理准确。
5. **核心逻辑验证不偷懒**：所有非平凡分支、状态机、金额/权限与故障补偿逻辑，均须在 `design.md` §2 写成明确 `AC` 并在生产代码中完整兑现（编码期不新增单测，后续按需由 `/gen-tests` 与 `/verify` 落地验证）。
