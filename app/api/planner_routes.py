"""REST API for the Study Planner tab."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.routes import ALLOWED_CONTACT_EXT, _save_upload, _upload_path
from app.config import settings
from app.db import get_db
from app.models import DayStatus, PlanDay, PlanStatus, StudyPlan
from app.services import blocklist, planner, settings_store
from app.services.contacts import ContactFileError, normalize_phone
from app.services.planner_scheduler import failed_today_query, deliver, plan_exam, scheduler
from app.services.settings_store import TIME_RE
from app.services.wasender import WasenderError, make_client

router = APIRouter(prefix="/api/planner")
PENDING, SENT, FAILED, SKIPPED, MISSED = (s.value for s in DayStatus)


# ------------------------------------------------------------------ helpers
def _sheet(upload_id: str, date_column: str | None) -> planner.PlanSheet:
    try:
        return planner.parse_plan_sheet(_upload_path(upload_id), date_column or None)
    except ContactFileError as exc:
        raise HTTPException(422, str(exc))


def _get_plan(db: Session, plan_id: int) -> StudyPlan:
    plan = db.get(StudyPlan, plan_id)
    if not plan:
        raise HTTPException(404, "Plan not found")
    return plan


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _next_message(plan: StudyPlan, days: list[PlanDay], today: date) -> dict | None:
    """What goes out next, for the plans list ('Aaj 07:00', 'Kal 21:00' ...)."""
    if plan.status != PlanStatus.ACTIVE.value:
        return None
    now_t = planner.local_now().time()
    todays = next((d for d in days if d.day == today), None)
    if todays and todays.status == SENT and todays.reminder_status == PENDING:
        return {"kind": "reminder", "date": today.isoformat(), "time": plan.reminder_time, "today": True,
                "due": now_t >= planner.parse_hhmm(plan.reminder_time)}
    pending = [d for d in days if d.status == PENDING]
    if not pending:
        return None
    first = pending[0]
    if first.day <= today:
        catchup = any(d.day < today for d in pending)
        return {"kind": "catchup" if catchup else "morning", "date": today.isoformat(), "time": plan.send_time,
                "today": True, "due": now_t >= planner.parse_hhmm(plan.send_time)}
    return {"kind": "morning", "date": first.day.isoformat(), "time": plan.send_time, "due": False,
            "today": False, "tomorrow": first.day == today + timedelta(days=1)}


def _plan_dict(db: Session, plan: StudyPlan, with_days: bool = False) -> dict:
    today = planner.local_now().date()
    days = list(db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id).order_by(PlanDay.day)))
    stats = {s.value: 0 for s in DayStatus}
    reminders = {s.value: 0 for s in DayStatus}
    for d in days:
        stats[d.status] = stats.get(d.status, 0) + 1
        reminders[d.reminder_status] = reminders.get(d.reminder_status, 0) + 1
    countable = len(days) - stats[SKIPPED]
    todays = next((d for d in days if d.day == today), None)
    data = {
        "id": plan.id, "student_name": plan.student_name, "phone": plan.phone, "raw_phone": plan.raw_phone,
        "send_time": plan.send_time, "reminder_time": plan.reminder_time, "status": plan.status,
        "message_template": plan.message_template, "reminder_template": plan.reminder_template,
        "catchup_template": plan.catchup_template, "task_columns": plan.task_columns,
        "source_filename": plan.source_filename, "last_error": plan.last_error,
        "created_at": _iso(plan.created_at),
        "total_days": len(days), "stats": stats, "reminders": reminders,
        "progress": round(100 * stats[SENT] / countable, 1) if countable else 0,
        "first_day": days[0].day.isoformat() if days else None,
        "last_day": days[-1].day.isoformat() if days else None,
        "today": {"status": todays.status, "reminder_status": todays.reminder_status} if todays else None,
        "next": _next_message(plan, days, today),
        "blocked": blocklist.is_blocked(db, plan.phone),
        "number_saved": bool(plan.number_saved), "number_saved_at": _iso(plan.number_saved_at),
        "exam_date": plan.exam_date.isoformat() if plan.exam_date else None,
        "exam": _exam_info(plan, today),
        "subjects": planner.plan_subjects(d.rows for d in days),
    }
    if with_days:
        data["days"] = [{
            "id": d.id, "date": d.day.isoformat(), "date_label": planner.fmt_date(d.day),
            "day": planner.day_name(d.day), "is_today": d.day == today, "is_past": d.day < today,
            "tasks": planner.format_tasks(d.rows, plan.task_columns or []), "row_count": len(d.rows),
            "status": d.status, "late": d.late, "attempts": d.attempts, "error": d.error,
            "sent_at": _iso(d.sent_at), "message_id": d.message_id,
            "reminder_status": d.reminder_status, "reminder_error": d.reminder_error,
            "reminder_sent_at": _iso(d.reminder_sent_at),
        } for d in days]
    return data


def _add_days(db: Session, plan: StudyPlan, sheet: planner.PlanSheet, today: date, only_from: date | None = None,
              existing: set[date] | None = None) -> int:
    """Insert one PlanDay per date. Dates before today are kept for the record but marked skipped."""
    n = 0
    for d, rows in sorted(sheet.days.items()):
        if (only_from and d < only_from) or (existing and d in existing):
            continue
        past = d < today
        db.add(PlanDay(plan_id=plan.id, day=d, rows=rows,
                       status=SKIPPED if past else PENDING, reminder_status=SKIPPED if past else PENDING,
                       error="Plan banne se pehle ki date" if past else None))
        n += 1
    return n


def _check_times(send_time: str, reminder_time: str) -> None:
    if planner.parse_hhmm(reminder_time) <= planner.parse_hhmm(send_time):
        raise HTTPException(422, "Raat ke reminder ka time subah ke message ke time ke baad hona chahiye.")


class _Times(BaseModel):
    send_time: str = "07:00"
    reminder_time: str = "21:00"

    @field_validator("send_time", "reminder_time")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        v = (v or "").strip()[:5]
        if not TIME_RE.fullmatch(v):
            raise ValueError("Time HH:MM format mein hona chahiye, maslan 07:00")
        return v


# ------------------------------------------------------------------ sheet preview / template
@router.get("/template.xlsx")
def download_template():
    content = planner.build_template_xlsx(planner.local_now().date() + timedelta(days=1))
    return StreamingResponse(
        iter([content]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="study-planner-template.xlsx"'})


@router.get("/defaults")
def defaults():
    return {"message_template": planner.DEFAULT_MESSAGE_TEMPLATE,
            "reminder_template": planner.DEFAULT_REMINDER_TEMPLATE,
            "catchup_template": planner.DEFAULT_CATCHUP_TEMPLATE,
            "placeholders": planner.PLACEHOLDER_HELP,
            "timezone": str(planner.LOCAL_TZ), "now": planner.local_now().isoformat(timespec="minutes"),
            "max_catchup_days": 7}


@router.post("/preview")
async def preview_sheet(file: UploadFile = File(...), date_column: str | None = Form(None)):
    path = await _save_upload(file, ALLOWED_CONTACT_EXT, settings.max_upload_mb)
    try:
        sheet = planner.parse_plan_sheet(path, date_column or None)
    except ContactFileError as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(422, str(exc))
    return {"upload_id": path.name, "filename": file.filename, **sheet.summary(planner.local_now().date())}


@router.post("/preview/{upload_id}")
def repreview_sheet(upload_id: str, date_column: str = Form(...)):
    return {"upload_id": upload_id, **_sheet(upload_id, date_column).summary(planner.local_now().date())}


def _exam_info(plan: StudyPlan, today: date) -> dict | None:
    exam = plan_exam(plan)
    if not exam:
        return None
    return {"days_left": exam.days_left(today), "total_days": exam.total_days(today),
            "date_label": planner.fmt_date(exam.date)}


def _check_exam(value: date | None) -> None:
    if value and value < planner.local_now().date():
        raise HTTPException(422, "Exam ki date guzar chuki hai. Aaj ya aage ki date chunein.")


def _set_saved(plan: StudyPlan, value: bool) -> None:
    if bool(plan.number_saved) != value:
        plan.number_saved = value
        plan.number_saved_at = datetime.now(timezone.utc) if value else None


class RenderIn(BaseModel):
    upload_id: str | None = None
    plan_id: int | None = None
    date_column: str | None = None
    student_name: str = ""
    exam_date: date | None = None
    message_template: str = ""
    reminder_template: str = ""
    catchup_template: str = ""


@router.post("/render")
def render_preview(body: RenderIn, db: Session = Depends(get_db)):
    """The three messages exactly as the student will get them, for the live preview."""
    today = planner.local_now().date()
    if body.plan_id:
        plan = _get_plan(db, body.plan_id)
        columns = plan.task_columns or []
        days = {d.day: d.rows for d in db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id))}
    elif body.upload_id:
        sheet = _sheet(body.upload_id, body.date_column)
        columns, days = sheet.task_columns, sheet.days
    else:
        raise HTTPException(422, "upload_id or plan_id is required")
    ordered = sorted(days)
    upcoming = [d for d in ordered if d >= today] or ordered
    first = upcoming[0]
    name = body.student_name.strip() or "Student"
    exam = planner.Exam(date=body.exam_date, start=min(ordered[0], body.exam_date)) if body.exam_date else None
    # sample for the "sorry" message: the day before the first upcoming day, as if it was missed
    missed_day = next((d for d in reversed(ordered) if d < first), None)
    missed = [(missed_day, days[missed_day])] if missed_day else [(first - timedelta(days=1), days[first])]
    note = settings_store.active_note(settings_store.load(db), today)
    return {
        "date": first.isoformat(),
        "message": planner.render_day(body.message_template, name, first, days[first], columns, exam=exam,
                                      note=note),
        "reminder": planner.render_reminder(body.reminder_template, name, first, days[first], columns, exam=exam),
        "catchup": planner.render_catchup(body.catchup_template, name, missed, (first, days[first]), columns,
                                          exam=exam, note=note),
    }


# ------------------------------------------------------------------ plans
class PlanIn(_Times):
    upload_id: str
    date_column: str | None = None
    filename: str = ""
    student_name: str = Field(..., min_length=1, max_length=200)
    phone: str = Field(..., min_length=5, max_length=64)
    exam_date: date | None = None
    number_saved: bool = False
    message_template: str = ""
    reminder_template: str = ""
    catchup_template: str = ""


def _clean_phone(raw: str) -> str:
    phone = normalize_phone(raw, settings.default_country)
    if not phone:
        raise HTTPException(422, "WhatsApp number sahi nahi hai (maslan 03001234567).")
    return phone


def _clean_templates(body) -> dict:
    out = {}
    for key, default in (("message_template", planner.DEFAULT_MESSAGE_TEMPLATE),
                         ("reminder_template", planner.DEFAULT_REMINDER_TEMPLATE),
                         ("catchup_template", planner.DEFAULT_CATCHUP_TEMPLATE)):
        value = getattr(body, key, None)
        if value is None:
            continue
        value = value.strip() or default
        if len(value) > 3000:
            raise HTTPException(422, "Template bahut lamba hai (max 3000 characters).")
        out[key] = value
    return out


@router.post("/plans")
def create_plan(body: PlanIn, db: Session = Depends(get_db)):
    _check_times(body.send_time, body.reminder_time)
    _check_exam(body.exam_date)
    phone = _clean_phone(body.phone)
    sheet = _sheet(body.upload_id, body.date_column)
    today = planner.local_now().date()
    if not any(d >= today for d in sheet.days):
        raise HTTPException(422, "Sheet ki saari dates guzar chuki hain. Aaj ya aage ki dates wali sheet upload karein.")
    plan = StudyPlan(student_name=body.student_name.strip(), phone=phone, raw_phone=body.phone.strip(),
                     send_time=body.send_time, reminder_time=body.reminder_time,
                     task_columns=sheet.task_columns, source_filename=body.filename[:300],
                     exam_date=body.exam_date, **_clean_templates(body))
    _set_saved(plan, body.number_saved)
    db.add(plan)
    db.flush()
    _add_days(db, plan, sheet, today)
    db.commit()
    _upload_path(body.upload_id).unlink(missing_ok=True)
    return _plan_dict(db, plan, with_days=True)


@router.get("/plans")
def list_plans(db: Session = Depends(get_db)):
    plans = db.scalars(select(StudyPlan).order_by(StudyPlan.id.desc())).all()
    return [_plan_dict(db, p) for p in plans]


@router.get("/plans/{plan_id}")
def get_plan(plan_id: int, db: Session = Depends(get_db)):
    return _plan_dict(db, _get_plan(db, plan_id), with_days=True)


class PlanUpdate(BaseModel):
    student_name: str | None = Field(None, min_length=1, max_length=200)
    phone: str | None = None
    send_time: str | None = None
    reminder_time: str | None = None
    exam_date: date | None = None        # send null to remove the countdown
    number_saved: bool | None = None
    message_template: str | None = None
    reminder_template: str | None = None
    catchup_template: str | None = None


@router.put("/plans/{plan_id}")
def update_plan(plan_id: int, body: PlanUpdate, db: Session = Depends(get_db)):
    plan = _get_plan(db, plan_id)
    times = _Times(send_time=body.send_time or plan.send_time, reminder_time=body.reminder_time or plan.reminder_time)
    _check_times(times.send_time, times.reminder_time)
    plan.send_time, plan.reminder_time = times.send_time, times.reminder_time
    if body.student_name:
        plan.student_name = body.student_name.strip()
    if body.phone and body.phone.strip() != plan.raw_phone:
        plan.phone, plan.raw_phone = _clean_phone(body.phone), body.phone.strip()
    if "exam_date" in body.model_fields_set and body.exam_date != plan.exam_date:
        _check_exam(body.exam_date)
        plan.exam_date = body.exam_date
    if body.number_saved is not None:
        _set_saved(plan, body.number_saved)
    for key, value in _clean_templates(body).items():
        setattr(plan, key, value)
    db.commit()
    scheduler.clear_backoff(plan_id)
    return _plan_dict(db, plan, with_days=True)


class SavedIn(BaseModel):
    number_saved: bool


@router.post("/plans/{plan_id}/saved")
def mark_saved(plan_id: int, body: SavedIn, db: Session = Depends(get_db)):
    """The quick ✅ tick: the student confirmed they saved our number."""
    plan = _get_plan(db, plan_id)
    _set_saved(plan, body.number_saved)
    db.commit()
    return {"id": plan.id, "number_saved": bool(plan.number_saved), "number_saved_at": _iso(plan.number_saved_at)}


@router.post("/plans/{plan_id}/pause")
def pause_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = _get_plan(db, plan_id)
    if plan.status == PlanStatus.ACTIVE.value:
        plan.status = PlanStatus.PAUSED.value
        db.commit()
    return _plan_dict(db, plan, with_days=True)


@router.post("/plans/{plan_id}/resume")
def resume_plan(plan_id: int, db: Session = Depends(get_db)):
    """Days that passed while the plan was paused on purpose are skipped (no 'sorry' message for them)."""
    plan = _get_plan(db, plan_id)
    if plan.status != PlanStatus.PAUSED.value:
        raise HTTPException(409, f"Plan is {plan.status}.")
    today = planner.local_now().date()
    for d in db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id, PlanDay.day < today,
                                              PlanDay.status == PENDING)):
        d.status, d.reminder_status, d.error = SKIPPED, SKIPPED, "Plan pause tha"
    plan.status, plan.last_error = PlanStatus.ACTIVE.value, None
    db.commit()
    scheduler.clear_backoff(plan_id)
    return _plan_dict(db, plan, with_days=True)


@router.post("/plans/{plan_id}/replace-sheet")
async def replace_sheet(plan_id: int, file: UploadFile = File(...), date_column: str | None = Form(None),
                        db: Session = Depends(get_db)):
    """New sheet for the same student: today and future dates are replaced, history stays."""
    plan = _get_plan(db, plan_id)
    path = await _save_upload(file, ALLOWED_CONTACT_EXT, settings.max_upload_mb)
    try:
        sheet = planner.parse_plan_sheet(path, date_column or None)
    except ContactFileError as exc:
        raise HTTPException(422, str(exc))
    finally:
        path.unlink(missing_ok=True)
    today = planner.local_now().date()
    if not any(d >= today for d in sheet.days):
        raise HTTPException(422, "Nayi sheet mein aaj ya aage ki koi date nahi hai.")
    async with scheduler.lock(plan_id):
        kept: set[date] = set()
        removed = 0
        for d in db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id, PlanDay.day >= today)):
            if d.status == SENT:
                kept.add(d.day)     # today's message already went out: keep it (and its reminder)
            else:
                db.delete(d)
                removed += 1
        db.flush()
        added = _add_days(db, plan, sheet, today, only_from=today, existing=kept)
        plan.task_columns = sheet.task_columns
        plan.source_filename = (file.filename or "")[:300]
        if plan.status == PlanStatus.COMPLETED.value:
            plan.status = PlanStatus.ACTIVE.value
        db.commit()
    return {"added": added, "removed": removed, "kept_sent": len(kept), "plan": _plan_dict(db, plan, with_days=True)}


@router.post("/days/{day_id}/send")
async def send_day_now(day_id: int, kind: str = "morning", db: Session = Depends(get_db)):
    if kind not in ("morning", "reminder"):
        raise HTTPException(422, "kind must be morning or reminder")
    if not db.get(PlanDay, day_id):
        raise HTTPException(404, "Day not found")
    try:
        result = await scheduler.send_now(day_id, kind)
    except WasenderError as exc:
        raise HTTPException(exc.status_code if exc.status_code and 400 <= exc.status_code < 600 else 502, exc.message)
    day = db.get(PlanDay, day_id)
    db.refresh(day)
    plan = db.get(StudyPlan, day.plan_id)
    db.refresh(plan)
    if plan.status == PlanStatus.COMPLETED.value and kind == "morning" and day.reminder_status == PENDING:
        plan.status = PlanStatus.ACTIVE.value   # so tonight's reminder still goes
        db.commit()
    return result


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: int, db: Session = Depends(get_db)):
    db.delete(_get_plan(db, plan_id))
    db.commit()
    return {"ok": True}


@router.get("/plans/{plan_id}/report.csv")
def export_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = _get_plan(db, plan_id)
    buf = io.StringIO()
    buf.write("﻿")  # Excel-friendly UTF-8
    w = csv.writer(buf)
    w.writerow(["Date", "Day", "Tasks", "Morning status", "Sent late (sorry msg)", "Sent at (UTC)",
                "Reminder status", "Reminder sent at (UTC)", "Error"])
    for d in db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id).order_by(PlanDay.day)):
        w.writerow([planner.fmt_date(d.day), planner.day_name(d.day),
                    planner.format_tasks(d.rows, plan.task_columns or []).replace("*", ""),
                    d.status, "yes" if d.late else "", _iso(d.sent_at) or "", d.reminder_status,
                    _iso(d.reminder_sent_at) or "", d.error or d.reminder_error or ""])
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", plan.student_name)[:50] or "student"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="study_plan_{plan.id}_{safe}.csv"'})


@router.get("/status")
def scheduler_status(db: Session = Depends(get_db)):
    active = db.scalar(select(func.count()).select_from(StudyPlan).where(StudyPlan.status == PlanStatus.ACTIVE.value))
    return {"active_plans": active or 0, "now": planner.local_now().isoformat(timespec="minutes"),
            "last_check": scheduler.last_tick.isoformat(timespec="seconds") if scheduler.last_tick else None}


# ------------------------------------------------------------------ "send to everyone now" button
@router.get("/today")
def today_summary(db: Session = Depends(get_db)):
    """What the two buttons would do right now: how many students still need today's plan / reminder."""
    today = planner.local_now().date()
    counts = {"active": 0, "morning_due": 0, "catchup_due": 0, "morning_sent": 0, "morning_failed": 0, "no_work": 0,
              "reminder_ready": 0, "reminder_sent": 0, "blocked": 0, "not_saved": 0}
    for plan in db.scalars(select(StudyPlan).where(StudyPlan.status == PlanStatus.ACTIVE.value)):
        counts["active"] += 1
        counts["not_saved"] += not plan.number_saved
        if blocklist.is_blocked(db, plan.phone):
            counts["blocked"] += 1
            continue
        days = list(db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id, PlanDay.day <= today)))
        todays = next((d for d in days if d.day == today), None)
        due = [d for d in days if d.status == PENDING]
        if due:
            counts["morning_due"] += 1
            counts["catchup_due"] += any(d.day < today for d in due)
        elif todays and todays.status == SENT:
            counts["morning_sent"] += 1
        elif todays and todays.status == FAILED:
            counts["morning_failed"] += 1
        else:
            counts["no_work"] += 1
        if todays and todays.status == SENT:
            if todays.reminder_status == SENT:
                counts["reminder_sent"] += 1
            elif todays.reminder_status == PENDING:
                counts["reminder_ready"] += 1
    for kind in ("morning", "reminder"):   # what the retry buttons would send
        counts[f"retry_{kind}"] = sum(not blocklist.is_blocked(db, p.phone)
                                      for p in db.scalars(failed_today_query(kind, today)))
    return {"date": today.isoformat(), "date_label": planner.fmt_date(today), "day": planner.day_name(today),
            **counts, "job": scheduler.job}


@router.post("/send-all")
async def send_all(kind: str = "morning", retry: bool = False, db: Session = Depends(get_db)):
    if kind not in ("morning", "reminder"):
        raise HTTPException(422, "kind must be morning or reminder")
    cfg = settings_store.load(db)
    if not cfg.api_key and not settings.wasender_mock:
        raise HTTPException(400, "Pehle Settings mein WasenderAPI API key add karein.")
    try:
        return scheduler.start_bulk(kind, retry=retry)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))


@router.get("/send-all")
def send_all_status():
    return scheduler.job or {"running": False}


@router.post("/send-all/stop")
def send_all_stop():
    scheduler.stop_bulk()
    return scheduler.job or {"running": False}


# ------------------------------------------------------------------ v1.4: daily "Important Note / Promotion"
def _note_dict(cfg: settings_store.SendingSettings) -> dict:
    today = planner.local_now().date()
    active = settings_store.active_note(cfg, today)
    return {"note": cfg.planner_note, "mode": cfg.planner_note_mode, "date": cfg.planner_note_date or None,
            "active": bool(active), "block": planner.note_block(active), "today": today.isoformat(),
            "max_length": settings_store.NOTE_MAX}


class NoteIn(BaseModel):
    note: str = Field("", max_length=settings_store.NOTE_MAX)
    mode: str = "today"


@router.get("/note")
def get_note(db: Session = Depends(get_db)):
    return _note_dict(settings_store.load(db))


@router.put("/note")
def save_note(body: NoteIn, db: Session = Depends(get_db)):
    """Save (or clear, with an empty note) the note added to today's morning messages."""
    if body.mode not in settings_store.NOTE_MODES:
        raise HTTPException(422, "mode must be 'today' or 'until_cleared'")
    note = body.note.strip()
    cfg = settings_store.save(db, planner_note=note, planner_note_mode=body.mode,
                              planner_note_date=planner.local_now().date().isoformat() if note else "")
    return _note_dict(cfg)


# ------------------------------------------------------------------ v1.4: message to chosen students
class BroadcastIn(BaseModel):
    plan_ids: list[int] = Field(..., min_length=1, max_length=5000)
    message: str = Field(..., min_length=1, max_length=3000)
    message_not_saved: str | None = Field(None, max_length=3000)   # set = students without ✅ get this one


class BroadcastRenderIn(BaseModel):
    plan_id: int | None = None
    message: str = Field("", max_length=3000)


class BroadcastTestIn(BroadcastRenderIn):
    phone: str = Field(..., min_length=5, max_length=64)


def _broadcast_text(plan: StudyPlan | None, template: str, today: date) -> str:
    if plan is None:
        return planner.render_broadcast(template, "Student", None, today)
    return planner.render_broadcast(template, plan.student_name, plan_exam(plan), today)


def _recipients(db: Session, body: BroadcastIn) -> tuple[list[dict], int]:
    """One recipient per phone number (the first chosen plan of that number). Returns (list, duplicates)."""
    today = planner.local_now().date()
    split = bool(body.message_not_saved and body.message_not_saved.strip())
    plans = {p.id: p for p in db.scalars(select(StudyPlan).where(StudyPlan.id.in_(body.plan_ids)))}
    out, seen, dupes = [], set(), 0
    for pid in body.plan_ids:
        plan = plans.get(pid)
        if not plan:
            continue
        if plan.phone in seen:
            dupes += 1
            continue
        seen.add(plan.phone)
        group = "saved" if plan.number_saved else "not_saved"
        template = body.message_not_saved if split and group == "not_saved" else body.message
        out.append({"plan_id": plan.id, "name": plan.student_name, "phone": plan.phone,
                    "group": group if split else "all", "text": _broadcast_text(plan, template.strip(), today)})
    return out, dupes


@router.post("/broadcast/render")
def broadcast_render(body: BroadcastRenderIn, db: Session = Depends(get_db)):
    """The message as one student will get it (for the live preview)."""
    plan = _get_plan(db, body.plan_id) if body.plan_id else None
    return {"text": _broadcast_text(plan, body.message, planner.local_now().date())}


@router.post("/broadcast/test")
async def broadcast_test(body: BroadcastTestIn, db: Session = Depends(get_db)):
    """Send the rendered message once to any number (usually the owner's own) before the real run."""
    cfg = settings_store.load(db)
    if not cfg.api_key and not settings.wasender_mock:
        raise HTTPException(400, "Pehle Settings mein WasenderAPI API key add karein.")
    if not body.message.strip():
        raise HTTPException(422, "Message khali hai.")
    phone = _clean_phone(body.phone)
    plan = _get_plan(db, body.plan_id) if body.plan_id else None
    text = _broadcast_text(plan, body.message, planner.local_now().date())
    try:
        async with make_client(cfg.api_key) as client:
            await deliver(client, phone, text)
    except WasenderError as exc:
        raise HTTPException(exc.status_code if exc.status_code and 400 <= exc.status_code < 600 else 502, exc.message)
    return {"ok": True, "phone": phone, "text": text}


@router.post("/broadcast")
async def broadcast_start(body: BroadcastIn, db: Session = Depends(get_db)):
    cfg = settings_store.load(db)
    if not cfg.api_key and not settings.wasender_mock:
        raise HTTPException(400, "Pehle Settings mein WasenderAPI API key add karein.")
    if not body.message.strip():
        raise HTTPException(422, "Message khali hai.")
    recipients, dupes = _recipients(db, body)
    if not recipients:
        raise HTTPException(422, "Koi student nahi chuna gaya.")
    try:
        job = scheduler.start_broadcast(recipients)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    job["duplicates"] = dupes
    return job


@router.get("/broadcast")
def broadcast_status():
    return scheduler.broadcast or {"running": False}


@router.post("/broadcast/stop")
def broadcast_stop():
    scheduler.stop_broadcast()
    return scheduler.broadcast or {"running": False}
