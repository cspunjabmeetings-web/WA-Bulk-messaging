"""v1.4 REST API: subject-wise bulk update of study plans (preview → apply → undo)."""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import ALLOWED_CONTACT_EXT, _save_upload
from app.config import settings
from app.db import get_db
from app.models import PlanDay, PlanEdit, PlanStatus, StudyPlan
from app.services import planner, settings_store
from app.services import subject_update as su
from app.services.contacts import ContactFileError
from app.services.planner_scheduler import plan_exam, scheduler

router = APIRouter(prefix="/api/planner")
OPEN_STATUSES = (PlanStatus.ACTIVE.value, PlanStatus.PAUSED.value)
PREVIEW_TTL = 3600          # seconds a preview can still be applied
_PREVIEWS: dict[str, dict] = {}


def _views(db: Session, plan_id: int) -> list[su.DayView]:
    return [su.DayView(d.id, d.day, list(d.rows or []), d.status, d.reminder_status, d.error)
            for d in db.scalars(select(PlanDay).where(PlanDay.plan_id == plan_id).order_by(PlanDay.day))]


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ subjects
@router.get("/subjects")
def list_subjects(db: Session = Depends(get_db)):
    """Every subject in active and paused plans, with the plans that have it and their unsent days."""
    found: dict[str, dict] = {}
    for plan in db.scalars(select(StudyPlan).where(StudyPlan.status.in_(OPEN_STATUSES)).order_by(StudyPlan.student_name)):
        days = _views(db, plan.id)
        per_plan: dict[str, dict] = {}
        for d in days:
            for row in d.rows:
                for sub in planner.split_subjects(planner.row_subject(row)):
                    key = planner.subject_key(sub)
                    entry = found.setdefault(key, {"subject": sub, "key": key, "plans": []})
                    info = per_plan.setdefault(key, {"unsent_days": set(), "alone": False})
                    if d.status in su.EDITABLE:
                        info["unsent_days"].add(d.day)
                    if planner.subject_key(planner.row_subject(row)) == key:
                        info["alone"] = True
        for key, info in per_plan.items():
            found[key]["plans"].append({"id": plan.id, "name": plan.student_name, "phone": plan.phone,
                                        "status": plan.status, "number_saved": bool(plan.number_saved),
                                        "unsent_days": len(info["unsent_days"]), "alone": info["alone"]})
    out = sorted(found.values(), key=lambda e: e["subject"].casefold())
    for e in out:
        e["plan_count"] = len(e["plans"])
    return out


@router.get("/subject-template.xlsx")
def subject_template():
    return StreamingResponse(
        iter([su.build_sequence_template()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="subject-sequence-template.xlsx"'})


# ------------------------------------------------------------------ preview
def _clean_old_previews() -> None:
    cutoff = time.time() - PREVIEW_TTL
    for pid in [k for k, v in _PREVIEWS.items() if v["created"] < cutoff]:
        _PREVIEWS.pop(pid, None)
    while len(_PREVIEWS) > 20:
        _PREVIEWS.pop(next(iter(_PREVIEWS)))


def _ids(raw: str) -> list[int]:
    try:
        ids = [int(x) for x in raw.replace(";", ",").split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, "plan_ids ghalat hain")
    if not ids:
        raise HTTPException(422, "Koi student nahi chuna gaya.")
    return list(dict.fromkeys(ids))


@router.post("/subject-update/preview")
async def preview_update(mode: str = Form(...), subject: str = Form(...), plan_ids: str = Form(...),
                         find: str = Form(""), replace: str = Form(""), columns: str = Form(""),
                         match_case: bool = Form(False), file: UploadFile | None = File(None),
                         db: Session = Depends(get_db)):
    """Work out every change without saving anything."""
    if mode not in ("replace", "sequence"):
        raise HTTPException(422, "mode must be 'replace' or 'sequence'")
    key = planner.subject_key(subject)
    if not key:
        raise HTTPException(422, "Subject chunein.")
    ids = _ids(plan_ids)
    seq = None
    if mode == "replace":
        if not find.strip():
            raise HTTPException(422, "'Ye text dhoondein' khali hai.")
        if len(find) > 500 or len(replace) > 1000:
            raise HTTPException(422, "Text bahut lamba hai.")
        only_cols = [c.strip() for c in columns.split(",") if c.strip()] or None
    else:
        if file is None:
            raise HTTPException(422, "Naye sequence ki sheet upload karein.")
        path = await _save_upload(file, ALLOWED_CONTACT_EXT, settings.max_upload_mb)
        try:
            seq = su.parse_sequence(path)
        except ContactFileError as exc:
            raise HTTPException(422, str(exc))
        finally:
            path.unlink(missing_ok=True)
    today = planner.local_now().date()
    results: list[su.PlanResult] = []
    plans = {p.id: p for p in db.scalars(select(StudyPlan).where(StudyPlan.id.in_(ids)))}
    for pid in ids:
        plan = plans.get(pid)
        if not plan:
            continue
        if plan.status not in OPEN_STATUSES:
            r = su.PlanResult(plan.id, plan.student_name)
            r.skipped = f"Plan {plan.status} hai – sirf active / paused plans badalte hain."
            results.append(r)
            continue
        days, cols = _views(db, plan.id), list(plan.task_columns or [])
        if mode == "replace":
            r = su.find_replace(plan.id, plan.student_name, cols, days, key, find, replace, only_cols, match_case)
        else:
            r = su.apply_sequence(plan.id, plan.student_name, cols, days, key, seq, today, plan.exam_date)
        results.append(r)

    _clean_old_previews()
    preview_id = uuid.uuid4().hex
    spelling = subject.strip()
    _PREVIEWS[preview_id] = {"created": time.time(), "mode": mode, "subject": spelling, "key": key,
                             "results": results, "find": find, "replace": replace}
    changed = [r for r in results if r.changes]
    totals = {
        "plans": len(results), "plans_changed": len(changed), "plans_skipped": len(results) - len(changed),
        "days_changed": sum(len(r.changes) for r in changed),
        "days_cleared": sum(1 for r in changed for c in r.changes if c.kind == "clear"),
        "days_added": sum(1 for r in changed for c in r.changes if c.kind in ("new", "append")),
        "replacements": sum(r.replacements for r in changed),
    }
    return {
        "preview_id": preview_id, "mode": mode, "subject": spelling, "totals": totals,
        "sequence": seq.summary() if seq else None,
        "plans": [{"plan_id": r.plan_id, "name": r.name, "skipped": r.skipped, "warnings": r.warnings,
                   "replacements": r.replacements, "add_columns": r.add_columns,
                   "changes": [su.change_view(c, list(plans[r.plan_id].task_columns or []) + r.add_columns)
                               for c in r.changes]}
                  for r in results],
    }


# ------------------------------------------------------------------ apply
class ApplyIn(BaseModel):
    preview_id: str
    notice_message: str | None = Field(None, max_length=3000)


def _matches(day: PlanDay, snap: dict) -> bool:
    return list(day.rows or []) == snap["rows"] and day.status == snap["status"]


@router.post("/subject-update/apply")
async def apply_update(body: ApplyIn, db: Session = Depends(get_db)):
    prev = _PREVIEWS.pop(body.preview_id, None)
    if not prev or time.time() - prev["created"] > PREVIEW_TTL:
        raise HTTPException(410, "Ye preview purana ho gaya hai. Dobara 'Preview' dabayein.")
    applied, skipped, data = [], [], {"plans": {}}
    days_total = 0
    for r in prev["results"]:
        if not r.changes:
            continue
        async with scheduler.lock(r.plan_id):
            plan = db.get(StudyPlan, r.plan_id)
            if not plan or plan.status not in OPEN_STATUSES:
                skipped.append({"name": r.name, "reason": "Plan ab active / paused nahi hai."})
                continue
            current = {d.id: d for d in db.scalars(select(PlanDay).where(PlanDay.plan_id == plan.id))}
            by_date = {d.day: d for d in current.values()}
            ok = all((c.day_id in current and _matches(current[c.day_id], c.before)) if c.day_id
                     else c.day not in by_date for c in r.changes)
            if not ok:
                skipped.append({"name": r.name, "reason": "Preview ke baad is plan ka koi din bhej diya gaya ya badal gaya. "
                                                         "Dobara preview karein."})
                continue
            record = {"name": plan.student_name, "days": [], "created": [],
                      "columns_before": list(plan.task_columns or []), "columns_after": None}
            new_days = []
            for c in r.changes:
                if c.day_id:
                    d = current[c.day_id]
                    d.rows, d.status = c.after["rows"], c.after["status"]
                    d.reminder_status, d.error = c.after["reminder_status"], c.after["error"]
                    record["days"].append({"day_id": d.id, "date": c.day.isoformat(), "kind": c.kind,
                                           "before": c.before, "after": c.after})
                else:
                    d = PlanDay(plan_id=plan.id, day=c.day, rows=c.after["rows"], status="pending",
                                reminder_status="pending")
                    db.add(d)
                    new_days.append((d, c))
            if r.add_columns:
                plan.task_columns = list(plan.task_columns or []) + [x for x in r.add_columns
                                                                     if x not in (plan.task_columns or [])]
                record["columns_after"] = list(plan.task_columns)
            db.flush()
            for d, c in new_days:
                record["created"].append({"day_id": d.id, "date": c.day.isoformat(), "after": c.after})
            data["plans"][str(plan.id)] = record
            db.commit()
            scheduler.clear_backoff(plan.id)
            applied.append({"plan_id": plan.id, "name": plan.student_name, "phone": plan.phone,
                            "number_saved": bool(plan.number_saved), "days": len(r.changes)})
            days_total += len(r.changes)

    edit_id = None
    if applied:
        desc = (f"'{prev['find']}' → '{prev['replace']}'" if prev["mode"] == "replace" else "Naya sequence")
        edit = PlanEdit(kind=prev["mode"], subject=prev["subject"], data=data,
                        summary={"plans": len(applied), "days": days_total, "description": desc,
                                 "skipped": len(skipped), "names": [a["name"] for a in applied][:50]})
        db.add(edit)
        db.commit()
        edit_id = edit.id

    notice = None
    if applied and body.notice_message and body.notice_message.strip():
        cfg = settings_store.load(db)
        if not cfg.api_key and not settings.wasender_mock:
            notice = {"error": "API key nahi hai – notice nahi gaya."}
        else:
            today = planner.local_now().date()
            seen, recipients = set(), []
            for a in applied:
                if a["phone"] in seen:
                    continue
                seen.add(a["phone"])
                plan = db.get(StudyPlan, a["plan_id"])
                text = planner.render_broadcast(body.notice_message.strip().replace("{subject}", prev["subject"]),
                                                plan.student_name, plan_exam(plan), today)
                recipients.append({"plan_id": plan.id, "name": plan.student_name, "phone": plan.phone,
                                   "group": "all", "text": text})
            try:
                notice = scheduler.start_broadcast(recipients)
            except RuntimeError as exc:
                notice = {"error": f"Notice nahi gaya: {exc}"}
    return {"edit_id": edit_id, "applied": applied, "skipped": skipped, "days": days_total, "notice": notice}


# ------------------------------------------------------------------ history + undo
def _edit_dict(e: PlanEdit) -> dict:
    return {"id": e.id, "created_at": e.created_at.isoformat() if e.created_at else None, "kind": e.kind,
            "subject": e.subject, "summary": e.summary, "undone_at": e.undone_at.isoformat() if e.undone_at else None,
            "undo_result": e.undo_result}


@router.get("/subject-update/history")
def update_history(db: Session = Depends(get_db)):
    return [_edit_dict(e) for e in db.scalars(select(PlanEdit).order_by(PlanEdit.id.desc()).limit(20))]


UNDOABLE = ("pending", "failed", "skipped")


@router.post("/subject-update/{edit_id}/undo")
async def undo_update(edit_id: int, db: Session = Depends(get_db)):
    """Put back the old rows of every day that has not been sent since the update."""
    edit = db.get(PlanEdit, edit_id)
    if not edit:
        raise HTTPException(404, "Update nahi mila")
    if edit.undone_at:
        raise HTTPException(409, "Ye update pehle hi wapas ho chuka hai.")
    restored, removed, not_restored = 0, 0, []
    for pid, rec in (edit.data or {}).get("plans", {}).items():
        async with scheduler.lock(int(pid)):
            plan = db.get(StudyPlan, int(pid))
            if not plan:
                not_restored.append({"name": rec["name"], "date": None, "reason": "Plan delete ho chuka hai"})
                continue
            for item in rec["days"]:
                d = db.get(PlanDay, item["day_id"])
                if not d:
                    not_restored.append({"name": rec["name"], "date": item["date"], "reason": "Din ab maujood nahi"})
                elif d.status not in UNDOABLE or list(d.rows or []) != item["after"]["rows"]:
                    reason = "Bheja ja chuka hai" if d.status == "sent" else "Update ke baad badal gaya"
                    not_restored.append({"name": rec["name"], "date": item["date"], "reason": reason})
                else:
                    b = item["before"]
                    d.rows, d.status, d.reminder_status, d.error = b["rows"], b["status"], b["reminder_status"], b["error"]
                    restored += 1
            for item in rec["created"]:
                d = db.get(PlanDay, item["day_id"])
                if not d:
                    continue
                if d.status in ("pending", "failed") and list(d.rows or []) == item["after"]["rows"]:
                    db.delete(d)
                    removed += 1
                else:
                    not_restored.append({"name": rec["name"], "date": item["date"],
                                         "reason": "Naya din bheja ja chuka hai" if d.status == "sent" else "Badal gaya"})
            if rec.get("columns_after") and list(plan.task_columns or []) == rec["columns_after"]:
                plan.task_columns = rec["columns_before"]
            db.commit()
    edit.undone_at = _now()
    edit.undo_result = {"restored": restored, "removed": removed, "not_restored": not_restored[:200]}
    db.commit()
    return _edit_dict(edit)
