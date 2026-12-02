import asyncio
import json

import httpx
import pytest

from assessments.benchmark import _arguments, run_benchmark
from assessments.llm import GenerationError, build_request, call_bounds_rub, generate_llm
from assessments.models import PlanRequest
from assessments.planner import build_plan
from pilot.processing.transport import ProviderConfig


@pytest.fixture
def plan():
    return build_plan(PlanRequest(
        grade=7, topic_id="linear_equations", duration_minutes=25, difficulty="standard", task_count=2,
    ))


@pytest.fixture
def config():
    return ProviderConfig(api_key="mock-test-key")


def _reply(request, *, mutate=None):
    body = json.loads(request.content)
    prompt = json.loads(body["messages"][1]["content"])
    result = {
        "variants": [
            {"number": number, "tasks": [
                {"position_id": position["id"], "equations": [f"{number}*x+{i}=5"], "answer": "$x=999$"}
                for i, position in enumerate(prompt["positions"])
            ]}
            for number in prompt["variant_numbers"]
        ]
    }
    if mutate:
        mutate(result)
    return httpx.Response(200, json={
        "id": "test-provider-id",
        "choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 15, "completion_tokens": 17, "cost_rub": 0.02},
    })


def test_request_uses_exact_plan_and_structured_schema(plan, config):
    request = build_request(plan, [1, 2, 3], config)
    assert request["response_format"]["json_schema"]["strict"] is True
    data = json.loads(request["messages"][1]["content"])
    assert data["variant_numbers"] == [1, 2, 3]
    assert [row["id"] for row in data["positions"]] == [position.id for position in plan.positions]
    assert len(call_bounds_rub(plan, 15, strategy="batch", config=config)) == 3


@pytest.mark.asyncio
async def test_batch_is_bounded_and_preserves_original_answers(plan, config):
    inflight, high_water = 0, 0

    async def handler(request):
        nonlocal inflight, high_water
        inflight += 1
        high_water = max(high_water, inflight)
        await asyncio.sleep(0.01)
        inflight -= 1
        return _reply(request)

    result = await generate_llm(
        plan, config=config, strategy="batch", concurrency=2, transport=httpx.MockTransport(handler),
    )
    assert high_water == 2
    assert [variant.number for variant in result.variants] == list(range(1, 16))
    assert len(result.requests) == 3
    assert {row["actual_cost_rub"] for row in result.requests} == {"0.02"}
    assert len(result.equations_by_task) == 30
    assert all(task.answer == "$x=999$" for variant in result.variants for task in variant.tasks)


@pytest.mark.asyncio
async def test_missing_tasks_rejected_without_retry(plan, config):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return _reply(request, mutate=lambda result: result["variants"][0]["tasks"].pop())

    with pytest.raises(GenerationError, match="unexpected_position_ids") as caught:
        await generate_llm(plan, 2, config=config, transport=httpx.MockTransport(handler))
    assert calls == 1
    assert caught.value.requests[0]["actual_cost_rub"] == "0.02"


@pytest.mark.asyncio
async def test_budget_rejects_live_run_before_requests(monkeypatch):
    monkeypatch.setenv("POLZA_API_KEY", "mock-test-key")
    parser = _arguments()
    args = parser.parse_args([
        "--topics", "linear_equations", "--strategies", "single", "batch",
        "--budget-rub", "0.01", "--max-requests", "4",
    ])
    with pytest.raises(SystemExit) as caught:
        await run_benchmark(args, parser)
    assert caught.value.code == 2
