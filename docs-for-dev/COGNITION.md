# Cognition layer: System 1 + System 2 routing

[Handbook](README.md) · [Architecture](ARCHITECTURE.md) · [Tools and capabilities](TOOLS_AND_CAPABILITIES.md)

The cognition layer is a **control plane** over the existing two-layer plugin
model: it decides, per turn, how much cognitive effort the problem deserves
and where the answer should be double-checked. It adds no capabilities of its
own — it routes, verifies, escalates, caches, accounts and budgets. Every
feature is off by default and degrades to the pre-cognition behaviour when
disabled, misconfigured, or erroring.

```
chat-default turn ──► CognitiveRouter ──► chat @ primary/fast   (System 1)
   (explicit picks bypass it)      └──► deep_solve/research/question @ deep
                                        + verification (System 2)
budget-exhausted salvage ──► deep tier finishes the turn (escalation)
```

## Components

| Component | Source | What it does |
| --- | --- | --- |
| Router | [`runtime/capability_routing.py`](../deeptutor/runtime/capability_routing.py), [`services/cognition/router.py`](../deeptutor/services/cognition/router.py) | Two levels: deterministic request rules (zero LLM calls), then a fast-tier JSON triage (`router_level: full`). Explicit capability picks and workspace turns are never re-routed. |
| Verifier | [`services/cognition/verifier.py`](../deeptutor/services/cognition/verifier.py) | One deep-tier adversarial review of a finished deep answer; the verdict lands in the result envelope's `metadata.verification`. Reviewer failures never fail the turn. |
| Escalation | [`services/cognition/escalation.py`](../deeptutor/services/cognition/escalation.py) | Hands the tool-free salvage call (round budget exhausted) to the deep tier. Only that call switches models. |
| Answer cache | [`services/cognition/cache.py`](../deeptutor/services/cognition/cache.py) | Exact-match cache replayed at the LLM client boundary — a hit is one call, zero tokens, identical downstream protocol. Tool-free, reasoning-free, history-free requests only. |
| Decision ledger | [`services/cognition/ledger.py`](../deeptutor/services/cognition/ledger.py) | Per-account SQLite of every route / verdict / escalation, hashes and numbers only. Feeds threshold tuning and future priors. |
| Budget | [`services/cognition/budget.py`](../deeptutor/services/cognition/budget.py) | Per-turn USD ceiling for the optional deep calls (verification, escalation); reaching it declines them with a visible `budget` reason. |

## Settings

All keys live under `cognition` in
[`data/user/settings/system.json`](../deeptutor/services/config/runtime_settings.py)
(`system.json`); every one has a `DEEPTUTOR_COGNITION_*` process override.

| Key | Default | Meaning |
| --- | --- | --- |
| `fast_model` / `deep_model` | `""` | Model names for the fast / deep tiers; unset tiers fall back to the primary model. |
| `router_level` | `rules` | `rules` = deterministic rules only; `full` adds fast-tier triage. Requires `capability_routing_enabled` (or per-turn `auto_route`). |
| `verify` | `off` | `deep` adversarially reviews deep turns before completion. |
| `escalate` | `off` | `deep` hands the budget-exhausted salvage call to the deep tier. |
| `ledger` | `off` | `on` appends decisions to `cognition.sqlite3` in the user root. |
| `cache` | `off` | `on` enables the exact-match answer cache (`cognition_cache.sqlite3`, 7-day TTL, 500-entry cap). |
| `budget_turn_cost_usd` | `0.0` | Per-turn ceiling for optional deep calls; `0` disables. |

Routing itself is gated by the pre-existing
`capability_routing_enabled` system setting, or per turn by the `auto_route`
request flag — `deeptutor run chat "..." --auto-route` opts a single command
in without touching settings (`auto` itself is a deliberately removed
capability name upstream, so the option form is used).

## Evaluation

`scripts/cognition_eval.py` runs a 60-sample labeled golden set through the
real router and reports accuracy, confusion pairs and triage latency
percentiles. The rules layer is deterministic and covered by CI
(`tests/runtime/test_cognitive_routing.py`); `--rules-only` needs no model.
A live full-level run needs a configured model and writes its decisions to
the ledger when enabled.

## Learning loop: ledger → priors

The decision ledger is hash-only, so the priors it can teach are
capability-level aggregates — which requested capability ends up where
and how confident the triage was — never content-level rules:

```bash
deeptutor cognition stats --days 7          # aggregate the window
deeptutor cognition distill --days 7        # write priors into L2 chat memory
```

`distill` deterministically (no LLM call) replaces the ``Routing priors``
section of the L2 chat memory doc — one entry per line, snapshot-ref'd to
``cognition.sqlite3``. The triage prompt then reads that section as a
reference-only hint ("prior routing outcomes on this account"), which
calibrates confidence for repeated routing patterns. Every step degrades
to "no priors": an empty window writes nothing, store errors are
swallowed, and the L2 consolidator may prune the section at any time
(re-run ``distill`` to refresh). Without priors the triage prompt is
byte-identical to the pre-priors one.

## Privacy contracts

- The decision ledger stores message **hashes and lengths**, never text;
  review issues are counted, not stored. Routing priors inherit this:
  they are capability-level statistics only.
- The answer cache stores the answer text itself — it is the user's own data,
  in the per-account user root, with the same lifetime rules as session
  history.
- No cognition component sends data anywhere beyond the configured model
  provider.

## Upstream sync notes

Every intrusion into upstream hot files carries a `# cognition:` marker —
`grep -rn "cognition:" deeptutor/` lists them all. The layer is designed so
that a future upstream refactor only strands the marked hooks, not the
modules (see the refactor plan's sync section for the conflict whitelist and
the candidate upstream PRs).
