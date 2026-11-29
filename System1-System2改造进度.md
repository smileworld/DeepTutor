# System 1 + System 2 改造进度报告（第 1 天）

> 日期：2026-11-29 · 分支：`local/cognition`（基于 v1.7.4 + 既有 14 提交补丁集）
> 计划文档：[System1-System2改造计划.md](<System1-System2改造计划.md>)（v1.2）

## 一句话结论

计划的 **Phase 0 / 1 / 2 已全部实现、测试并提交**（3 个提交，约 +1430 行含测试）；认知路由器今天起真实可用——默认关闭、开启后先走零成本规则层、`full` 档再走 fast 模型分诊。

## 提交清单

| 提交 | 阶段 | 内容 |
| --- | --- | --- |
| `1978afac1` | Phase 0 | `UsageTracker` 逐调用归因（agent_name/stage/model）+ `summary()` 按阶段 `breakdown`（行级按各自模型计价）+ 结果信封新增 `cost_breakdown`；三个调用点（chat 循环 / labeled_step / question 工具摘要器）传阶段标签 |
| `aa8384c9a` | Phase 1 | `services/llm/tiers.py`：fast/primary/deep 三档模型解析；system settings 新增 `cognition` 块（`fast_model`/`deep_model` + 环境变量覆盖）；`reason` 工具改走 deep 档（显式参数优先） |
| `e09050246` | Phase 2 | `route_cognitive_turn` 两级路由（quiz 规则 → fast 档 triage）；新包 `services/cognition/`（保守 JSON 分诊器）；`CapabilityRoute` 增加 `tier` 提示；`request_preparer` 接入；设置键 `cognition.router_level` |

## 怎么开启（演示路径）

```bash
# 方式一：环境变量
DEEPTUTOR_CAPABILITY_ROUTING_ENABLED=true        # 总开关（上游既有键）
DEEPTUTOR_COGNITION_ROUTER_LEVEL=full            # rules=仅规则层(默认)；full=加 LLM 分诊
DEEPTUTOR_COGNITION_FAST_MODEL=gpt-4o-mini       # 可选，缺省回落主模型
DEEPTUTOR_COGNITION_DEEP_MODEL=o3                # 可选，缺省回落主模型

# 方式二：data/user/settings/system.json 的 cognition 块
```

效果：用户未显式选能力时，「生成测验题」类请求在 rules 层就会被路由到 `deep_question`（零 LLM 成本）；`full` 档下，fast 模型分诊置信度 ≥ 0.75 才升级 deep_solve / deep_research / deep_question，其余一切保持 chat。显式选择与 workspace 轮**永不**被重路由（与上游守卫语义一致）。

## 验证结果

| 套件 | 结果 | 备注 |
| --- | --- | --- |
| 新增测试（3 个阶段合计） | **75 通过** | 归因 13 + 双轨 16 + 路由 46（含 17 条规则层黄金样本） |
| tests/core + chat loop + session usage stats | 606 通过 | Phase 0 回归 |
| tests/services/config + tests/tools + builtin_tools | 738 通过 | Phase 1 回归 |
| tests/services/session + tests/runtime | 952 通过 | Phase 2 回归（含 24 项走完整 turn 路径的路由集成测试） |
| 失败项 | 全部为基线预存 | 3×exec 沙箱、1×tex 工具、8×launcher 信号/sqlite 迁移——均已用 `git stash` 基线对照确认，与本改造无关 |

## 计划修正（v1.2 勘误，重要）

初版计划断言"全仓库不存在自动路由"——**错误**。实施 Phase 1 时发现上游已有 `runtime/capability_routing.py`（窄规则路由：chat→deep_question 出题请求，默认关）+ `request_preparer.py` 的完整集成（含路由元数据持久化）。Phase 2 因此从"新建路由器"改为"泛化既有机制"，`orchestrator.py` 保持零改动，同步冲突面进一步缩小。勘误已写入计划 v1.2（含方法论教训：结论性"不存在 X"必须按 X 的可能命名全面检索）。

## 未完成 / 下一步（按优先级）

1. **Phase 2 收尾**：带真实 fast 模型的 live golden set（≥100 条标注样本）——现在的 17 条只覆盖规则层；triage 的 p50 延迟实测。
2. **Phase 3**：答案级 verify 阶段（检查清单取材 REASONING_SAFETY_CHECKLIST）+ 结果信封 confidence 字段 + 循环宿主升降级钩子。
3. **Phase 4**：语义响应缓存 + 路由先验回流 L2 记忆。
4. **上游化**（把同步成本变负数）：PR 候选 1 = UsageTracker 归因（最易被接受）；候选 2 = manifest 可选字段；候选 3 = 路由泛化 RFC。
5. 汇报后若方向认可，考虑 `cognition.router_level: full` 在 1.8.x 的灰度默认值。

## 分支与同步状态

- `local/cognition` 领先 v1.7.4：71 文件 +5916/-85（含改造前已有的 4490 行补丁；本改造约 1430 行，其中约一半是测试）。
- C 类热区侵入点（带 `# cognition:` 标记可 grep）：`request_preparer.py`（1 处调用点）、`agent_loop.py`/`labeled_step.py`/`question/pipeline.py`（各 1 处标签传参）、`capability_result.py`（附加字段）、`runtime_settings.py`/`capability_routing.py`（认知配置与路由本体）。冲突白名单纪律见计划第 8 节。
