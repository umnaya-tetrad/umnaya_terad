import asyncio
import json

import httpx
import pytest

from assessments import sample_generation
from assessments.models import PlanRequest
from assessments.planner import build_plan
from pilot.domain.errors import DomainError
from pilot.processing.transport import AssessmentProviderConfig, ProviderConfig, request_base


@pytest.fixture
def plan():
    return build_plan(PlanRequest(
        grade=11, duration_minutes=25, difficulty="standard",
        sample=[
            {"condition": "Решите квадратное уравнение.", "guidance": "Использовать рациональные коэффициенты."},
            {"condition": "Решите неравенство."},
        ],
    ))


@pytest.fixture
def config():
    return AssessmentProviderConfig(api_key="fixture-key")


def _request_data(request):
    body = json.loads(request.content)
    assert body["model"] == "deepseek/deepseek-v4.1-flash"
    assert body["provider"]["only"] == ["baidu/fp8"]
    assert body["max_completion_tokens"] == 50_000
    assert request.extensions["timeout"]["read"] == 300
    return json.loads(body["messages"][1]["content"])


def test_deepseek_has_its_own_output_cap(config):
    assert request_base(config)["max_completion_tokens"] == 50_000
    with pytest.raises(ValueError, match="completion cap"):
        AssessmentProviderConfig(api_key="fixture-key", max_completion_tokens=50_001)
    with pytest.raises(ValueError, match="completion cap"):
        ProviderConfig(api_key="fixture-key", max_completion_tokens=50_000)


def _response(items):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps({"items": items})}, "finish_reason": "stop"}],
        "usage": {"cost_rub": 0.02},
    })


def _equation(slot):
    return {"id": slot["id"], "mode": "template", "template_id": "equation", "givens": {
        "left": "x", "right": str(slot["variant_number"]),
    }}


def _inequality(slot, threshold):
    return {"id": slot["id"], "mode": "ready", "condition": f"Решите неравенство $x>{threshold}$.",
            "answer": [rf"$({threshold};+\infty)$"]}


def test_local_and_llm_renderings_of_an_equation_share_duplicate_key():
    local = "Решите уравнение. $$2^{3 x - 1}=32$$"
    llm = "Решите уравнение $2^{3x-1}=32$."

    assert sample_generation._condition_key(local) == sample_generation._condition_key(llm)


@pytest.mark.asyncio
async def test_custom_topic_retries_identical_equations_with_different_wording(config):
    plan = build_plan(PlanRequest(
        grade=8, duration_minutes=25, difficulty="standard", task_count=1,
        topic_text="Квадратные уравнения без Виета",
    ))
    requests = []

    def handler(request):
        body = _request_data(request)
        requests.append(body)
        slots = body["slots"]
        rows = [
            {"id": slot["id"], "mode": "ready", "condition": condition, "answer": [answer]}
            for slot, condition, answer in zip(
                slots,
                ["Решите через дискриминант $x^2=9$.", "Реши через дискриминант без Виета $$x^2 = 9$$"]
                if len(requests) == 1 else ["Решите через дискриминант $x^2=25$."],
                ["$x=\\pm3$"] * 2 if len(requests) == 1 else ["$x=\\pm5$"],
                strict=True,
            )
        ]
        return _response(rows)

    variants = await sample_generation.generate_free_topic(plan, 2, config, transport=httpx.MockTransport(handler))

    assert [len(request["slots"]) for request in requests] == [2, 1]
    assert requests[1]["slots"][0]["id"] == "v02-p1"
    assert requests[1]["avoid"]["p1"] == [variants[0].tasks[0].condition]
    assert "x^2=25" in variants[1].tasks[0].condition


@pytest.mark.asyncio
async def test_single_ready_item_without_array_wrapper_is_retained(config):
    plan = build_plan(PlanRequest(
        grade=11, duration_minutes=25, difficulty="standard", sample=[{"condition": "Решите неравенство."}],
    ))

    def handler(request):
        slot = _request_data(request)["slots"][0]
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(_inequality(slot, 3))}, "finish_reason": "stop"}],
        })

    result = await sample_generation.generate_sample(plan, 1, config, transport=httpx.MockTransport(handler))
    assert result[0].tasks[0].source == "llm"


@pytest.mark.asyncio
async def test_mixed_generation_keeps_local_and_ready_tasks_with_targeted_fallback(plan, config):
    calls = []

    def handler(request):
        data = _request_data(request)
        slots = data["slots"]
        calls.append([slot["id"] for slot in slots])
        if "avoid" in data:
            return _response([_inequality(slots[0], 3)])
        assert data["references"][0]["guidance"] == "Использовать рациональные коэффициенты."
        unsupported = _equation(slots[1])
        unsupported["givens"]["left"] = "cos(x)"
        return _response([_equation(slots[0]), unsupported, _equation(slots[2]), _inequality(slots[3], 8)])

    result = await sample_generation.generate_sample(plan, 2, config, transport=httpx.MockTransport(handler))

    assert calls == [["v01-p1", "v01-p2", "v02-p1", "v02-p2"], ["v01-p2"]]
    assert [[task.source for task in variant.tasks] for variant in result] == [["local", "llm"], ["local", "llm"]]
    assert [variant.tasks[0].answer for variant in result] == ["$x=1$", "$x=2$"]
    assert result[1].tasks[0].givens == {"left": "x", "right": "2"}
    assert result[0].tasks[1].answer == r"$(3;+\infty)$"


@pytest.mark.asyncio
async def test_cas_timeout_keeps_ready_candidate_and_falls_back_only_for_typed(plan, config, monkeypatch):
    calls = []

    async def timeout(*_args, **_kwargs):
        raise TimeoutError()

    def handler(request):
        data = _request_data(request)
        slots = data["slots"]
        calls.append([slot["id"] for slot in slots])
        if "avoid" in data:
            return _response([{"id": slots[0]["id"], "mode": "ready", "condition": "Найдите $x$ из $x^2=9$.",
                               "answer": [r"$x=\pm3$"]}])
        return _response([_equation(slots[0]), _inequality(slots[1], 8)])

    monkeypatch.setattr(sample_generation.to_process, "run_sync", timeout)
    result = await sample_generation.generate_sample(plan, 1, config, transport=httpx.MockTransport(handler))

    assert calls == [["v01-p1", "v01-p2"], ["v01-p1"]]
    assert [task.answer for task in result[0].tasks] == [r"$x=\pm3$", r"$(8;+\infty)$"]


@pytest.mark.asyncio
async def test_duplicate_condition_across_batches_only_regenerates_duplicate(config):
    plan = build_plan(PlanRequest(
        grade=11, duration_minutes=25, difficulty="standard", sample=[{"condition": "Решите неравенство."}],
    ))
    calls = []

    def handler(request):
        data = _request_data(request)
        slots = data["slots"]
        calls.append([slot["id"] for slot in slots])
        if "avoid" in data:
            assert len(data["avoid"]["p1"]) == 6
            assert "Решите неравенство $x>15$." in data["avoid"]["p1"]
            return _response([_inequality(slots[0], 99)])
        return _response([_inequality(slot, 1 if slot["variant_number"] == 13 else slot["variant_number"])
                          for slot in slots])

    result = await sample_generation.generate_sample(plan, 15, config, transport=httpx.MockTransport(handler))

    assert calls[-1] == ["v13-p1"]
    assert len({variant.tasks[0].condition for variant in result}) == 15
    assert [variant.number for variant in result] == list(range(1, 16))


@pytest.mark.asyncio
async def test_unknown_provider_dispatch_is_not_rebilled(plan, config):
    calls = 0

    def handler(_request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("fixture failure")

    with pytest.raises(DomainError) as error:
        await sample_generation.generate_sample(plan, 1, config, transport=httpx.MockTransport(handler))

    assert error.value.code == "assessment_generation_unavailable"
    assert calls == 1


@pytest.mark.asyncio
async def test_terminal_failure_stops_batches_waiting_for_a_connection(config):
    plan = build_plan(PlanRequest(
        grade=11, duration_minutes=25, difficulty="standard",
        sample=[{"condition": f"Решите уравнение с коэффициентом {index}."} for index in range(4)],
    ))
    requests = []

    async def handler(request):
        data = _request_data(request)
        requests.append(data)
        if len(requests) == 1:
            await asyncio.sleep(0)
            raise httpx.ReadTimeout("fixture failure")
        await asyncio.sleep(0.01)
        return _response([])

    with pytest.raises(DomainError) as error:
        await sample_generation.generate_sample(plan, 15, config, transport=httpx.MockTransport(handler))

    assert error.value.code == "assessment_generation_unavailable"
    assert len(requests) == 3
    assert sum(len(data["slots"]) for data in requests) == 36
