"""Persistence and deterministic assembly of printed assessment pages."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from random import SystemRandom
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from pilot.domain.errors import DomainError, not_found

from .paper_pdf import render_papers, render_spares
from .repository import get_assessment


def enabled(settings, actor) -> bool:
    allowed = {entry.strip().lower() for entry in settings.assessment_print_teacher_ids.split(",")}
    return settings.assessment_print_enabled and actor.role == "teacher" and str(actor.user_id) in allowed


def require_enabled(svc, actor):
    if not enabled(svc.settings, actor):
        raise DomainError(403, "forbidden", "Печатные бланки недоступны для этого аккаунта.")


async def require_run(con, actor, assessment_id, run_id, *, lock=False):
    row = await con.fetchrow(
        """SELECT r.id, r.source_revision, r.snapshot, r.student_codes, r.spare_pdf IS NOT NULL AS has_spares
           FROM assessment_print_runs r JOIN assessment_sets a ON a.id=r.assessment_id
           WHERE r.id=$1 AND a.id=$2 AND a.owner_id=$3""" + (" FOR UPDATE OF r" if lock else ""),
        run_id, assessment_id, actor.user_id,
    )
    if row is None:
        not_found()
    return row


async def list_runs(svc, actor, assessment_id):
    await get_assessment(svc.pool, actor, assessment_id)
    return [dict(row) for row in await svc.pool.fetch(
        """SELECT id, source_revision, cardinality(student_codes) AS copies,
                  spare_pdf IS NOT NULL AS has_spares, created_at
           FROM assessment_print_runs WHERE assessment_id=$1 ORDER BY created_at DESC LIMIT 50""", assessment_id,
    )]


async def create_run(svc, ctx, assessment_id, copies, spares):
    assessment = await get_assessment(svc.pool, ctx.actor, assessment_id)
    replay = await svc.pool.fetchrow(
        """SELECT id, source_revision, cardinality(student_codes) AS copies, initial_spares AS spares
           FROM assessment_print_runs r WHERE assessment_id=$1 AND request_key=$2""",
        assessment_id, ctx.idempotency_key,
    )
    if replay:
        if (replay["source_revision"], replay["copies"], replay["spares"]) != (ctx.expected_revision, copies, spares):
            raise DomainError(409, "idempotency_conflict", "Этот ключ уже использован для другого тиража.")
        return replay["id"]
    if assessment.revision != ctx.expected_revision:
        raise DomainError(409, "revision_conflict", "Работа обновилась. Откройте свежую версию.", assessment.revision)
    main, extra, manifest = await run_in_threadpool(render_papers, assessment, copies, spares)
    codes = [f"{number:04d}" for number in SystemRandom().sample(range(1000, 10000), copies)]
    run_id = uuid4()
    async with svc.pool.acquire() as con, con.transaction():
        latest = await con.fetchval("SELECT revision FROM assessment_sets WHERE id=$1 FOR UPDATE", assessment_id)
        replay = await con.fetchrow(
            """SELECT id, source_revision, cardinality(student_codes) AS copies, initial_spares AS spares
               FROM assessment_print_runs r WHERE assessment_id=$1 AND request_key=$2""",
            assessment_id, ctx.idempotency_key,
        )
        if replay:
            if (replay["source_revision"], replay["copies"], replay["spares"]) != (ctx.expected_revision, copies, spares):
                raise DomainError(409, "idempotency_conflict", "Этот ключ уже использован для другого тиража.")
            return replay["id"]
        if latest != ctx.expected_revision:
            raise DomainError(409, "revision_conflict", "Работа обновилась. Откройте свежую версию.", latest)
        await con.execute(
            """INSERT INTO assessment_print_runs
               (id, assessment_id, request_key, source_revision, snapshot, student_codes, main_pdf, spare_pdf, initial_spares)
               VALUES($1,$2,$3,$4,$5::jsonb,$6,$7,$8,$9)""",
            run_id, assessment_id, ctx.idempotency_key, assessment.revision, assessment.model_dump_json(), codes, main, extra, spares,
        )
        await _store_pages(con, run_id, manifest)
    return run_id


async def _store_pages(con, run_id, pages):
    await con.executemany(
        """INSERT INTO assessment_paper_pages (id,run_id,short_code,copy_number,variant_number,page_number,task_numbers)
           VALUES($1,$2,$3,$4,$5,$6,$7)""",
        [(p.id, run_id, p.short_code, p.copy_number, p.variant_number, p.number, list(p.task_numbers)) for p in pages],
    )


async def add_spares(svc, ctx, assessment_id, run_id, count):
    async with svc.pool.acquire() as con, con.transaction():
        await require_run(con, ctx.actor, assessment_id, run_id, lock=True)
        existing = await con.fetchrow(
            "SELECT count, pdf FROM assessment_paper_spare_batches WHERE run_id=$1 AND request_key=$2",
            run_id, ctx.idempotency_key,
        )
        if existing:
            if existing["count"] != count:
                raise DomainError(409, "idempotency_conflict", "Этот ключ уже использован для другого заказа листов.")
            return existing["pdf"]
        offset = await con.fetchval(
            "SELECT count(*) FROM assessment_paper_pages WHERE run_id=$1 AND copy_number IS NULL", run_id,
        )
        if offset + count > 200:
            raise DomainError(422, "invalid_input", "На один тираж можно подготовить до 200 запасных листов.")
        pdf, pages = await run_in_threadpool(render_spares, count, offset)
        await _store_pages(con, run_id, pages)
        await con.execute(
            "INSERT INTO assessment_paper_spare_batches (run_id,request_key,count,pdf) VALUES($1,$2,$3,$4)",
            run_id, ctx.idempotency_key, count, pdf,
        )
        return pdf


async def ingest(con, run_id, images):
    valid = await con.fetch(
        "SELECT id FROM assessment_paper_pages WHERE run_id=$1 AND id=ANY($2::uuid[])",
        run_id, [identifier for identifier, _, _ in images if identifier],
    )
    valid_ids = {row["id"] for row in valid}
    existing = await con.fetchval("SELECT count(*) FROM assessment_paper_scans WHERE run_id=$1", run_id)
    if existing + len(images) > 1000:
        raise DomainError(413, "invalid_input", "Тираж достиг предела в 1000 загруженных страниц.")
    counts = Counter()
    for candidate, digest, jpeg in images:
        page_id = candidate if candidate in valid_ids else None
        reason = "foreign_qr" if candidate else "unreadable_qr"
        result = await con.fetchval(
            """INSERT INTO assessment_paper_scans (id,run_id,page_id,digest,jpeg,status,reason)
               VALUES($1,$2,$3,$4,$5,$6,$7)
               ON CONFLICT DO NOTHING RETURNING id""",
            uuid4(), run_id, page_id, digest, jpeg,
            "queued" if page_id else "needs_review", None if page_id else reason,
        )
        counts["matched_qr" if page_id else "needs_review"] += bool(result)
        counts["duplicates"] += result is None
    return {key: counts[key] for key in ("matched_qr", "needs_review", "duplicates")}


async def _scan_rows(con, run_id):
    return await con.fetch(
        """SELECT s.id, s.page_id, s.status, s.reason, s.student_code, s.task_number, s.continuation_number,
                  p.short_code, p.copy_number, p.variant_number, p.page_number
           FROM assessment_paper_scans s LEFT JOIN assessment_paper_pages p ON p.id=s.page_id
           WHERE s.run_id=$1 ORDER BY s.created_at, s.id""", run_id,
    )


async def assemble(con, run_id):
    scans = await _scan_rows(con, run_id)
    by_page = {scan["page_id"]: scan for scan in scans if scan["page_id"]}
    groups = defaultdict(list)
    for page in await con.fetch(
        """SELECT id, copy_number, variant_number, page_number, task_numbers
           FROM assessment_paper_pages WHERE run_id=$1 AND copy_number IS NOT NULL
           ORDER BY copy_number, page_number""", run_id,
    ):
        groups[page["copy_number"]].append(page)

    extras = defaultdict(list)
    for scan in scans:
        if scan["page_id"] and scan["copy_number"] is None and scan["status"] == "matched":
            extras[scan["student_code"]].append(scan)
    codes_by_copy = {
        number: {by_page[p["id"]]["student_code"] for p in pages
                 if p["id"] in by_page and by_page[p["id"]]["status"] == "matched"}
        for number, pages in groups.items()
    }
    used = Counter(code for codes in codes_by_copy.values() for code in codes)
    copies = []
    jobs = []
    for number, pages in groups.items():
        codes = codes_by_copy[number]
        code = next(iter(codes)) if len(codes) == 1 else None
        received = sum(page["id"] in by_page for page in pages)
        verified = sum(page["id"] in by_page and by_page[page["id"]]["status"] == "matched" for page in pages)
        continuation_keys = {(scan["task_number"], scan["continuation_number"]) for scan in extras[code]}
        if len(codes) > 1 or (code and used[code] > 1) or len(continuation_keys) != len(extras[code]):
            state = "conflict"
        elif verified == len(pages) and code:
            state = "assembled"
        else:
            state = "incomplete"
        copy = {
            "number": number, "variant": pages[0]["variant_number"], "student_code": code,
            "pages": len(pages), "received": received, "state": state,
            "continuations": len(extras[code]) if state == "assembled" else 0,
            "reviews": [],
        }
        copies.append(copy)
        if state != "assembled":
            continue
        sections = []
        for page in pages:
            numbers = set(page["task_numbers"])
            if sections and sections[-1][1] & numbers:
                sections[-1][0].append(page)
                sections[-1][1].update(numbers)
            else:
                sections.append(([page], numbers))
        for main, numbers in sections:
            attachments = sorted(
                (scan for scan in extras[code] if scan["task_number"] in numbers),
                key=lambda scan: (scan["task_number"], scan["continuation_number"]),
            )
            inputs = [by_page[page["id"]] for page in main] + attachments
            jobs.append((copy, main[0]["id"], input_signature(inputs), [scan["id"] for scan in inputs]))
    return scans, copies, jobs


def input_signature(scans):
    return sha256(json.dumps(
        [(str(scan["id"]), scan["student_code"], scan["task_number"], scan["continuation_number"]) for scan in scans],
        ensure_ascii=True,
    ).encode()).hexdigest()


async def run_details(con, run):
    scans, copies, jobs = await assemble(con, run["id"])
    reports = {
        (row["page_id"], row["signature"]): row for row in await con.fetch(
            """SELECT page_id, signature, status, reason, report
               FROM assessment_paper_reviews WHERE run_id=$1""", run["id"],
        )
    }
    for copy, page_id, signature, inputs in jobs:
        report = reports.get((page_id, signature))
        copy["reviews"].append({
            "page_id": page_id, "status": report["status"] if report else "waiting",
            "reason": report["reason"] if report else None,
            "report": json.loads(report["report"]) if report and report["report"] else None,
        })
    return {
        "id": run["id"], "source_revision": run["source_revision"], "has_spares": run["has_spares"],
        "student_codes": run["student_codes"], "copies": copies,
        "scans": [dict(scan) for scan in scans],
    }


async def enqueue_reviews(con, run_id):
    _, _, jobs = await assemble(con, run_id)
    for _, page_id, signature, scan_ids in jobs:
        await con.execute(
            """INSERT INTO assessment_paper_reviews (id, run_id, page_id, signature, scan_ids, status, reason)
               VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING""",
            uuid4(), run_id, page_id, signature, scan_ids, "queued" if len(scan_ids) <= 10 else "failed",
            None if len(scan_ids) <= 10 else "too_many_pages",
        )
