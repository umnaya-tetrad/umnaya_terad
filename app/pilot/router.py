from fastapi import APIRouter

from assessments.pdf_routes import router as assessment_pdf_router
from assessments.routes import router as assessments_router
from pilot.routes import application, auth, events, processing, staff

router = APIRouter()
router.include_router(auth.router)
router.include_router(application.router)
router.include_router(processing.router)
router.include_router(events.router)
router.include_router(staff.router)
router.include_router(assessments_router)
router.include_router(assessment_pdf_router)
