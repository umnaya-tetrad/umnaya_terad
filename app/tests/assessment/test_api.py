import asyncio
import json
import os
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
import httpx
import pytest
import pytest_asyncio
from pypdf import PdfReader, PdfWriter

from config import Settings
from assessments.paper_worker import run_once as run_paper_job
from pilot.domain import auth
from pilot.domain.errors import install_error_handlers
from pilot.domain.migrate import migrate
from pilot.domain.services import create_services
from pilot.router import router
from tests.pilot import conftest as pilot_test_fixtures


ORIGIN = "http://localhost"
BASE = "/api/assessments"
PASSWORD = "synthetic-assessment-password"
pg_factory = pilot_test_fixtures.pg_factory
TOPIC_REQUEST = {
    "grade": 8, "topic_text": "квадратное уравнение",
    "difficulty": "advanced", "duration_minutes": 40,
}

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("PILOT_TEST_DATABASE_URL"),
        reason="API integration requires an isolated PILOT_TEST_DATABASE_URL (PostgreSQL 16)",
    ),
]


@pytest_asyncio.fixture
async def api(pg_factory, tmp_path):
    pool = await pg_factory()
    await migrate(pool)
    service = create_services(
        pool, tmp_path, Settings(
            pilot_transport="fixture", visitor_cookie_secure=False, visitor_cookie_secret="a" * 40,
        ),
    )
    for login, role in (("assessment_teacher_a", "teacher"), ("assessment_teacher_b", "teacher"),
                        ("assessment_staff", "staff")):
        await auth.ensure_account(service, login, PASSWORD, role)
    app = FastAPI()
    install_error_handlers(app)
    app.state.pilot_services = service
    app.state.pilot_settings = service.settings
    app.state.pilot_origins = frozenset({ORIGIN})
    app.include_router(router, prefix="/api")
    return app, pool


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN)


async def _login(client, user="assessment_teacher_a"):
    response = await client.post("/api/auth/login", headers={"Origin": ORIGIN},
                                 json={"login": user, "password": PASSWORD})
    assert response.status_code == 200, response.text


def _headers(revision=None, key=None):
    headers = {"Origin": ORIGIN, "Idempotency-Key": str(key or uuid4())}
    if revision is not None:
        headers["If-Match"] = f'"{revision}"'
    return headers


async def _approve(client, request=None):
    request = TOPIC_REQUEST if request is None else request
    response = await client.post(f"{BASE}/plan", json=request, headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
    preview = response.json()
    return preview["plan"], {"request": request, "plan_fingerprint": preview["plan_fingerprint"]}


async def test_catalog_planning_and_plan_confirmation_use_real_session(api):
    app, _ = api
    async with _client(app) as client:
        assert (await client.get(f"{BASE}/catalog")).status_code == 401
        await _login(client)
        catalog = await client.get(f"{BASE}/catalog")
        assert catalog.status_code == 200
        assert {topic["id"] for topic in catalog.json()} == {
            "linear_equations", "linear_systems", "quadratic_equations",
        }
        assert (await client.post(f"{BASE}/plan", json=TOPIC_REQUEST)).status_code == 403
        plan, create = await _approve(client)
        assert plan["task_count"] == 5
        assert plan["distribution"] == {"basic": 0, "standard": 2, "advanced": 3}
        assert [p["difficulty"] for p in plan["positions"]] == [
            "standard", "standard", "advanced", "advanced", "advanced",
        ]
        manual, _ = await _approve(client, {**TOPIC_REQUEST, "task_count": 9})
        assert manual["task_count"] == 9
        assert manual["warnings"]
        invalid_confirm = await client.post(BASE, headers=_headers(), json={
            **create, "request": {**TOPIC_REQUEST, "task_count": 2},
        })
        assert invalid_confirm.status_code == 409
        assert invalid_confirm.json()["error"]["code"] == "plan_changed"
        assert (await client.post(BASE, headers=_headers(), json={
            **create, "variant_count": 16,
        })).status_code == 422
        assert (await client.get(BASE)).json() == []


async def test_create_idempotency_owner_isolation_and_collection(api):
    app, pool = api
    async with _client(app) as teacher, _client(app) as other, _client(app) as staff:
        await _login(teacher)
        await _login(other, "assessment_teacher_b")
        await _login(staff, "assessment_staff")
        _, create_body = await _approve(teacher)
        headers = _headers()
        replies = await asyncio.gather(*(
            teacher.post(BASE, headers=headers, json=create_body) for _ in range(4)
        ))
        assert [reply.status_code for reply in replies] == [201] * 4
        created = replies[0].json()
        assert all(reply.json() == created for reply in replies)
        assert replies[0].headers["ETag"] == '"1"'
        assert len(created["variants"]) == 15
        assert all(len(variant["tasks"]) == 5 for variant in created["variants"])
        assert await pool.fetchval("SELECT count(*) FROM assessment_sets") == 1
        idempotency_conflict = await teacher.post(BASE, headers=headers, json={
            **create_body, "variant_count": 2,
        })
        assert idempotency_conflict.status_code == 409
        assert idempotency_conflict.json()["error"]["code"] == "idempotency_conflict"

        resource = f"{BASE}/{created['id']}"
        owner_reply = await teacher.get(resource)
        assert owner_reply.json() == created
        assert owner_reply.headers["Cache-Control"] == "private, no-store"
        assert (await other.get(resource)).status_code == 404
        assert (await other.get(BASE)).json() == []
        assert (await staff.get(BASE)).status_code == 403
        assert (await staff.get(resource)).status_code == 403
        summary = (await teacher.get(BASE)).json()[0]
        assert summary["id"] == created["id"]
        assert summary["variant_count"] == 15
        assert summary["task_count"] == 5
        assert "variants" not in summary
        assert "owner_id" not in owner_reply.json()
        cross_owner_create = await other.post(BASE, headers=headers, json=create_body)
        assert cross_owner_create.status_code == 201
        assert cross_owner_create.json()["id"] != created["id"]


async def test_sample_generation_is_opt_in_and_persists_local_and_llm_tasks(api):
    app, pool = api
    body = {
        "grade": 11, "topic_text": "Пробная работа", "difficulty": "standard", "duration_minutes": 35,
        "sample": [
            {"condition": "Решите $x^2-5x+6=0$.", "guidance": "Два действительных корня"},
            {"condition": "Решите $x>1$."},
        ],
    }
    calls = []

    def provider(request):
        wire = json.loads(request.content)
        assert wire["model"] == "deepseek/deepseek-v4.1-flash"
        slots = json.loads(wire["messages"][1]["content"])["slots"]
        calls.append([slot["id"] for slot in slots])
        items = [
            {
                "id": slot["id"], "mode": "template", "template_id": "equation",
                "givens": {"left": "x**2", "right": str(9 * slot["variant_number"] ** 2)},
            } if slot["position_id"] == "p1" else {
                "id": slot["id"], "mode": "ready",
                "condition": f"Решите $x>{slot['variant_number'] + 1}$.",
                "answer": [rf"$({slot['variant_number'] + 1};+infty)$"],
            } for slot in slots
        ]
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"items": items})}, "finish_reason": "stop"}],
        })

    async with _client(app) as teacher:
        await _login(teacher)
        plan, create_body = await _approve(teacher, body)
        assert plan["topic_id"] == "sample" and plan["task_count"] == 2
        disabled = await teacher.post(BASE, headers=_headers(), json=create_body)
        assert disabled.status_code == 503
        assert await pool.fetchval("SELECT count(*) FROM assessment_sets") == 0

        service = app.state.pilot_services
        service.settings = service.settings.model_copy(update={
            "assessment_polza_enabled": True, "polza_api_key": "fixture-key",
        })
        service.http_transport = httpx.MockTransport(provider)
        headers = _headers()
        responses = await asyncio.gather(*(
            teacher.post(BASE, headers=headers, json={**create_body, "variant_count": 2}) for _ in range(2)
        ))
        assert [response.status_code for response in responses] == [201, 201]
        created = responses[0].json()
        assert responses[1].json() == created
        assert calls == [["v01-p1", "v01-p2", "v02-p1", "v02-p2"]]
        assert await pool.fetchval("SELECT count(*) FROM assessment_sets") == 1
        for variant in created["variants"]:
            rule_task, ready_task = variant["tasks"]
            assert rule_task["source"] == "local" and rule_task["givens"] is not None
            assert ready_task["source"] == "llm" and ready_task["givens"] is None
        path = f"{BASE}/{created['id']}/pdf"
        for kind in ("student", "key"):
            document = await teacher.get(f"{path}/{kind}")
            assert document.status_code == 200 and document.content.startswith(b"%PDF-")


async def test_free_topic_uses_hybrid_but_exact_alias_still_uses_rules(api):
    app, _ = api
    service = app.state.pilot_services
    service.settings = service.settings.model_copy(update={
        "assessment_polza_enabled": True, "polza_api_key": "fixture-key",
    })
    requests = []

    def provider(request):
        wire = json.loads(request.content)
        assert wire["model"] == "deepseek/deepseek-v4.1-flash"
        data = json.loads(wire["messages"][1]["content"])
        requests.append(data)
        items = []
        for slot in data["slots"]:
            value = slot["variant_number"] + 3
            if data["topic"] == "Логарифмы":
                items.append({
                    "id": slot["id"], "mode": "template", "template_id": "equation",
                    "givens": {"left": "log(x,2)", "right": str(value)},
                })
            else:
                items.append({
                    "id": slot["id"], "mode": "ready",
                    "condition": f"Решите через дискриминант $x^2-{value**2}=0$.",
                    "answer": [f"$x=\\pm {value}$"],
                })
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"items": items})}, "finish_reason": "stop"}],
        })

    service.http_transport = httpx.MockTransport(provider)
    async with _client(app) as teacher:
        await _login(teacher)
        _, rules_body = await _approve(teacher)
        exact = await teacher.post(BASE, headers=_headers(), json={**rules_body, "variant_count": 1})
        assert exact.status_code == 201
        assert exact.json()["plan"]["topic_id"] == "quadratic_equations"
        assert requests == []
        for grade, topic, source in (
            (10, "Логарифмы", "local"),
            (8, "Квадратные уравнения без Виета", "llm"),
        ):
            n = len(requests)
            plan, body = await _approve(teacher, {
                **TOPIC_REQUEST, "grade": grade, "topic_text": topic, "task_count": 1,
            })
            assert plan["title"] == topic and plan["topic_id"] == "free"
            assert len(requests) == n
            reply = await teacher.post(BASE, headers=_headers(), json={**body, "variant_count": 2})
            assert reply.status_code == 201, reply.text
            tasks = [variant["tasks"][0] for variant in reply.json()["variants"]]
            assert all(task["source"] == source and task["answer"] for task in tasks)
            query, = requests[n:]
            assert query["topic"] == topic
            assert query["grade"] == grade
            assert query["positions"][0]["id"] == "p1"
            assert "references" not in query


async def test_multi_topic_catalog_and_hybrid_assemble_the_same_plan_in_each_variant(api):
    app, _ = api
    service = app.state.pilot_services
    requests = []

    def provider(request):
        body = json.loads(request.content)
        data = json.loads(body["messages"][1]["content"])
        requests.append(data)
        topics = {position["id"]: position["topic"] for position in data["positions"]}
        items = []
        for slot in data["slots"]:
            value = slot["variant_number"] + 3
            topic = topics[slot["position_id"]]
            condition, answer = (
                (f"Решите $\\log_2 x={value}$.", [f"$x={2**value}$"])
                if topic == "Логарифмы"
                else (f"Решите через дискриминант $x^2={value**2}$.", [f"$x=\\pm {value}$"])
            )
            items.append({"id": slot["id"], "mode": "ready", "condition": condition, "answer": answer})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"items": items})}, "finish_reason": "stop"}],
        })

    service.http_transport = httpx.MockTransport(provider)
    async with _client(app) as teacher:
        await _login(teacher)
        request = {
            "grade": 9, "duration_minutes": 40, "difficulty": "standard",
            "topics": [
                {"topic_id": "linear_equations", "task_count": 2},
                {"topic_text": "уравнения второй степени", "task_count": 1},
            ],
        }
        plan, body = await _approve(teacher, request)
        assert plan["topic_id"] == "multi"
        local = await teacher.post(BASE, headers=_headers(), json={**body, "variant_count": 2})
        assert local.status_code == 201, local.text
        assert all(task["math"] for variant in local.json()["variants"] for task in variant["tasks"])
        assert requests == []

        mixed = {**request, "topics": [
            request["topics"][0],
            {"topic_text": "Логарифмы", "task_count": 1},
            {"topic_text": "Квадратные уравнения без Виета", "task_count": 1},
        ]}
        plan, body = await _approve(teacher, mixed)
        assert [row["task_count"] for row in plan["topic_breakdown"]] == [2, 1, 1]
        assert requests == []
        service.settings = service.settings.model_copy(update={
            "assessment_polza_enabled": True, "polza_api_key": "fixture-key",
        })
        created = await teacher.post(BASE, headers=_headers(), json={**body, "variant_count": 2})
        assert created.status_code == 201, created.text
        data = created.json()
        assert len(data["variants"]) == 2
        assert len(requests) == 1
        assert [position["topic"] for position in requests[0]["positions"]] == [
            "Логарифмы", "Квадратные уравнения без Виета",
        ]
        assert {slot["position_id"] for slot in requests[0]["slots"]} == {"p2", "p3"}
        for variant in data["variants"]:
            assert [task["position_id"] for task in variant["tasks"]] == ["p1", "p2", "p3", "p4"]
            assert variant["tasks"][0]["math"] and variant["tasks"][3]["math"]
            assert r"\log_2" in variant["tasks"][1]["condition"]
            assert "дискриминант" in variant["tasks"][2]["condition"]
        resource = f"{BASE}/{data['id']}"
        reordered = await teacher.put(f"{resource}/order", headers=_headers(1), json={
            "position_ids": ["p4", "p3", "p1", "p2"],
        })
        assert reordered.status_code == 200 and reordered.json()["plan"]["topic_breakdown"] == plan["topic_breakdown"]
        for kind in ("student", "key"):
            document = await teacher.get(f"{resource}/pdf/{kind}")
            assert document.status_code == 200 and document.content.startswith(b"%PDF-")


async def test_unknown_sample_dispatch_does_not_repeat_with_same_key(api):
    app, pool = api
    service = app.state.pilot_services
    service.settings = service.settings.model_copy(update={
        "assessment_polza_enabled": True, "polza_api_key": "fixture-key",
    })
    calls = 0

    def provider(_request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("uncertain inference outcome")

    service.http_transport = httpx.MockTransport(provider)
    async with _client(app) as teacher:
        await _login(teacher)
        _, body = await _approve(teacher, {
            "grade": 10, "difficulty": "standard", "duration_minutes": 35,
            "sample": [{"condition": "Решите $x>1$."}],
        })
        body["variant_count"] = 1
        headers = _headers()
        assert (await teacher.post(BASE, headers=headers, json=body)).status_code == 503
        replay = await teacher.post(BASE, headers=headers, json=body)
        assert replay.status_code == 409
        assert replay.json()["error"]["code"] == "assessment_generation_unconfirmed"
        assert calls == 1
        assert await pool.fetchval("SELECT count(*) FROM assessment_sets") == 0
        assert await pool.fetchval("SELECT count(*) FROM assessment_requests WHERE assessment_id IS NULL") == 1


async def test_edits_replacement_reorder_and_revisions(api):
    app, _ = api
    async with _client(app) as teacher, _client(app) as other:
        await _login(teacher)
        await _login(other, "assessment_teacher_b")
        _, create_body = await _approve(teacher)
        reply = await teacher.post(BASE, headers=_headers(), json=create_body)
        assert reply.status_code == 201, reply.text
        original = reply.json()
        original_variant = original["variants"][0]
        original_task = original_variant["tasks"][0]
        resource = f"{BASE}/{original['id']}"
        task_path = f"{resource}/variants/{original_variant['id']}/tasks/{original_task['id']}"
        body = {"condition": "Решите $x^2-5x+6=0$.", "answer": "$2, 3$"}
        assert (await other.patch(task_path, headers=_headers(1), json=body)).status_code == 404
        assert (await teacher.patch(task_path, headers=_headers(1), json={
            **body, "answer": "  ",
        })).status_code == 422

        edited_reply = await teacher.patch(task_path, headers=_headers(1), json=body)
        assert edited_reply.status_code == 200, edited_reply.text
        edited = edited_reply.json()
        assert edited_reply.headers["ETag"] == '"2"'
        assert edited["variants"][0]["tasks"][0] == {
            **original_task, **body, "template": None, "math": None,
        }
        assert edited["variants"][1:] == original["variants"][1:]

        stale = await teacher.post(f"{task_path}/replace", headers=_headers(1))
        assert stale.status_code == 409
        assert stale.json()["error"]["current_revision"] == 2
        headers = _headers(2)
        replaced_reply = await teacher.post(f"{task_path}/replace", headers=headers)
        assert replaced_reply.status_code == 200, replaced_reply.text
        replaced = replaced_reply.json()
        updated_task = replaced["variants"][0]["tasks"][0]
        assert updated_task["condition"] != body["condition"]
        assert updated_task["id"] == original_task["id"]
        assert updated_task["position_id"] == original_task["position_id"]
        assert replaced["variants"][0]["tasks"][1:] == edited["variants"][0]["tasks"][1:]
        assert replaced["variants"][1:] == edited["variants"][1:]
        repeated = await teacher.post(f"{task_path}/replace", headers=headers)
        assert repeated.json() == replaced

        positions = [pos["id"] for pos in reversed(original["plan"]["positions"])]
        invalid_order = await teacher.put(f"{resource}/order", headers=_headers(3), json={
            "position_ids": [positions[0]] * len(positions),
        })
        assert invalid_order.status_code == 422
        response = await teacher.put(f"{resource}/order", headers=_headers(3), json={
            "position_ids": positions,
        })
        assert response.status_code == 200, response.text
        reordered = response.json()
        assert reordered["revision"] == 4
        assert [pos["id"] for pos in reordered["plan"]["positions"]] == positions
        for before, after in zip(replaced["variants"], reordered["variants"]):
            assert list(reversed(before["tasks"])) == after["tasks"]
        assert (await teacher.get(resource)).json() == reordered


async def test_instructed_replacement_updates_keys_and_selected_scope(api):
    app, _ = api
    service = app.state.pilot_services
    service.settings = service.settings.model_copy(update={
        "assessment_polza_enabled": True, "polza_api_key": "fixture-key",
    })
    calls = []

    def provider(request):
        wire = json.loads(request.content)
        assert wire["model"] == "deepseek/deepseek-v4.1-flash"
        data = json.loads(wire["messages"][1]["content"])
        assert data["operation"] == "replace_task"
        calls.append(data)
        offset = 30 if data["instruction"] == "Замените во всех вариантах" else 10
        items = [{
            "id": slot["id"], "mode": "ready",
            "condition": f"Решите неравенство $x > {offset + slot['variant_number']}$.",
            "answer": [rf"$({offset + slot['variant_number']};+\infty)$"],
        } for slot in data["slots"]]
        if data["instruction"] == "Неполный ответ":
            items.pop()
        if data["instruction"] == "Замените во всех вариантах" and "Во всех записях используй mode=ready" not in wire["messages"][0]["content"]:
            items[-1] = {
                "id": items[-1]["id"], "mode": "template", "template_id": "unavailable", "givens": {},
            }
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"items": items})}, "finish_reason": "stop"}],
        })

    service.http_transport = httpx.MockTransport(provider)
    async with _client(app) as teacher, _client(app) as other:
        await _login(teacher)
        await _login(other, "assessment_teacher_b")
        _, body = await _approve(teacher)
        created = (await teacher.post(BASE, headers=_headers(), json={**body, "variant_count": 3})).json()
        first = created["variants"][0]
        resource = f"{BASE}/{created['id']}"
        endpoint = f"{resource}/variants/{first['id']}/tasks/{first['tasks'][0]['id']}/replace"
        one = {"instruction": "  Добавьте неравенство  ", "scope": "variant"}
        assert (await other.post(endpoint, headers=_headers(1), json=one)).status_code == 404
        assert (await teacher.post(endpoint, headers=_headers(1), json={**one, "instruction": " "})).status_code == 422
        assert calls == []
        headers = _headers(1)
        reply = await teacher.post(endpoint, headers=headers, json=one)
        assert reply.status_code == 200, reply.text
        assert reply.headers["ETag"] == '"2"'
        single = reply.json()
        assert single["variants"][1:] == created["variants"][1:]
        assert single["variants"][0]["tasks"][1:] == first["tasks"][1:]
        assert single["variants"][0]["tasks"][0]["answer"] == r"$(11;+\infty)$"
        assert (await teacher.post(endpoint, headers=headers, json=one)).json() == single
        assert len(calls) == 1 and calls[0]["instruction"] == "Добавьте неравенство"

        all_variants = {"instruction": "Замените во всех вариантах", "scope": "all"}
        pending_headers = _headers(2)
        failed_body = {**all_variants, "instruction": "Неполный ответ"}
        incomplete = await teacher.post(endpoint, headers=pending_headers, json=failed_body)
        assert incomplete.status_code == 503
        assert (await teacher.get(resource)).json() == single
        repeated = await teacher.post(endpoint, headers=pending_headers, json=failed_body)
        assert repeated.json()["error"]["code"] == "assessment_generation_unconfirmed"
        assert len(calls) == 2
        assert (await teacher.post(endpoint, headers=_headers(1), json=all_variants)).status_code == 409
        assert len(calls) == 2

        reply = await teacher.post(endpoint, headers=_headers(2), json=all_variants)
        assert reply.status_code == 200, reply.text
        assert reply.headers["ETag"] == '"3"'
        assert [len(call["slots"]) for call in calls[-2:]] == [3, 1]
        for before, after in zip(single["variants"], reply.json()["variants"], strict=True):
            task = after["tasks"][0]
            value = 30 + after["number"]
            assert task["id"] == before["tasks"][0]["id"]
            assert task["position_id"] == before["tasks"][0]["position_id"]
            assert task["condition"] == f"Решите неравенство $x > {value}$."
            assert task["answer"] == rf"$({value};+\infty)$"
            assert after["tasks"][1:] == before["tasks"][1:]

        started = asyncio.Event()
        release = asyncio.Event()

        async def slower_provider(request):
            started.set()
            await release.wait()
            return provider(request)

        service.http_transport = httpx.MockTransport(slower_provider)
        pending = asyncio.create_task(teacher.post(endpoint, headers=_headers(3), json=one))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            manual_edit = await teacher.patch(endpoint.removesuffix("/replace"), headers=_headers(3),
                                              json={"condition": "Решите $x-8=0$.", "answer": "$x=8$"})
            assert manual_edit.status_code == 200
        finally:
            release.set()
        assert (await pending).json()["error"]["code"] == "revision_conflict"
        assert (await teacher.get(resource)).json() == manual_edit.json()


async def test_paper_run_qr_mixed_order_spares_access_and_background_review(api):
    app, pool = api
    app_services = app.state.pilot_services
    async with _client(app) as teacher, _client(app) as other:
        await _login(teacher)
        await _login(other, "assessment_teacher_b")
        _, body = await _approve(teacher, {**TOPIC_REQUEST, "task_count": 1})
        work = (await teacher.post(BASE, headers=_headers(), json={**body, "variant_count": 2})).json()
        runs = f"{BASE}/{work['id']}/print-runs"
        issue = {"copies": 1, "spares": 1}
        assert (await teacher.post(runs, headers=_headers(1), json=issue)).status_code == 403
        teacher_id = await pool.fetchval("SELECT id FROM users WHERE username='assessment_teacher_a'")
        other_id = await pool.fetchval("SELECT id FROM users WHERE username='assessment_teacher_b'")
        app_services.settings = app_services.settings.model_copy(update={
            "assessment_print_enabled": True, "assessment_print_teacher_ids": f"{teacher_id},{other_id}",
            "polza_api_key": "test-key",
        })
        assert (await other.get(runs)).status_code == 404
        headers = _headers(1)
        created = await teacher.post(runs, headers=headers, json=issue)
        assert created.status_code == 201, created.text
        run = runs + "/" + created.json()["id"]
        details = (await teacher.get(run)).json()
        student_code, = details["student_codes"]
        assert len(student_code) == 4 and student_code.isdigit()
        original = await teacher.get(f"{run}/pdf")
        assert original.status_code == 200 and len(PdfReader(BytesIO(original.content)).pages) == 1
        assert not any(word in PdfReader(BytesIO(original.content)).pages[0].extract_text() for word in (
            "УМНАЯ ТЕТРАДЬ", work["plan"]["title"],
        ))
        more_key = _headers()
        more = await teacher.post(f"{run}/spares", headers=more_key, json={"count": 1})
        assert more.status_code == 201 and more.content.startswith(b"%PDF-")
        again = await teacher.post(f"{run}/spares", headers=more_key, json={"count": 1})
        assert again.content == more.content
        assert (await teacher.post(runs, headers=headers, json=issue)).json() == created.json()

        writer = PdfWriter()
        writer.append(BytesIO(more.content))
        writer.append(BytesIO(original.content))
        data = BytesIO()
        writer.write(data)
        files = [("files", ("stack.pdf", data.getvalue(), "application/pdf"))]
        uploaded = await teacher.post(f"{run}/scans", headers=_headers(), files=files)
        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json() == {"matched_qr": 2, "needs_review": 0, "duplicates": 0}
        repeated = await teacher.post(f"{run}/scans", headers=_headers(), files=files)
        assert repeated.json()["duplicates"] == 2
        assert (await other.get(run)).status_code == 404

        def replies(request):
            wire = json.loads(request.content)
            if wire["response_format"]["type"] == "json_object":
                spare = "Часть №" in wire["messages"][0]["content"][0]["text"]
                payload = {"student_code": student_code, "task_number": 1 if spare else None,
                           "continuation_number": 1 if spare else None}
            else:
                context = json.loads(wire["messages"][1]["content"][0]["text"])
                assert context["pages"] == [
                    {"photo_index": 1, "assignments": [1], "continuation": None},
                    {"photo_index": 2, "assignments": [1], "continuation": 1},
                ]
                payload = {"schema_version": "page-check/1.2", "status": "ok", "message": "", "tasks": [{
                    "task_id": "1", "locator": "Задание 1", "photo_indices": [1, 2],
                    "condition": context["assignments"][0]["condition"], "result": "not_assessed",
                    "completeness": "incomplete", "detail_level": "unknown", "omitted_steps_note": "",
                    "completeness_note": "", "evidence": [], "first_error": None, "uncheckable_reason": "Решение пустое.",
                }]}
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}],
            })

        app_services.http_transport = httpx.MockTransport(replies)
        assert all(await asyncio.gather(run_paper_job(app_services), run_paper_job(app_services)))
        details = (await teacher.get(run)).json()
        copy, = details["copies"]
        assert copy["state"] == "assembled" and copy["continuations"] == 1
        first_scan = details["scans"][0]
        image = f"{run}/scans/{first_scan['id']}/image"
        assert (await teacher.get(image)).status_code == 200
        assert (await other.get(image)).status_code == 404
        assert (await teacher.post(f"{run}/review", headers=_headers())).status_code == 202
        assert (await teacher.post(f"{run}/review", headers=_headers())).status_code == 202
        assert await run_paper_job(app_services)
        assert not await run_paper_job(app_services)
        review, = (await teacher.get(run)).json()["copies"][0]["reviews"]
        assert review["status"] == "ready" and review["report"]["tasks"][0]["task_id"] == "1"


async def test_migration_adds_tables_without_modifying_existing_accounts(pg_factory, tmp_path):
    pool = await pg_factory()
    source = Path(__file__).resolve().parents[2] / "migrations"
    prefix = tmp_path / "schema_before_assessments"
    prefix.mkdir()
    for migration in source.glob("*.sql"):
        if migration.name < "016_assessment_sets.sql":
            (prefix / migration.name).write_bytes(migration.read_bytes())
    await migrate(pool, migrations_path=prefix)
    service = create_services(pool, tmp_path, Settings(pilot_transport="fixture"))
    account = await auth.ensure_account(service, "assessment_existing", PASSWORD, "teacher")
    assert await pool.fetchval("SELECT to_regclass('assessment_sets')") is None

    await asyncio.gather(migrate(pool), migrate(pool))
    assert await pool.fetchval("SELECT count(*) FROM assessment_sets") == 0
    preserved = await pool.fetchval("SELECT id FROM users WHERE username=$1", "assessment_existing")
    assert str(preserved) == account["user_id"]
    assert await pool.fetchval("SELECT count(*) FROM pilot_migrations") == len(list(source.glob("*.sql")))


async def test_pdf_downloads_are_private_and_use_selected_revision(api):
    app, _ = api
    async with _client(app) as teacher, _client(app) as other:
        await _login(teacher)
        await _login(other, "assessment_teacher_b")
        _, create_body = await _approve(teacher)
        reply = await teacher.post(BASE, headers=_headers(), json={**create_body, "variant_count": 2})
        assert reply.status_code == 201, reply.text
        path = f"{BASE}/{reply.json()['id']}/pdf"

        assert (await other.get(f"{path}/key")).status_code == 404
        assert (await teacher.get(f"{path}/student?revision=2")).status_code == 409
        student = await teacher.get(f"{path}/student?revision=1")
        key = await teacher.get(f"{path}/key?revision=1")
        assert student.status_code == key.status_code == 200
        assert student.headers["content-type"] == key.headers["content-type"] == "application/pdf"
        assert key.headers["cache-control"] == "private, no-store"
        assert 'filename="assessment-key-v1.pdf"' in key.headers["content-disposition"]
        student_pages = PdfReader(BytesIO(student.content)).pages
        key_pages = PdfReader(BytesIO(key.content)).pages
        assert len(student_pages) == 2
        assert "Вариант 2" in student_pages[1].extract_text()
        assert "Ответы" in key_pages[0].extract_text()
