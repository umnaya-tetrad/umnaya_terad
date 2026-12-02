"""Polza generation for a confirmed assessment plan."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal
import json
import time
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pilot.processing.checker_contract import provider_schema
from pilot.processing.transport import ProviderConfig, request_base, send_once

from .math_input import parse_equations, render_condition
from .models import Plan, Task, Variant


Strategy = Literal["single", "batch"]
PromptProfile = Literal["baseline", "refined"]


class _CandidateTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    position_id: str = Field(min_length=1, max_length=80)
    equations: list[str] = Field(min_length=1, max_length=2)
    answer: str = Field(min_length=1, max_length=260)


class _CandidateVariant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    number: int
    tasks: list[_CandidateTask]


class _CandidateBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    variants: list[_CandidateVariant]


_INSTRUCTIONS = (
    "Составь варианты школьной алгебры по утвержденному плану. "
    "Сохрани номер варианта, position_id и все позиции в порядке плана. "
    "В equations верни именно те уравнения, которые получит ученик, без текста и LaTeX. "
    "Синтаксис: x, y (y только для систем), целые числа, + - * /, скобки и **2. "
    "Пиши знак * явно: 2*x и (x-2)*(x+3). В каждой строке ровно одно равенство. "
    "Для системы верни две строки, для одного уравнения одну. "
    "Дели только на явно записанное ненулевое целое число, например (3*x+1)/2. "
    "Ответ вычисли и верни кратко одной формулой в долларах: "
    "для линейного уравнения '$x=-2$', для системы '$(x,y)=(-2;3)$', "
    "для квадратного '$x_1=-2, x_2=3$' или '$x=2$' для единственного корня. "
    "Если корень дробный, можно писать точную дробь как -3/2. "
    "Используй действительные корни и однозначно решаемые задачи. "
    "Для квадратных уравнений используй целые или рациональные корни. "
    "Варьируй конструкцию, а не только коэффициенты, в пределах умения и сложности слота. "
    "Делай условия различными, даже между разными позициями и вариантами. "
    "Верни только JSON по схеме, без решений и пояснений."
)

_REFINEMENT = (
    " Перед выдачей каждого ответа подставь его в исходное уравнение (в обе строки системы) "
    "и проверь, что ответ полный. Удобно сначала выбрать решение, затем составить "
    "уравнение или систему под него. Для системы проверь, что коэффициенты двух "
    "уравнений не пропорциональны. Для квадратного уравнения можно построить "
    "произведение двух линейных множителей, контролируя оба корня. "
    "Проверку выполни мысленно и не включай ее в JSON."
)


@dataclass(frozen=True)
class GenerationResult:
    variants: list[Variant]
    equations_by_task: dict[str, tuple[str, ...]]
    requests: list[dict]
    elapsed_seconds: float


class GenerationError(RuntimeError):
    def __init__(self, code: str, requests: list[dict], elapsed_seconds: float):
        super().__init__(code)
        self.code = code
        self.requests = requests
        self.elapsed_seconds = elapsed_seconds


def _chunks(variant_count: int, strategy: Strategy) -> list[list[int]]:
    if type(variant_count) is not int or not 1 <= variant_count <= 15:
        raise ValueError("variant_count_out_of_range")
    numbers = list(range(1, variant_count + 1))
    if strategy == "single":
        return [numbers]
    if strategy == "batch":
        return [numbers[start:start + 5] for start in range(0, len(numbers), 5)]
    raise ValueError("unknown_strategy")


def build_request(
    plan: Plan,
    variant_numbers: list[int],
    config: ProviderConfig,
    *,
    profile: PromptProfile = "baseline",
) -> dict:
    if profile not in ("baseline", "refined"):
        raise ValueError("unknown_prompt_profile")
    return {
        **request_base(config),
        "messages": [
            {"role": "system", "content": _INSTRUCTIONS + (_REFINEMENT if profile == "refined" else "")},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "grade": plan.request.grade,
                        "topic_id": plan.topic_id,
                        "topic_title": plan.title,
                        "variant_numbers": variant_numbers,
                        "positions": [position.model_dump(mode="json") for position in plan.positions],
                    },
                    ensure_ascii=False,
                ),
            },
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "assessment_variants",
                "strict": True,
                "schema": provider_schema(_CandidateBatch.model_json_schema()),
            },
        },
    }


def request_bound_rub(request: dict, config: ProviderConfig) -> Decimal:
    """Conservative text-only estimate using enforced route price and output caps."""
    prompt_bound = len(json.dumps(request, ensure_ascii=False).encode("utf-8")) + 8192
    return (
        prompt_bound * Decimal(str(config.max_price_prompt))
        + config.max_completion_tokens * Decimal(str(config.max_price_completion))
    ) / 1_000_000


def call_bounds_rub(
    plan: Plan,
    variant_count: int,
    *,
    strategy: Strategy,
    config: ProviderConfig,
    profile: PromptProfile = "baseline",
) -> list[Decimal]:
    return [
        request_bound_rub(build_request(plan, numbers, config, profile=profile), config)
        for numbers in _chunks(variant_count, strategy)
    ]


def _parse_batch(plan: Plan, numbers: list[int], payload: dict | None) -> tuple[list[Variant], dict]:
    try:
        batch = _CandidateBatch.model_validate(payload)
    except ValidationError:
        raise ValueError("invalid_assessment_payload") from None
    if [item.number for item in batch.variants] != numbers:
        raise ValueError("unexpected_variant_numbers")
    expected_ids = [position.id for position in plan.positions]
    variants = []
    sources = {}
    for candidate in batch.variants:
        if [item.position_id for item in candidate.tasks] != expected_ids:
            raise ValueError("unexpected_position_ids")
        tasks = []
        for position, item in zip(plan.positions, candidate.tasks, strict=True):
            names = ("x", "y") if "system" in position.topic_id else ("x",)
            parsed = parse_equations(item.equations, names)
            if not item.answer.strip() or any(ord(char) < 32 for char in item.answer):
                raise ValueError("empty_or_multiline_answer")
            task = Task(
                id=str(uuid4()),
                position_id=position.id,
                condition=render_condition(parsed),
                answer=item.answer,
            )
            sources[task.id] = tuple(item.equations)
            tasks.append(task)
        variants.append(Variant(id=str(uuid4()), number=candidate.number, tasks=tasks))
    return variants, sources


async def generate_llm(
    plan: Plan,
    variant_count: int = 15,
    *,
    config: ProviderConfig,
    strategy: Strategy = "single",
    profile: PromptProfile = "baseline",
    concurrency: int = 2,
    transport: httpx.AsyncBaseTransport | None = None,
    local_address: str | None = None,
) -> GenerationResult:
    groups = _chunks(variant_count, strategy)
    if type(concurrency) is not int or not 1 <= concurrency <= 3:
        raise ValueError("concurrency_out_of_range")
    if local_address is not None and transport is not None:
        raise ValueError("transport_address_conflict")
    semaphore = asyncio.Semaphore(concurrency)
    started = time.perf_counter()

    async def dispatch(numbers: list[int]):
        request = build_request(plan, numbers, config, profile=profile)
        async with semaphore:
            connection = transport
            if local_address is not None:
                connection = httpx.AsyncHTTPTransport(
                    local_address=local_address, retries=0, trust_env=False, verify=True
                )
            response = await send_once(request, config=config, transport=connection)
        metadata = {
            **response.safe_metadata(),
            "variant_numbers": numbers,
            "completed_after_seconds": time.perf_counter() - started,
        }
        if response.outcome != "success":
            return None, metadata
        try:
            return _parse_batch(plan, numbers, response.payload), metadata
        except ValueError as error:
            return None, {**metadata, "outcome": "invalid_response", "error_code": str(error)}

    outcomes = await asyncio.gather(*(dispatch(numbers) for numbers in groups))
    requests = [metadata for _, metadata in outcomes]
    elapsed = time.perf_counter() - started
    failures = [metadata["error_code"] or metadata["outcome"] for value, metadata in outcomes if value is None]
    if failures:
        raise GenerationError(failures[0], requests, elapsed)
    variants = []
    equations_by_task = {}
    for value, _ in outcomes:
        group_variants, sources = value
        variants.extend(group_variants)
        equations_by_task.update(sources)
    return GenerationResult(variants, equations_by_task, requests, elapsed)
