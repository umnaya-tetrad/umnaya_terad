import base64
from io import BytesIO
import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
import httpx
from PIL import Image
import pytest
from reportlab.pdfgen.canvas import Canvas

from assessments import sample_upload
from config import Settings
from pilot.domain.access import Actor, require_actor
from pilot.domain.errors import install_error_handlers


ORIGIN = "http://localhost:5173"


class AttemptPool:
    def __init__(self):
        self.claimed = set()

    async def fetchval(self, query, owner_id, request_key):
        assert "INSERT INTO assessment_sample_extract_requests" in query
        key = (owner_id, request_key)
        if key in self.claimed:
            return None
        self.claimed.add(key)
        return True


def _client(handler, *, role="teacher", enabled=True):
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(sample_upload.router, prefix="/api/assessments")
    app.state.pilot_origins = {ORIGIN}
    actor = Actor(user_id=uuid4(), role=role)
    app.dependency_overrides[require_actor] = lambda: actor
    app.state.pilot_services = SimpleNamespace(
        settings=Settings(assessment_polza_enabled=enabled, polza_api_key="not-real"),
        pool=AttemptPool(),
        http_transport=httpx.MockTransport(handler),
    )
    return httpx.AsyncClient(base_url=ORIGIN, transport=httpx.ASGITransport(app=app))


def _png():
    output = BytesIO()
    Image.new("RGB", (70, 50), "white").save(output, "PNG")
    return output.getvalue()


def _pdf(count):
    output = BytesIO()
    document = Canvas(output, pagesize=(300, 400))
    for index in range(count):
        document.setPageSize((300 + 50 * index, 400))
        document.drawString(50, 50, str(index))
        document.showPage()
    document.save()
    return output.getvalue()


def _body(sample, warnings=None):
    content = json.dumps({"sample": sample, "warnings": warnings or []}, ensure_ascii=False)
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})


def _headers():
    return {"Origin": ORIGIN, "Idempotency-Key": str(uuid4())}


@pytest.mark.asyncio
async def test_extract_sends_pdf_and_photo_pages_in_order_and_reserves_once():
    calls = []

    def handler(request):
        calls.append(request)
        payload = json.loads(request.content)
        assert payload["model"] == "google/gemini-3.8-flash"
        assert payload["provider"]["only"] == ["google-ai-studio/flex"]
        assert payload["max_completion_tokens"] <= 8000
        images = payload["messages"][1]["content"][1:]
        assert len(images) == 3
        dimensions = []
        for item in images:
            assert item["type"] == "image_url"
            scheme, data = item["image_url"]["url"].split(",", 1)
            assert scheme == "data:image/jpeg;base64"
            with Image.open(BytesIO(base64.b64decode(data))) as image:
                dimensions.append(image.size)
        assert dimensions[0][0] < dimensions[1][0] < dimensions[1][1]
        assert dimensions[2] == (70, 50)
        return _body([{"condition": "Решите $x + 5 = 0$."}], ["Проверьте формулу на странице 2."])

    async with _client(handler) as client:
        files = [("files", ("sample.pdf", _pdf(2), "application/pdf")), ("files", ("page.png", _png(), "image/png"))]
        headers = _headers()
        response = await client.post("/api/assessments/sample/extract", headers=headers, files=files)
        assert response.status_code == 200, response.text
        assert response.json() == {
            "sample": [{"condition": "Решите $x + 5 = 0$.", "guidance": None}],
            "warnings": ["Проверьте формулу на странице 2."],
        }
        assert response.headers["cache-control"] == "private, no-store"
        repeated = await client.post("/api/assessments/sample/extract", headers=headers, files=files)
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "assessment_sample_request_repeated"
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_extract_rejects_bad_file_page_limit_and_staff_without_calling_provider(monkeypatch):
    def handler(_):
        pytest.fail("invalid inputs should not reach Polza")

    cases = (
        (b"not an image", "image/png", 422, "assessment_sample_invalid_file"),
        (_pdf(7), "application/pdf", 413, "assessment_sample_page_limit"),
    )
    async with _client(handler) as client:
        for content, mime, status, code in cases:
            response = await client.post(
                "/api/assessments/sample/extract", headers=_headers(), files=[("files", ("invalid", content, mime))],
            )
            assert response.status_code == status, response.text
            assert response.json()["error"]["code"] == code
        monkeypatch.setattr(sample_upload, "MAX_MULTIPART_BYTES", 200)
        response = await client.post(
            "/api/assessments/sample/extract", headers=_headers(), files=[("files", ("large", _png(), "image/png"))],
        )
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "assessment_sample_size_limit"

    async with _client(handler, role="staff") as client:
        response = await client.post("/api/assessments/sample/extract", headers=_headers())
        assert response.status_code == 403
    async with _client(handler, enabled=False) as client:
        response = await client.post("/api/assessments/sample/extract", headers=_headers())
        assert response.status_code == 503


@pytest.mark.asyncio
async def test_extract_requires_origin_and_handles_empty_ocr():
    async with _client(lambda _: _body([])) as client:
        endpoint = "/api/assessments/sample/extract"
        files = [("files", ("page.png", _png(), "image/png"))]
        wrong_origin = await client.post(endpoint, headers={**_headers(), "Origin": "http://example.test"}, files=files)
        assert wrong_origin.status_code == 403
        empty_ocr = await client.post(endpoint, headers=_headers(), files=files)
        assert empty_ocr.status_code == 422
        assert empty_ocr.json()["error"]["code"] == "assessment_sample_no_tasks"
