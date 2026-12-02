from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from starlette.concurrency import run_in_threadpool

from pilot.domain.access import Actor, get_services, require_actor
from pilot.domain.errors import DomainError
from pilot.domain.services import Services

from .pdf import PdfDocument, render_pdf
from .repository import get_assessment


router = APIRouter(prefix="/assessments", tags=["assessments"])


@router.get("/{assessment_id}/pdf/{document}", response_class=Response)
async def assessment_pdf(
    assessment_id: UUID,
    document: PdfDocument,
    actor: Annotated[Actor, Depends(require_actor)],
    service: Annotated[Services, Depends(get_services)],
    revision: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    assessment = await get_assessment(service.pool, actor, assessment_id)
    if revision is not None and revision != assessment.revision:
        raise DomainError(
            409, "revision_conflict", "Работа уже обновилась. Откройте свежую версию.", assessment.revision
        )
    content = await run_in_threadpool(render_pdf, assessment, document)
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="assessment-{document}-v{assessment.revision}.pdf"',
        },
    )
