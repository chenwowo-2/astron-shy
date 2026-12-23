# Astron Agent 测评体系与数据飞轮 方案概要设计

> **文档状态**：v1.1（已确认架构选型）  
> **适用范围**：Astron Agent（Console Frontend / Console Backend / `core/agent` / `core/workflow` / `core/common`） + Langfuse v4  
> **已确认决策**：
> 1. **个人 + 团队双模式隔离**：复用 Astron 原生 `ResourceScope`（个人默认空间按 `uid` + `space_id IS NULL` 隔离，个人子空间/团队空间按 `space_id` + 成员角色隔离），在单 Langfuse Project 内通过统一作用域键 `astron_scope_key`（`personal:<uid>` 或 `space:<space_id>`）实现后端强制鉴权隔离；
> 2. **Judge 模型**：复用 Astron 现有模型管理（`resources.Model` / `OfficialModel`），经 `core/agent` 统一路由；
> 3. **覆盖形态**：同时覆盖纯对话 / RAG 知识库问答，以及含写操作工具 / MCP / RPA / Workflow 的复杂行动型 Agent（引入工具 Mock / 只读沙箱回放保护）。

---

## 一、建设背景、现状盘点与核心目的

### 1.1 现状基础盘点

| 层次 | 已有能力 | 关键代码/部署位置 | 本次需补齐的断点 |
| :--- | :--- | :--- | :--- |
| **链路观测层** | 已内置隐私脱敏的 OTel → Langfuse OTLP/HTTP 导出桥接，并支持 `core/workflow` → `core/agent` 跨服务 HMAC 签名上下文传播 | `core/common/otlp/trace/langfuse.py`、`core/workflow/service/chat_service.py`、`core/agent/service/llm_completion.py` | ① 私有化环境受控开启 `LANGFUSE_CAPTURE_INPUT_OUTPUT=true`；② `AgentRun` 持久化 `langfuse_trace_id`；③ Trace 补齐统一的 `astron_space_id` / `astron_agent_id` / `astron_version_id` / `environment` 元数据 |
| **Langfuse 底座** | 已部署 **Langfuse v4**（ClickHouse、PostgreSQL、Redis、MinIO、AI Gateway、Code Evaluator 扩展），具备 Public API v2（Evaluators、Evaluation Rules）、Datasets/Experiments、Scores v3、Annotation Queues | `/home/shy/deploy/langfuse/docker-compose.yml` | 尚未与 Astron Console 后端打通管理、空间隔离、数据集回放与结果回流 |
| **Astron 管理层** | 已具备不可变版本快照（`AgentVersion`、`PublicationCandidate`）、会话执行记录（`AgentSession`、`AgentRun`）、统一模型注册表（`Model` / `OfficialModel`）、发布审批（`Approval`） | `console/backend/astron_console/{agents,workflows,resources,publishing}` | 缺少独立的测评领域模块、评估器/模板管理、离线批量回放调度、工具回放保护与发布前质量门禁 |

### 1.2 Agent 测评的目的

1. **把“凭感觉调优”变成“可量化的工程迭代”**：修改 Prompt、切换基座模型、调整知识库参数或增改工具后，可量化回答“变好了还是变差了、在哪些维度变差了”。
2. **防止隐性退化（Regression Guard）**：修复某类 Badcase 时避免破坏原有正常场景，通过回归集守住每次发布基线。
3. **支持多维权衡（质量 × 延迟 × 成本）**：结合 Langfuse 的 Token、Latency、工具调用步数与成功率，科学选型。
4. **过程可解释与精准归因**：不仅评最终回答（Outcome），还评中间 Observation（RAG 检索、工具选择、工具入参、工作流节点），精确定位问题根因。

### 1.3 数据飞轮（Data Flywheel）的目的

静态测评集很快会脱离线上真实分布。**数据飞轮的核心是将线上生产流量持续转化为可复用的高质量评测资产**：
- 自动发现线上长尾 Badcase 与分布漂移；
- 人机协同复核确认，将高价值失败/边界样本沉淀进分层数据集；
- 实现 **Agent 优化** 与 **评估器/数据集自身修正校准** 的双闭环，越跑越准、越跑越省人力。

---

## 二、端到端总体流程设计（完整数据飞轮闭环）

```mermaid
flowchart TD
    subgraph S1["1. 执行与链路采集 (Astron Runtime → Langfuse OTLP)"]
        A1["线上/调试请求 (Chat / API / Workflow)"] --> A2["core/agent & core/workflow 执行"]
        A2 --> A3["写入 Langfuse Trace & Observations\n(含 RAG检索/工具调用/LLM生成/版本与空间元数据)"]
    end

    subgraph S2["2. 自动评估与规则触发 (Langfuse Rules & Evaluators)"]
        A3 --> B1["Evaluation Rules 规则过滤与采样\n(按 space_id / agent_id / env / 异常标记)"]
        B1 --> B2["L0 确定性规则 & Code 评估器\n(格式/工具成功/延迟/关键词)"]
        B1 --> B3["L1/L2 LLM-as-a-Judge 评估器\n(忠实度/相关性/任务完成度)"]
        B2 & B3 --> B4["写入 Langfuse Scores\n(挂载 Trace 级 & Observation 级)"]
    end

    subgraph S3["3. 异常分诊与人工审查 (Astron Review Queue ↔ Annotation Queue)"]
        B4 -->|"低分 / 高分歧 / 工具失败 / 用户点踩"| C1["自动进入人工审查队列"]
        C1 --> C2{"人工审阅与根因判定"}
    end

    subgraph S4["4. 三向修正回路 (飞轮核心引擎)"]
        C2 -->|"① Agent 真实 Badcase"| D1["编辑期望输出 & 归因标签\n(Prompt / 知识库 / 工具 / 模型)"]
        C2 -->|"② 评估器误判 (FP/FN)"| D2["修正 Evaluator Rubric/Prompt/Rules\n并加入校准集验证一致率"]
        C2 -->|"③ 数据集题目/答案过时或有误"| D3["就地修订 Dataset Item\n(保留修订记录)"]
        D1 --> E1["沉淀至分层 Dataset\n(Golden / Regression / Edge)"]
        D3 --> E1
        D2 -->|"更新评估器版本"| B3
    end

    subgraph S5["5. 离线实验与发布门禁 (Astron Experiment ↔ Langfuse Dataset Runs)"]
        D1 -->|"开发者修复 Agent / 知识库 / Workflow"| F1["生成新不可变版本快照\n(AgentVersion / Candidate)"]
        E1 --> F2["触发离线 Experiment 批量回放\n(含工具 Mock/沙箱保护 + 版本 A/B 对比)"]
        F1 --> F2
        F2 -->|"产出实验 Trace + Scores"| F3{"门禁判定\n(核心指标达标 & 无严重退化?)"}
        F3 -->|"未通过"| D1
        F3 -->|"通过"| F4["Astron 发布上线 (Publication)\n进入下一轮线上观测"]
        F4 --> A1
    end
```

---

## 三、在线测评 vs 离线测评：必要性分析与协同策略

**结论：在线测评与离线测评必须双轨并行、缺一不可。**

| 维度 | 离线测评（Offline Evaluation） | 在线测评（Online Evaluation） |
| :--- | :--- | :--- |
| **核心使命** | **发版前防线 & 科学选型**：版本对比、回归防劣化、Prompt/模型/RAG A/B 实验 | **发版后哨兵 & 飞轮燃料源**：质量监控告警、分布漂移感知、长尾 Badcase 挖掘 |
| **输入来源** | 策划维护的分层 `Dataset` | 真实线上用户流量（Chat / 分享页 / API / 渠道）的 `Trace` |
| **参考答案** | 通常具备（标准答案、期望工具调用、Mock 返回、关键事实） | 通常无参考答案（依赖上下文、检索片段、确定性规则与无参考 Judge） |
| **执行时机** | 主动触发（调试后、发版前、定时回归） | 异步准实时触发（不阻塞主对话延迟） |
| **成本控制** | 全量跑测试集（100%，可控） | 四层漏斗：L0 规则/Code 100% → L1 异常/点踩 100% 升级 → L2 LLM Judge 5%~15% 抽样 → L3 人工复核 |

---

## 四、LLM-as-a-Judge 误差消除与可信评估体系

1. **确定性评估优先（Code/Rule First）**：JSON Schema、工具选择与参数合法性、延迟、Token、敏感词红线全部由 Code/Rule 评判，零模型误差。
2. **禁用宽连续分制，采用强锚点离散 Rubric**：默认使用 **Pass / Fail** 或 **1~3 档锚点 Rubric** + Few-shot 示例 + `temperature = 0`。
3. **强制先证后分（CoT + Structured Output）**：强制裁判模型先输出 `evidence`（原文/轨迹摘录）与 `reasoning`（逐条核对 Rubric），最后输出 `score`。
4. **异构裁判防自我偏好 + Pairwise 双向 Swap 消偏**：避免用被测模型自身当裁判；A/B 对比自动正反两序 `(A,B)` / `(B,A)` 评判，结论不一致自动判 `Tie` 或转人工。
5. **Observation 级分治防长链路迷失**：RAG 检索片段、工具调用、最终生成拆开独立评估。
6. **校准集人机对齐门禁（Calibration Gate）**：每个 LLM Evaluator 可绑定 20~50 条人工金标校准集，改完 Rubric/模型自动计算 Precision / Recall / F1 / Cohen's Kappa（建议 $\kappa \ge 0.75$ 方可启用为发布门禁），并与 Langfuse 评估器版本号强绑定。

---

## 五、基础评测模板与单 Agent 差异化配置模型

采用 **L1 平台内置基础模板 → L2 空间业务模板 → L3 单 Agent 评测档案（Copy-on-Write 增量覆写）** 的三层继承模型：

| 内置模板（L1） | 自动推荐触发特征 | 默认核心 Evaluators |
| :--- | :--- | :--- |
| **1. 通用对话与指令遵循** | 所有对话 Agent 默认基线 | 回答相关性、指令遵循度、格式合规（Code）、延迟（Code） |
| **2. RAG 知识库问答** | Agent 绑定了 `AgentDataset` 知识库 | Context Precision/Recall（Obs 级）、Faithfulness 防幻觉、Answer Correctness、引用溯源（Code） |
| **3. 工具 / MCP / RPA 行动型** | 挂载了插件 / MCP / RPA / 数据库工具 | Tool Selection 准确率、入参 Schema 合规（Code）、工具执行成功率（Code）、任务完成度、步数效率 |
| **4. Workflow 多步编排** | `core/workflow` 编排应用 | 端到端输出质量、关键节点检查（Obs 级）、分支路由正确性（Code）、异常兜底率 |
| **5. 企业安全与合规基线（可叠加）** | 对外发布或生产 Agent | 越狱/注入防御、敏感信息泄露检测（Code/正则）、拒答边界准确性 |

**单 Agent 差异化协同机制**：
- 支持在单 Agent 上多模板叠加，并单独增删 Evaluator、微调 Rubric/阈值/权重、指定独立 Judge 模型（从 Astron 模型管理选择）、配置该 Agent 的在线采样 Rules 与专属 Dataset；
- 单 Agent 的修改自动 Fork 为局部覆盖配置，不污染基础模板，且支持一键恢复模板默认；
- 在线 Rule 同步至 Langfuse 时自动附加 `astron_space_id` + `astron_agent_id` + `environment == "production"` 硬过滤，防止跨 Agent/跨空间串扰与实验流量递归评估。

---

## 六、行动型 Agent 离线回放安全机制（工具 Mock / 只读沙箱 / 录制回放）

针对 Astron 中大量使用的 **写操作工具、MCP、RPA、数据库 DML 与 Workflow**，离线批量跑几十上百条测试集时若直接真实执行工具，会带来三大问题：
1. **真实业务副作用**：真实写入数据库、真实发消息/邮件、真实触发 RPA 下单或退款；
2. **结果不可复现**：外部接口状态随时间变化，或被上一条测试数据改坏，导致同一版本跑两次分数不同；
3. **成本与耗时不可控**：外部 RPA/第三方 API 动辄耗时数十秒甚至限流报错，拖垮回归实验。

为此在 `EvalAgentProfile` 与 `Experiment` 中提供 **4 种工具回放策略（按工具粒度可混配）**：

| 回放模式 | 行为说明 | 适用场景 |
| :--- | :--- | :--- |
| **`live`（真实执行）** | 所有工具按线上方式真实调用 | 纯只读查询（如知识库检索、查天气、查静态百科），或专属测试环境集成验收 |
| **`readonly_guard`（只读守卫）** | 白名单内的只读工具真实执行；未在白名单内的写操作/MCP/RPA 工具自动拦截并返回标准模拟成功/拦截占位，同时记录 Agent 尝试调用的工具名与入参 | 混合型 Agent（既查知识库又做写操作）的快速安全回归 |
| **`mock`（预设 Mock 回放）** | 在中间件层拦截工具调用：不真正调用外部服务，而是根据 Dataset Item 中的 `mock_tool_responses`（或工具级默认 Mock 规则）返回固定 JSON 结果，让 Agent 基于模拟结果继续完成推理与回复 | **离线回归首选**：零副作用、100% 可复现、可主动构造“工具超时/报错/余额不足”等边界异常场景来测 Agent 的容错能力！ |
| **`record_replay`（录制与回放，Phase 2 扩展）** | 当线上真实 Trace 转正入库 Dataset 时，自动把该次 Trace 中各工具真实的入参/出参快照一并存入 Dataset Item，后续离线重跑直接按快照回放工具响应 | 从线上真实 Badcase 沉淀的复杂多步工具/Workflow 场景 |

**工程实现落点（极轻量、无侵入）**：
- **`core/agent`**：在 `core/agent/engine/deepagents_runner.py` 的 `PlatformMiddleware.awrap_tool_call` 中，于 `await handler(request)` 之前检查请求上下文中的 `eval_tool_policy`：命中 Mock/拦截策略时，直接构造标准 `ToolMessage` 返回预设结果，并向 Langfuse 上报带 `mocked: true` 与完整 `tool_name`、`tool_args` 的 Observation，供 Evaluator 准确评估“工具选没选对、参数填没填对”。
- **`core/workflow`**：在节点执行层对指定 `plugin` / `mcp` / `rpa` / `database` 节点支持按 `node_id` 或工具名注入 Mock 输出，确保 Workflow 离线回放同样零副作用。

---

## 七、Astron 全栈集成与 Langfuse v4 对接架构

### 7.1 分层职责与数据流

- **Console Frontend（React 18 + Ant Design 5）**：在左侧导航栏新增独立一级模块 **「测评中心」**（`/evaluation/*`），复用空间状态 `spaceId`。
- **Console Backend（新增 Django App：`astron_console.evaluations`）**：
  - 负责空间鉴权与 `space_id` 强制隔离、模板/单 Agent 档案管理、离线实验与校准异步调度（基于现有 Redis + ASGI 后台任务/Worker）、复用 Astron 模型管理调用 Judge（通过 `core/agent` `/agent/v1/llm/chat/completions`）、Langfuse v4 Public API 代理与缓存、发布门禁接口。
- **Core Microservices（轻量增强）**：
  - `core/common/otlp/trace/langfuse.py`：支持按请求透传标准化 `astron_*` 元数据与 `langfuse.environment`（`production` / `debug` / `evaluation`）；
  - `core/agent` & `core/workflow`：上报标准元数据、回传 `langfuse_trace_id` 给 Console 落库、支持离线实验 `eval_tool_policy`（Mock/只读守卫）。
- **Langfuse v4（观测与评测事实存储）**：
  - 统一存储 Traces、Observations、Scores & Score Configs、Datasets & Dataset Items、Dataset Runs & Run Items、v2 Evaluators & Evaluation Rules、Annotation Queues。

### 7.2 前端核心视图与飞轮运转交互

独立页面 `/evaluation/*` 包含 6 大子模块：
1. **飞轮总览（`/evaluation/overview`）**：质量趋势 + 飞轮健康度仪表盘（线上覆盖率、待审积压、本周转正样本数、评估器平均 $\kappa$）。
2. **离线实验中心（`/evaluation/experiments`）**：绑定 Agent/Workflow 不可变版本快照、选择数据集与工具回放策略、实时进度流、双版本 A/B Diff 对比矩阵。
3. **在线观测挖掘（`/evaluation/traces`）**：按 Agent、版本、Score 区间、异常标签筛选线上 Trace。
4. **人工审查工作台（`/evaluation/review-queue`）**：自动汇聚低分、工具报错、点踩、Judge 分歧样本，支持快捷键高效批处理与一键转正入库。
5. **数据集管理（`/evaluation/datasets`）**：分层管理（Golden / Regression / Edge / Calibration）、CSV/JSON 导入、Trace 一键导入、Mock 工具响应配置、单条修订记录。
6. **评估器、规则与模板中心（`/evaluation/evaluators`）**：模板库、Evaluator 管理、校准集 $\kappa$ 验证面板、在线 Rules 配置、单 Agent 差异化配置视图。

**飞轮核心引擎 —— 一体化三栏诊断与干预抽屉**：
- **左栏**：Langfuse Trace & Observation 完整执行树（含 RAG 片段、工具入参/出参/Mock 标识、最终回答）；
- **中栏**：期望输出对比、各维度自动评分与 Judge 理由、命中规则；
- **右栏**：无需跳页即可即时完成 ① 人工覆写评分与根因归类；② **就地修改数据集条目**并单条即刻重跑；③ **侧边即时调试 Evaluator Rubric/Rules** 并用当前 Case + 校准集试跑发版；④ 一键沉淀入库 Dataset / 校准集，或带上下文跳转编辑 Agent Prompt。

---

## 八、分阶段实施路线图

- **Phase 1（链路打通 + 离线测评 MVP + 工具 Mock 安全回放）**：
  1. 补齐 `core/common`、`core/agent`、`core/workflow` 标准元数据、`langfuse_trace_id` 回传与 `eval_tool_policy`（Live / Read-only Guard / Mock）；
  2. 新建 `astron_console.evaluations` 模块、MySQL 表迁移、Langfuse v4 Adapter、Astron 模型复用 Judge 引擎；
  3. 内置 5 大基础模板 + 单 Agent `EvalProfile`；
  4. 上线前端 `/evaluation` 独立模块（数据集管理、评估器与模板管理、离线实验与双版本 A/B 对比、基础诊断抽屉与就地改 Dataset/单条重跑）。
- **Phase 2（在线测评 + 人工审查队列 + 完整数据飞轮）**：
  1. 对接 Langfuse v4 `/api/public/v2/evaluators` 与 `/evaluation-rules` 在线自动评估；
  2. 上线在线 Trace 挖掘与人工审查工作台（Review Queue + 快捷键批处理 + AI 辅助生成期望输出 + 工具响应自动录制 Record-Replay）；
  3. 补齐诊断抽屉内的评估器即时调试（Dry-Run）与飞轮健康度看板。
- **Phase 3（Judge 误差校准治理 + 发布门禁集成）**：
  1. 校准集 $\kappa$/F1/混淆矩阵自动化验证；
  2. Pairwise A/B 双向 Swap 消偏评估；
  3. 与 `astron_console.publishing` 发布流程对接质量门禁。
