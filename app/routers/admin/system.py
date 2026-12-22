"""System tab: the wall's check-ins, backups. (Change PIN is on this tab too; its routes live
with the rest of the PIN handling in login.py.)"""

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse

from app import backup, contained
from app.admin_tabs import admin_url
from app.auth import require_admin
from app.routers.admin import common
from app.routers.admin.common import admin_error, tab_context
from app.services import phones, wall
from app.widgets import WIDGETS

router = APIRouter(prefix="/admin")


@tab_context("system")
async def system_context(db, base: dict, extra: dict) -> dict:
    tz = await common.family_timezone(db)
    return {
        "backup_status": backup.status(tz),
        "phone_count": await phones.count(db),  # Change PIN offers to unpair them
        "wall": wall.summary(tz),
        "wall_failing": [WIDGETS[part].label if part in WIDGETS else part for part in contained.failing()],
    }


# --- Backups ---


@router.post("/backups/run", dependencies=[Depends(require_admin)])
async def run_backup_now():
    if await backup.create_backup() is None:
        return admin_error("backup-failed")
    return RedirectResponse(url=admin_url("backups"), status_code=303)
