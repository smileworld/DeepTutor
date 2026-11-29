"""Live golden-set evaluation for the cognitive router (Phase 2 closing).

Runs the generalized router over a labeled JSONL sample set against the
configured LLM and reports routing accuracy, the confusion pairs, and the
triage latency percentiles. The rules layer is deterministic and already
covered by CI (tests/runtime/test_cognitive_routing.py); this harness
exists for the ``full`` level, which needs a live fast-tier model.

Usage (from the repo root, with a configured model)::

    python scripts/cognition_eval.py                   # all samples, full level
    python scripts/cognition_eval.py --limit 20        # first 20 samples
    python scripts/cognition_eval.py --rules-only      # no model needed
    python scripts/cognition_eval.py --min-accuracy 0.85 --json

The script forces the router level through the process environment, so it
never edits the settings files on disk.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

_DEFAULT_SAMPLES = Path(__file__).resolve().parent / "cognition_golden_set.jsonl"


def _load_samples(path: Path, limit: int | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        row = json.loads(line)
        if "message" in row and "expect" in row:
            rows.append(row)
    return rows[:limit] if limit else rows


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))
    return ordered[index]


async def _evaluate(samples: list[dict[str, Any]]) -> dict[str, Any]:
    from deeptutor.runtime.capability_routing import route_cognitive_turn

    results: list[dict[str, Any]] = []
    from deeptutor.services.cognition.ledger import ledger_enabled, record_route_decision

    capture = ledger_enabled()
    for row in samples:
        started = time.perf_counter()
        route = await route_cognitive_turn(row["message"], "chat", enabled=True)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if capture:
            # The eval drives the router directly, so it keeps its own ledger row.
            record_route_decision(row["message"], "chat", route, session_id="cognition-eval")
        actual = route.capability if route is not None else "chat"
        strategy = route.strategy if route is not None else "none"
        results.append(
            {
                "message": row["message"],
                "expect": row["expect"],
                "actual": actual,
                "strategy": strategy,
                "confidence": route.confidence if route is not None else None,
                "latency_ms": round(elapsed_ms, 1),
                "ok": actual == row["expect"],
            }
        )

    total = len(results)
    hits = sum(1 for r in results if r["ok"])
    per_class: dict[str, dict[str, int]] = {}
    for r in results:
        bucket = per_class.setdefault(r["expect"], {"total": 0, "ok": 0})
        bucket["total"] += 1
        bucket["ok"] += int(r["ok"])
    confusions: dict[str, int] = {}
    for r in results:
        if not r["ok"]:
            key = f"{r['expect']} -> {r['actual']}"
            confusions[key] = confusions.get(key, 0) + 1
    triage_latencies = [r["latency_ms"] for r in results if r["strategy"] == "triage"]
    return {
        "total": total,
        "accuracy": (hits / total) if total else 0.0,
        "per_class": per_class,
        "confusions": dict(sorted(confusions.items(), key=lambda kv: -kv[1])),
        "triage_calls": len(triage_latencies),
        "triage_latency_ms": {
            "p50": round(_percentile(triage_latencies, 0.5), 1),
            "p95": round(_percentile(triage_latencies, 0.95), 1),
        },
        "results": results,
    }


def _print_report(report: dict[str, Any], *, show_misses: bool) -> None:
    print()
    print(f"samples={report['total']}  accuracy={report['accuracy']:.1%}  "
          f"triage_calls={report['triage_calls']}  "
          f"triage_p50={report['triage_latency_ms']['p50']}ms  "
          f"triage_p95={report['triage_latency_ms']['p95']}ms")
    print()
    print("per expected class:")
    for expected, bucket in sorted(report["per_class"].items()):
        print(f"  {expected:<14} {bucket['ok']}/{bucket['total']}")
    if report["confusions"]:
        print()
        print("confusions (expect -> actual):")
        for pair, count in report["confusions"].items():
            print(f"  {pair:<30} x{count}")
    if show_misses:
        misses = [r for r in report["results"] if not r["ok"]]
        if misses:
            print()
            print("misses:")
            for r in misses:
                print(f"  [{r['strategy']}] expect={r['expect']} got={r['actual']}  {r['message'][:70]}")


async def _amain(argv: list[str] | None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the cognitive router on a labeled set.")
    parser.add_argument("--samples", type=Path, default=_DEFAULT_SAMPLES)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--rules-only", action="store_true", help="rules layer only; no model needed")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--min-accuracy", type=float, default=None, help="exit 1 below this accuracy")
    parser.add_argument("--hide-misses", action="store_true")
    parser.add_argument(
        "--no-ledger",
        action="store_true",
        help="do not capture decisions into the cognition ledger during the run",
    )
    args = parser.parse_args(argv)

    # Force the level through the process environment; never touch settings files.
    os.environ["DEEPTUTOR_COGNITION_ROUTER_LEVEL"] = "rules" if args.rules_only else "full"
    if not args.no_ledger and not args.rules_only:
        # Live runs are exactly the data the ledger exists to collect.
        os.environ.setdefault("DEEPTUTOR_COGNITION_LEDGER", "on")

    samples = _load_samples(args.samples, args.limit)
    if not samples:
        print("no samples loaded", file=sys.stderr)
        return 2

    if not args.rules_only:
        from deeptutor.services.llm.config import get_llm_config

        try:
            get_llm_config()
        except Exception as exc:  # noqa: BLE001 - report any config failure verbatim
            print(f"no usable LLM configuration: {exc}", file=sys.stderr)
            print("use --rules-only to evaluate the deterministic layer without a model", file=sys.stderr)
            return 2

    report = await _evaluate(samples)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(report, show_misses=not args.hide_misses)
    if args.min_accuracy is not None and report["accuracy"] < args.min_accuracy:
        print(f"accuracy {report['accuracy']:.1%} below required {args.min_accuracy:.1%}", file=sys.stderr)
        return 1
    return 0


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:  # noqa: BLE001 - best effort for exotic consoles
                pass
    raise SystemExit(asyncio.run(_amain(sys.argv[1:])))


if __name__ == "__main__":
    main()
