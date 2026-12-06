# 上游化 PR 准备（3 个候选）

> 日期：2026-12-06 · 分支基线：v1.7.4（origin/main 之祖，仅领先若干 CI 提交，rebase 平凡）
> 远端：`origin` = HKUDS/DeepTutor（上游）· `fork` = smileworld/DeepTutor（用户 fork）

## PR 候选 1：UsageTracker 逐调用归因 ✅ 分支已就绪

**状态**：本地分支 `upstream/usage-attribution` 已备好，基于干净的 v1.7.4 + 1 个提交（`17e3a2aa6`，7 文件 +395/−7），零认知层内部标记，分支上 295 项测试全绿（`tests/core/test_usage_breakdown.py` + `tests/agents/test_capability_result_breakdown.py` + `tests/agents/chat`）。

**发布步骤**：

```bash
git fetch origin main
git rebase origin/main upstream/usage-attribution   # v1.7.4 是 origin/main 之祖，应平凡
git push fork upstream/usage-attribution            # 然后在 GitHub 上向 HKUDS/DeepTutor 开 PR
```

**PR 描述草稿（英文）**：

```markdown
## What

UsageTracker now records per-call attribution labels (`agent_name` / `stage` /
`model`) alongside the token totals, and `summary()` emits a per-stage
`breakdown` next to the legacy turn-level keys. `emit_capability_result`
exposes the same rows as an additive `cost_breakdown` envelope field.

## Why

Turns that mix models (e.g. a small model for exploration and a larger one for
the final answer) currently bill every call at the tracker's headline model.
Per-row pricing at each row's own model keeps mixed-model turns honest, and the
per-stage breakdown makes it visible where a turn's cost actually came from —
groundwork for cost budgets and smarter routing.

## Compatibility

- `summary()` keys are unchanged; `breakdown` is additive.
- Labels are optional: unlabeled calls group under empty labels, so callers
  that pass none keep exactly the old shape plus one key.
- The envelope addition is additive metadata; existing clients ignore unknown
  keys.

## Testing

- New contract tests (`tests/core/test_usage_breakdown.py`,
  `tests/agents/test_capability_result_breakdown.py`): labels survive
  aggregation, totals reconcile with the legacy keys, envelope stays additive.
- Local suite: tests/agents/chat + the two new files (295 passed, 2 skipped).
```

## PR 候选 2：manifest 可选字段 `cognitive_class` / `effort_hint`（待实现）

**动机**：控制平面（如路由器）需要知道一个能力是"快而交互"还是"深而昂贵"，不应硬编码能力名（`deep_solve` 等内名字写进路由代码会破坏插件生态）。让 manifest 自描述即可。

**设计**：

```python
class CapabilityManifest(...):
    # Optional, purely informational. Registries and callers that do not
    # know about cognition ignore them; defaults keep every manifest valid.
    cognitive_class: Literal["primary", "fast", "deep"] = "primary"
    effort_hint: Literal["low", "medium", "high"] = "medium"
```

- 纯增量元数据：默认值下所有既有 manifest 语义不变；注册表透传，不做行为改动。
- 改动面：`deeptutor/core/capability_protocol.py`（字段 + 校验）、注册表加载路径透传、manifest 校验测试。
- 估 <100 行 + 测试；适合与候选 1 同批或随后提交。

## PR 候选 3：路由泛化 RFC（先讨论后实现）

**要点**（给上游维护者的 RFC 大纲）：

1. 现状：上游已有 `runtime/capability_routing.py` 窄规则路由（quiz→deep_question，默认关）+ `request_preparer` 完整集成、路由元数据随会话持久化。
2. 提案：泛化为两级路由——确定性规则层（零 LLM 成本）+ fast 档 triage（JSON 分类，置信度门槛，低于门槛保持 chat）；模型档解析（fast/primary/deep）；按轮 `auto_route` 旁路全局开关。
3. 纪律（上游最可能关心的）：默认关；关闭时行为与现状逐字节一致（契约测试证明）；任何路由失败静默保持 chat、绝不打断轮次；显式能力选择与 workspace 轮永不重路由；决策账本（可选，哈希与数值）独立于核心路由。
4. 开放问题：泛化路由放 `runtime/` 还是 `services/`？settings 命名空间（建议 `cognition.*`）；triage prompt 的 i18n 策略；账本是否随 RFC 一起上还是独立 PR。
5. 本地参照实现：`deeptutor/runtime/capability_routing.py` + `deeptutor/services/cognition/`（`local/cognition` 分支），46 项路由契约测试可直接迁移。

## 顺序建议

候选 1 立即可发（分支就绪）；候选 2 小、可随后；候选 3 先提 RFC 讨论，等维护者意见再动代码。
