"""Tables for the System Admin module and the business records it monitors.

The trading tables (stock, requirements, quotes, deals, orders, payments, disputes) are
created here so the admin monitors work now; the company-side modules will write to them.
Append-only (DB trigger, like audit_events): rate_history, quotes, deal_approvals, payments,
ledger_entries, commission_entries, settings_versions, master_versions.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _fk(table: str, nullable: bool = False, index: bool = True):
    return mapped_column(ForeignKey(f"{table}.id"), nullable=nullable, index=index)


# ---------------------------------------------------------------- onboarding

class SignupReview(Base):
    """Every round of a company's sign-up: submitted, approved, rejected, more info, resubmitted."""
    __tablename__ = "signup_reviews"
    id: Mapped[uuid.UUID] = _id()
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    round: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)
    checks: Mapped[dict | None] = mapped_column(JSONB)
    by_user: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = _at()


class Warehouse(Base):
    __tablename__ = "warehouses"
    id: Mapped[uuid.UUID] = _id()
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    name: Mapped[str] = mapped_column(String(120))
    gstin_last4: Mapped[str | None] = mapped_column(String(4))
    gstin_enc: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = _at()


class WarehouseUser(Base):
    __tablename__ = "warehouse_users"
    warehouse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("warehouses.id"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    assigned_at: Mapped[datetime] = _at()


class OrgItem(Base):
    """Items a company deals in (from the item master)."""
    __tablename__ = "org_items"
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), primary_key=True)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("master_records.id"), primary_key=True)


# ---------------------------------------------------------------- masters (versioned)

class MasterRecord(Base):
    """One current row per master entry. Every edit writes a MasterVersion; past deals keep snapshots.

    kind: item | category | document_type | reason | business_type | state | nbfc_criteria_field | unit | form
    """
    __tablename__ = "master_records"
    __table_args__ = (UniqueConstraint("kind", "code", name="uq_master_kind_code"),)
    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(String(32), index=True)
    code: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(160))
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=1)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = _at()
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class MasterVersion(Base):
    __tablename__ = "master_versions"
    id: Mapped[uuid.UUID] = _id()
    record_id: Mapped[uuid.UUID] = _fk("master_records")
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(160))
    data: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(String(255))
    at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- documents

class Document(Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = _id()
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    doc_type: Mapped[str] = mapped_column(String(80))       # master code (document_type)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending, approved, rejected, reupload, expired
    queue: Mapped[str] = mapped_column(String(16), default="new")       # new | reuploaded
    expiry_date: Mapped[date | None] = mapped_column(Date)
    requested_by_nbfc: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders_sent: Mapped[list | None] = mapped_column(JSONB)  # e.g. [30, 15]
    created_at: Mapped[datetime] = _at()
    updated_at: Mapped[datetime] = _at()


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    id: Mapped[uuid.UUID] = _id()
    document_id: Mapped[uuid.UUID] = _fk("documents")
    version: Mapped[int] = mapped_column(Integer)
    file_key: Mapped[str] = mapped_column(String(255))
    filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(80))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    scan_status: Mapped[str] = mapped_column(String(16), default="clean")
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    uploaded_at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- settings (versioned)

class SettingVersion(Base):
    """Append-only. The newest row per key is the value in force; old rows are history."""
    __tablename__ = "settings_versions"
    __table_args__ = (Index("ix_settings_key_ver", "key", "version"),)
    id: Mapped[uuid.UUID] = _id()
    key: Mapped[str] = mapped_column(String(64))
    value: Mapped[dict] = mapped_column(JSONB)  # {"v": ...}
    version: Mapped[int] = mapped_column(Integer)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str] = mapped_column(String(255))
    at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- stock & rates

class StockLine(Base):
    """One line per warehouse x item x brand. Unique index uq_stock_wh_item_brand (migration 0004)."""
    __tablename__ = "stock_lines"
    id: Mapped[uuid.UUID] = _id()
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    warehouse_id: Mapped[uuid.UUID] = _fk("warehouses")
    item_id: Mapped[uuid.UUID] = _fk("master_records")
    qty_mt: Mapped[float] = mapped_column(Numeric(12, 3))
    rate: Mapped[float] = mapped_column(Numeric(12, 2))          # ₹ per MT, mandatory
    show_price: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="live")  # live | hidden_cutoff | sold_out | pending_approval
    updated_at: Mapped[datetime] = _at()
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    brand_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("master_records.id"))
    held_mt: Mapped[float] = mapped_column(Numeric(12, 3), default=0)
    rate_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    qty_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)


class WarehouseService(Base):
    __tablename__ = "warehouse_services"
    warehouse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("warehouses.id"), primary_key=True)
    service: Mapped[str] = mapped_column(String(12), primary_key=True)  # loading | transport | unloading
    mode: Mapped[str] = mapped_column(String(12))                      # free | per_mt | on_request | not_offered
    rate: Mapped[float | None] = mapped_column(Numeric(12, 2))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = _at()


class RateHistory(Base):
    __tablename__ = "rate_history"
    __table_args__ = (Index("ix_rate_item_time", "item_id", "recorded_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stock_line_id: Mapped[uuid.UUID] = _fk("stock_lines")
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    city: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(60))
    rate: Mapped[float] = mapped_column(Numeric(12, 2))
    qty_mt: Mapped[float] = mapped_column(Numeric(12, 3))
    show_price: Mapped[bool] = mapped_column(Boolean)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    how: Mapped[str | None] = mapped_column(String(16))     # new | manual | bulk | approval
    batch: Mapped[str | None] = mapped_column(String(20))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class ProductChange(Base):
    """Stockist admin changes waiting for the Stockist owner's approval."""
    __tablename__ = "product_changes"
    id: Mapped[uuid.UUID] = _id()
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    warehouse_id: Mapped[uuid.UUID] = _fk("warehouses")
    item_id: Mapped[uuid.UUID] = _fk("master_records")
    change: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    submitted_at: Mapped[datetime] = _at()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(16), default="update")  # new_line | update | sold_out
    stock_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stock_lines.id"))
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reject_reason: Mapped[str | None] = mapped_column(String(255))
    batch: Mapped[str | None] = mapped_column(String(20))


# ---------------------------------------------------------------- requirements & negotiation

class Enquiry(Base):
    """A buyer's enquiry (cart): header + draft lines. On submit each line becomes a Requirement."""
    __tablename__ = "enquiries"
    id: Mapped[uuid.UUID] = _id()
    enquiry_no: Mapped[str] = mapped_column(String(20), unique=True)
    buyer_org_id: Mapped[uuid.UUID] = _fk("organisations")
    kind: Mapped[str] = mapped_column(String(10), default="post")  # post | direct
    target_org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"))
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft | submitted | closed
    delivery_warehouse_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("warehouses.id"))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(80))
    state: Mapped[str | None] = mapped_column(String(60))
    required_by: Mapped[date | None] = mapped_column(Date)
    open_hours: Mapped[int | None] = mapped_column(Integer)
    services_wanted: Mapped[list | None] = mapped_column(JSONB)
    lines: Mapped[list | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _at()
    updated_at: Mapped[datetime] = _at()
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(String(255))
    version: Mapped[int] = mapped_column(Integer, default=1)


class Requirement(Base):
    __tablename__ = "requirements"
    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = mapped_column(String(20), unique=True)
    buyer_org_id: Mapped[uuid.UUID] = _fk("organisations")
    kind: Mapped[str] = mapped_column(String(10))  # post | direct
    target_org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"))
    item_id: Mapped[uuid.UUID] = _fk("master_records")
    qty_mt: Mapped[float] = mapped_column(Numeric(12, 3))
    city: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(60))
    required_by: Mapped[date | None] = mapped_column(Date)
    open_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed | expired | converted
    notified_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _at()
    enquiry_no: Mapped[str | None] = mapped_column(String(20), index=True)
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    spec: Mapped[dict | None] = mapped_column(JSONB)               # snapshot of the buyer's specification
    manufacturer_rule: Mapped[dict | None] = mapped_column(JSONB)  # {"mode": any|preferred|exclude|only, "brands": [ids]}
    services_wanted: Mapped[list | None] = mapped_column(JSONB)    # ["loading", "transport", "unloading"]
    address: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    enquiry_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("enquiries.id"), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(String(255))
    qty_unit: Mapped[str] = mapped_column(String(4), default="MT")


class Quote(Base):
    """Append-only negotiation log: quote, counter, accept, decline."""
    __tablename__ = "quotes"
    id: Mapped[uuid.UUID] = _id()
    requirement_id: Mapped[uuid.UUID] = _fk("requirements")
    stockist_org_id: Mapped[uuid.UUID] = _fk("organisations")
    buyer_org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    side: Mapped[str] = mapped_column(String(10))     # stockist | buyer
    action: Mapped[str] = mapped_column(String(10))   # quote | counter | accept | decline
    rate: Mapped[float | None] = mapped_column(Numeric(12, 2))
    qty_mt: Mapped[float | None] = mapped_column(Numeric(12, 3))
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    terms: Mapped[str | None] = mapped_column(String(255))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _at()
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    stock_line_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    services: Mapped[dict | None] = mapped_column(JSONB)   # {"loading": {"mode": "per_mt", "rate": 150}, ...}
    quoted_incl_gst: Mapped[float | None] = mapped_column(Numeric(12, 2))
    credit_days: Mapped[int | None] = mapped_column(Integer)
    pay_terms: Mapped[str | None] = mapped_column(String(12))  # advance | on_delivery | credit


# ---------------------------------------------------------------- deals & orders

class Deal(Base):
    __tablename__ = "deals"
    id: Mapped[uuid.UUID] = _id()
    deal_no: Mapped[str] = mapped_column(String(24), unique=True)
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("requirements.id"))
    stockist_org_id: Mapped[uuid.UUID] = _fk("organisations")
    buyer_org_id: Mapped[uuid.UUID] = _fk("organisations")
    item_id: Mapped[uuid.UUID] = _fk("master_records")
    qty_mt: Mapped[float] = mapped_column(Numeric(12, 3))
    rate: Mapped[float] = mapped_column(Numeric(12, 2))
    value: Mapped[float] = mapped_column(Numeric(14, 2))
    source: Mapped[str] = mapped_column(String(16))  # negotiation | shown_price
    snapshot: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="awaiting_approval")  # awaiting_approval | approved | rejected | cancelled
    stockist_decision: Mapped[str] = mapped_column(String(12), default="pending")
    buyer_decision: Mapped[str] = mapped_column(String(12), default="pending")
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0)
    last_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agreed_at: Mapped[datetime] = _at()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    warehouse_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    stock_line_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    held_mt: Mapped[float] = mapped_column(Numeric(12, 3), default=0)
    services: Mapped[dict | None] = mapped_column(JSONB)
    payment_mode: Mapped[str] = mapped_column(String(8), default="nbfc", server_default="nbfc")  # nbfc | self
    pay_terms: Mapped[str | None] = mapped_column(String(12))     # self only: advance | on_delivery | credit
    credit_days: Mapped[int | None] = mapped_column(Integer)


class DealApproval(Base):
    """Append-only. Records approver and role at decision time; escalation is marked."""
    __tablename__ = "deal_approvals"
    id: Mapped[uuid.UUID] = _id()
    deal_id: Mapped[uuid.UUID] = _fk("deals")
    side: Mapped[str] = mapped_column(String(10))
    decision: Mapped[str] = mapped_column(String(10))  # approved | rejected
    by_user: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    role_snapshot: Mapped[str | None] = mapped_column(String(80))
    by_escalation: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(String(255))
    at: Mapped[datetime] = _at()


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = _id()
    order_no: Mapped[str] = mapped_column(String(24), unique=True)
    deal_id: Mapped[uuid.UUID] = _fk("deals")
    stockist_org_id: Mapped[uuid.UUID] = _fk("organisations")
    buyer_org_id: Mapped[uuid.UUID] = _fk("organisations")
    nbfc_org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"), index=True)
    value: Mapped[float] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(16), default="waiting_nbfc")
    # waiting_nbfc | on_hold | confirmed | paid | dispatched | delivered | accepted | disputed | closed | cancelled
    hold_reason: Mapped[str | None] = mapped_column(String(255))
    dispatch: Mapped[dict | None] = mapped_column(JSONB)  # vehicle, LR no., qty, photos
    delivery_window_ends: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_accepted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _at()
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_confirmed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    qty_mt: Mapped[float | None] = mapped_column(Numeric(12, 3))  # current order quantity (buyer may reduce while on hold)
    payment_mode: Mapped[str] = mapped_column(String(8), default="nbfc", server_default="nbfc")  # nbfc | self
    pay_terms: Mapped[str | None] = mapped_column(String(12))     # self only: advance | on_delivery | credit
    credit_days: Mapped[int | None] = mapped_column(Integer)
    pay_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pay_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    buyer_paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))   # buyer reported paying (self)


class Dispatch(Base):
    """Append-only (DB trigger). One row per vehicle; several rows = partial dispatch."""
    __tablename__ = "dispatches"
    __table_args__ = (UniqueConstraint("order_id", "seq", name="uq_dispatch_seq"),)
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = _fk("orders")
    seq: Mapped[int] = mapped_column(Integer)
    qty_mt: Mapped[float] = mapped_column(Numeric(12, 3))
    vehicle_no: Mapped[str] = mapped_column(String(20))
    lr_no: Mapped[str | None] = mapped_column(String(40))
    transporter: Mapped[str | None] = mapped_column(String(120))
    photos: Mapped[list | None] = mapped_column(JSONB)      # [{key, sha256, mime, name}]
    weighbridge: Mapped[dict | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(String(255))
    by_user: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = _at()


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = _fk("orders")
    attempt: Mapped[int] = mapped_column(Integer)
    amount: Mapped[float] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(12))  # success | failed | pending
    reference: Mapped[str | None] = mapped_column(String(80))
    error: Mapped[str | None] = mapped_column(String(255))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    at: Mapped[datetime] = _at()
    source: Mapped[str] = mapped_column(String(10), default="nbfc", server_default="nbfc")  # nbfc | buyer | stockist (who reported it)
    reported_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    proof: Mapped[dict | None] = mapped_column(JSONB)
    paid_on: Mapped[date | None] = mapped_column(Date)


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = _fk("orders")
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    entry: Mapped[str] = mapped_column(String(40))   # nbfc_disbursement, commission, refund, ...
    direction: Mapped[str] = mapped_column(String(2))  # dr | cr
    amount: Mapped[float] = mapped_column(Numeric(14, 2))
    note: Mapped[str | None] = mapped_column(String(255))
    at: Mapped[datetime] = _at()


class Cancellation(Base):
    __tablename__ = "cancellations"
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = _fk("orders")
    requested_side: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(String(120))
    stockist_agreed: Mapped[bool] = mapped_column(Boolean, default=False)
    buyer_agreed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | done | refused
    at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- disputes

class Dispute(Base):
    __tablename__ = "disputes"
    id: Mapped[uuid.UUID] = _id()
    dispute_no: Mapped[str] = mapped_column(String(24), unique=True)
    order_id: Mapped[uuid.UUID] = _fk("orders")
    kind: Mapped[str] = mapped_column(String(16))  # partial | damaged | wrong_item | other
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | info_requested | decided
    description: Mapped[str] = mapped_column(Text)
    raised_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    raised_at: Mapped[datetime] = _at()
    decision: Mapped[str | None] = mapped_column(String(10))   # replace | credit | return
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    corrects_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("disputes.id"))  # later correction = new linked record


class DisputeMessage(Base):
    __tablename__ = "dispute_messages"
    id: Mapped[uuid.UUID] = _id()
    dispute_id: Mapped[uuid.UUID] = _fk("disputes")
    side: Mapped[str] = mapped_column(String(10))  # buyer | stockist | admin
    body: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list | None] = mapped_column(JSONB)  # [{name, kind}]
    by_user: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- credit (NBFC)

class CreditProfile(Base):
    __tablename__ = "credit_profiles"
    id: Mapped[uuid.UUID] = _id()
    buyer_org_id: Mapped[uuid.UUID] = _fk("organisations")
    nbfc_org_id: Mapped[uuid.UUID] = _fk("organisations")
    status: Mapped[str] = mapped_column(String(16))  # pending | approved | declined | suspended
    limit_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    used_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    emi_status: Mapped[str | None] = mapped_column(String(40))
    updated_at: Mapped[datetime] = _at()


class EmiInstallment(Base):
    """EMI schedule per order. Set up by the NBFC after delivery is accepted; buyers see it read-only."""
    __tablename__ = "emi_installments"
    __table_args__ = (UniqueConstraint("order_id", "seq", name="uq_emi_order_seq"),)
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = _fk("orders")
    buyer_org_id: Mapped[uuid.UUID] = _fk("organisations")
    nbfc_org_id: Mapped[uuid.UUID] = _fk("organisations")
    seq: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[float] = mapped_column(Numeric(14, 2))
    principal: Mapped[float | None] = mapped_column(Numeric(14, 2))
    interest: Mapped[float | None] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(10), default="due")  # due | paid | overdue
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NbfcCriteria(Base):
    __tablename__ = "nbfc_criteria"
    nbfc_org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- commission

class CommissionRule(Base):
    """Effective-dated. Every option the owner still has to decide (C1–C6) is a field here."""
    __tablename__ = "commission_rules"
    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(String(120))
    payer: Mapped[str] = mapped_column(String(10))       # C1: stockist | buyer | both
    buyer_share_pct: Mapped[float] = mapped_column(Numeric(5, 2), default=50)  # when payer = both
    rate_type: Mapped[str] = mapped_column(String(10))   # C2: percent | fixed
    rate: Mapped[float] = mapped_column(Numeric(12, 4))  # % of deal value, or ₹ per deal
    category_overrides: Mapped[dict | None] = mapped_column(JSONB)  # {"category code": rate}
    company_overrides: Mapped[dict | None] = mapped_column(JSONB)   # {"org id": rate}
    trigger: Mapped[str] = mapped_column(String(20))     # C3: order_confirmed | delivery_accepted
    collection: Mapped[str] = mapped_column(String(16))  # C4: deduct_nbfc | invoice_monthly
    refund_on_cancel: Mapped[bool] = mapped_column(Boolean, default=True)   # C5
    refund_on_return: Mapped[bool] = mapped_column(Boolean, default=True)   # C5
    gst_invoice: Mapped[bool] = mapped_column(Boolean, default=True)        # C6
    gst_rate: Mapped[float] = mapped_column(Numeric(5, 2), default=18)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | retired
    reason: Mapped[str] = mapped_column(String(255))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _at()


class CommissionEntry(Base):
    __tablename__ = "commission_entries"
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = _fk("orders")
    deal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    payer_org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    rule_id: Mapped[uuid.UUID] = _fk("commission_rules")
    kind: Mapped[str] = mapped_column(String(10))     # earned | reversal
    base: Mapped[float] = mapped_column(Numeric(14, 2))
    rate_used: Mapped[float] = mapped_column(Numeric(12, 4))
    amount: Mapped[float] = mapped_column(Numeric(14, 2))
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    collected: Mapped[bool] = mapped_column(Boolean, default=False)
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = _at()


class CommissionInvoice(Base):
    __tablename__ = "commission_invoices"
    id: Mapped[uuid.UUID] = _id()
    invoice_no: Mapped[str] = mapped_column(String(24), unique=True)
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    amount: Mapped[float] = mapped_column(Numeric(14, 2))
    gst_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(12), default="issued")  # issued | collected
    issued_at: Mapped[datetime] = _at()
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_ref: Mapped[str | None] = mapped_column(String(80))


# ---------------------------------------------------------------- access requests & inbox

class AccessChangeRequest(Base):
    """Money / privileged access changes wait here for a second Super admin (O5)."""
    __tablename__ = "access_change_requests"
    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(String(24))  # role_cell | user_override | officer_rights | add_super_admin | role_channel
    summary: Mapped[str] = mapped_column(String(255))
    change: Mapped[dict] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | approved | rejected
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    requested_at: Mapped[datetime] = _at()
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(255))


class InboxItem(Base):
    """In-app notifications (bell). Also used for alerts to all Super admins."""
    __tablename__ = "inbox"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = _fk("users")
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _at()
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- notifications

class NotificationTemplate(Base):
    __tablename__ = "notification_templates"
    __table_args__ = (UniqueConstraint("event", "channel", name="uq_tpl_event_channel"),)
    id: Mapped[uuid.UUID] = _id()
    event: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(12))  # whatsapp | push | email | sms | in_app
    title: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    history: Mapped[list] = mapped_column(JSONB, default=list)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = _at()


class NotificationLog(Base):
    __tablename__ = "notification_log"
    id: Mapped[uuid.UUID] = _id()
    event: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(12))
    to_user: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    to_org: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(12))  # queued | sent | delivered | failed
    detail: Mapped[str | None] = mapped_column(String(255))
    announcement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = _at()


class Announcement(Base):
    __tablename__ = "announcements"
    id: Mapped[uuid.UUID] = _id()
    audience: Mapped[str] = mapped_column(String(16))  # all | stockists | buyers | nbfcs | selected
    org_ids: Mapped[list | None] = mapped_column(JSONB)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    channels: Mapped[list] = mapped_column(JSONB)
    recipients: Mapped[int] = mapped_column(Integer, default=0)
    sent_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sent_at: Mapped[datetime] = _at()


# ---------------------------------------------------------------- view as user

class ViewAsSession(Base):
    __tablename__ = "view_as_sessions"
    id: Mapped[uuid.UUID] = _id()
    admin_user_id: Mapped[uuid.UUID] = _fk("users")
    target_user_id: Mapped[uuid.UUID] = _fk("users")
    reason: Mapped[str] = mapped_column(String(255))
    started_at: Mapped[datetime] = _at()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pages: Mapped[list] = mapped_column(JSONB, default=list)


# ---------------------------------------------------------------- privacy

class ConsentRecord(Base):
    __tablename__ = "consent_records"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"))
    purpose: Mapped[str] = mapped_column(String(80))   # terms, privacy_policy, nbfc_lead_sharing, marketing
    text_version: Mapped[str] = mapped_column(String(20))
    given_at: Mapped[datetime] = _at()
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    channel: Mapped[str] = mapped_column(String(8), default="web")


class PrivacyRequest(Base):
    __tablename__ = "privacy_requests"
    id: Mapped[uuid.UUID] = _id()
    ref: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"))
    kind: Mapped[str] = mapped_column(String(10))  # access | correct | delete
    details: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="received")  # received | in_progress | completed | rejected
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    history: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _at()
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LegalHold(Base):
    __tablename__ = "legal_holds"
    id: Mapped[uuid.UUID] = _id()
    entity_type: Mapped[str] = mapped_column(String(24))  # organisation | user | order | deal
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    reason: Mapped[str] = mapped_column(String(255))
    placed_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    placed_at: Mapped[datetime] = _at()
    released_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_reason: Mapped[str | None] = mapped_column(String(255))


# ---------------------------------------------------------------- system health

class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = (Index("ix_job_name_started", "job", "started_at"),)
    id: Mapped[uuid.UUID] = _id()
    job: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(12))  # running | succeeded | failed
    trigger: Mapped[str] = mapped_column(String(12), default="schedule")  # schedule | manual | retry
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    result: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = _at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retry_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    alerted: Mapped[bool] = mapped_column(Boolean, default=False)  # admins told it gave up after the last attempt


class StockMovement(Base):
    """Append-only: written by the stock_lines trigger (migration 0007), never by app code."""
    __tablename__ = "stock_movements"
    id: Mapped[uuid.UUID] = _id()
    stock_line_id: Mapped[uuid.UUID] = _fk("stock_lines")
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    old_qty: Mapped[float] = mapped_column(Numeric(14, 3))
    new_qty: Mapped[float] = mapped_column(Numeric(14, 3))
    delta: Mapped[float] = mapped_column(Numeric(14, 3))
    reason: Mapped[str] = mapped_column(String(32))
    ref: Mapped[str | None] = mapped_column(String(64))
    actor: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = _at()


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    id: Mapped[uuid.UUID] = _id()
    ticket_no: Mapped[str] = mapped_column(String(16), unique=True)
    org_id: Mapped[uuid.UUID] = _fk("organisations")
    raised_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))  # question | problem | profile_change
    subject: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | waiting_company | resolved | closed
    change: Mapped[dict | None] = mapped_column(JSONB)
    change_status: Mapped[str | None] = mapped_column(String(16))  # requested | applied | declined
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _at()
    updated_at: Mapped[datetime] = _at()


class SupportMessage(Base):
    """Append-only thread of a ticket."""
    __tablename__ = "support_messages"
    id: Mapped[uuid.UUID] = _id()
    ticket_id: Mapped[uuid.UUID] = _fk("support_tickets")
    side: Mapped[str] = mapped_column(String(12))  # company | support
    by_user: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    body: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = _at()
