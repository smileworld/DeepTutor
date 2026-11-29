# System 1 + System 2 改造进度报告（第 1 天）

> 日期：2026-11-29 · 分支：`local/cognition`（基于 v1.7.4 + 既有 14 提交补丁集）
> 计划文档：[System1-System2改造计划.md](<System1-System2改造计划.md>)（v1.2）

## 一句话结论

计划的 **Phase 0 / 1 / 2 全部落地，Phase 3 的答案级验证切片也已完成**——5 个代码提交、约 +2100 行（约一半是测试）；认知路由器与对抗式验证器今天起真实可用：全部默认关闭、开启即生效、关闭时行为与上游逐字节一致。

## 提交清单

| 提交 | 阶段 | 内容 |
| --- | --- | --- |
| `1978afac1` | Phase 0 | `UsageTracker` 逐调用归因（agent_name/stage/model）+ `summary()` 按阶段 `breakdown`（行级按各自模型计价）+ 结果信封新增 `cost_breakdown`；三个调用点传阶段标签 |
| `aa8384c9a` | Phase 1 | `services/llm/tiers.py`：fast/primary/deep 三档模型解析；system settings 新增 `cognition` 块 + 环境变量覆盖；`reason` 工具改走 deep 档 |
| `e09050246` | Phase 2 | `route_cognitive_turn` 两级路由（quiz 规则 → fast 档 triage）；新包 `services/cognition/`；`CapabilityRoute` 增加 `tier`；`request_preparer` 接入 |
| `eeac26fcc` | 文档 | 计划 v1.2 + 本进度报告入库 |
| `2650b894c` | Phase 3 切片 | 对抗式答案验证器（deep 档审查：内部一致性/约束丢失/过度自信），结果进信封 `metadata.verification` + trace 事件；成本计入 `cognition/verify` 归因行；共享循环发射点一次接入、所有循环型能力受益。附 `scripts/cognition_eval.py` + 60 条标注黄金样本 |

## 怎么开启（演示路径）

```bash
# 方式一：环境变量（不改任何设置文件）
DEEPTUTOR_CAPABILITY_ROUTING_ENABLED=true        # 路由总开关（上游既有键）
DEEPTUTOR_COGNITION_ROUTER_LEVEL=full            # rules=仅规则层(默认)；full=加 fast 模型分诊
DEEPTUTOR_COGNITION_VERIFY=deep                  # off(默认)；deep=deep 轮回答后对抗式审查
DEEPTUTOR_COGNITION_FAST_MODEL=gpt-4o-mini       # 可选，缺省回落主模型
DEEPTUTOR_COGNITION_DEEP_MODEL=o3                # 可选，缺省回落主模型

# 方式二：data/user/settings/system.json 的 "cognition" 块
```

效果：用户未显式选能力时，「生成测验题」类请求在 rules 层就会路由到 `deep_question`（零 LLM 成本）；`full` 档下 fast 模型分诊置信度 ≥ 0.75 才升级到 deep_solve / deep_research / deep_question，其余保持 chat；`verify=deep` 时 deep 轮的回答在完成前经 deep 档审查，结论随结果信封与 trace 一起可见。显式选择与 workspace 轮**永不**被重路由；任何分诊/审查失败都静默回退、绝不打断对话。

## 验证结果

| 套件 | 结果 | 备注 |
| --- | --- | --- |
| 认知相关新增测试（Phase 0–3） | **85 通过** | 归因 13 · 双轨 16 · 路由 46（含 17 条规则层黄金样本）· 验证器 10 |
| tests/core + chat loop | 576 通过 | 验证钩子默认关闭 = 零行为变化 |
| tests/services/config + tools + builtin_tools | 738 通过 | Phase 1 回归 |
| tests/services/session + runtime | 952 通过 | Phase 2 回归（含 24 项完整 turn 路径的路由集成测试） |
| tests/api/test_creations_router | 12 通过 | 引用了路由的 API 测试 |
| 评估工具干跑（`--rules-only`） | chat **25/25 零误报** | 规则命中的出题请求 4/4 正确；其余 31 条正是 `full` 档要解决的 |
| 失败项 | 全部为基线预存 | 3×exec 沙箱、1×tex 工具、8×launcher 信号/sqlite 迁移——均经 `git stash` 基线对照确认，与本改造无关 |

**Live 评估（需在配置了模型的环境运行）**：

```bash
python scripts/cognition_eval.py                        # 60 条样本，full 档
python scripts/cognition_eval.py --min-accuracy 0.85    # 作为门禁：低于阈值 exit 1
python scripts/cognition_eval.py --rules-only           # 无需模型
```

本开发环境未配置模型，所以 live 准确率与 triage 延迟分位数**尚未实测**——这是明天汇报时需要明确的待办。

## 计划修正（v1.2 勘误，重要）

初版计划断言"全仓库不存在自动路由"——**错误**。实施 Phase 1 时发现上游已有 `runtime/capability_routing.py`（窄规则路由，默认关）+ `request_preparer.py` 的完整集成（含路由元数据持久化）。Phase 2 因此从"新建路由器"改为"泛化既有机制"，`orchestrator.py` 保持零改动。勘误已入计划 v1.2。

## 未完成 / 下一步（按优先级）

1. **Live golden set 评估**：在配置模型的机器上跑 `scripts/cognition_eval.py`，拿到 full 档准确率与 triage p50/p95；根据混淆对调 prompt 或阈值（`_TRIAGE_MIN_CONFIDENCE = 0.75`）。
2. **Phase 3 剩余**：轮内升降级钩子（循环宿主：接近轮数上限无收敛 → 升 effort / 换 deep 档 / 转顾问）；验证结论接入置信度展示（信封字段已有，前端呈现待做）。
3. **Phase 4**：语义响应缓存 + 路由先验回流 L2 记忆。
4. **上游化**：PR 候选 1 = `UsageTracker` 归因（最易被接受）；候选 2 = manifest 可选字段；候选 3 = 路由泛化 RFC。
5. 汇报后若方向认可：考虑 `router_level: full` + `verify: deep` 在 1.8.x 的灰度默认值。

## 分支与同步状态

- `local/cognition` 领先 v1.7.4：约 79 文件、+6600 行（含改造前已有的 4490 行补丁；本改造约 2100 行，其中约一半是测试与评估样本）。
- C 类热区侵入点（均带 `# cognition:` 标记，`grep -rn "cognition:" deeptutor/` 可全量定位）：`request_preparer.py`（1 处调用点）、`agent_loop.py`（标签传参 + 验证钩子）、`labeled_step.py` / `question/pipeline.py`（各 1 处标签传参）、`capability_result.py`（附加字段）、`runtime_settings.py` / `capability_routing.py`（认知配置与路由本体）。冲突白名单纪律见计划第 8 节。
