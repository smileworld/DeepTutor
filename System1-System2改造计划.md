# DeepTutor「System 1 + System 2」架构改造计划

> 版本：v1.2（2026-11-29，Phase 1 实施中发现既有 capability_routing 雏形，修正路由相关结论与 Phase 2 方案）· 状态：提案（待评审）
> 依据：对当前源码的直接核查（1.7.0 模块化布局），所有关键论断附 `文件:行号` 证据，见附录 A。

---

## 0. 结论摘要（TL;DR）

DeepTutor 已经是一个**插件原生的两层代理架构**（Tool / Capability），执行链路、事件流、成本信封、分层记忆都已就位。但它今天是一个**单认知档位**系统：

- 全局只有一个主模型（`LLMConfig.model`），`reason` 工具调的也是同一个模型，只是换了个推理向 system prompt（`deeptutor/tools/reason.py:76`）；
- capability 的"深浅"只由 temperature / max_tokens / 轮数预算表达（`deeptutor/services/config/capabilities_settings.py:54-66`），深度是**用户手动选择的 UI 概念**，不是系统对问题的判断（`deeptutor/runtime/orchestrator.py:113`）；
- 自动路由仅有一个**窄雏形**：`runtime/capability_routing.py` 的纯规则路由（仅识别"生成测验题"类显式请求，chat→deep_question，默认关闭）——通用的难度/意图分诊不存在（grep `escalat|triage|difficulty|complexity_scor` 仅命中出题难度与 token 预算升级）；
- 成本只做轮级聚合，`add_usage()` 的 `agent_name`/`stage` 参数收了就丢（`deeptutor/runtime/agentic/usage.py:51`）。

**改造方向**：不做"两个大脑"，而做一个**认知预算控制平面**（metacognition layer）——

1. **System 1（快思轨）**：默认 chat 循环 + 可选 fast 模型档 + 反射式工具（rag / web_search / 记忆先验）；
2. **System 2（慢想轨）**：deep 模型档 + 计划纪律（solve_plan 泛化）+ 对抗式验证 + 外部顾问（consult_subagent）；
3. **中间的认知路由器（CognitiveRouter）**：按意图/难度/接地需求为每一轮分配 capability、模型档与预算，并支持轮内升降级；显式用户选择永远优先。

分 6 个阶段落地（Phase 0 观测 → Phase 1 双轨模型 → Phase 2 路由器 → Phase 3 验证与置信度 → Phase 4 学习闭环 → Phase 5 产品面），全部特性在 runtime settings 开关后面，默认关闭，可逐阶段独立回滚。

---

## 1. 现状核实：认知深度今天是怎么表达的

### 1.1 一轮对话的真实执行链路

```
CLI(deeptutor_cli/main.py:78 run_capability, 显式 capability 参数)
  │  WebSocket(deeptutor/api/routers/unified_ws.py)   │  Python SDK(deeptutor/app/facade.py:57 DeepTutorApp)
  ▼                                                    ▼
TurnApplicationService (deeptutor/app/service.py:21)   ← 持久化、幂等提交、replay
  ▼
TurnEngine (deeptutor/runtime/turn_engine.py:11)       ← 薄封装，lazy import
  ▼
ChatOrchestrator.handle (deeptutor/runtime/orchestrator.py:54)
  ▼
cap_name = context.active_capability or "chat" (orchestrator.py:113)   ← ★ 唯一的路由决策点
  ▼
capability.run(context, bus)  →  agents/loop/pipeline.py（循环宿主，所有 loop 共享）
  ▼
emit_capability_result (deeptutor/agents/_shared/capability_result.py:21) + cost_summary
```

**关键事实**：`active_capability` 由入口层显式传入（CLI 是必填位置参数，`deeptutor_cli/main.py:78-84`），未传时一律落到 `chat`。中间没有任何自动意图判断。

### 1.2 "深度"的现有三种表达方式

| 表达方式 | 位置 | 实质 |
| --- | --- | --- |
| 用户选 capability | `orchestrator.py:113` | 把难度判断外部化给用户 |
| per-capability 参数 | `agents.yaml`（temperature/max_tokens，solve 另有 `max_rounds`/`max_replans`，`capabilities_settings.py:44-66,460-473`） | 用预算换深度 |
| `reason` 工具 | `tools/builtin/__init__.py:852` → `tools/reason.py` | **同一个主模型**再调一次，换推理向 prompt（`reason.py:76`：`model = model or llm_cfg.model`） |

chat 默认循环上限 8 轮（`deeptutor/agents/loop/pipeline.py:106` `DEFAULT_MAX_ROUNDS = 8`）。所有 loop 共享同一个 LLM 客户端（`pipeline.py` 的循环宿主设计），模型层面无快慢之分。

### 1.3 已经存在的"两层认知"雏形（可以复用的资产）

| 资产 | 证据 | 在新架构中的角色 |
| --- | --- | --- |
| `reasoning_effort` 逐调用通道 | `deeptutor/services/llm/config.py:111,125`；`factory.py:169-214` 已解析 per-call effort | System 2 的"用力程度"旋钮，管道已通 |
| 外部 subagent 顾问 | `deeptutor/services/subagent/`（codex/claude/grok/kimi/opencode/hermes/openclaw/deepseek harness，`models.py` 模块 docstring）；`consult_subagent` 工具（`core.json` order 79）；轮内咨询预算 `subagent_consult_budget`（`core/context.py:74`） | 天然的外部 System 2 / 验证者 |
| 计划纪律工具 | `solve.json`：`solve_plan` / `solve_finish_step` / `solve_replan` | System 2 的规划协议，可泛化 |
| 媒体管线的校验阶段 | `visualize.json:24` `reviewing`、`renderer-manim.json:21` `code_retry`、`video-lesson.json:19` `render_check` | 生成物校验已有先例，缺的是**答案校验** |
| 分层记忆 + 巩固器 | `deeptutor/services/memory/store.py:69`（L1 事件 → L2 巩固 → L3 槽位，`update_l2`/`update_l3` 自动巩固） | System 1 从 System 2 结果中学习的底座 |
| 成本信封 | `emit_capability_result`（`capability_result.py:21-42`）统一挂 `cost_summary` | 扩展 breakdown 字段即可支撑路由评估 |
| 自动路由雏形 | `runtime/capability_routing.py`（`CapabilityRoute` 决策对象 + chat→deep_question 规则）；`request_preparer.py:366-405,961-962`（生效点+持久化）；开关 `capability_routing_enabled` + per-turn `auto_route` | CognitiveRouter 的骨架与挂载点——泛化而非新建 |
| 失败模式知识库 | `docs-for-dev/REASONING_SAFETY_CHECKLIST.md`（16 种检索失败模式 + 4 类推理失败） | 直接转化为 verify 阶段的检查清单 |

### 1.4 明确缺失的东西

1. **认知路由只有窄雏形**：`runtime/capability_routing.py` 提供纯规则路由（`_QUIZ_PATTERNS` 正则识别"生成测验题"请求，chat→deep_question；confidence 0.96、strategy "rule"），默认关闭（`capability_routing_enabled`），在 `request_preparer.py:366` 生效并持久化（`:961-962`）。不存在难度评估、意图分类或 LLM triage；
2. **模型分层**：单一 `LLMConfig.model`；`reason` 不换模型；
3. **轮内升降级**：一个 turn 开了就是那个档位跑到底（math_animator 的 `escalated_max_tokens` 只升 token，不升模型/不换策略）；
4. **答案级验证**：`reviewing`/`render_check` 校验的是产物，不是回答的正确性/置信度；
5. **阶段级成本归因**：`UsageTracker` 轮级聚合（`usage.py:13`），`add_usage()` 的 `stage`/`agent_name` 参数被丢弃（`usage.py:51`）；
6. **学习闭环**：`services/llm` 下无响应缓存（grep 无命中）；记忆巩固只服务用户记忆，不沉淀运营知识（路由先验、FAQ 答案）。

---

## 2. 第一性原理分析

### 2.1 这个产品的本质约束

学习助手的存在理由：**最大化单位成本的学习效果**。由此推出五条公理：

- **公理 1（资源匹配）**：认知资源（tokens、轮数、延迟、钱）是稀缺的；问题的认知需求是高度双峰分布的——大量"这个概念是什么/帮我找资料"和少量"推导/证明/多步综合"。资源投放应与需求分布匹配，而不是恒定档位。
- **公理 2（难度是问题属性）**：一道题需不需要慢想，是问题本身的属性，不是用户该做的 UI 决策。让学习者自己挑 deep_solve，等于把系统该有的判断力转嫁给最不该承担它的人。
- **公理 3（深度是控制结构差异，不只是参数差异）**：真正的深思 = 显式规划 + 分解 + 验证 + 自我纠错，需要不同的控制循环（plan → execute → verify → replan），而不只是更多 max_tokens。现有 `solve_replan` 证明作者已经直觉到这一点。
- **公理 4（可信度来自校准）**：导师的信任建立在"知道自己不知道"。单次生成的答案没有自我校准机制；必须有一个对抗式的验证环节才能产出可用的置信度。
- **公理 5（快思应从慢想中学习）**：System 1 的价值在于把 System 2 的昂贵结论沉淀为廉价反射（缓存、蒸馏、先验）。已有 L1→L2→L3 记忆巩固器说明这个机制在产品哲学里已经存在，只是还没用在"认知运营"上。

### 2.2 当前架构对照公理的差距

| 公理 | 现状 | 差距 |
| --- | --- | --- |
| 1 资源匹配 | 单档位、单模型、恒定预算 | 无分配机制 |
| 2 难度是问题属性 | 用户显式选择 capability；唯一例外是窄规则路由（显式出题请求→deep_question，默认关闭） | 判断力缺位（有雏形，无分诊） |
| 3 控制结构差异 | deep_research 是真多阶段（`research.json` 4 阶段）；deep_solve 只是 chat loop + 计划工具（`solve.json`："driven by the chat agent loop"） | 计划纪律未泛化到通用深路径；无验证环 |
| 4 校准 | 无答案验证，无置信度输出 | 缺整个 verify 层 |
| 5 学习 | 记忆巩固只服务用户内容 | 无响应缓存、无路由先验沉淀 |

### 2.3 对"System 1 + System 2"隐喻的诚实边界

LLM 没有真正的双系统。在**同一个模型家族**上，"双系统"只能是控制平面的差异：路由决策（谁处理）、预算分配（多少轮/多少 token/什么 effort）、控制结构（有无 plan/verify 环）、模型档位（快模型 vs 强模型，可选）。因此本计划的核心交付物是一个**认知预算控制器**，而不是两套 agent。这一点决定了改造是"加一层薄控制平面"，而非重写执行层——也解释了为什么现有两层插件模型完全不需要推翻。

---

## 3. 目标架构

### 3.1 概念映射（本代码库的具体含义）

| 认知概念 | 落到 DeepTutor 的具体机制 |
| --- | --- |
| System 1 快思 | `chat` capability + fast 模型档（可选）+ 反射式工具（rag/web_search/记忆注入）+ 响应缓存命中 |
| System 2 慢想 | deep 模型档 + 计划纪律（泛化的 plan/finish/replan）+ 验证阶段 + consult_subagent 外部校验 |
| 元认知（选哪个系统） | **CognitiveRouter**：意图/难度/接地需求分诊 → 选 capability + tier + 预算 |
| 注意力分配 | 轮内升降级（低置信 → 升 effort/换档；工具churn → replan 或转顾问） |
| 直觉训练 | 路由决策与结果回流 L2 巩固 → 路由先验；FAQ 语义缓存 |

### 3.2 架构图

```
入口(CLI/WS/SDK) → TurnApplicationService → TurnEngine → ChatOrchestrator
                                                        │
                                    ┌───────────────────▼──────────────────┐
                                    │  CognitiveRouter（新增，orchestrator   │
                                    │  选 capability 之前；显式选择旁路）      │
                                    │  规则短路 → 历史特征 → fast档 triage    │
                                    └───────┬──────────────────┬───────────┘
                                    fast 路径 │              deep 路径
                                            ▼                  ▼
                              chat loop @ fast 档    chat/deep_* loop @ deep 档
                              + 反射工具             + 计划纪律 + 验证阶段
                                            │                  │
                                            └───────┬──────────┘
                                                    ▼
                              UsageTracker（阶段级归因）→ cost_summary breakdown
                                                    │
                              L1 事件 → L2 巩固器 → 路由先验 / FAQ 缓存（学习闭环）
```

### 3.3 关键设计决策与理由

1. **路由点复用 request_preparer 的既有路由层（v1.2 修订）**：`runtime/capability_routing.py` + `request_preparer.py:366-405` 已在 turn 创建前完成路由、联动工具面并持久化路由元数据（`:961-962`），且天然满足"显式选择旁路"（`requested != "chat"` 不路由）与 workspace 守卫。泛化它优于在 `orchestrator.py:113` 新挂钩子：更早生效（持久层之前）、决策已入会话流、三个入口全覆盖。**`orchestrator.py` 保持零改动。**
2. **router 只改三样东西**：capability、模型档、预算。**不改工具面**——工具授权继续由 `ToolMountFlags`（`deeptutor/agents/_shared/tool_composition.py`）治理，路由不成为绕过工具门控的后门。
3. **路由决策持久化在 turn 行**：replay 时不再重算（TurnApplicationService 的 replay 语义保持确定性）。
4. **triage 必须便宜**：规则短路优先（0 额外调用），LLM triage 用 fast 档、结构化输出、温度 0、≤300 token。违反这一条的 router 会把 System 1 的成本变成 System 2。
5. **tier 是配置不是硬编码**：`fast_model`/`deep_model` 默认回退到 `model`——单 key 部署优雅降级为"同模型 + 不同 effort/温度/轮数"，架构依然成立。
6. **第三方能力可声明认知属性**：module manifest 的 capability 声明（如 `core.json` 的 `manifest` 字段）增加可选 `cognitive_class`（fast/deep）与 `effort_hint`，插件生态保持"声明式注册"的精神。

---

## 4. 分阶段改造计划

> 每阶段独立交付、独立验证、独立回滚。依赖链：**0 → 1 → 2 →（3 ∥ 4）→ 5**。

### Phase 0 — 观测先行（改行为之前先能度量）｜工作量 S

**改动点**
- `UsageTracker`（`deeptutor/runtime/agentic/usage.py:13`）：把 `add_usage()`（:51）签名里已被传入却遭丢弃的 `agent_name`/`stage` 真正存下来；新增 per-call 记录数组；`summary()` 输出按 stage 分组的 breakdown。
- `emit_capability_result`（`capability_result.py:21-42`）：在 `metadata.cost_summary` 旁附加 `cost_breakdown`（纯新增字段，现有 CLI/SDK 消费者不受影响）。
- turn 行 metadata 扩展：记录 capability、轮数、预算、latency——为 Phase 2 的路由评估和 Phase 4 的先验积累攒数据。

**验证标准**：`deeptutor run chat` / `deep_solve` 的 JSON 输出包含 per-stage 成本；全量现有测试通过；`pip check` 干净。

**回滚**：纯可观测性改动，revert 单个 PR 即可。

### Phase 1 — 双轨模型档｜工作量 S–M

**改动点（v1.2 按实施微调：tier 模型住 system settings 的 cognition 块，LLMConfig 零改动）**
- 新模块 `deeptutor/services/llm/tiers.py`：`resolve_tier_model(tier)`——`fast`/`primary`/`deep` 三档；从 system settings `cognition.fast_model` / `cognition.deep_model` 读取（支持 `DEEPTUTOR_COGNITION_FAST_MODEL` / `DEEPTUTOR_COGNITION_DEEP_MODEL` 环境覆盖）；未配置回退主模型。
- `reason` 工具（`tools/reason.py:76`）的模型解析改为 deep 档（显式 model 参数仍然最优先）。
- deep 档的 `reasoning_effort` 加成留待有真实消费者时（Phase 2 triage / Phase 3 verify）随 factory 一起做；agents.yaml 各档参数同理——避免无消费者的死代码。

**验证标准**：未配置双档时行为与现状逐字节等价（回归测试）；配置后 `reason` 调用日志显示 deep 模型；配置解析单测覆盖回退路径。

**回滚**：settings 键不配置即回退单模型；代码回滚无数据迁移负担。

### Phase 2 — 认知路由器（核心交付）｜工作量 M–L

**改动点（v1.2 修订：泛化既有路由，而非另起炉灶）**
- 既有基座：`deeptutor/runtime/capability_routing.py` 已提供 `CapabilityRoute` 决策对象（requested/capability/confidence/strategy/reason）与窄规则路由；`request_preparer.py:366-405` 在 turn 创建前完成路由并联动工具面，`:961-962` 把路由元数据持久化进 SESSION 事件；开关 `capability_routing_enabled`（默认 off）+ per-turn `auto_route` 已就位。
- Phase 2 = 把单一 quiz 规则泛化为三级路由：① 规则短路（扩展现有 `_QUIZ_PATTERNS` 一类的显式意图规则）；② 会话历史特征；③ fast 档结构化 triage（新增 `deeptutor/services/cognition/` 模块，i18n prompt 进 `capabilities/prompts/{en,zh}/`）。
- `CapabilityRoute` 增加可选 `tier` / `budget` 字段（向后兼容）；路由照旧走 request_preparer 既有通路生效（capability + 工具面 + 持久化），**`orchestrator.py` 零改动**。
- 显式选择旁路已内建（现行行为：`requested != "chat"` 不路由）；workspace 守卫已内建。
- 开关沿用 `capability_routing_enabled`（bool），新增 `cognitive_router_level: rules | full`（默认 rules，即现状行为）。
- manifest 可选字段：`cognitive_class` / `effort_hint`（`modules/manifests/*.json`，缺省 fast）。

**验证标准**：golden set（≥100 条标注样本：意图×难度×接地）路由一致率有基线报告；显式选择旁路有专门测试；triage p50 < 500ms；`off` 模式下现有 e2e 全绿。

**回滚**：settings 开关切 `off`，一行配置。

### Phase 3 — System 2 加固：验证与置信度｜工作量 M（可与 Phase 4 并行）

**改动点**
- 通用 **verify 阶段**：deep 路径回答完成后，用 deep 档或 `consult_subagent` 做对抗式校验；检查清单直接取材 `docs-for-dev/REASONING_SAFETY_CHECKLIST.md` 的失败模式表（弱证据过度自信、检索漂移、约束丢失……）。
- 结果信封（`capability_result.py`）新增可选 `confidence` + `verification` 字段（向后兼容）。
- **轮内升降级**：在循环宿主（`agents/loop/pipeline.py`——所有 loop 的共享宿主，加一个钩子比改十个 capability 便宜）挂共享钩子：接近轮数上限（`DEFAULT_MAX_ROUNDS = 8`）仍无收敛、或自报低置信 → 升 effort / 换 deep 档 / 转 `consult_subagent`（预算字段 `subagent_consult_budget` 已存在，`core/context.py:74`）。

**验证标准**：seeded-error 基准（≥20 道故意埋错题）验证捕获率 ≥ 目标线；置信度校准（按日志统计，如 ECE）；升降级路径有 trace 证据。

**回滚**：verify 阶段独立 settings 开关；信封字段纯可选。

### Phase 4 — 学习闭环：让 System 1 从 System 2 长经验｜工作量 M（可与 Phase 3 并行）

**改动点**
- **语义响应缓存**：高频 FAQ 型 turn 命中即复答（键 = 模型+tier+prompt hash+KB 指纹，KB 变更失效）。现状无缓存（已核实），新增独立 cache 模块，不侵入 `services/llm` 客户端。
- **运营记忆**：新增 L2 surface（如 `router_priors`）沉淀"路由决策 vs 实际结果"，复用现有巩固器（`services/memory/store.py:69` 的 `update_l2` 通路）；triage 时作为先验注入。
- router 的决策—结果对账：Phase 0 的日志 + Phase 2 的决策记录在此变现。

**验证标准**：重复问题命中率与成本下降可量化；无质量回退（golden set 复跑）；缓存失效正确性（KB 更新后不复用旧答案）。

**回滚**：缓存开关 + 先验注入开关分离，可只关一半。

### Phase 5 — 产品面与成本护栏｜工作量 S–M

**改动点**
- CLI：`deeptutor run auto ...`（不带 capability 时默认 auto）；Web composer 增加 Auto 模式。
- trace 面板显示路由理由（cognition 事件的 source/rationale）。
- 成本护栏：session/日预算，超限自动降 fast 并提示（依赖 Phase 0 的归因数据）。
- i18n：cognition 状态文案 `capabilities/prompts/{en,zh}/`。

**验证标准**：`deeptutor run auto` e2e；护栏触发路径测试；文档更新（AGENTS.md 架构段落 + docs-for-dev）。

**回滚**：auto 是新增入口，不动既有命令。

---

## 5. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 路由误判（该深的不深） | 学习质量下降 | 显式选择永远旁路；trace 透明；golden set 回归门禁；Phase 2 先 `rules` 模式灰度 |
| triage 反而增加成本/延迟 | 违背公理 1 | 规则短路优先；triage 结果按 prompt hash 缓存；p50 < 500ms 作为验收线 |
| 单模型部署 | 双轨失效 | tier 回退同模型，仅 effort/温度/轮数差异——控制结构收益（plan/verify）仍在 |
| 无法评估效果 | 改造变成信仰 | Phase 0 是硬前置；每个 Phase 的验证标准都可量化 |
| 破坏插件生态兼容 | 第三方能力失联 | manifest 新字段全部可选；`CapabilityManifest`（`core/capability_protocol.py:34`）只加不删；router 对未声明 `cognitive_class` 的能力默认按 fast 处理 |
| replay 语义漂移 | 历史轮不可复现 | 路由决策持久化为 turn 输入，replay 不重算 |

## 6. 反目标（明确不做）

1. **不**推翻 `TurnCapability` / 注册表 / 两层插件模型——它们与本改造正交；
2. **不** fork 循环宿主（`pipeline.py` 保持唯一宿主，升降级走共享钩子）；
3. **不**让 router 具备修改工具授权的能力（工具面仍由 `ToolMountFlags` 独占治理）；
4. **不**在 triage 里做长推理（router 自己必须保持 System 1 成本结构）；
5. **不**静默改变显式选择的语义（用户选了 chat 就跑 chat）。

## 7. 建议的评审问题（给决策者）

1. Phase 2 的 `full` 模式默认开启放 1.8 还是 1.9？（建议 1.9，先收一轮 Phase 0 数据）
2. fast/deep 双档是否要支持不同供应商（fast=本地/廉价 API，deep=订阅 CLI）？（现有 `services/subagent` 的多后端能力让它可行，但会扩大 Phase 1 范围）
3. 验证阶段的预算上限（deep 路径成本可能翻倍）用户可接受的下限是多少？

## 8. 与上游（HKUDS/DeepTutor）的同步策略

### 8.1 Fork 现状（已核实）

- 远端：`origin` = HKUDS/DeepTutor（经 ghfast.top 代理），`fork` = smileworld/DeepTutor；
- 本地在 `v1.7.4` 之上已叠加 **14 个提交、52 个文件、约 +4490 行**的本地改造（当前分支 `local/turn-budget-hardening-v174`，且 pipeline 上下文预算正是最近提交的热区）；
- fork 侧已有 `mydeeptutor-v1.7.2` / `mydeeptutor-v1.7.4` 的按版本分支惯例；上游 1.7.x 以小步快跑的 tag 发版（v1.7.0→v1.7.4）。

结论：这不是“偶尔拉一下 upstream”的仓库，而是**长期携带补丁集的 fork**。改造必须按“叠加补丁”设计，而不是“改写主干”。

### 8.2 同步成本模型：按冲突面把改动分四类

| 类别 | 本计划中的改动 | 与上游冲突面 | 同步策略 |
| --- | --- | --- | --- |
| **A 新增路径** | `services/cognition/` 新模块 + `modules/manifests/cognition.json` + 各能力 `prompts/{en,zh}/system.md` | 零（上游无此路径） | 直接携带，rebase 无感 |
| **B 加可选字段** | `LLMConfig` 双档、`CapabilityManifest` 的 `cognitive_class`、settings 新键、`cost_breakdown` | 低（字段级冲突，好解） | 常规 rebase |
| **C 小改热区文件** | `orchestrator.py:113` 路由钩子、`pipeline.py:106` 附近升降级钩子、`usage.py:51` 归因 | 中（上游活跃区，且本地补丁已在此） | 三条军规 + 优先上游化（见 8.3/8.4） |
| **D 文案/默认值** | cognition prompts、settings 默认 | 零 | 直接携带 |

### 8.3 C 类改动的三条军规

1. **每处 ≤10 行**：钩子只做“调 router / 查 tier / 记 stage”，逻辑全部住在 A 类新模块里；
2. **统一 `# cognition:` 注释标记**：rebase 冲突时 `grep cognition:` 即可定位全部本地侵入点；
3. **钩子必须可静默回退**：cognition 模块 import 失败或 settings 关闭时，行为与上游完全一致（`cognitive_router: off` 即上游行为）。

### 8.4 能上游化的尽量上游化（把同步成本变成负数）

向 HKUDS 提 PR 的三个候选，按被接受概率排序：

1. **UsageTracker per-stage 归因**（Phase 0）：纯增益、无行为变化，上游最容易接受；合入后本地 `usage.py` 补丁删除；
2. **manifest 可选 `cognitive_class`/`effort_hint` 字段**（Phase 2）：向后兼容的协议扩展，与上游“声明式注册”哲学一致；
3. **capability 选择策略钩子**（Phase 2 的 orchestrator 钩子）：需要社区共识，建议先提 issue 附本计划作 RFC，不要直接甩实现。

上游每合入一项，本地 C 类冲突面就缩小一项；终极状态是本地只剩 A/D 类资产，**同步成本趋近于零**。

### 8.5 同步节奏与门禁（跟 tag，不追 main）

每次上游发版（1.7.x 约月级节奏）执行一轮：

```
git fetch origin
git checkout -b local/cognition-rebase v1.7.5   # 从新 tag 建 base
# 逐个 rebase：local/turn-budget-hardening → local/cognition-*
# 门禁：pip check + deeptutor module list + 全量测试
#      + golden set 路由回归 + cognitive_router:off 等价回归
# 全绿后 → fork/mydeeptutor-v1.7.5
```

分支形态沿用现有惯例：

```
v1.7.5 (upstream tag) ── local/cognition（集成）── fork/mydeeptutor-v1.7.5
                            ├─ local/cognition-router
                            ├─ local/cognition-tiers
                            └─ local/turn-budget-hardening（现有补丁）
```

**冲突白名单**：rebase 冲突只允许出现在 8.2 的 C 类三处；其他任何冲突都说明改造侵入了不该侵入的路径，是走偏警报而不是待解冲突。

版本纪律（沿 AGENTS.md 依赖层）：cognition 若做成独立分发的模块 wheel，随上游版本同步发（`build_metadata.py` 同版本 pin）；跨升级保留同一 `DEEPTUTOR_HOME`。

### 8.6 最坏情况兑底

若上游大版本重构（orchestrator / loop 换形）：可整体搬运的资产 = 路由器实现、prompts、golden set 与 Phase 0 积累的观测数据；真正锁死在本地的只有 C 类三个 ≤10 行的钩子。这是“加控制平面而非重写执行层”在同步维度上的红利——改造的核心价值不依赖任何具体上游代码形态。

---

## 附录 A — 证据引用清单（全部经直接核查）

| # | 论断 | 证据 |
| --- | --- | --- |
| 1 | CLI 必须显式传 capability | `deeptutor_cli/main.py:78-84`（`run_capability` 的必填参数） |
| 2 | 唯一路由决策点是 `active_capability or "chat"` | `deeptutor/runtime/orchestrator.py:113` |
| 3 | 执行链路与持久化边界 | `deeptutor/app/service.py:21`、`deeptutor/runtime/turn_engine.py:11`、`deeptutor/runtime/orchestrator.py:54`、`docs-for-dev/ARCHITECTURE.md` |
| 4 | 单一主模型 + per-call effort 通道 | `deeptutor/services/llm/config.py:111,125`、`deeptutor/services/llm/factory.py:169-214` |
| 5 | reason 工具用同一主模型 | `deeptutor/tools/reason.py:76`、包装层 `deeptutor/tools/builtin/__init__.py:852` |
| 6 | 深度=参数而非模型档 | `deeptutor/services/config/capabilities_settings.py:44-66,460-473`（agents.yaml 温度/token/轮数） |
| 7 | chat 循环 8 轮上限、共享循环宿主 | `deeptutor/agents/loop/pipeline.py:106` 及模块 docstring |
| 8 | deep_solve 实为 chat loop + 计划工具 | `deeptutor/modules/manifests/solve.json`（"driven by the chat agent loop"；solve_plan/finish/replan） |
| 9 | deep_research 是真多阶段 | `deeptutor/modules/manifests/research.json`（rephrasing→decomposing→researching→reporting） |
| 10 | 外部顾问体系 | `deeptutor/services/subagent/models.py`（模块 docstring 后端清单）、`core.json`（consult_subagent）、`deeptutor/core/context.py:74`（consult 预算） |
| 11 | 生成物校验先例 | `visualize.json:24`（reviewing）、`renderer-manim.json:21`（code_retry）、`video-lesson.json:19`（render_check） |
| 12 | 分层记忆与巩固器 | `deeptutor/services/memory/store.py:69`（L1/L2/L3、update_l2/update_l3） |
| 13 | 成本轮级聚合、stage 被丢弃 | `deeptutor/runtime/agentic/usage.py:13,51`（add_usage 签名含 agent_name/stage，函数体未存储） |
| 14 | 统一结果信封 | `deeptutor/agents/_shared/capability_result.py:21-42` |
| 15 | 自动路由仅有窄雏形（无通用分诊） | `runtime/capability_routing.py`（`_QUIZ_PATTERNS`、`CapabilityRoute`、confidence 0.96）；`request_preparer.py:366-371,622-632,961-962`；`runtime_settings.py:41-43`（默认 off）；`core/turn_request.py:254`（per-turn auto_route）。初版 grep `escalat\|triage\|difficulty` 未命中此机制（命名不含这些词），v1.2 修正 |
| 16 | 无 LLM 响应缓存 | grep `response_cache|llm_cache|cached_response` 于 `deeptutor/services/llm`：无命中 |
| 17 | 协议层扩展点 | `deeptutor/core/capability_protocol.py:34,46`、`deeptutor/core/context.py:59,100`、`deeptutor/core/tool_protocol.py`（ToolDefinition/ToolParameter） |
| 18 | 工具门控归属 | `deeptutor/agents/_shared/tool_composition.py`（ToolMountFlags；经 `pipeline.py` import 核实） |
| 19 | 用户可切换/上下文门控工具面 | `deeptutor/tools/builtin/__init__.py:2405,2430`（USER_TOGGLEABLE/CONFIGURABLE） |
| 20 | 推理失败模式知识库 | `docs-for-dev/REASONING_SAFETY_CHECKLIST.md` |

## 附录 B — 调查过程说明

本次分析分派了 3 个并行子代理调查（执行链路 / capability 清单 / 推理资源），全部因子代理供应商容量不足而失败（`subagent_provider_capacity_temporarily_unavailable`）。所有结论由主代理直接读取源码完成核查：核心协议与上下文（`core/`）、编排链（`app/`、`runtime/`）、循环宿主（`agents/loop/pipeline.py` 前 150 行 + 常量）、模型层（`services/llm/`）、配置层（`services/config/`）、记忆（`services/memory/store.py`）、工具层（`tools/builtin/__init__.py` 关键段）、subagent 后端（`services/subagent/models.py` 头部）、模块清单（`modules/manifests/` 中 core/solve/research/visualize/renderer-manim/video-lesson）。capability 逐个深读（prompts yaml、各 stage 实现）未完成，留给 Phase 0/2 落地前的专项调研。

v1.2 勘误：初版的"无自动路由"判断来自关键词式 grep（`escalat|triage|difficulty|complexity_scor`），漏掉了命名为 `capability_routing` 的既有机制——Phase 1 实施中读 `runtime_settings.py` 时发现。教训已吸收进方法：结论性"不存在 X"必须按 X 的可能命名全面检索后才能写入证据表。
