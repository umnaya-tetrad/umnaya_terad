"""Teacher API for issuing and collecting printed copies."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pilot.domain.access import Actor, get_services, require_actor
from pilot.domain.errors import DomainError, not_found
from pilot.domain.revision import MutationContext
from pilot.domain.services import Services
from pilot.services.application import existing_mutation, new_check_mutation, require_origin

from . import paper_runs
from .paper_scan import read_scans
from .repository import Assessment


router = APIRouter()
Svc = Annotated[Services, Depends(get_services)]
SessionActor = Annotated[Actor, Depends(require_actor)]
Mutation = Annotated[MutationContext, Depends(existing_mutation)]
Intent = Annotated[MutationContext, Depends(new_check_mutation)]
PRIVATE = {"Cache-Control": "private, no-store"}
RUNS = "/{assessment_id}/print-runs"
RUN = RUNS + "/{run_id}"
SCAN = RUN + "/scans/{scan_id}"


def _paper_actor(svc: Svc, actor: SessionActor) -> Actor:
    paper_runs.require_enabled(svc, actor)
    return actor


PaperActor = Annotated[Actor, Depends(_paper_actor)]


class PrintBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    copies: int = Field(strict=True, ge=1, le=40)
    spares: int = Field(strict=True, ge=0, le=80)


class ScanCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    page_code: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{10}$")
    student_code: str = Field(pattern=r"^[0-9]{4}$")
    task_number: int | None = Field(default=None, strict=True, ge=1, le=20)
    continuation_number: int | None = Field(default=None, strict=True, ge=1, le=20)


class SpareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(strict=True, ge=1, le=40)


@router.get("/print/capability")
async def capability(response: Response, svc: Svc, actor: SessionActor):
    response.headers.update(PRIVATE)
    return {"enabled": paper_runs.enabled(svc.settings, actor)}


@router.get(RUNS)
async def list_runs(assessment_id: UUID, response: Response, svc: Svc, actor: PaperActor):
    response.headers.update(PRIVATE)
    return await paper_runs.list_runs(svc, actor, assessment_id)


@router.post(RUNS, status_code=201)
async def create_run(assessment_id: UUID, body: PrintBody, response: Response, svc: Svc, ctx: Mutation):
    paper_runs.require_enabled(svc, ctx.actor)
    response.headers.update(PRIVATE)
    run_id = await paper_runs.create_run(svc, ctx, assessment_id, body.copies, body.spares)
    return {"id": run_id}


@router.get(RUN)
async def details(assessment_id: UUID, run_id: UUID, response: Response, svc: Svc, actor: PaperActor):
    response.headers.update(PRIVATE)
    async with svc.pool.acquire() as con, con.transaction(isolation="repeatable_read", readonly=True):
        run = await paper_runs.require_run(con, actor, assessment_id, run_id)
        return await paper_runs.run_details(con, run)


@router.get(RUN + "/pdf")
async def download(assessment_id: UUID, run_id: UUID, svc: Svc, actor: PaperActor,
                   part: Literal["main", "spares"] = "main"):
    await paper_runs.require_run(svc.pool, actor, assessment_id, run_id)
    column = "main_pdf" if part == "main" else "spare_pdf"
    content = await svc.pool.fetchval(f"SELECT {column} FROM assessment_print_runs WHERE id=$1", run_id)
    if not content:
        not_found()
    return Response(content, media_type="application/pdf", headers={
        **PRIVATE, "Content-Disposition": f'attachment; filename="smartnote-{part}.pdf"',
    })


@router.post(RUN + "/spares", status_code=201)
async def spares(assessment_id: UUID, run_id: UUID, body: SpareBody, svc: Svc, ctx: Intent):
    paper_runs.require_enabled(svc, ctx.actor)
    pdf = await paper_runs.add_spares(svc, ctx, assessment_id, run_id, body.count)
    return Response(pdf, status_code=201, media_type="application/pdf", headers={
        **PRIVATE, "Content-Disposition": 'attachment; filename="smartnote-spares.pdf"',
    })


@router.post(RUN + "/scans", dependencies=[Depends(require_origin)], status_code=201)
async def upload(assessment_id: UUID, run_id: UUID, request: Request, response: Response, svc: Svc, actor: PaperActor):
    await paper_runs.require_run(svc.pool, actor, assessment_id, run_id)
    images = await read_scans(request)
    response.headers.update(PRIVATE)
    async with svc.pool.acquire() as con, con.transaction():
        await paper_runs.require_run(con, actor, assessment_id, run_id, lock=True)
        return await paper_runs.ingest(con, run_id, images)


@router.get(SCAN + "/image")
async def image(assessment_id: UUID, run_id: UUID, scan_id: UUID, svc: Svc, actor: PaperActor):
    await paper_runs.require_run(svc.pool, actor, assessment_id, run_id)
    content = await svc.pool.fetchval("SELECT jpeg FROM assessment_paper_scans WHERE run_id=$1 AND id=$2", run_id, scan_id)
    if not content:
        not_found()
    return Response(content, media_type="image/jpeg", headers=PRIVATE)


@router.patch(SCAN, dependencies=[Depends(require_origin)], status_code=204)
async def correct(assessment_id: UUID, run_id: UUID, scan_id: UUID, body: ScanCorrection, svc: Svc, actor: PaperActor):
    async with svc.pool.acquire() as con, con.transaction():
        run = await paper_runs.require_run(con, actor, assessment_id, run_id, lock=True)
        scan = await con.fetchrow(
            "SELECT page_id, status FROM assessment_paper_scans WHERE run_id=$1 AND id=$2 FOR UPDATE", run_id, scan_id,
        )
        if not scan:
            not_found()
        if scan["status"] == "processing":
            raise DomainError(409, "scan_busy", "Дождитесь распознавания листа.")
        if body.student_code not in run["student_codes"]:
            raise DomainError(422, "invalid_input", "Этого кода ученика нет в тираже.")
        page = await con.fetchrow(
            """SELECT id, copy_number FROM assessment_paper_pages WHERE run_id=$1
               AND (short_code=$2 OR ($2::text IS NULL AND id=$3))""",
            run_id, body.page_code.upper() if body.page_code else None, scan["page_id"],
        )
        if not page:
            raise DomainError(422, "invalid_input", "Укажите код листа из этого тиража.")
        if await con.fetchval("SELECT EXISTS(SELECT 1 FROM assessment_paper_scans WHERE page_id=$1 AND id<>$2)",
                              page["id"], scan_id):
            raise DomainError(409, "duplicate_scan", "Лист уже загружен. Удалите старый снимок, чтобы заменить его.")
        if page["copy_number"] is None:
            limit = Assessment.model_validate_json(run["snapshot"]).plan.task_count
            if body.task_number is None or body.task_number > limit:
                raise DomainError(422, "invalid_input", "Укажите номер задания с дополнительного листа.")
        await con.execute(
            """UPDATE assessment_paper_scans SET page_id=$2, student_code=$3, task_number=$4, continuation_number=$5,
                   status='matched', reason=NULL WHERE id=$1""",
            scan_id, page["id"], body.student_code, body.task_number if page["copy_number"] is None else None,
            (body.continuation_number or 1) if page["copy_number"] is None else None,
        )
    return Response(status_code=204, headers=PRIVATE)


@router.delete(SCAN, dependencies=[Depends(require_origin)], status_code=204)
async def remove_scan(assessment_id: UUID, run_id: UUID, scan_id: UUID, svc: Svc, actor: PaperActor):
    async with svc.pool.acquire() as con, con.transaction():
        await paper_runs.require_run(con, actor, assessment_id, run_id, lock=True)
        deleted = await con.fetchval(
            "DELETE FROM assessment_paper_scans WHERE run_id=$1 AND id=$2 AND status<>'processing' RETURNING id",
            run_id, scan_id,
        )
        if not deleted:
            raise DomainError(409, "scan_busy", "Снимок недоступен. Обновите список листов.")
    return Response(status_code=204, headers=PRIVATE)


@router.post(RUN + "/review", dependencies=[Depends(require_origin)], status_code=202)
async def review(assessment_id: UUID, run_id: UUID, svc: Svc, actor: PaperActor):
    async with svc.pool.acquire() as con, con.transaction():
        await paper_runs.require_run(con, actor, assessment_id, run_id, lock=True)
        await paper_runs.enqueue_reviews(con, run_id)
    return Response(status_code=202, headers=PRIVATE)
