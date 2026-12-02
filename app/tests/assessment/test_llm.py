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
    schema = request["response_format"]["json_schema"]["schema"]
    allowed_ids = schema["$defs"]["_CandidateTask"]["properties"]["position_id"]["enum"]
    assert allowed_ids == [position.id for position in plan.positions]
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
async def test_position_blocks_merge_whole_variants_in_order(plan, config):
    plan = build_plan(plan.request.model_copy(update={"task_count": 5}))
    expected_ids = [position.id for position in plan.positions]
    sent = []

    async def handler(request):
        body = json.loads(request.content)
        prompt = json.loads(body["messages"][1]["content"])
        ids = [row["id"] for row in prompt["positions"]]
        assert body["reasoning"] == {"effort": "low"}
        assert prompt["variant_numbers"] == list(range(1, 16))
        sent.append(ids)
        await asyncio.sleep(0.02 if ids[0] == expected_ids[0] else 0)
        def reverse_tasks(result):
            for variant in result["variants"]:
                variant["tasks"].reverse()

        return _reply(request, mutate=reverse_tasks)

    result = await generate_llm(
        plan,
        config=config,
        strategy="position_blocks",
        reasoning_effort="low",
        concurrency=3,
        transport=httpx.MockTransport(handler),
    )
    assert sent == [expected_ids[:2], expected_ids[2:4], expected_ids[4:]]
    assert [variant.number for variant in result.variants] == list(range(1, 16))
    for variant in result.variants:
        assert [task.position_id for task in variant.tasks] == expected_ids
    assert len(result.equations_by_task) == 75
    assert result.first_variant_seconds == max(row["completed_after_seconds"] for row in result.requests)
    assert len(call_bounds_rub(plan, 15, strategy="position_blocks", config=config)) == 3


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
async def test_duplicate_position_rejected_even_when_expected_positions_present(plan, config):
    def handler(request):
        def duplicate_task(result):
            tasks = result["variants"][0]["tasks"]
            tasks.append(tasks[0])

        return _reply(request, mutate=duplicate_task)

    with pytest.raises(GenerationError, match="unexpected_position_ids"):
        await generate_llm(plan, 1, config=config, transport=httpx.MockTransport(handler))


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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("flags", "duration", "task_count"),
    [
        (["--topics", "quadratic_equations", "--duration", "80", "--task-count", "auto",
          "--difficulty", "advanced"], 80, 10),
        (["--short-profile"], 40, 20),
    ],
)
async def test_cli_builds_advanced_experiment_plans(flags, duration, task_count):
    parser = _arguments()
    result = await run_benchmark(parser.parse_args([*flags, "--variant-count", "1"]), parser)
    assert result["request_count"] == 0
    assert len(result["runs"]) == 1
    run = result["runs"][0]
    assert run["plan"]["request"]["duration_minutes"] == duration
    assert run["plan"]["task_count"] == task_count
    assert run["metrics"]["outcomes"]["match"] == task_count
