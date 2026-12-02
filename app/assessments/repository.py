from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

import asyncpg
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from pilot.domain.access import Actor
from pilot.domain.errors import DomainError, not_found
from pilot.domain.revision import MutationContext

from .models import Plan, Variant


class Assessment(BaseModel):
    id: UUID
    revision: int
    plan: Plan
    variants: list[Variant]
    created_at: datetime
    updated_at: datetime


class AssessmentSummary(BaseModel):
    id: UUID
    revision: int
    title: str
    grade: int
    task_count: int
    variant_count: int
    created_at: datetime
    updated_at: datetime


def require_teacher(actor: Actor) -> None:
    if actor.role != "teacher":
        raise DomainError(403, "forbidden", "Раздел доступен учителям.")


def fingerprint(value: dict) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _read(row: asyncpg.Record | None) -> Assessment:
    if row is None:
        not_found()
    data = dict(row)
    data["plan"] = json.loads(row["plan"])
    data["variants"] = json.loads(row["variants"])
    return Assessment.model_validate(data)


async def _select(connection, actor: Actor, assessment_id: UUID, *, lock: bool = False) -> Assessment:
    sql = "SELECT * FROM assessment_sets WHERE owner_id=$1 AND id=$2"
    if lock:
        sql += " FOR UPDATE"
    return _read(await connection.fetchrow(sql, actor.user_id, assessment_id))


async def get_assessment(pool: asyncpg.Pool, actor: Actor, assessment_id: UUID) -> Assessment:
    require_teacher(actor)
    return await _select(pool, actor, assessment_id)


async def list_assessments(
    pool: asyncpg.Pool, actor: Actor, *, limit: int, offset: int,
) -> list[AssessmentSummary]:
    require_teacher(actor)
    rows = await pool.fetch(
        """
        SELECT id, revision, created_at, updated_at, plan->>'title' AS title,
               (plan #>> '{request,grade}')::int AS grade,
               (plan->>'task_count')::int AS task_count,
               jsonb_array_length(variants) AS variant_count
        FROM assessment_sets
        WHERE owner_id=$1
        ORDER BY updated_at DESC, id DESC
        LIMIT $2 OFFSET $3
        """,
        actor.user_id, limit, offset,
    )
    return [AssessmentSummary.model_validate(dict(row)) for row in rows]


def _lock_key(context: MutationContext) -> str:
    return f"assessments:{context.actor.user_id}:{context.idempotency_key}"


async def _replay(
    connection: asyncpg.Connection, context: MutationContext, digest: str,
) -> Assessment | None:
    recorded = await connection.fetchrow(
        "SELECT fingerprint, assessment_id FROM assessment_requests WHERE owner_id=$1 AND request_key=$2",
        context.actor.user_id, context.idempotency_key,
    )
    if recorded is None:
        return None
    if recorded["fingerprint"] != digest:
        raise DomainError(
            409, "idempotency_conflict", "Этот ключ уже используется для другого действия.",
        )
    if recorded["assessment_id"] is None:
        raise DomainError(
            409, "assessment_generation_unconfirmed",
            "Предыдущая попытка не сохранила изменения. Подтвердите новый запрос, чтобы попробовать еще раз.",
        )
    return await _select(connection, context.actor, recorded["assessment_id"])


async def _record(
    connection: asyncpg.Connection, context: MutationContext, digest: str, assessment_id: UUID | None,
) -> None:
    await connection.execute(
        """
        INSERT INTO assessment_requests (owner_id, request_key, fingerprint, assessment_id)
        VALUES ($1, $2, $3, $4)
        """,
        context.actor.user_id, context.idempotency_key, digest, assessment_id,
    )


def _variants_json(variants: list[Variant]) -> str:
    values = [variant.model_dump(mode="json") for variant in variants]
    return json.dumps(values, ensure_ascii=False, allow_nan=False)


async def create_assessment(
    pool: asyncpg.Pool, context: MutationContext, payload: dict,
    generate: Callable[[Callable[[], Awaitable[None]]], Awaitable[tuple[Plan, list[Variant]]]],
) -> Assessment:
    require_teacher(context.actor)
    digest = fingerprint({"operation": "create", "payload": payload})
    lock_key = _lock_key(context)
    async with pool.acquire() as connection:
        # Serialize retries for the same key without keeping a transaction open during generation.
        await connection.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", lock_key)
        try:
            replay = await _replay(connection, context, digest)
            if replay is not None:
                return replay
            reserved = False

            async def reserve_paid_attempt() -> None:
                nonlocal reserved
                await _record(connection, context, digest, None)
                reserved = True

            plan, variants = await generate(reserve_paid_attempt)
            assessment_id = uuid4()
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO assessment_sets (id, owner_id, plan, variants)
                    VALUES ($1, $2, $3::jsonb, $4::jsonb)
                    RETURNING *
                    """,
                    assessment_id, context.actor.user_id, plan.model_dump_json(), _variants_json(variants),
                )
                if reserved:
                    await connection.execute(
                        "UPDATE assessment_requests SET assessment_id=$3 WHERE owner_id=$1 AND request_key=$2",
                        context.actor.user_id, context.idempotency_key, assessment_id,
                    )
                else:
                    await _record(connection, context, digest, assessment_id)
            return _read(row)
        finally:
            await connection.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", lock_key)


async def update_assessment(
    pool: asyncpg.Pool, context: MutationContext, assessment_id: UUID,
    operation: str, payload: dict, change: Callable[[Assessment], tuple[Plan, list[Variant]]],
) -> Assessment:
    require_teacher(context.actor)
    digest = fingerprint({
        "operation": operation,
        "assessment_id": str(assessment_id),
        "revision": context.expected_revision,
        "payload": payload,
    })
    async with pool.acquire() as connection, connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", _lock_key(context))
        replay = await _replay(connection, context, digest)
        if replay is not None:
            return replay
        assessment = await _select(connection, context.actor, assessment_id, lock=True)
        _check_revision(assessment, context)
        plan, variants = await run_in_threadpool(change, assessment)
        updated = await _save_update(connection, context.actor, assessment_id, plan, variants)
        await _record(connection, context, digest, assessment_id)
        return updated


def _check_revision(assessment: Assessment, context: MutationContext) -> None:
    if context.expected_revision != assessment.revision:
        raise DomainError(
            409, "revision_conflict", "Работа уже обновилась. Откройте свежую версию.",
            assessment.revision,
        )


async def _save_update(connection, actor: Actor, assessment_id: UUID, plan: Plan, variants: list[Variant]) -> Assessment:
    row = await connection.fetchrow(
        """
        UPDATE assessment_sets
        SET plan=$3::jsonb, variants=$4::jsonb, revision=revision+1, updated_at=NOW()
        WHERE owner_id=$1 AND id=$2
        RETURNING *
        """,
        actor.user_id, assessment_id, plan.model_dump_json(), _variants_json(variants),
    )
    return _read(row)


async def update_assessment_with_generation(
    pool: asyncpg.Pool, context: MutationContext, assessment_id: UUID, payload: dict,
    generate: Callable[[Assessment, Callable[[], Awaitable[None]]], Awaitable[list[Variant]]],
) -> Assessment:
    require_teacher(context.actor)
    digest = fingerprint({
        "operation": "replace_with_generation", "assessment_id": str(assessment_id),
        "revision": context.expected_revision, "payload": payload,
    })
    lock_key = _lock_key(context)
    async with pool.acquire() as connection:
        await connection.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", lock_key)
        try:
            replay = await _replay(connection, context, digest)
            if replay is not None:
                return replay
            assessment = await _select(connection, context.actor, assessment_id)
            _check_revision(assessment, context)

            async def reserve_paid_attempt() -> None:
                await _record(connection, context, digest, None)

            variants = await generate(assessment, reserve_paid_attempt)
            async with connection.transaction():
                latest = await _select(connection, context.actor, assessment_id, lock=True)
                _check_revision(latest, context)
                updated = await _save_update(connection, context.actor, assessment_id, latest.plan, variants)
                await connection.execute(
                    "UPDATE assessment_requests SET assessment_id=$3 WHERE owner_id=$1 AND request_key=$2",
                    context.actor.user_id, context.idempotency_key, assessment_id,
                )
            return updated
        finally:
            await connection.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", lock_key)
