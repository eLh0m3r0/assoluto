"""Attachment routes: upload (multipart), download, delete.

The current flow is multipart-server-side: the client POSTs the file
to FastAPI, which streams it to S3. This is simpler to test and
sufficient for MVP (files up to MAX_UPLOAD_SIZE_MB). Direct-to-S3
presigned uploads land in roadmap item R0 together with the queue
migration.
"""

from __future__ import annotations

from urllib.parse import quote
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import RedirectResponse, Response

from app.deps import Principal, get_db, require_login
from app.i18n import t as _t
from app.logging import get_logger
from app.security.csrf import verify_csrf
from app.services.attachment_service import (
    AttachmentError,
    AttachmentTooLarge,
    AttachmentTypeNotAllowed,
    create_attachment_row,
    delete_attachment,
    get_attachment,
    keys_still_unreferenced,
    upload_open,
)
from app.services.audit_service import actor_from_principal
from app.services.order_service import (
    ActorRef,
    OrderAccessDenied,
    OrderNotFound,
    get_order_for_principal,
    list_items,
)
from app.storage import s3 as s3_storage
from app.tasks.thumbnail_tasks import generate_thumbnail

log = get_logger("app.attachments")

router = APIRouter(prefix="/app", tags=["attachments"], dependencies=[Depends(verify_csrf)])


def _upload_size(file: UploadFile) -> int:
    """Size of the spooled upload without reading it into memory."""
    if file.size is not None:
        return file.size
    fh = file.file
    pos = fh.tell()
    fh.seek(0, 2)
    size = fh.tell()
    fh.seek(pos)
    return size


async def _visible_attachment(db, attachment_id: UUID, principal: Principal):
    """The attachment, or ``None`` when it is an internal one and the
    caller is a customer contact. The order check is separate."""
    attachment = await get_attachment(db, attachment_id)
    if attachment is not None and attachment.is_internal and not principal.is_staff:
        return None
    return attachment


def _actor(principal: Principal) -> ActorRef:
    return ActorRef(
        type=principal.type,
        id=principal.id,
        customer_id=principal.customer_id,
    )


@router.post(
    "/orders/{order_id}/attachments",
    include_in_schema=False,
)
async def upload_attachment(
    order_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    order_item_id: str = Form(""),
    is_internal: str = Form(""),
    principal: Principal = Depends(require_login),
    db=Depends(get_db),
) -> Response:
    # Read settings off request.state so tests can tweak limits on the
    # live app without juggling the lru_cache.
    settings = request.app.state.settings
    try:
        order = await get_order_for_principal(db, order_id=order_id, actor=_actor(principal))
    except (OrderNotFound, OrderAccessDenied):
        raise HTTPException(status_code=404, detail="Order not found") from None

    # Server-side enforcement of can_upload_files (round-4 audit A1).
    if not principal.is_staff:
        from sqlalchemy import select

        from app.models.customer import Customer
        from app.services.customer_permissions import OrderPermissions

        customer = (
            await db.execute(select(Customer).where(Customer.id == order.customer_id))
        ).scalar_one_or_none()
        perms = OrderPermissions.from_dict(customer.order_permissions if customer else None)
        if not perms.can_upload_files:
            raise HTTPException(
                status_code=403, detail="Uploading files is disabled for your account"
            )

    # Never read the body into RAM: Starlette has already spooled the
    # part to a temp file (in memory only up to 1 MB) and recorded its
    # size, so the limit is checked against that number and the bytes go
    # to S3 straight from the spool. The pure-ASGI ``BodySizeLimitMiddleware``
    # rejects anything far above the limit before multipart parsing even
    # starts (audit BE-17 / SEC-3).
    # A browser form submit gets a flash on the order page instead of raw
    # JSON (W1-5 / W2-3); API and HTMX callers keep the status codes.
    wants_page = "text/html" in request.headers.get("accept", "")
    max_mb = max(1, settings.max_upload_size_bytes // (1024 * 1024))

    def _refuse(status_code: int, detail: str, message: str) -> Response:
        if wants_page:
            return RedirectResponse(
                url=f"/app/orders/{order.id}?error={quote(message)}", status_code=303
            )
        raise HTTPException(status_code=status_code, detail=detail)

    if not upload_open(order, is_staff=principal.is_staff):
        if principal.is_staff:
            message = _t(request, "Files cannot be added to a cancelled order.")
        else:
            message = _t(
                request,
                "Files can be added only while the order is a draft. "
                "Send the supplier a comment if something changed.",
            )
        return _refuse(409, "Uploads are closed for this order", message)

    size_bytes = _upload_size(file)
    if size_bytes <= 0:
        return _refuse(400, "Empty file", _t(request, "The file is empty."))
    if size_bytes > settings.max_upload_size_bytes:
        return _refuse(
            413,
            f"file exceeds max size of {settings.max_upload_size_bytes} bytes",
            _t(request, "The file is larger than {mb} MB.").format(mb=max_mb),
        )

    # Public demo (E3): images / PDF only, 2 MB, 20 new files a day.
    # No-op on every other tenant.
    from app.demo.guard import demo_upload_refusal

    refusal = await demo_upload_refusal(
        request,
        db,
        content_type=file.content_type or "",
        size_bytes=size_bytes,
        fileobj=file.file,
    )
    if refusal is not None:
        return RedirectResponse(
            url=f"/app/orders/{order.id}?error={quote(refusal)}", status_code=303
        )

    item_uuid: UUID | None = None
    if order_item_id:
        try:
            item_uuid = UUID(order_item_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid order_item_id") from None
        if item_uuid not in {i.id for i in await list_items(db, order.id)}:
            return _refuse(400, "Unknown item", _t(request, "The file could not be uploaded."))

    tenant = request.state.tenant
    try:
        attachment = await create_attachment_row(
            db,
            tenant=tenant,
            order=order,
            filename=file.filename or "upload.bin",
            content_type=file.content_type or "application/octet-stream",
            size_bytes=size_bytes,
            max_size_bytes=settings.max_upload_size_bytes,
            order_item_id=item_uuid,
            uploaded_by_user_id=principal.id if principal.is_staff else None,
            uploaded_by_contact_id=principal.id if not principal.is_staff else None,
            is_internal=principal.is_staff and bool(is_internal),
            audit_actor=actor_from_principal(principal),
        )
    except AttachmentTooLarge as exc:
        return _refuse(
            413, str(exc), _t(request, "The file is larger than {mb} MB.").format(mb=max_mb)
        )
    except AttachmentTypeNotAllowed as exc:
        return _refuse(
            400,
            str(exc),
            _t(
                request,
                "This file type cannot be uploaded. Allowed: PDF, images (PNG, JPEG, WebP, "
                "HEIC, TIFF), CAD files, XLSX, DOCX, CSV, TXT and ZIP. Save older XLS and DOC "
                "files as XLSX or DOCX.",
            ),
        )
    except AttachmentError as exc:
        return _refuse(400, str(exc), _t(request, "The file could not be uploaded."))

    # Off the event loop: a blocking PUT here used to freeze every tenant
    # for the length of the upload. If S3 fails, raising rolls the row
    # back with the request transaction, so no row points at nothing.
    try:
        await s3_storage.upload_fileobj_async(
            attachment.storage_key, file.file, content_type=attachment.content_type
        )
    except Exception as exc:
        # Roll the row back so nothing points at an object that isn't
        # there, and tell the uploader instead of a bare 500.
        log.error(
            "attachment.s3_upload_failed",
            order_id=str(order.id),
            error_class=type(exc).__name__,
        )
        order_ref = order.id
        await db.rollback()
        error = quote(_t(request, "The file could not be stored. Please try again."))
        return RedirectResponse(url=f"/app/orders/{order_ref}?error={error}", status_code=303)

    # Snapshot IDs before committing — after commit the ORM instance may be
    # expired and touching it would fire a fresh query.
    att_id = attachment.id
    tenant_id = tenant.id

    # Notify the other side. In a job shop this is the single most
    # valuable notification there is — a revised drawing nobody sees is
    # scrap metal — and it used to send nothing at all. Built before the
    # commit so the queries still run under RLS in this session.
    from app.services.notification_service import build_order_attachment
    from app.urls import tenant_base_url

    # A staff upload mails the customer side only, so an internal file has
    # nobody to announce it to.
    internal = attachment.is_internal
    notifications = (
        []
        if internal
        else await build_order_attachment(
            db,
            tenant=tenant,
            order=order,
            uploader_email=principal.email,
            uploader_name=principal.full_name,
            uploader_is_staff=principal.is_staff,
            filename=attachment.filename,
            base_url=tenant_base_url(settings, tenant),
            settings=settings,
        )
    )

    # IMPORTANT: commit BEFORE registering the background task. FastAPI runs
    # background tasks inside `await response(send)`, which executes before
    # the request-scoped dependency stack (and therefore `get_db`'s cleanup)
    # has a chance to commit. Without this explicit commit, the background
    # task opens a new connection and sees no row yet.
    await db.commit()

    background_tasks.add_task(generate_thumbnail, att_id, tenant_id)

    if notifications:
        from app.tasks.email_tasks import send_order_notifications

        background_tasks.add_task(
            send_order_notifications, request.app.state.email_sender, notifications
        )

    if internal:
        notice = quote(_t(request, "Internal file uploaded. The client does not see it."))
    else:
        notice = quote(_t(request, "Attachment uploaded."))
    return RedirectResponse(url=f"/app/orders/{order.id}?notice={notice}", status_code=303)


@router.get("/attachments/{attachment_id}/download")
async def download_attachment(
    attachment_id: UUID,
    request: Request,
    principal: Principal = Depends(require_login),
    db=Depends(get_db),
) -> Response:
    attachment = await _visible_attachment(db, attachment_id, principal)
    if attachment is None:
        raise HTTPException(status_code=404, detail="Attachment not found")

    try:
        await get_order_for_principal(db, order_id=attachment.order_id, actor=_actor(principal))
    except (OrderNotFound, OrderAccessDenied):
        raise HTTPException(status_code=404, detail="Attachment not found") from None

    # Force-download via Content-Disposition so a user-uploaded HTML
    # file cannot render inline in the browser (session-less XSS via
    # the S3 origin). Inline image previews use the thumbnail endpoint,
    # which serves our own server-generated JPG, not the raw upload.
    url = s3_storage.generate_presigned_get(
        attachment.storage_key,
        download_filename=attachment.filename or "attachment",
    )
    return RedirectResponse(url=url, status_code=302)


@router.get("/attachments/{attachment_id}/thumbnail")
async def thumbnail_redirect(
    attachment_id: UUID,
    request: Request,
    principal: Principal = Depends(require_login),
    db=Depends(get_db),
) -> Response:
    attachment = await _visible_attachment(db, attachment_id, principal)
    if attachment is None or attachment.thumbnail_key is None:
        raise HTTPException(status_code=404, detail="No thumbnail")
    try:
        await get_order_for_principal(db, order_id=attachment.order_id, actor=_actor(principal))
    except (OrderNotFound, OrderAccessDenied):
        raise HTTPException(status_code=404, detail="No thumbnail") from None

    # Served from our own origin instead of a 302 to a presigned S3 URL:
    # the CSP is ``img-src 'self' data:``, so the browser refused the
    # redirected image and no thumbnail ever rendered (2026-10 E2E).
    # Thumbnails are small JPEGs (~400 px), so proxying them is cheap and
    # keeps the storage endpoint out of the page.
    # W2-4: ``private, no-cache`` + ETag — the browser must revalidate on
    # every view (so access is re-checked above and nothing is shown
    # after logout from cache without a round-trip), but an unchanged
    # preview costs a 304 instead of an S3 download through the app.
    import hashlib

    etag = '"' + hashlib.sha256(attachment.thumbnail_key.encode()).hexdigest()[:32] + '"'
    cache_headers = {"Cache-Control": "private, no-cache", "ETag": etag}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=cache_headers)
    try:
        data = await s3_storage.download_bytes_async(attachment.thumbnail_key)
    except Exception:
        log.warning("attachment.thumbnail_fetch_failed", attachment_id=str(attachment_id))
        raise HTTPException(status_code=404, detail="No thumbnail") from None
    return Response(content=data, media_type="image/jpeg", headers=cache_headers)


@router.post("/attachments/{attachment_id}/delete")
async def delete_attachment_route(
    attachment_id: UUID,
    request: Request,
    principal: Principal = Depends(require_login),
    db=Depends(get_db),
) -> Response:
    attachment = await _visible_attachment(db, attachment_id, principal)
    if attachment is None:
        raise HTTPException(status_code=404, detail="Attachment not found")

    try:
        order = await get_order_for_principal(
            db, order_id=attachment.order_id, actor=_actor(principal)
        )
    except (OrderNotFound, OrderAccessDenied):
        raise HTTPException(status_code=404, detail="Attachment not found") from None

    # Contacts can only delete their *own* uploads, and only while the
    # order is a DRAFT — a supplier's drawing is not theirs to remove
    # (LOGIC-13). Staff may delete at any stage; every deletion is
    # audited, and past confirmation the UI warns that the file was part
    # of the agreement.
    if not principal.is_staff:
        if order.status.value != "draft":
            raise HTTPException(status_code=409, detail="Attachments are locked")
        if attachment.uploaded_by_contact_id != principal.id:
            return RedirectResponse(
                url=f"/app/orders/{order.id}?error="
                + quote(_t(request, "You can only delete files you uploaded yourself.")),
                status_code=303,
            )

    storage_keys = [attachment.storage_key]
    if attachment.thumbnail_key:
        storage_keys.append(attachment.thumbnail_key)

    # Row first, then S3 (audit BE-19): the row is the source of truth.
    # Deleting the object first meant a failed row delete left a row
    # pointing at nothing; this order can at worst leave an orphaned
    # object, which the retention job's orphan sweep removes.
    await delete_attachment(
        db, attachment, order=order, audit_actor=actor_from_principal(principal)
    )
    # A stored file may back more than one row (the public demo re-arms
    # a quote with rows pointing at the seed's drawings): keep any object
    # another attachment still uses.
    storage_keys = await keys_still_unreferenced(db, storage_keys)
    await db.commit()

    try:
        if storage_keys:
            await s3_storage.delete_objects_async(storage_keys)
    except Exception:
        log.warning("attachment.s3_delete_failed", attachment_id=str(attachment_id))

    notice = quote(_t(request, "Attachment deleted."))
    return RedirectResponse(url=f"/app/orders/{order.id}?notice={notice}", status_code=303)
