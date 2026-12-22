"""
The phone upload page (assistant spec A1): a paired phone photographs a
letter and sends it to the School inbox, where a parent approves what
Claude finds. No PIN: Admin → School → Phones pairs the phone once by QR
code (app/services/phones.py), and the device token in its cookie is the
key to this page and nothing else. app/upload_guard.py checks the token
before an upload's body is read.
"""

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import appearance
from app.auth import is_https
from app.database import get_db
from app.routers.admin.common import ADMIN_ERRORS
from app.routers.letter_form import read_letter
from app.services import extraction, imports, phones
from app.services.phones import PHONE_COOKIE
from app.templating import templates

router = APIRouter(prefix="/phone")

# Browsers cap a cookie's life at 400 days; each visit to the page renews it.
COOKIE_MAX_AGE = 400 * 24 * 60 * 60

# ?error=<code> -> what the page says. Only these fixed messages are shown.
UPLOAD_ERRORS = {
    "import-empty": "Take a photo or choose a file first.",
    "import-already": "That's already in the School inbox, so it wasn't added twice.",
    **{code: ADMIN_ERRORS[code][1] for code in ("import-too-big", "import-too-many", "import-bad-type")},
    "import-pdf-pages": ADMIN_ERRORS["import-pdf-pages"][1],
}
PAIRING_ERRORS = {
    "expired": "This code has already been used or has run out. "
    "Make a new one in Admin → School → Phones, and scan that.",
    "full": f"Huddle keeps at most {phones.MAX_PHONES} phones. Remove one in Admin → School → Phones first.",
}


async def _page(request: Request, context: dict, status_code: int = 200) -> HTMLResponse:
    async with get_db() as db:
        context["appearance"] = await appearance.current_mode(db)
    response = templates.TemplateResponse(request, "phone.html", context, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"  # the children's names, or a pairing code
    return response


def _remember(response, request: Request, token: str) -> None:
    # Lax, not Strict, so the page still opens from a link or a home-screen
    # icon. Only sent to /phone; Secure only over HTTPS, like the Admin session.
    response.set_cookie(
        PHONE_COOKIE,
        token,
        max_age=COOKIE_MAX_AGE,
        path="/phone",
        httponly=True,
        samesite="lax",
        secure=is_https(request),
    )


@router.get("", response_class=HTMLResponse)
async def upload_page(request: Request, sent: str | None = None, error: str | None = None):
    token = request.cookies.get(PHONE_COOKIE)
    async with get_db() as db:
        phone = await phones.phone_for_token(db, token)
        children = await imports.get_children(db) if phone else []
    if phone is None or token is None:
        return await _page(request, {"view": "unpaired"}, 403)
    response = await _page(
        request,
        {
            "view": "upload",
            "phone": phone,
            "children": children,
            "configured": extraction.is_configured(),
            "sent": sent == "1",
            "error": UPLOAD_ERRORS.get(error or ""),
            "max_files": extraction.MAX_ATTACHMENTS,
            "max_file_bytes": extraction.MAX_ATTACHMENT_BYTES,
            "max_total_bytes": extraction.MAX_TOTAL_BYTES,
            "messages": UPLOAD_ERRORS,
        },
    )
    _remember(response, request, token)
    return response


@router.post("/upload")
async def upload(request: Request):
    async with get_db() as db:
        phone = await phones.phone_for_token(db, request.cookies.get(PHONE_COOKIE))
    if phone is None:  # upload_guard has already refused this; never rely on it alone
        return RedirectResponse(url="/phone", status_code=303)
    try:
        letter = await read_letter(request, sent_from=phone["name"])
        async with get_db() as db:
            # Again: it may have been unpaired while a slow upload came in.
            if await phones.phone_for_token(db, request.cookies.get(PHONE_COOKIE)) is None:
                return RedirectResponse(url="/phone", status_code=303)
        result = await imports.start_ingest(letter)
    except imports.UploadRejected as exc:
        return RedirectResponse(url=f"/phone?error={exc.code}", status_code=303)
    if result.already:
        return RedirectResponse(url="/phone?error=import-already", status_code=303)
    async with get_db() as db:
        await phones.note_upload(db, phone["id"])
    return RedirectResponse(url="/phone?sent=1", status_code=303)


@router.get("/pair", response_class=HTMLResponse)
async def pair_page(request: Request, code: str = ""):
    """What the QR code opens. Only the button pairs, so a phone's link
    preview can't use the code up."""
    async with get_db() as db:
        live = await phones.code_is_live(db, code)
    if not live:
        return await _page(request, {"view": "pair", "error": PAIRING_ERRORS["expired"]}, 410)
    return await _page(request, {"view": "pair", "code": code, "max_name": phones.MAX_NAME})


@router.post("/pair")
async def pair(request: Request, code: str = Form(""), name: str = Form("")):
    async with get_db() as db:
        try:
            token = await phones.pair(db, code, name, request.cookies.get(PHONE_COOKIE))
        except phones.PairingError as exc:
            return await _page(request, {"view": "pair", "error": PAIRING_ERRORS[exc.code]}, 410)
    response = RedirectResponse(url="/phone", status_code=303)
    _remember(response, request, token)
    return response
