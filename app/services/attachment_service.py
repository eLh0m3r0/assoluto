"""Attachment service: key generation, DB creation, deletion."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.attachment import OrderAttachment
from app.models.enums import AttachmentKind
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


ALLOWED_CONTENT_TYPES: set[str] = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
    # CAD formats — stored as opaque blobs, no thumbnail generation.
    "application/acad",
    "image/vnd.dwg",
    "application/dxf",
    "image/vnd.dxf",
    "application/octet-stream",  # fallback for DWG/DXF uploads
    # 3D CAD (STEP / STL / IGES) — promised on the website; browsers and
    # operating systems report them under many names (W2-3).
    "model/step",
    "model/stl",
    "model/iges",
    "application/step",
    "application/sla",
    "application/vnd.ms-pki.stl",
    "application/iges",
    # Bills of materials and specifications (Fable PLAN_REVIEW #11):
    # macro-free Office formats only; .xlsm / .docm stay blocked below.
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    # ZIP archives (operator decision 2026-12-12): a drawing set is often
    # sent as one archive. Browsers report it under several names.
    "application/zip",
    "application/x-zip-compressed",
    "application/x-zip",
}

#: CAD files are accepted by extension whatever MIME type the browser
#: reports for them (Windows calls ``.stl`` ``application/vnd.ms-pki.stl``,
#: some browsers send nothing at all).
CAD_EXTENSIONS: tuple[str, ...] = (".dwg", ".dxf", ".step", ".stp", ".stl", ".iges", ".igs")

#: Accepted by extension like the CAD files above (some browsers send a
#: ZIP with no MIME type or an unlisted one).
ARCHIVE_EXTENSIONS: tuple[str, ...] = (".zip",)

#: Never accepted, even as ``application/octet-stream``: executables,
#: scripts, browser-renderable markup and macro-enabled Office files. The
#: forced ``Content-Disposition: attachment`` on download makes them inert
#: in the portal itself, but the portal must not become a trusted channel
#: for handing them to the supplier (W2-3 / Fable SEC-1).
BLOCKED_EXTENSIONS: tuple[str, ...] = (
    ".exe", ".msi", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".psm1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".jar", ".lnk",
    ".reg", ".dll", ".sh", ".app", ".html", ".htm", ".xhtml", ".svg",
    ".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".iso", ".img",
    ".xlsb", ".xlam", ".xla", ".ppam", ".potm", ".sldm", ".xll", ".mht",
    ".mhtml", ".url", ".scf", ".cpl", ".msc", ".chm", ".gadget", ".appx",
    ".msix", ".vb", ".ws", ".psc1", ".ps1xml", ".vhd", ".vhdx", ".dmg", ".pkg",
)  # fmt: skip


def stored_filename(filename: str) -> str:
    """The name exactly as it will be stored and offered on download:
    basename, at most 255 characters, without trailing dots / spaces
    (Windows drops those, turning ``evil.exe.`` into ``evil.exe``).
    The allow-list must judge this name, not the raw one (Fable A-4)."""
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1][:255]
    return name.rstrip(". ") or "upload.bin"


def is_allowed_upload(content_type: str, filename: str) -> bool:
    """The upload allow-list: a known MIME type or a CAD extension, and
    never a blocked extension."""
    name = stored_filename(filename).lower()
    if name.endswith(BLOCKED_EXTENSIONS):
        return False
    normalized_ct = (content_type or "application/octet-stream").lower().strip()
    return normalized_ct in ALLOWED_CONTENT_TYPES or name.endswith(
        CAD_EXTENSIONS + ARCHIVE_EXTENSIONS
    )


def stored_content_type(content_type: str) -> str:
    """Keep the client's MIME only when it is on the allow-list; a file
    accepted for its CAD extension is stored as an opaque blob (an
    ``evil.dxf`` declared as ``text/html`` must not keep that type)."""
    normalized_ct = (content_type or "application/octet-stream").lower().strip()
    return normalized_ct if normalized_ct in ALLOWED_CONTENT_TYPES else "application/octet-stream"


def _detect_kind(content_type: str, filename: str) -> AttachmentKind:
    name = filename.lower()
    if content_type.startswith("image/"):
        return AttachmentKind.PHOTO
    if name.endswith((".dwg", ".dxf", ".step", ".stp", ".stl", ".iges", ".igs")):
        return AttachmentKind.DRAWING
    if content_type == "application/pdf":
        return AttachmentKind.DOCUMENT
    return AttachmentKind.OTHER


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

    # Reject anything that isn't an allowed MIME — this both enforces the
    # whitelist defined above and prevents arbitrary uploads (executables,
    # archives, scripts) from landing in S3 and counting against plan
    # storage. Browsers can lie about the type, so this is defense-in-depth
    # alongside the forced ``Content-Disposition: attachment`` on download.
    normalized_ct = (content_type or "application/octet-stream").lower().strip()
    if not is_allowed_upload(normalized_ct, filename):
        raise AttachmentTypeNotAllowed(
            f"content type {normalized_ct!r} is not allowed; "
            f"accepted: PDF, PNG/JPEG/WebP images, DWG/DXF/STEP/STL/IGES drawings, XLSX/DOCX, ZIP"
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

    attachment = OrderAttachment(
        id=uuid4(),
        tenant_id=tenant.id,
        order_id=order.id,
        order_item_id=order_item_id,
        kind=_detect_kind(content_type, filename),
        filename=stored_filename(filename),
        content_type=stored_content_type(content_type),
        size_bytes=size_bytes,
        storage_key="",  # set below once id is fixed
        uploaded_by_user_id=uploaded_by_user_id,
        uploaded_by_contact_id=uploaded_by_contact_id,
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
                "content_type": normalized_ct,
            },
        )
    return attachment


async def list_for_order(db: AsyncSession, order_id: UUID) -> list[OrderAttachment]:
    result = await db.execute(
        select(OrderAttachment)
        .where(OrderAttachment.order_id == order_id)
        .order_by(OrderAttachment.created_at)
    )
    return list(result.scalars().all())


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
    await db.delete(attachment)
    await db.flush()
    await audit_service.record(
        db,
        action="attachment.deleted",
        entity_type="order",
        entity_id=attachment.order_id,
        entity_label=order.number if order is not None else str(attachment.order_id),
        actor=audit_actor or SYSTEM_ACTOR,
        before=snapshot,
        tenant_id=attachment.tenant_id,
    )
