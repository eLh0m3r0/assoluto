"""Order, OrderItem, OrderStatusHistory, OrderComment models.

Core of the MVP domain. Status transitions live in
`app.services.order_service`; this module is pure data definition.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import OrderStatus
from app.models.mixins import TenantMixin, TimestampMixin

_ORDER_STATUS_ENUM = Enum(
    OrderStatus,
    name="order_status",
    native_enum=False,
    length=32,
    values_callable=lambda obj: [e.value for e in obj],
)


class Order(Base, TimestampMixin, TenantMixin):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number", name="uq_orders_tenant_id_number"),
        Index("ix_orders_tenant_id_status", "tenant_id", "status"),
        Index(
            "ix_orders_tenant_id_customer_id_created_at",
            "tenant_id",
            "customer_id",
            "created_at",
        ),
        Index("ix_orders_tenant_id_assigned_to", "tenant_id", "assigned_to_user_id"),
        Index(
            "ix_orders_tenant_id_promised_delivery_at",
            "tenant_id",
            "promised_delivery_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)

    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # Human-facing serial per tenant, e.g. "2026-000001".
    number: Mapped[str] = mapped_column(String(32), nullable=False)

    title: Mapped[str] = mapped_column(String(255), nullable=False)

    status: Mapped[OrderStatus] = mapped_column(
        _ORDER_STATUS_ENUM,
        nullable=False,
        default=OrderStatus.DRAFT,
        server_default=OrderStatus.DRAFT.value,
    )

    created_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_contact_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("customer_contacts.id", ondelete="SET NULL"), nullable=True
    )

    # Staff member responsible for this order. NULL = unassigned, which is
    # a normal state (the list has an "Unassigned" filter for triage), not
    # a defect. Drives notification routing for recipients whose scope is
    # ``involved`` — see app.services.notification_service.
    assigned_to_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    requested_delivery_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    promised_delivery_at: Mapped[date | None] = mapped_column(Date, nullable=True)

    quoted_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(
        String(8), nullable=False, default="CZK", server_default="CZK"
    )

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Recorded on transition into ``OrderStatus.DELIVERED``; drives SLA
    # on-time calculations in ``app.services.sla_service``. Nullable —
    # historical or never-delivered orders stay NULL.
    delivered_at: Mapped[date | None] = mapped_column(Date, nullable=True)

    # When the order last entered QUOTED. Re-stamped on every landing on
    # QUOTED (a re-quote is a new offer); drives the "waiting for the
    # customer" queue and the quote follow-up reminder.
    quoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Idempotency marker for the quote reminder job. A reminder is due
    # only while this is NULL or older than ``quoted_at``.
    quote_reminder_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Snapshot of what was agreed, written when the order lands on
    # CONFIRMED (see ``order_service.transition_order``). ``quoted_total``
    # is a live cache re-summed on every item edit, so it cannot prove
    # which amount the customer accepted; this can.
    confirmed_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    confirmed_by_contact_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("customer_contacts.id", ondelete="SET NULL"), nullable=True
    )

    # The tenant's price note ("prices exclude VAT") as the customer saw it
    # when confirming. Empty string = there was none; NULL = confirmed
    # before this was recorded.
    confirmed_price_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "net" / "gross" at that moment (app.services.vat_settings): accounting
    # exports must not reread old amounts under a later setting.
    confirmed_price_basis: Mapped[str | None] = mapped_column(String(10), nullable=True)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Order {self.number} status={self.status.value}>"


class OrderItem(Base, TimestampMixin, TenantMixin):
    __tablename__ = "order_items"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Optional link to a catalog product (set in M4). NULL = free-text item.
    product_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)

    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    description: Mapped[str] = mapped_column(String(2000), nullable=False)

    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="ks", server_default="ks")

    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    line_total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<OrderItem #{self.position} qty={self.quantity}>"


class OrderStatusHistory(Base, TimestampMixin, TenantMixin):
    __tablename__ = "order_status_history"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    from_status: Mapped[OrderStatus | None] = mapped_column(_ORDER_STATUS_ENUM, nullable=True)
    to_status: Mapped[OrderStatus] = mapped_column(_ORDER_STATUS_ENUM, nullable=False)

    changed_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    changed_by_contact_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("customer_contacts.id", ondelete="SET NULL"), nullable=True
    )

    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class OrderComment(Base, TimestampMixin, TenantMixin):
    __tablename__ = "order_comments"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)

    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    author_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author_contact_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("customer_contacts.id", ondelete="SET NULL"), nullable=True
    )

    body: Mapped[str] = mapped_column(Text, nullable=False)

    # Internal comments are visible only to tenant staff.
    is_internal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
