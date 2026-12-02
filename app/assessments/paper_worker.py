"""Two bounded consumers for code recognition and paper solution reviews."""
import asyncio
import base64
from dataclasses import replace
from io import BytesIO
import json
import logging
import re

from PIL import Image
import zxingcpp

from pilot.processing.checker import load_prompt, validate_result
from pilot.processing.checker_contract import Report, indexed_schema, provider_schema
from pilot.processing.transport import ProviderConfig, request_base, send_once

from .paper_runs import input_signature
from .repository import Assessment


logger = logging.getLogger(__name__)


def _image(content):
    return {"type": "image_url", "image_url": {
        "url": "data:image/jpeg;base64," + base64.b64encode(content).decode("ascii"), "detail": "high",
    }}


def _header(content):
    with Image.open(BytesIO(content)) as image:
        qr = zxingcpp.read_barcode(image, formats=zxingcpp.BarcodeFormat.QRCode)
        if not qr or qr.position.top_right.y > image.height * .28 or qr.position.top_right.x < image.width * .57:
            return content
        out = BytesIO()
        image.crop((0, 0, image.width, int(image.height * .36))).save(out, "JPEG", quality=90)
        return out.getvalue()


async def _recognize(svc, item):
    row = await svc.pool.fetchrow(
        """SELECT s.jpeg, p.copy_number, r.student_codes, r.snapshot
           FROM assessment_paper_scans s JOIN assessment_paper_pages p ON p.id=s.page_id
           JOIN assessment_print_runs r ON r.id=s.run_id WHERE s.id=$1""", item["id"],
    )
    if not row:
        return
    config = replace(ProviderConfig.from_settings(svc.settings), max_completion_tokens=1200, timeout_seconds=55)
    extra = row["copy_number"] is None
    context = (
        "Прочитай ТОЛЬКО четыре рукописные цифры в четырех клетках рядом с надписью «Код ученика». "
        "Если хотя бы одна цифра отсутствует или неразборчива, верни null. "
        "Печатные цифры, QR, код листа и условие задачи не являются кодом ученика. "
        "Верни JSON с полями student_code (строка ровно из 4 цифр или null), task_number и continuation_number "
        "(целые числа или null). "
        + ("Прочитай рукописный номер в клетках «Задание №» и номер в клетках «Часть №»." if extra
           else "В task_number и continuation_number запиши null.")
    )
    request = {
        **request_base(config), "reasoning": {"effort": "low"},
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": context},
            _image(await asyncio.to_thread(_header, row["jpeg"])),
        ]}],
    }
    result = await send_once(request, config=config, transport=svc.http_transport)
    data = result.payload if result.outcome == "success" else {}
    data = data or {}
    code = data.get("student_code")
    task = data.get("task_number") if extra else None
    part = data.get("continuation_number") if extra else None
    max_task = Assessment.model_validate_json(row["snapshot"]).plan.task_count if extra else 0
    reason = (
        "code_read_failed" if result.outcome != "success"
        else "student_code" if not isinstance(code, str) or not re.fullmatch(r"[0-9]{4}", code) or code not in row["student_codes"]
        else "task_number" if extra and (type(task) is not int or not 1 <= task <= max_task)
        else None
    )
    await svc.pool.execute(
        """UPDATE assessment_paper_scans SET status=$2, reason=$3, student_code=$4, task_number=$5, continuation_number=$6
           WHERE id=$1 AND status='processing' AND claimed_at=$7""",
        item["id"], "needs_review" if reason else "matched", reason,
        code if isinstance(code, str) and code in row["student_codes"] else None,
        task if type(task) is int and 1 <= task <= max_task else None,
        (part if type(part) is int and 1 <= part <= 20 else 1) if extra else None, item["claimed_at"],
    )
    logger.info("Paper code recognition outcome=%s cost_rub=%s", result.outcome, result.actual_cost_rub)


async def _review(svc, item):
    async with svc.pool.acquire() as con:
        rows = await con.fetch(
            """SELECT s.id, s.jpeg, s.student_code, s.task_number, s.continuation_number, p.task_numbers, p.variant_number
               FROM unnest($1::uuid[]) WITH ORDINALITY AS u(id, position)
               JOIN assessment_paper_scans s ON s.id=u.id AND s.status='matched'
               JOIN assessment_paper_pages p ON p.id=s.page_id ORDER BY u.position""", item["scan_ids"],
        )
        snapshot = await con.fetchval("SELECT snapshot FROM assessment_print_runs WHERE id=$1", item["run_id"])
    if len(rows) != len(item["scan_ids"]) or not snapshot or input_signature(rows) != item["signature"]:
        await _fail(svc, "assessment_paper_reviews", item, "input_changed")
        return
    assessment = Assessment.model_validate_json(snapshot)
    variant = next(variant for variant in assessment.variants if variant.number == rows[0]["variant_number"])
    numbers = sorted({number for row in rows for number in row["task_numbers"]})
    context = json.dumps({
        "assignments": [
            {"number": number, "condition": variant.tasks[number - 1].condition, "reference_answer": variant.tasks[number - 1].answer}
            for number in numbers
        ],
        "pages": [
            {"photo_index": index, "assignments": row["task_numbers"] or [row["task_number"]],
             "continuation": row["continuation_number"]}
            for index, row in enumerate(rows, start=1)
        ],
    }, ensure_ascii=False)
    config = ProviderConfig.from_settings(svc.settings)
    request = {**request_base(config), "messages": [
        {"role": "system", "content": load_prompt() + (
            "\nТы проверяешь контрольную, условия и ключ известны. Используй условия из assignments. "
            "Ключ помогает проверять, но не заменяет проверку рукописных переходов. "
            "Учитывай страницы продолжения только для указанного номера. Не принимай напечатанное условие за запись ученика. "
            "Для каждого задания верни task_id равный строке его номера. Когда рукописного решения нет, "
            "верни not_assessed и incomplete с пояснением «Решение не записано». Баллы и оценки не выставляй."
        )},
        {"role": "user", "content": [
            {"type": "text", "text": context},
            *[_image(row["jpeg"]) for row in rows],
        ]},
    ], "response_format": {"type": "json_schema", "json_schema": {
        "name": "SmartNotePrintedPage", "strict": True,
        "schema": provider_schema(indexed_schema(Report.model_json_schema(), len(rows))),
    }}}
    result = await send_once(request, config=config, transport=svc.http_transport)
    payload = None
    reason = result.error_code or result.outcome
    if result.outcome == "success":
        try:
            payload = validate_result(result.payload, len(rows))
            if payload["status"] == "ok" and sorted(task["task_id"] for task in payload["tasks"]) != sorted(map(str, numbers)):
                raise ValueError("Unexpected assignment numbers")
        except (ValueError, KeyError, TypeError):
            payload, reason = None, "invalid_analysis"
    await svc.pool.execute(
        """UPDATE assessment_paper_reviews SET status=$2, reason=$3, report=$4::jsonb, cost_rub=$5
           WHERE id=$1 AND status='processing' AND claimed_at=$6""",
        item["id"], "ready" if payload else "failed", None if payload else reason,
        json.dumps(payload, ensure_ascii=False) if payload else None, result.actual_cost_rub, item["claimed_at"],
    )


async def _fail(svc, table, item, reason):
    scan = table == "assessment_paper_scans"
    await svc.pool.execute(
        f"UPDATE {table} SET status=$2,reason=$3 WHERE id=$1 AND status='processing' AND claimed_at=$4",
        item["id"], "needs_review" if scan else "failed", reason, item["claimed_at"],
    )


async def run_once(svc):
    allowed = [word.strip().lower() for word in svc.settings.assessment_print_teacher_ids.split(",") if word.strip()]
    if not allowed or not svc.settings.assessment_print_enabled:
        return False
    for table, processor in (("assessment_paper_scans", _recognize), ("assessment_paper_reviews", _review)):
        state = "needs_review" if table == "assessment_paper_scans" else "failed"
        await svc.pool.execute(
            f"""UPDATE {table} SET status=$1, reason='interrupted' WHERE status='processing'
                AND claimed_at < now() - interval '7 minutes'""", state,
        )
        item = await svc.pool.fetchrow(
            f"""UPDATE {table} SET status='processing', claimed_at=clock_timestamp()
                WHERE id=(SELECT q.id FROM {table} q JOIN assessment_print_runs r ON r.id=q.run_id
                 JOIN assessment_sets a ON a.id=r.assessment_id
                 WHERE q.status='queued' AND a.owner_id::text=ANY($1::text[]) ORDER BY q.created_at
                 FOR UPDATE OF q SKIP LOCKED LIMIT 1)
                RETURNING id, run_id, claimed_at""" + ("" if state == "needs_review" else ", scan_ids, signature"),
            allowed,
        )
        if item:
            try:
                await processor(svc, item)
            except Exception:
                logger.exception("Paper job could not finish")
                await _fail(svc, table, item, "interrupted")
            return True
    return False


async def run(svc):
    async def consume():
        while True:
            if not await run_once(svc):
                await asyncio.sleep(1)

    await asyncio.gather(consume(), consume())
