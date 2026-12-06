# System 1 + System 2 改造进度报告（第 1 天）

> 日期：2026-11-29 · 更新：2026-12-06 · 分支：`local/cognition`（基于 v1.7.4 + 既有 14 提交补丁集）
> 计划文档：[System1-System2改造计划.md](<System1-System2改造计划.md>)（v1.2）

## 一句话结论

计划的 **Phase 0–5 全部落地**：Phase 4 的账本先验回流（`deeptutor cognition distill`）与 Phase 5 的全部产品面——成本护栏、CLI 单轮路由入口、i18n 文案、手册页、Web composer 的 Auto 模式、trace 面板的认知事件呈现——均已提交；11 个代码提交，本改造约 5600 行（约一半是测试与评估样本）。认知路由器、对抗式验证器、轮内升级、决策账本、答案缓存、预算护栏、先验回流今天起真实可用：全部默认关闭、开启即生效、关闭时行为与上游逐字节一致。本机灰度数据收集已启动（两周后自动蒸馏），上游化候选 1 的 PR 分支已备好；仅剩 live 评估需要真实模型环境。

## 提交清单

| 提交 | 阶段 | 内容 |
| --- | --- | --- |
| `1978afac1` | Phase 0 | `UsageTracker` 逐调用归因（agent_name/stage/model）+ `summary()` 按阶段 `breakdown`（行级按各自模型计价）+ 结果信封新增 `cost_breakdown`；三个调用点传阶段标签 |
| `aa8384c9a` | Phase 1 | `services/llm/tiers.py`：fast/primary/deep 三档模型解析；system settings 新增 `cognition` 块 + 环境变量覆盖；`reason` 工具改走 deep 档 |
| `e09050246` | Phase 2 | `route_cognitive_turn` 两级路由（quiz 规则 → fast 档 triage）；新包 `services/cognition/`；`CapabilityRoute` 增加 `tier`；`request_preparer` 接入 |
| `eeac26fcc` … `d45695adf` | 文档 | 计划 v1.2 + 进度报告入库 |
| `2650b894c` | Phase 3 验证 | 对抗式答案验证器（deep 档审查），结论进信封 `metadata.verification` + trace 事件；成本计入 `cognition/verify` 归因行；附 `scripts/cognition_eval.py` + 60 条黄金样本 |
| `dbb406237` | Phase 3 升级 | 轮内升级：轮数预算耗尽时，无工具的收尾抢救调用交给 deep 档（System 2 收尾）；仅该次调用换模型，`cognition_escalation` trace 事件可见；错误型收尾永不升级 |
| `2052fc63c` | Phase 4 账本 | 决策账本 `cognition.sqlite3`：每次路由结果（含"保持 chat"）、验证结论、升级事件各记一行；隐私契约同 LLM 用量账本——只记 sha256 与数值，**绝不落消息原文**；评估脚本默认把决策记入账本 |
| `0fc896a29` | Phase 5 护栏 | 轮级预算护栏：本轮累计成本达到 `budget_turn_cost_usd` 时，验证与升级这两个"可跳过而不丢答案"的深度调用被显式拒绝（可见的 `budget` 原因，仍记账本），答案/循环/工具不受影响；花费直接读本轮 `UsageTracker`，与信封报告的数字一致 |
| `785a9e96c` | Phase 4 缓存 | 精确匹配答案缓存：命中在 **LLM 客户端边界回放为流**——循环/事件/持久化/记账按"模型回答了"正常运转，一次调用、零 token；只缓存无工具、无推理痕迹、finish=stop 的首轮请求；键 = 消息+工具+模型的规范化哈希（persona/记忆/系统提示变了即换键）；7 天 TTL、500 条 LRU、命中计数；存于用户根 `cognition_cache.sqlite3` |
| `2e70617c9` | Phase 5 产品面 | CLI `--auto-route` 单轮路由开关（尊重上游「auto 能力已移除」的决定，不占用保留字）；验证/升级 trace 提示接入 i18n（chat 包 en+zh，其余循环回退英文默认）；`docs-for-dev/COGNITION.md` 手册页 + 索引 |
| `af4ac9183` | Phase 4 先验回流 | 学习环闭环：决策账本 → 确定性蒸馏（无 LLM）→ L2 chat 记忆 `Routing priors` 段原子替换；triage 提示注入"仅参考"先验（无先验时 prompt 逐字节不变）；CLI `deeptutor cognition stats/distill`；空窗口/存储失败一律静默降级 |
| `87e8a8ae8` | Phase 5 Web 呈现 | 能力选择器新增 Auto 入口（客户端别名：chat + 单轮 auto_route，服务端永不注册该名，未知值兜底保持 Chat）；trace 面板新增认知决策行（无 call_id 的 cognition_* 进度按 trace_kind 分组，行标题用后端本地化文本，chip 显示校验结论/升级模型）；Auto 文案入全部 13 个 locale |

## 怎么开启（演示路径）

```bash
# 方式一：环境变量（不改任何设置文件）
DEEPTUTOR_CAPABILITY_ROUTING_ENABLED=true        # 路由总开关（上游既有键）
DEEPTUTOR_COGNITION_ROUTER_LEVEL=full            # rules=仅规则层(默认)；full=加 fast 模型分诊
DEEPTUTOR_COGNITION_VERIFY=deep                  # off(默认)；deep=deep 轮回答后对抗式审查
DEEPTUTOR_COGNITION_ESCALATE=deep                # off(默认)；deep=预算耗尽时收尾调用换 deep 档
DEEPTUTOR_COGNITION_LEDGER=on                    # off(默认)；on=决策账本 cognition.sqlite3
DEEPTUTOR_COGNITION_BUDGET_TURN_COST_USD=0.20    # 0(默认)=不限；每轮可选深度调用的成本上限（美元）
DEEPTUTOR_COGNITION_CACHE=on                     # off(默认)；on=首轮无工具回答的精确匹配缓存
DEEPTUTOR_COGNITION_FAST_MODEL=gpt-4o-mini       # 可选，缺省回落主模型
DEEPTUTOR_COGNITION_DEEP_MODEL=o3                # 可选，缺省回落主模型

# 方式二：data/user/settings/system.json 的 "cognition" 块

# 方式三：CLI 单轮选入/选出，不改任何设置
# deeptutor run chat "求解 x^2=4，给出完整推导" --auto-route

# 方式四：学习环回写
# deeptutor cognition distill --days 7    # 从决策账本蒸馏路由先验进 L2 记忆（stats 仅查看聚合）
```

效果：用户未显式选能力时，「生成测验题」类请求在 rules 层就会路由到 `deep_question`（零 LLM 成本）；`full` 档下 fast 模型分诊置信度 ≥ 0.75 才升级到 deep_solve / deep_research / deep_question，其余保持 chat；`verify=deep` 时 deep 轮的回答在完成前经 deep 档审查；`escalate=deep` 时跑满轮数仍无收敛的轮次由 deep 档完成收尾；`cache=on` 时首轮无工具回答进入缓存，同一问题再次出现直接零成本复答；`budget_turn_cost_usd>0` 时一旦本轮花费触顶，审查与升级被跳过并留痕；`ledger=on` 时每一次决策都可在 `cognition.sqlite3` 中回溯。显式选择与 workspace 轮**永不**被重路由；任何分诊/审查/升级/缓存/记账失败都静默回退、绝不打断对话。CLI 亦可用 `--auto-route` / `--no-auto-route` 为单轮选入或选出路由（`auto` 是上游刻意移除的能力名，故不占用该词）。账本开启积累决策后，`deeptutor cognition distill` 把能力级路由先验写回 L2 chat 记忆，分诊提示会读到"仅参考"的历史路由结果（隐私契约不变：账本只有哈希与数值，先验只有能力级统计）。

## 验证结果

| 套件 | 结果 | 备注 |
| --- | --- | --- |
| 认知相关新增测试（Phase 0–5，逐文件清点） | **157 通过** | 归因 11 · 模型档 9 · 认知设置 10 · 路由 41（规则层 31 + 分诊 10，含 17 条规则层黄金样本）· 验证器 13 · 升级策略 12 · 账本 12 · 护栏 9 · 缓存 15（含真实循环端到端：第二轮同题零模型调用）· 先验蒸馏 13（含 2 条分诊提示注入）· CLI 选项 3 · i18n 提示 7 · 循环升级集成 2 |
| 真实循环 / 真实 turn 路径集成 | 3 通过 | 收尾走 deep 模型；默认走原模型；turn 路径每轮写入一行路由账 |
| tests/agents/chat + session 路由 + 归因 | 315 通过 | 护栏接入后的循环与会话路径回归 |
| tests/services/session + agents + core | 1145 通过 | 热区文件（request_preparer / agent_loop / pipeline 客户端包裹）改动后的全量回归 |
| tests/services/config + tools + builtin_tools | 738 通过 | Phase 1 回归 |
| Web 前端检查 | 全绿 | typecheck · node 测试 1412 · vitest 1467 · eslint · architecture:check；i18n audit 的失败项为基线预存（hu/it 缺降级键 + 18 个 UI 字面量文件，经 stash 对照确认） |
| 评估工具干跑（`--rules-only`） | chat **25/25 零误报** | 规则命中的出题请求 4/4 正确；其余 31 条正是 `full` 档要解决的 |
| 失败项 | 全部为基线预存 | 3×exec 沙箱、1×video_lesson docker、1×tex、1×sqlite 迁移、7×launcher——均经 `git stash` 基线对照确认 |

**Live 评估（需在配置了模型的环境运行）**：

```bash
python scripts/cognition_eval.py                        # 60 条样本，full 档，决策自动入账本
python scripts/cognition_eval.py --min-accuracy 0.85    # 作为门禁：低于阈值 exit 1
python scripts/cognition_eval.py --rules-only           # 无需模型
```

本开发环境未配置模型，live 准确率与 triage 延迟分位数**尚未实测**。

## 计划修正（v1.2 勘误，重要）

初版计划断言"全仓库不存在自动路由"——**错误**。实施 Phase 1 时发现上游已有 `runtime/capability_routing.py`（窄规则路由，默认关）+ `request_preparer.py` 的完整集成（含路由元数据持久化）。Phase 2 因此从"新建路由器"改为"泛化既有机制"，`orchestrator.py` 保持零改动。勘误已入计划 v1.2。

## 未完成 / 下一步（按优先级）

1. **Live golden set 评估**：在配置模型的机器上跑 `python scripts/cognition_eval.py --min-accuracy 0.85`，拿到 full 档准确率、triage p50/p95 与首批账本数据；根据混淆对调 prompt 或阈值（`_TRIAGE_MIN_CONFIDENCE = 0.75`）。
2. **先验回流首批数据**（已启动）：本机运行时已写入灰度组合（`capability_routing_enabled=true` + `router_level=rules` + `ledger=on`，其余保持 off），从下次使用开始积累决策；已排定 2026-12-20 09:30 自动执行 `cognition distill --days 14` 并汇报（任务「认知先验蒸馏（账本两周数据）」，可随时取消）。
3. **上游化**（候选 1 已备好）：分支 `upstream/usage-attribution`（v1.7.4 + 干净单提交，7 文件 +395/−7，零内部标记，分支上 295 测试全绿）；三候选的规格/PR 草稿见 [上游化PR准备.md](<上游化PR准备.md>)；候选 2 待实现、候选 3 先提 RFC。
4. 汇报后若方向认可：考虑各开关在 1.8.x 的灰度默认值（建议首个灰度组合：`router_level=rules` + `ledger=on` + `budget_turn_cost_usd=0.2`，零 LLM 额外成本且开始积累数据）。

## 分支与同步状态

- `local/cognition` 领先 v1.7.4：109 文件、+10130/−264 行（含改造前已有的 4490 行补丁；本改造约 5600 行，其中测试、评估样本与文档约占六成）。
- C 类热区侵入点（均带 `# cognition:` 标记，`grep -rn "cognition:" deeptutor/` 可全量定位）：`request_preparer.py`（路由调用 + 记账，2 处）、`agent_loop.py`（标签传参 + 验证钩子 + 升级钩子 + `_call_llm` 按调用模型参数）、`pipeline.py`（`_completion_kwargs` 可选 model 参数）、`labeled_step.py` / `question/pipeline.py`（各 1 处标签传参）、`capability_result.py`（附加字段）、`runtime_settings.py` / `capability_routing.py`（认知配置与路由本体）。冲突白名单纪律见计划第 8 节。
- 已知限制：升级的收尾调用沿用的是主模型的上下文窗口估算与思考标签清洗规则（`_guard_context_window` / `_clean`），同供应商 deep 模型下无影响，跨供应商时需实测；账本 `reason` 字段沿用路由/验证的模型生成理由（与会话元数据同等持久），不含用户消息原文；预算护栏目前为轮级（会话/日级预算需聚合会话存储，留待后续）。
