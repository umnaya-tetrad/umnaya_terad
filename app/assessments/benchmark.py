"""Compare confirmed assessment plans locally; live requests are opt-in and bounded."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from ipaddress import ip_address
import json
from pathlib import Path
import time

from config import Settings
from pilot.processing.transport import ProviderConfig

from .llm import GenerationError, call_bounds_rub, generate_llm
from .models import PlanRequest
from .planner import build_plan
from .rules import generate
from .short_quadratics import generate_short, short_plan
from .validation import evaluate


_TOPICS = {"linear_equations": 7, "linear_systems": 7, "quadratic_equations": 8}


def _task_count(value: str) -> int | None:
    if value == "auto":
        return None
    count = int(value)
    if not 1 <= count <= 20:
        raise argparse.ArgumentTypeError("Use auto or a count from 1 to 20.")
    return count


def _arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topics", choices=_TOPICS, nargs="+", default=list(_TOPICS))
    parser.add_argument("--strategies", choices=("rules", "single", "batch", "position_blocks"),
                        nargs="+", default=["rules"])
    parser.add_argument("--variant-count", type=int, choices=range(1, 16), default=15)
    parser.add_argument("--task-count", type=_task_count, default=5, metavar="1..20|auto")
    parser.add_argument("--duration", type=int, default=40)
    parser.add_argument("--difficulty", choices=("basic", "standard", "advanced"), default="standard")
    parser.add_argument("--short-profile", action="store_true",
                        help="Use the fixed experimental 40-minute, 20-item quadratic plan.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--prompt", choices=("baseline", "refined"), default="baseline")
    parser.add_argument("--reasoning-effort", choices=("low", "medium"), default="medium")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--budget-rub", type=Decimal)
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-completion-tokens", type=int)
    parser.add_argument("--concurrency", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--local-address", type=lambda value: str(ip_address(value)))
    parser.add_argument("--output", type=Path)
    return parser


def _sum_requests(requests: list[dict]) -> dict:
    usage = Counter()
    known_cost = Decimal(0)
    unknown_cost = 0
    for request in requests:
        usage.update(request.get("usage", {}))
        value = request.get("actual_cost_rub")
        if value is None:
            unknown_cost += 1
        else:
            known_cost += Decimal(value)
    return {
        "request_count": len(requests),
        "known_cost_rub": str(known_cost),
        "unknown_cost_count": unknown_cost,
        "usage": dict(usage),
    }


async def run_benchmark(args, parser):
    strategies = tuple(dict.fromkeys(args.strategies))
    plans = [short_plan()] if args.short_profile else [
        build_plan(
            PlanRequest(
                grade=_TOPICS[topic],
                topic_id=topic,
                duration_minutes=args.duration,
                difficulty=args.difficulty,
                task_count=args.task_count,
            )
        )
        for topic in dict.fromkeys(args.topics)
    ]
    live = [strategy for strategy in strategies if strategy != "rules"]
    config = None
    expected_bound = Decimal(0)
    if live:
        if args.budget_rub is None or not args.budget_rub.is_finite() or args.budget_rub <= 0:
            parser.error("Live strategies require a positive --budget-rub.")
        if args.max_requests is None or args.max_requests < 1:
            parser.error("Live strategies require a positive --max-requests.")
        try:
            config = ProviderConfig.from_settings(Settings(_env_file=args.env_file))
            if args.max_completion_tokens is not None:
                config = replace(config, max_completion_tokens=args.max_completion_tokens)
        except ValueError:
            parser.error("Invalid Polza configuration. Set the API key without exposing it in CLI arguments.")
        bounds = [
            bound
            for plan in plans
            for strategy in live
            for bound in call_bounds_rub(
                plan, args.variant_count, strategy=strategy, config=config, profile=args.prompt,
                reasoning_effort=args.reasoning_effort,
            )
        ]
        expected_bound = sum(bounds)
        if len(bounds) > args.max_requests:
            parser.error(f"Batch requires {len(bounds)} requests, cap is {args.max_requests}.")
        if expected_bound > args.budget_rub:
            parser.error(f"Estimated ceiling {expected_bound:.2f} RUB exceeds budget {args.budget_rub:.2f} RUB.")

    runs = []
    all_requests = []
    for plan in plans:
        for strategy in strategies:
            run = {"topic": plan.topic_id, "strategy": strategy, "plan": plan.model_dump(mode="json")}
            requests = []
            started = time.perf_counter()
            try:
                if strategy == "rules":
                    generator = generate_short if args.short_profile else generate
                    variants = generator(plan, args.variant_count, seed=args.seed)
                    sources = None
                else:
                    result = await generate_llm(
                        plan, args.variant_count, config=config, strategy=strategy, profile=args.prompt,
                        concurrency=args.concurrency, local_address=args.local_address,
                        reasoning_effort=args.reasoning_effort,
                    )
                    variants, sources, requests = result.variants, result.equations_by_task, result.requests
                    run["first_variant_seconds"] = result.first_variant_seconds
                run["generation_seconds"] = time.perf_counter() - started
                if requests:
                    run["first_group_seconds"] = min(request["completed_after_seconds"] for request in requests)
                started_validation = time.perf_counter()
                run["metrics"] = evaluate(plan, variants, sources)
                run["validation_seconds"] = time.perf_counter() - started_validation
                run["status"] = "complete"
            except GenerationError as error:
                requests = error.requests
                run.update(status="failed", error_code=error.code, generation_seconds=error.elapsed_seconds)
            run["requests"] = requests
            run.update(_sum_requests(requests))
            all_requests.extend(requests)
            if run["status"] == "complete" and not run["unknown_cost_count"]:
                cost = Decimal(run["known_cost_rub"])
                run["cost_per_variant_rub"] = float(cost / run["metrics"]["variants"])
                run["cost_per_task_rub"] = float(cost / run["metrics"]["tasks"])
            runs.append(run)

    return {
        "prompt": args.prompt,
        "model": config.model if config else None,
        "provider": config.provider if config else None,
        "estimated_ceiling_rub": str(expected_bound),
        "settings": {
            "difficulty": plans[0].request.difficulty,
            "task_count": plans[0].request.task_count,
            "short_profile": args.short_profile,
            "variant_count": args.variant_count,
            "concurrency": args.concurrency,
            "seed": args.seed,
            "max_completion_tokens": config.max_completion_tokens if config else None,
            "reasoning_effort": args.reasoning_effort if config else None,
        },
        **_sum_requests(all_requests),
        "runs": runs,
    }


def main() -> int:
    parser = _arguments()
    args = parser.parse_args()
    report = asyncio.run(run_benchmark(args, parser))
    if args.output is not None:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for run in report["runs"]:
            summary = (
                f'{run["topic"]:22} {run["strategy"]:6} {run["generation_seconds"]:6.2f}s '
                f'{run["known_cost_rub"]} RUB'
            )
            metrics = run.get("metrics")
            print(summary, metrics["outcomes"] if metrics else run["error_code"])
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(run["status"] == "failed" for run in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
