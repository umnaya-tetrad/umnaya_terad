import asyncio
import os
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
import httpx
import pytest
import pytest_asyncio
from pypdf import PdfReader

from config import Settings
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
