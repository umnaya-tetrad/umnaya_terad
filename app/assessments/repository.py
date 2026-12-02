from __future__ import annotations

from collections.abc import Callable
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


async def _replay(
    connection: asyncpg.Connection, context: MutationContext, digest: str,
) -> Assessment | None:
    lock_key = f"assessments:{context.actor.user_id}:{context.idempotency_key}"
    await connection.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", lock_key)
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
    return await _select(connection, context.actor, recorded["assessment_id"])


async def _record(
    connection: asyncpg.Connection, context: MutationContext, digest: str, assessment_id: UUID,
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
    generate: Callable[[], tuple[Plan, list[Variant]]],
) -> Assessment:
    require_teacher(context.actor)
    digest = fingerprint({"operation": "create", "payload": payload})
    async with pool.acquire() as connection, connection.transaction():
        replay = await _replay(connection, context, digest)
        if replay is not None:
            return replay
        plan, variants = await run_in_threadpool(generate)
        assessment_id = uuid4()
        row = await connection.fetchrow(
            """
            INSERT INTO assessment_sets (id, owner_id, plan, variants)
            VALUES ($1, $2, $3::jsonb, $4::jsonb)
            RETURNING *
            """,
            assessment_id, context.actor.user_id, plan.model_dump_json(), _variants_json(variants),
        )
        await _record(connection, context, digest, assessment_id)
        return _read(row)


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
        replay = await _replay(connection, context, digest)
        if replay is not None:
            return replay
        assessment = await _select(connection, context.actor, assessment_id, lock=True)
        if context.expected_revision != assessment.revision:
            raise DomainError(
                409, "revision_conflict", "Работа уже обновилась. Откройте свежую версию.",
                assessment.revision,
            )
        plan, variants = await run_in_threadpool(change, assessment)
        row = await connection.fetchrow(
            """
            UPDATE assessment_sets
            SET plan=$3::jsonb, variants=$4::jsonb, revision=revision+1, updated_at=NOW()
            WHERE owner_id=$1 AND id=$2
            RETURNING *
            """,
            context.actor.user_id, assessment_id, plan.model_dump_json(), _variants_json(variants),
        )
        await _record(connection, context, digest, assessment_id)
        return _read(row)
