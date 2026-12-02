from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from pilot.domain.access import Actor, get_services, require_actor
from pilot.domain.errors import DomainError, not_found
from pilot.domain.revision import MutationContext
from pilot.domain.services import Services
from pilot.processing.transport import AssessmentProviderConfig
from pilot.services.application import existing_mutation, new_check_mutation, require_origin

from . import repository, rules
from .models import Plan, PlanRequest, Task, Variant
from .planner import build_plan, catalog
from .paper_routes import router as paper_router
from .repository import Assessment, AssessmentSummary, require_teacher
from .sample_generation import generate_free_topic, generate_sample
from .sample_upload import router as sample_upload_router
from .task_replacement import replace_tasks


router = APIRouter(prefix="/assessments")
router.include_router(sample_upload_router)
router.include_router(paper_router)
CurrentActor = Annotated[Actor, Depends(require_actor)]
Service = Annotated[Services, Depends(get_services)]
CreateContext = Annotated[MutationContext, Depends(new_check_mutation)]
UpdateContext = Annotated[MutationContext, Depends(existing_mutation)]
PositionId = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class PlanPreview(BaseModel):
    plan: Plan
    plan_fingerprint: str


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: PlanRequest
    plan_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    variant_count: int = Field(default=15, strict=True, ge=1, le=15)


class EditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    condition: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class OrderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position_ids: list[PositionId] = Field(min_length=1, max_length=20)


class ReplaceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    scope: Literal["variant", "all"]


def _plan(request: PlanRequest) -> Plan:
    try:
        return build_plan(request)
    except ValueError as error:
        raise DomainError(422, "invalid_input", str(error)) from None


def _plan_fingerprint(plan: Plan) -> str:
    canonical = plan.model_dump(mode="json")
    if plan.request.sample is None:
        canonical["request"].pop("sample")
    return repository.fingerprint(canonical)


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


def _versioned(response: Response, assessment: Assessment) -> Assessment:
    _private(response)
    response.headers["ETag"] = f'"{assessment.revision}"'
    return assessment


def _locate(assessment: Assessment, variant_id: UUID, task_id: UUID) -> Task:
    for variant in assessment.variants:
        if variant.id == str(variant_id):
            for task in variant.tasks:
                if task.id == str(task_id):
                    return task
            break
    not_found()


def _with_task(assessment: Assessment, variant_id: UUID, task: Task) -> tuple[Plan, list[Variant]]:
    variants = [
        variant.model_copy(update={
            "tasks": [task if item.id == task.id else item for item in variant.tasks],
        }) if variant.id == str(variant_id) else variant
        for variant in assessment.variants
    ]
    return assessment.plan, variants


@router.get("/catalog", operation_id="listAssessmentTopics")
async def list_topics(response: Response, actor: CurrentActor):
    require_teacher(actor)
    _private(response)
    return catalog()


@router.post("/plan", operation_id="planAssessment", dependencies=[Depends(require_origin)])
async def plan(request: PlanRequest, response: Response, actor: CurrentActor) -> PlanPreview:
    require_teacher(actor)
    _private(response)
    value = _plan(request)
    return PlanPreview(plan=value, plan_fingerprint=_plan_fingerprint(value))


@router.post("", operation_id="createAssessment", status_code=201)
async def create(body: CreateBody, response: Response, svc: Service, ctx: CreateContext) -> Assessment:
    async def generate(reserve_paid_attempt: Callable[[], Awaitable[None]]) -> tuple[Plan, list[Variant]]:
        plan = _plan(body.request)
        if _plan_fingerprint(plan) != body.plan_fingerprint:
            raise DomainError(409, "plan_changed", "Обновите и подтвердите состав работы.")
        use_sample = plan.topic_id == "sample"
        if not use_sample and all(position.topic_id != "free" for position in plan.positions):
            return plan, await run_in_threadpool(rules.generate, plan, variant_count=body.variant_count)
        operation = "Генерация по образцу" if use_sample else "Генерация по своей теме"
        if not svc.settings.assessment_polza_enabled:
            raise DomainError(503, "assessment_generation_unavailable", f"{operation} пока недоступна.")
        try:
            config = AssessmentProviderConfig(api_key=svc.settings.polza_api_key, base_url=svc.settings.polza_base_url)
        except ValueError:
            raise DomainError(503, "assessment_generation_unavailable", f"{operation} пока недоступна.") from None
        await reserve_paid_attempt()
        generate_variants = generate_sample if use_sample else generate_free_topic
        return plan, await generate_variants(plan, body.variant_count, config, transport=svc.http_transport)

    payload = body.model_dump(mode="json")
    if body.request.sample is None:
        payload["request"].pop("sample")
    assessment = await repository.create_assessment(
        svc.pool, ctx, payload, generate,
    )
    return _versioned(response, assessment)


@router.get("", operation_id="listAssessments")
async def list_assessments(
    response: Response, svc: Service, actor: CurrentActor,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> list[AssessmentSummary]:
    assessments = await repository.list_assessments(svc.pool, actor, limit=limit, offset=offset)
    _private(response)
    return assessments


@router.get("/{assessment_id}", operation_id="getAssessment")
async def get(
    assessment_id: UUID, response: Response, svc: Service, actor: CurrentActor,
) -> Assessment:
    return _versioned(response, await repository.get_assessment(svc.pool, actor, assessment_id))


@router.patch(
    "/{assessment_id}/variants/{variant_id}/tasks/{task_id}", operation_id="editAssessmentTask",
)
async def edit(
    assessment_id: UUID, variant_id: UUID, task_id: UUID, body: EditBody,
    response: Response, svc: Service, ctx: UpdateContext,
) -> Assessment:
    def change(assessment: Assessment) -> tuple[Plan, list[Variant]]:
        task = _locate(assessment, variant_id, task_id)
        edited = Task.model_validate({
            **task.model_dump(), "condition": body.condition, "answer": body.answer,
            "template": None, "math": None, "source": None, "givens": None,
        })
        return _with_task(assessment, variant_id, edited)

    payload = {"variant_id": str(variant_id), "task_id": str(task_id), **body.model_dump()}
    return _versioned(response, await repository.update_assessment(
        svc.pool, ctx, assessment_id, "edit", payload, change,
    ))


@router.post(
    "/{assessment_id}/variants/{variant_id}/tasks/{task_id}/replace",
    operation_id="replaceAssessmentTask",
)
async def replace(
    assessment_id: UUID, variant_id: UUID, task_id: UUID,
    response: Response, svc: Service, ctx: UpdateContext,
    body: ReplaceBody | None = None,
) -> Assessment:
    payload = {"variant_id": str(variant_id), "task_id": str(task_id)}
    if body is not None:
        async def generate(assessment: Assessment, reserve_paid_attempt: Callable[[], Awaitable[None]]) -> list[Variant]:
            task = _locate(assessment, variant_id, task_id)
            if not svc.settings.assessment_polza_enabled:
                raise DomainError(503, "assessment_generation_unavailable", "Замена через ИИ пока недоступна.")
            try:
                config = AssessmentProviderConfig(api_key=svc.settings.polza_api_key, base_url=svc.settings.polza_base_url)
            except ValueError:
                raise DomainError(503, "assessment_generation_unavailable", "Замена через ИИ пока недоступна.") from None
            position = next(item for item in assessment.plan.positions if item.id == task.position_id)
            await reserve_paid_attempt()
            return await replace_tasks(
                assessment.variants, task, str(variant_id), body.instruction, body.scope,
                grade=assessment.plan.request.grade, skill=position.skill, difficulty=position.difficulty,
                config=config, transport=svc.http_transport,
            )

        return _versioned(response, await repository.update_assessment_with_generation(
            svc.pool, ctx, assessment_id, {**payload, **body.model_dump()}, generate,
        ))

    def change(assessment: Assessment) -> tuple[Plan, list[Variant]]:
        _locate(assessment, variant_id, task_id)
        if assessment.plan.request.sample is not None:
            raise DomainError(409, "replacement_unavailable", "Задание по образцу можно отредактировать вручную.")
        try:
            replacement = rules.replace(
                assessment.plan, assessment.variants, str(variant_id), str(task_id),
            )
        except ValueError as error:
            raise DomainError(409, "replacement_unavailable", str(error)) from None
        return _with_task(assessment, variant_id, replacement)

    return _versioned(response, await repository.update_assessment(
        svc.pool, ctx, assessment_id, "replace", payload, change,
    ))


@router.put("/{assessment_id}/order", operation_id="reorderAssessmentTasks")
async def reorder(
    assessment_id: UUID, body: OrderBody, response: Response, svc: Service, ctx: UpdateContext,
) -> Assessment:
    def change(assessment: Assessment) -> tuple[Plan, list[Variant]]:
        position_by_id = {position.id: position for position in assessment.plan.positions}
        if len(body.position_ids) != len(position_by_id) or set(body.position_ids) != set(position_by_id):
            raise DomainError(422, "invalid_input", "Передайте все позиции работы по одному разу.")
        plan = assessment.plan.model_copy(update={
            "positions": [position_by_id[position_id] for position_id in body.position_ids],
        })
        variants = []
        for variant in assessment.variants:
            task_by_position = {task.position_id: task for task in variant.tasks}
            variants.append(variant.model_copy(update={
                "tasks": [task_by_position[position_id] for position_id in body.position_ids],
            }))
        return plan, variants

    return _versioned(response, await repository.update_assessment(
        svc.pool, ctx, assessment_id, "reorder", body.model_dump(), change,
    ))
