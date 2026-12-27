"""ORM models."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CampaignStatus(str, enum.Enum):
    DRAFT = "draft"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class RecipientStatus(str, enum.Enum):
    PENDING = "pending"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"


class Setting(Base):
    """Key/value store for settings editable from the UI (API key, delays...)."""

    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class BlockReason(str, enum.Enum):
    STOP = "stop"                      # replied STOP / unsubscribe
    ABUSIVE = "abusive"                # rude or vulgar reply
    NOT_INTERESTED = "not_interested"
    OTHER = "other"


class BlockedNumber(Base):
    """Numbers that must never receive a campaign message (opt-out / do-not-contact list)."""

    __tablename__ = "blocked_numbers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(32), unique=True, index=True)  # E.164
    reason: Mapped[str] = mapped_column(String(20), default=BlockReason.OTHER.value)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text, default="")
    image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    image_public_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    image_uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_filename: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(20), default=CampaignStatus.DRAFT.value)
    total: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    recipients: Mapped[list["Recipient"]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan"
    )


class Recipient(Base):
    __tablename__ = "recipients"
    __table_args__ = (Index("ix_recipient_campaign_status", "campaign_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    phone: Mapped[str] = mapped_column(String(32))  # E.164, e.g. +923001234567
    raw_phone: Mapped[str] = mapped_column(String(64), default="")
    variables: Mapped[dict] = mapped_column(JSON, default=dict)  # row data for {placeholders}
    status: Mapped[str] = mapped_column(String(20), default=RecipientStatus.PENDING.value)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    campaign: Mapped[Campaign] = relationship(back_populates="recipients")


# ---------------------------------------------------------------- study planner
class PlanStatus(str, enum.Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


class DayStatus(str, enum.Enum):
    PENDING = "pending"    # not sent yet
    SENT = "sent"
    FAILED = "failed"      # gave up after retries (can be re-sent by hand)
    SKIPPED = "skipped"    # date was before the plan started, plan was paused, or number is blocked
    MISSED = "missed"      # portal was off too long; older than the catch-up window


class StudyPlan(Base):
    """One student + one study-planner sheet. Each date of the sheet becomes a PlanDay."""

    __tablename__ = "study_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    student_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(32))          # E.164
    raw_phone: Mapped[str] = mapped_column(String(64), default="")
    send_time: Mapped[str] = mapped_column(String(5), default="07:00")      # HH:MM, local time
    reminder_time: Mapped[str] = mapped_column(String(5), default="21:00")  # HH:MM, local time
    message_template: Mapped[str] = mapped_column(Text, default="")
    reminder_template: Mapped[str] = mapped_column(Text, default="")
    catchup_template: Mapped[str] = mapped_column(Text, default="")
    task_columns: Mapped[list] = mapped_column(JSON, default=list)  # sheet columns shown in {tasks}
    source_filename: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(20), default=PlanStatus.ACTIVE.value)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # final exam date: every message ends with "paper shuru hone mein X din baqi hain"
    exam_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # the student confirmed they saved our number (WhatsApp policy: message only people who know us)
    number_saved: Mapped[bool] = mapped_column(Boolean, default=False)
    number_saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    days: Mapped[list["PlanDay"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PlanDay.day"
    )


class PlanDay(Base):
    """All the work of one date for one student: one morning message + one night reminder."""

    __tablename__ = "plan_days"
    __table_args__ = (
        UniqueConstraint("plan_id", "day", name="uq_plan_day"),   # never two messages for one date
        Index("ix_plan_day_status", "plan_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("study_plans.id", ondelete="CASCADE"))
    day: Mapped[date] = mapped_column(Date)
    rows: Mapped[list] = mapped_column(JSON, default=list)   # sheet rows of this date: [{column: value}]

    status: Mapped[str] = mapped_column(String(20), default=DayStatus.PENDING.value)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    late: Mapped[bool] = mapped_column(Boolean, default=False)   # sent later, with the "sorry" message
    message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    reminder_status: Mapped[str] = mapped_column(String(20), default=DayStatus.PENDING.value)
    reminder_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    plan: Mapped[StudyPlan] = relationship(back_populates="days")


class PlanEdit(Base):
    """v1.4: one subject-wise bulk update, with what each changed day looked like before (for undo)."""

    __tablename__ = "plan_edits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    kind: Mapped[str] = mapped_column(String(20))            # "replace" (find & replace) | "sequence"
    subject: Mapped[str] = mapped_column(String(200))
    summary: Mapped[dict] = mapped_column(JSON, default=dict)  # counts + short description for the history list
    # {"plans": {plan_id: {"name", "days": [{"day_id", "before": {...}, "after": {...}}], "created": [...]}}}
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undo_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
