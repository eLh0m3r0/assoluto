"""Attachment service: key generation, DB creation, deletion."""

from __future__ import annotations

import unicodedata
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.attachment import OrderAttachment
from app.models.enums import AttachmentKind, OrderStatus
from app.models.order import Order
from app.models.tenant import Tenant
from app.services import audit_service
from app.services.audit_service import ActorInfo


class AttachmentError(Exception):
    pass


class AttachmentTooLarge(AttachmentError):
    pass


class AttachmentTypeNotAllowed(AttachmentError):
    pass


#: What may be uploaded, by file extension, and the type it is stored and
#: served with. The browser's own claim is not trusted: the same RAR used
#: to pass or fail depending on which browser sent it, and anything called
#: ``application/octet-stream`` slipped past the block list (F-LIVE-005,
#: F-BIZ-009). Legacy .xls / .doc stay out: they can carry macros.
DOCUMENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".csv": "text/csv",
    ".txt": "text/plain",
}
IMAGE_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".jpe": "image/jpeg",
    ".jfif": "image/jpeg",
    ".webp": "image/webp",
    # Stored without a preview: decoding them is attack surface we do not
    # need (see app.tasks.thumbnail_tasks).
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
ARCHIVE_TYPES: dict[str, str] = {".zip": "application/zip"}

#: CAD and machine files: opaque blobs whatever type the browser reports.
CAD_EXTENSIONS: tuple[str, ...] = (
    ".dwg", ".dxf", ".step", ".stp", ".stl", ".iges", ".igs", ".3mf", ".obj",
    ".sldprt", ".sldasm", ".slddrw", ".ipt", ".iam", ".idw", ".prt", ".asm", ".drw",
    ".catpart", ".catproduct", ".catdrawing", ".x_t", ".x_b", ".sat", ".jt", ".3dm",
    ".f3d", ".par", ".psm", ".dft", ".nc", ".cnc", ".tap", ".gcode", ".mpf",
)  # fmt: skip

_KNOWN_TYPES: dict[str, str] = {**DOCUMENT_TYPES, **IMAGE_TYPES, **ARCHIVE_TYPES}

#: The only types accepted for a file whose name has no extension at all.
_TYPES_WITHOUT_EXTENSION: frozenset[str] = frozenset(
    {"application/pdf", "image/png", "image/jpeg", "image/webp"}
)


def stored_filename(filename: str) -> str:
    """The name exactly as it will be stored and offered on download:
    basename, at most 255 characters, without trailing dots / spaces
    (Windows drops those, turning ``evil.exe.`` into ``evil.exe``) and
    without invisible or control characters anywhere (a zero-width space
    after ``.exe`` hides the extension from a naive check).
    The allow-list must judge this name, not the raw one (Fable A-4)."""
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(
        " " if unicodedata.category(ch) == "Zs" else ch
        for ch in name
        if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp")
    )
    name = name[:255].rstrip(". ")
    return name or "upload.bin"


def _extension(name: str) -> str:
    stem, dot, ext = name.lower().rpartition(".")
    return f".{ext}" if dot and stem else ""


def is_allowed_upload(content_type: str, filename: str) -> bool:
    """The upload allow-list, judged on the file name as stored.

    The browser's type only decides for a name without an extension, and
    can veto one case: something it recognises as a web page or script.
    """
    name = stored_filename(filename)
    ext = _extension(name)
    declared = (content_type or "").lower().split(";", 1)[0].strip()
    if not ext:
        return declared in _TYPES_WITHOUT_EXTENSION
    if ext in (".csv", ".txt") and declared in ("text/html", "application/xhtml+xml"):
        return False
    return ext in _KNOWN_TYPES or ext in CAD_EXTENSIONS


def stored_content_type(content_type: str, filename: str) -> str:
    """The type the file is stored with, derived from its extension."""
    ext = _extension(stored_filename(filename))
    if ext:
        return _KNOWN_TYPES.get(ext, "application/octet-stream")
    declared = (content_type or "").lower().split(";", 1)[0].strip()
    return declared if declared in _TYPES_WITHOUT_EXTENSION else "application/octet-stream"


def _detect_kind(content_type: str, filename: str) -> AttachmentKind:
    """Badge for the file list. ``content_type`` is the stored one."""
    if _extension(filename) in CAD_EXTENSIONS:
        return AttachmentKind.DRAWING
    if content_type.startswith("image/"):
        return AttachmentKind.PHOTO
    if content_type in DOCUMENT_TYPES.values():
        return AttachmentKind.DOCUMENT
    return AttachmentKind.OTHER


# ------------------------------------------------------------ who, when


def upload_open(order: Order, *, is_staff: bool) -> bool:
    """May this side add a file to ``order`` in its current status?

    Staff may at any stage except a cancelled order, e.g. a photo from
    the shop floor during production (operator decision 2026-12-12).
    Contacts only while it is a draft: a drawing slipped into an agreed
    order is one the shop may produce from by mistake. The page and the
    upload route both ask here (F-SEC-001).
    """
    if is_staff:
        return order.status != OrderStatus.CANCELLED
    return order.status == OrderStatus.DRAFT


def uploads_default_to_internal(order: Order) -> bool:
    """Pre-tick "internal" from production on (F-BIZ-003)."""
    return order.status in (
        OrderStatus.IN_PRODUCTION,
        OrderStatus.READY,
        OrderStatus.DELIVERED,
        OrderStatus.CLOSED,
    )


def build_storage_key(
    *,
    tenant: Tenant,
    order_id: UUID,
    attachment_id: UUID,
    filename: str,
) -> str:
    """Return the canonical S3 key for an attachment.

    We embed the attachment UUID to avoid filename collisions and path
    traversal (client cannot choose the key). The raw filename is only
    kept in the DB row for display and Content-Disposition headers.
    """
    safe_name = filename.rsplit("/", 1)[-1].replace("\\", "_") or "file"
    return (
        f"{tenant.storage_prefix.rstrip('/')}/orders/{order_id}/attachments/"
        f"{attachment_id}/{safe_name}"
    )


def build_thumbnail_key(*, tenant: Tenant, order_id: UUID, attachment_id: UUID) -> str:
    return f"{tenant.storage_prefix.rstrip('/')}/orders/{order_id}/thumbnails/{attachment_id}.jpg"


async def create_attachment_row(
    db: AsyncSession,
    *,
    tenant: Tenant,
    order: Order,
    filename: str,
    content_type: str,
    size_bytes: int,
    max_size_bytes: int,
    order_item_id: UUID | None = None,
    uploaded_by_user_id: UUID | None = None,
    uploaded_by_contact_id: UUID | None = None,
    is_internal: bool = False,
    audit_actor: ActorInfo | None = None,
) -> OrderAttachment:
    """Insert an OrderAttachment row BEFORE the upload occurs.

    Returns the attachment so the caller can generate the presigned URL
    and hand the key back to the client.
    """
    if size_bytes <= 0:
        raise AttachmentError("size_bytes must be positive")
    if size_bytes > max_size_bytes:
        raise AttachmentTooLarge(f"file exceeds max size of {max_size_bytes} bytes")

    if not is_allowed_upload(content_type, filename):
        raise AttachmentTypeNotAllowed(
            f"{stored_filename(filename)!r} is not an accepted file type"
        )

    # Plan storage quota — 2 GB on Starter, 20 GB on Pro, unlimited on
    # community / Enterprise. Ceil to the next full MB so a 512-byte
    # file still counts as 1 MB of pressure (cheap safety margin).
    from app.platform.usage import ensure_within_limit

    size_mb = max(1, (size_bytes + 1024 * 1024 - 1) // (1024 * 1024))
    # A customer contact's upload is never bounced on the supplier's plan
    # (LOGIC-3): accepted, and the tenant admins are e-mailed instead.
    await ensure_within_limit(
        db,
        tenant_id=tenant.id,
        metric="storage_mb",
        delta=size_mb,
        soft=uploaded_by_contact_id is not None,
    )

    file_type = stored_content_type(content_type, filename)
    attachment = OrderAttachment(
        id=uuid4(),
        tenant_id=tenant.id,
        order_id=order.id,
        order_item_id=order_item_id,
        kind=_detect_kind(file_type, stored_filename(filename)),
        filename=stored_filename(filename),
        content_type=file_type,
        size_bytes=size_bytes,
        storage_key="",  # set below once id is fixed
        uploaded_by_user_id=uploaded_by_user_id,
        uploaded_by_contact_id=uploaded_by_contact_id,
        is_internal=is_internal and uploaded_by_contact_id is None,
    )
    attachment.storage_key = build_storage_key(
        tenant=tenant,
        order_id=order.id,
        attachment_id=attachment.id,
        filename=attachment.filename,
    )
    db.add(attachment)
    await db.flush()

    # Audit row — see commit 3caefe3 for the auth.login pattern.
    # Skip silently if no actor (system-driven uploads aren't a thing
    # today, but the parameter is optional for forward-compat).
    if audit_actor is not None:
        await audit_service.record(
            db,
            action="attachment.upload",
            entity_type="attachment",
            entity_id=attachment.id,
            entity_label=attachment.filename,
            actor=audit_actor,
            after={
                "order_id": str(order.id),
                "size_bytes": size_bytes,
                "content_type": file_type,
                **({"is_internal": True} if attachment.is_internal else {}),
            },
        )
    return attachment


async def list_for_order(
    db: AsyncSession, order_id: UUID, *, include_internal: bool
) -> list[OrderAttachment]:
    stmt = (
        select(OrderAttachment)
        .where(OrderAttachment.order_id == order_id)
        .order_by(OrderAttachment.created_at)
    )
    if not include_internal:
        stmt = stmt.where(OrderAttachment.is_internal.is_(False))
    return list((await db.execute(stmt)).scalars().all())


async def get_attachment(db: AsyncSession, attachment_id: UUID) -> OrderAttachment | None:
    return (
        await db.execute(select(OrderAttachment).where(OrderAttachment.id == attachment_id))
    ).scalar_one_or_none()


async def keys_still_unreferenced(db: AsyncSession, keys: list[str]) -> list[str]:
    """``keys`` minus those another attachment row still stores or thumbnails.

    Call after deleting a row and before removing its objects: a file can
    back more than one row (the public demo's re-armed quote reuses the
    seed's drawings), and deleting it would break the other one.
    """
    if not keys:
        return []
    used = (
        await db.execute(
            select(OrderAttachment.storage_key, OrderAttachment.thumbnail_key).where(
                (OrderAttachment.storage_key.in_(keys)) | (OrderAttachment.thumbnail_key.in_(keys))
            )
        )
    ).all()
    referenced = {k for row in used for k in row if k}
    return [k for k in keys if k not in referenced]


async def delete_attachment(
    db: AsyncSession,
    attachment: OrderAttachment,
    *,
    order=None,
    audit_actor=None,
) -> None:
    """Delete the row and record who removed which file (LOGIC-13).

    In a job shop the drawing *is* the specification; an unaudited
    delete left no trace of which file existed when the order was
    agreed. The audit row keeps the filename, size, uploader and the
    order status at the moment of deletion.
    """
    from app.services import audit_service
    from app.services.audit_service import SYSTEM_ACTOR

    snapshot = {
        "attachment_id": str(attachment.id),
        "filename": attachment.filename,
        "size_bytes": attachment.size_bytes,
        "content_type": attachment.content_type,
        "uploaded_by_user_id": (
            str(attachment.uploaded_by_user_id) if attachment.uploaded_by_user_id else None
        ),
        "uploaded_by_contact_id": (
            str(attachment.uploaded_by_contact_id) if attachment.uploaded_by_contact_id else None
        ),
        "order_status": order.status.value if order is not None else None,
    }
    if attachment.is_internal:
        snapshot["is_internal"] = True
    await db.delete(attachment)
    await db.flush()
    await audit_service.record(
        db,
        action="attachment.deleted",
        # The customer's activity feed shows events of type "order"; an
        # internal file must not surface there even when it is deleted.
        entity_type="attachment" if attachment.is_internal else "order",
        entity_id=attachment.id if attachment.is_internal else attachment.order_id,
        entity_label=order.number if order is not None else str(attachment.order_id),
        actor=audit_actor or SYSTEM_ACTOR,
        before=snapshot,
        tenant_id=attachment.tenant_id,
    )
