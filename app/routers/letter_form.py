"""Reads an upload form (files, pasted text, child) into a SourceDocument
for the School inbox. Shared by Admin's "Add from Classroom" and the phone
upload page; app/upload_guard.py has already checked who is asking and
capped the body."""

import asyncio

from fastapi import Request
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.database import get_db
from app.services import extraction, imports

MAX_FORM_FIELDS = 10


async def read_letter(request: Request, sent_from: str | None = None) -> imports.SourceDocument:
    """Raises imports.UploadRejected for anything the inbox won't take."""
    # Parsed here rather than via File()/Form() params, to cap the part count.
    try:
        async with request.form(max_files=extraction.MAX_ATTACHMENTS, max_fields=MAX_FORM_FIELDS) as form:
            uploads = [
                f for f in form.getlist("files") if isinstance(f, StarletteUploadFile) and (f.filename or f.size)
            ]
            text = str(form.get("text") or "").strip()
            child_id = str(form.get("child_id") or "")
            blobs = []
            imports.check_attachment_limits(len(uploads), 0)
            for upload in uploads:
                # Read one byte past the cap, so an oversized file is refused
                # without reading all of it.
                data = await upload.read(extraction.MAX_ATTACHMENT_BYTES + 1)
                if len(data) > extraction.MAX_ATTACHMENT_BYTES:
                    raise imports.UploadRejected("import-too-big")
                blobs.append((upload.filename or "", data))
    except StarletteHTTPException:  # more parts than max_files / max_fields
        raise imports.UploadRejected("import-too-many") from None
    if not blobs and not text:
        raise imports.UploadRejected("import-empty")
    imports.check_attachment_limits(len(blobs), sum(len(d) for _, d in blobs))
    attachments = [await asyncio.to_thread(imports.prepare_attachment, name, data) for name, data in blobs]
    async with get_db() as db:
        children = {c.profile_id for c in await imports.get_children(db)}
    child_hint = int(child_id) if child_id.isdecimal() and int(child_id) in children else None
    return imports.SourceDocument(
        kind="upload" if attachments else "paste",
        source_ref=imports.content_ref(text, [data for _, data in blobs]),
        text=text[: extraction.MAX_TEXT_CHARS],
        attachments=tuple(attachments),
        subject=", ".join(name for name, _ in blobs if name) or None,
        child_hint=child_hint,
        sent_from=sent_from,
    )
