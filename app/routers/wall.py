"""Script errors from the dashboard page (static/js/wall.js, app/services/wall.py).
PIN-free like the rest of the kiosk's routes; what it stores is capped."""

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError

from app.services import wall

router = APIRouter()
MAX_BODY = 16 * 1024  # bytes: well over the longest valid report


class PageErrorReport(BaseModel):
    screen: str = Field(pattern=r"^[a-z0-9]{8,32}$")
    message: str = Field(max_length=1000)
    source: str = Field(default="", max_length=1000)
    line: int = Field(default=0, ge=0, le=10_000_000)


@router.post("/api/wall/error", status_code=204)
async def page_error(request: Request):
    # Read by hand: size-capped, and FastAPI's own 422 echoes the input back,
    # which itself fails on half an emoji (wall.js cuts messages to length).
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return Response(status_code=413)
    try:
        report = PageErrorReport.model_validate_json(body)
    except ValidationError:
        return Response(status_code=422)
    wall.record_error(report.screen, report.message, report.source, report.line)
    return Response(status_code=204)
