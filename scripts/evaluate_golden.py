#!/usr/bin/env python3
"""Evaluate the deterministic NEXA golden set without external services."""
from __future__ import annotations

import argparse
import json
import math
import platform
import re
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import watch_bot

GOLDEN_SET = ROOT / "tests" / "golden_questions.json"
_HONEST_FALLBACK = re.compile(r"\bnao (?:peguei|achei)\b", re.IGNORECASE)


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def _run_case(case: dict) -> dict:
    web_calls = []

    def synthetic_web_dispatch(query, limit):
        web_calls.append({"query": query, "limit": limit})
        return True

    context = {}
    with (
        patch.object(watch_bot, "list_online", return_value=["SyntheticPlayer"]),
        patch.object(watch_bot, "posicao", return_value=None),
        patch.object(watch_bot, "item_na_mao", return_value=None),
        patch.object(watch_bot.config, "WEB_AUTO", False),
        patch.object(
            watch_bot.web,
            "pesquisar",
            side_effect=AssertionError("network disabled during golden evaluation"),
        ),
        patch.object(
            watch_bot,
            "LAST_STATUS",
            {"tps": 18.0, "ms": 55.5, "top": None, "ts": 0.0},
        ),
        patch.object(watch_bot, "LAST_TPS", 18.0),
    ):
        started = time.perf_counter_ns()
        decision = watch_bot.route_intent(case["question"])
        parts, topic = watch_bot.pensar(
            "SyntheticPlayer",
            case["question"],
            ctx=context,
            web_dispatch=synthetic_web_dispatch,
        )
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000

    response_text = " ".join(parts)
    actual_honest_fallback = bool(
        topic is None and response_text and _HONEST_FALLBACK.search(response_text)
    )
    expected_topic = case["expected_topic"]
    route_correct = decision.name == case["expected_route"]
    topic_correct = topic == expected_topic
    fallback_correct = actual_honest_fallback == case["expected_honest_fallback"]
    if case["expected_behavior"] == "synthetic_web_dispatch":
        behavior_correct = topic_correct and len(web_calls) == 1
    elif case["expected_behavior"] == "honest_fallback":
        behavior_correct = topic_correct and actual_honest_fallback
    else:
        behavior_correct = topic_correct and fallback_correct

    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "expected_route": case["expected_route"],
        "actual_route": decision.name,
        "route_correct": route_correct,
        "expected_behavior": case["expected_behavior"],
        "expected_topic": expected_topic,
        "actual_topic": topic,
        "behavior_correct": behavior_correct,
        "expected_honest_fallback": case["expected_honest_fallback"],
        "actual_honest_fallback": actual_honest_fallback,
        "fallback_correct": fallback_correct,
        "synthetic_web_calls": len(web_calls),
        "local_latency_ms": round(elapsed_ms, 6),
    }


def evaluate(cases: list[dict] | None = None) -> dict:
    if cases is None:
        cases = json.loads(GOLDEN_SET.read_text(encoding="utf-8"))
    if len(cases) < 50:
        raise ValueError(f"Golden set must contain at least 50 questions; got {len(cases)}")
    identifiers = [case["id"] for case in cases]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("Golden case ids must be unique")

    results = [_run_case(case) for case in cases]
    latencies = [result["local_latency_ms"] for result in results]
    route_correct = sum(result["route_correct"] for result in results)
    behavior_correct = sum(result["behavior_correct"] for result in results)
    actual_fallbacks = sum(result["actual_honest_fallback"] for result in results)
    expected_fallbacks = sum(result["expected_honest_fallback"] for result in results)
    fallback_true_positives = sum(
        result["actual_honest_fallback"] and result["expected_honest_fallback"]
        for result in results
    )
    return {
        "mode": "offline-deterministic",
        "latency_scope": "local process only; includes deterministic route and response evaluation",
        "web_scope": "synthetic dispatcher accepted requests; no web provider or network call",
        "python": platform.python_version(),
        "question_count": len(cases),
        "routing": {
            "correct": route_correct,
            "accuracy": round(route_correct / len(cases), 6),
            "covered": sum(result["actual_route"] != "unknown" for result in results),
            "coverage": round(
                sum(result["actual_route"] != "unknown" for result in results) / len(cases),
                6,
            ),
        },
        "behavior": {
            "correct": behavior_correct,
            "accuracy": round(behavior_correct / len(cases), 6),
        },
        "honest_fallback": {
            "expected": expected_fallbacks,
            "classified": actual_fallbacks,
            "true_positives": fallback_true_positives,
            "precision": round(fallback_true_positives / actual_fallbacks, 6)
            if actual_fallbacks
            else 1.0,
            "recall": round(fallback_true_positives / expected_fallbacks, 6)
            if expected_fallbacks
            else 1.0,
        },
        "local_latency_ms": {
            "sample_count": len(latencies),
            "mean": round(statistics.fmean(latencies), 6),
            "p50_nearest_rank": round(_percentile(latencies, 0.50), 6),
            "p95_nearest_rank": round(_percentile(latencies, 0.95), 6),
            "max": round(max(latencies), 6),
        },
        "all_cases_passed": all(
            result["route_correct"] and result["behavior_correct"] for result in results
        ),
        "cases": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write the complete JSON report to a file")
    args = parser.parse_args(argv)
    report = evaluate()
    serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    return 0 if report["all_cases_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
