"""Script errors from the dashboard page (static/js/wall.js, app/services/wall.py).
PIN-free like the rest of the kiosk's routes; what it stores is capped."""

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.services import wall

router = APIRouter()


class PageErrorReport(BaseModel):
    screen: str = Field(pattern=r"^[a-z0-9]{8,32}$")
    message: str = Field(max_length=1000)
    source: str = Field(default="", max_length=1000)
    line: int = Field(default=0, ge=0, le=10_000_000)


@router.post("/api/wall/error", status_code=204)
async def page_error(report: PageErrorReport):
    wall.record_error(report.screen, report.message, report.source, report.line)
    return Response(status_code=204)
