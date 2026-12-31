"""Study-planner scheduler: sends each student's daily plan in the morning and a reminder at night.

Every 30 seconds it looks at every *active* plan (times are local, see settings.timezone):

* Morning, at or after the plan's send_time:
    - only today's work is pending          -> normal message
    - older dates are still pending too      -> ONE "sorry" (catch-up) message with the missed days
      (portal was off)                          and today's work; dates older than MAX_CATCHUP_DAYS
                                                are marked "missed" instead of being sent
* Night, at or after reminder_time (and at least REMINDER_GAP after the morning message):
    - reminder for today's work. A reminder that could not go out on its own day is never sent late.

Everything is kept in SQLite, so after a restart it simply carries on. Messages go out one by one
with the same random delay as campaigns, and 429 / network errors are retried.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.config import settings
from app.db import session_scope
from app.models import DayStatus, PlanDay, PlanStatus, StudyPlan
from app.services import blocklist, planner, settings_store
from app.services.wasender import WasenderClient, WasenderError, make_client

log = logging.getLogger("planner")

TICK_SECONDS = 30
MAX_CATCHUP_DAYS = 7                  # a "sorry" message carries at most this many missed days
REMINDER_GAP = timedelta(minutes=60)  # if the morning message went out late, wait this long for the reminder
ERROR_BACKOFF = timedelta(minutes=3)  # after a failed send, wait before trying that plan again
PENDING, SENT, FAILED, SKIPPED, MISSED = (s.value for s in DayStatus)


def utcnow() -> datetime:
    """One clock for the whole scheduler (the planner's local clock, in UTC)."""
    return planner.local_now().astimezone(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class PlannerScheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._locks: dict[int, asyncio.Lock] = {}
        self._backoff: dict[int, datetime] = {}   # plan_id -> do not try before (UTC)
        self.last_tick: datetime | None = None
        self.job: dict | None = None             # the "send to everyone now" button run
        self._job_task: asyncio.Task | None = None
        self.broadcast: dict | None = None       # v1.4: "message to students" run
        self._bc_task: asyncio.Task | None = None

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="study-planner")

    async def shutdown(self) -> None:
        self._stop.set()
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)

    def lock(self, plan_id: int) -> asyncio.Lock:
        return self._locks.setdefault(plan_id, asyncio.Lock())

    def clear_backoff(self, plan_id: int) -> None:
        self._backoff.pop(plan_id, None)

    async def _loop(self) -> None:
        log.info("Study planner scheduler started (timezone %s)", planner.LOCAL_TZ)
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception:  # never let the loop die
                log.exception("Planner tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=TICK_SECONDS)
            except asyncio.TimeoutError:
                pass

    # ------------------------------------------------------------- one round
    async def tick(self) -> None:
        now = planner.local_now()
        self.last_tick = now
        today = now.date()
        with session_scope() as db:
            # A reminder belongs to its own evening; once that day is over it is not sent any more.
            db.execute(update(PlanDay).where(PlanDay.day < today, PlanDay.reminder_status == PENDING)
                       .values(reminder_status=MISSED))
            cfg = settings_store.load(db)
            plan_ids = list(db.scalars(select(StudyPlan.id).where(StudyPlan.status == PlanStatus.ACTIVE.value)
                                       .order_by(StudyPlan.id)))
        if not plan_ids:
            return
        if not cfg.planner_auto_send:
            return  # automatic sending is off: plans go out only with the "send to all" button
        if not cfg.api_key and not settings.wasender_mock:
            return  # nothing can be sent without an API key; days stay pending and go out later

        client: WasenderClient | None = None
        try:
            for pid in plan_ids:
                if self._stop.is_set():
                    break
                wait_until = self._backoff.get(pid)
                if wait_until and utcnow() < wait_until:
                    continue
                if client is None:
                    client = make_client(cfg.api_key)
                async with self.lock(pid):
                    sent = (await self._process_plan(client, pid, cfg.max_retries))["sent"]
                    self._complete_if_done(pid)
                if sent:
                    lo, hi = sorted((cfg.min_delay_sec, cfg.max_delay_sec))
                    await self._sleep(random.uniform(lo, hi))
        finally:
            if client is not None:
                await client.close()

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=max(0.0, seconds))
        except asyncio.TimeoutError:
            pass

    async def _process_plan(self, client: WasenderClient, plan_id: int, max_retries: int,
                            force: str | None = None) -> dict:
        """Send whatever is due for one plan.

        force=None       normal scheduler run: respects send_time / reminder_time
        force="morning"  button: send the due morning message (with catch-up) now, whatever the time
        force="reminder" button: send today's reminder now (morning must have gone out already)

        Returns {"sent": n, "morning": outcome, "reminder": outcome, "error": text}.
        Outcomes: sent, catchup, failed, blocked, already, nothing, not_ready (or None = not looked at).
        """
        now = planner.local_now()
        today = now.date()
        out: dict = {"sent": 0, "morning": None, "reminder": None, "error": None}
        with session_scope() as db:
            plan = db.get(StudyPlan, plan_id)
            if not plan or plan.status != PlanStatus.ACTIVE.value:
                return out
            p = _PlanInfo(plan)
            due = list(db.scalars(select(PlanDay).where(PlanDay.plan_id == plan_id, PlanDay.status == PENDING,
                                                        PlanDay.day <= today).order_by(PlanDay.day)))
            blocked = blocklist.is_blocked(db, plan.phone)
            todays_row = db.scalars(select(PlanDay).where(PlanDay.plan_id == plan_id, PlanDay.day == today)).first()
            note = settings_store.active_note(settings_store.load(db), today)

        sent = 0
        if force == "morning" and not due:
            if blocked:
                out["morning"] = "blocked"
            elif todays_row and todays_row.status == SENT:
                out["morning"] = "already"
            elif todays_row and todays_row.status == FAILED:
                out["morning"], out["error"] = "failed", todays_row.error   # "Abhi bhejo" in the plan retries it
            else:
                out["morning"] = "nothing"
        # ---------------- morning message (with catch-up)
        if due and force != "reminder" and (force == "morning" or now.time() >= planner.parse_hhmm(p.send_time)):
            missed = [d for d in due if d.day < today]
            todays = next((d for d in due if d.day == today), None)
            too_old = missed[:-MAX_CATCHUP_DAYS] if len(missed) > MAX_CATCHUP_DAYS else []
            missed = missed[len(too_old):]
            if too_old:
                self._set_days([d.id for d in too_old], status=MISSED, reminder_status=MISSED,
                               error=f"Portal {MAX_CATCHUP_DAYS}+ din band raha – ye din nahi bheja gaya")
            batch = missed + ([todays] if todays else [])
            if blocked:
                self._set_days([d.id for d in batch], status=SKIPPED, reminder_status=SKIPPED,
                               error="Number blocklist mein hai – nahi bheja")
                out["morning"] = "blocked"
            elif not batch:
                out["morning"] = "nothing"   # only days older than the catch-up window were due
            else:
                if missed:
                    text = planner.render_catchup(p.catchup_template, p.name,
                                                  [(d.day, d.rows) for d in missed],
                                                  (todays.day, todays.rows) if todays else None, p.columns,
                                                  exam=p.exam, on=today, note=note)
                else:
                    text = planner.render_day(p.message_template, p.name, todays.day, todays.rows, p.columns,
                                              exam=p.exam, note=note)
                ok, error = await self._send_and_record(client, p, batch, text, max_retries,
                                                        late_ids={d.id for d in missed})
                sent += ok
                out["morning"] = ("catchup" if missed else "sent") if ok else "failed"
                out["error"] = error

        if force == "morning":
            out["sent"] = sent
            return out

        # ---------------- night reminder
        with session_scope() as db:
            todays = db.scalars(select(PlanDay).where(PlanDay.plan_id == plan_id, PlanDay.day == today)).first()
        if force == "reminder":
            if not todays:
                out["reminder"] = "nothing"
            elif todays.reminder_status == SENT:
                out["reminder"] = "already"
            elif blocked:
                out["reminder"] = "blocked"
            elif todays.status != SENT or todays.reminder_status != PENDING:
                out["reminder"] = "not_ready"   # today's plan has not gone out (or reminder skipped)
        if (todays and todays.status == SENT and todays.reminder_status == PENDING and not blocked
                and (force == "reminder"
                     or (force is None and now.time() >= planner.parse_hhmm(p.reminder_time)
                         and utcnow() - (_as_utc(todays.sent_at) or utcnow()) >= REMINDER_GAP))):
            if sent:
                await self._sleep(random.uniform(3, 6))
            text = planner.render_reminder(p.reminder_template, p.name, todays.day, todays.rows, p.columns,
                                           exam=p.exam)
            try:
                await deliver(client, p.phone, text)
                self._set_days([todays.id], reminder_status=SENT, reminder_sent_at=utcnow(), reminder_error=None)
                self._plan_error(plan_id, None)
                sent += 1
                out["reminder"] = "sent"
                log.info("Plan %s (%s): reminder sent for %s", plan_id, p.name, today)
            except WasenderError as exc:
                self._on_error(plan_id, exc)
                out["reminder"], out["error"] = "failed", exc.message
                out["auth_error"] = exc.is_auth_error
                if not exc.is_auth_error and not exc.is_retryable:
                    self._set_days([todays.id], reminder_status=FAILED, reminder_error=exc.message)
                else:
                    self._set_days([todays.id], reminder_error=exc.message)
        out["sent"] = sent
        return out

    async def _send_and_record(self, client: WasenderClient, p: "_PlanInfo", batch: list[PlanDay], text: str,
                               max_retries: int, late_ids: set[int]) -> tuple[int, str | None]:
        ids = [d.id for d in batch]
        try:
            msg_id = await deliver(client, p.phone, text)
        except WasenderError as exc:
            self._on_error(p.id, exc)
            if exc.is_auth_error:
                self._set_days(ids, error=exc.message)  # stays pending; goes out once the session is back
                return 0, f"WhatsApp session / API key / subscription: {exc.message}"
            with session_scope() as db:
                for d in db.scalars(select(PlanDay).where(PlanDay.id.in_(ids))):
                    d.attempts += 1
                    d.error = exc.message
                    if not exc.is_retryable or d.attempts > max_retries:
                        d.status = FAILED
                        d.reminder_status = SKIPPED
            log.warning("Plan %s (%s): send failed: %s", p.id, p.name, exc.message)
            return 0, exc.message
        now = utcnow()
        with session_scope() as db:
            for d in db.scalars(select(PlanDay).where(PlanDay.id.in_(ids))):
                d.status, d.sent_at, d.message_id, d.error = SENT, now, msg_id, None
                d.attempts += 1
                d.late = d.id in late_ids
                if d.id in late_ids:
                    d.reminder_status = SKIPPED  # that evening is over
        self._plan_error(p.id, None)
        log.info("Plan %s (%s): sent %s day(s)%s", p.id, p.name, len(ids), " with catch-up" if late_ids else "")
        return 1, None

    # ------------------------------------------------------------- helpers
    def _on_error(self, plan_id: int, exc: WasenderError) -> None:
        self._backoff[plan_id] = utcnow() + ERROR_BACKOFF
        prefix = "WhatsApp session / API key / subscription ka masla" if exc.is_auth_error else "Message nahi gaya"
        self._plan_error(plan_id, f"{prefix}: {exc.message}")

    @staticmethod
    def _plan_error(plan_id: int, error: str | None) -> None:
        with session_scope() as db:
            plan = db.get(StudyPlan, plan_id)
            if plan and plan.last_error != error:
                plan.last_error = error

    @staticmethod
    def _set_days(ids: list[int], **values) -> None:
        if ids:
            with session_scope() as db:
                db.execute(update(PlanDay).where(PlanDay.id.in_(ids)).values(**values))

    @staticmethod
    def _complete_if_done(plan_id: int) -> None:
        with session_scope() as db:
            open_days = db.scalar(select(PlanDay.id).where(
                PlanDay.plan_id == plan_id,
                (PlanDay.status == PENDING) | (PlanDay.reminder_status == PENDING)).limit(1))
            plan = db.get(StudyPlan, plan_id)
            if plan and open_days is None and plan.status == PlanStatus.ACTIVE.value:
                plan.status = PlanStatus.COMPLETED.value
                log.info("Plan %s (%s) completed", plan_id, plan.student_name)

    # ------------------------------------------------------------- "send to everyone now" button
    def job_running(self) -> bool:
        return bool(self._job_task and not self._job_task.done())

    def broadcast_running(self) -> bool:
        return bool(self._bc_task and not self._bc_task.done())

    def busy(self) -> str | None:
        """Why a new background run cannot start now (None = free). One run at a time keeps the number safe."""
        if self.job_running():
            return "Pehle wala bhejna (aaj ka plan / reminder) abhi chal raha hai."
        if self.broadcast_running():
            return "Students ko message abhi ja raha hai. Wo khatam hone dein ya rok dein."
        return None

    def start_bulk(self, kind: str, retry: bool = False) -> dict:
        """Start sending today's plan (kind="morning") or tonight's reminder (kind="reminder")
        to every active student, now. Runs in the background; progress is in self.job.
        retry=True: only the students whose message of today failed."""
        if reason := self.busy():
            raise RuntimeError(reason)
        with session_scope() as db:
            query = (failed_today_query(kind, planner.local_now().date()) if retry
                     else select(StudyPlan).where(StudyPlan.status == PlanStatus.ACTIVE.value))
            plans = [(p.id, p.student_name, p.phone) for p in db.scalars(query.order_by(StudyPlan.id))]
        self.job = {"kind": kind, "retry": retry, "running": True, "stop": False, "total": len(plans), "done": 0,
                    "sent": 0, "failed": 0, "current": None, "results": [], "error": None,
                    "started_at": planner.local_now().isoformat(timespec="seconds"), "finished_at": None}
        self._job_task = asyncio.create_task(self._run_bulk(kind, plans, retry), name=f"planner-bulk-{kind}")
        return self.job

    @staticmethod
    def _reopen_failed(plan_id: int, kind: str) -> None:
        """Retry button: put today's failed message back to pending. Called one student at a time, just before
        sending, so students not reached yet stay "failed" if the run is stopped."""
        today = planner.local_now().date()
        with session_scope() as db:
            plan = db.get(StudyPlan, plan_id)
            day = db.scalars(select(PlanDay).where(PlanDay.plan_id == plan_id, PlanDay.day == today)).first()
            if not plan or not day or plan.status == PlanStatus.PAUSED.value:
                return
            if kind == "morning" and day.status == FAILED:
                day.status, day.attempts, day.error = PENDING, 0, None
                if day.reminder_status == SKIPPED:
                    day.reminder_status = PENDING   # skipped only because the morning message failed
            elif kind == "reminder" and day.status == SENT and day.reminder_status == FAILED:
                day.reminder_status, day.reminder_error = PENDING, None
            else:
                return   # sent by hand in the meantime
            plan.status = PlanStatus.ACTIVE.value   # a failed last day may have closed the plan

    def stop_bulk(self) -> None:
        if self.job and self.job_running():
            self.job["stop"] = True

    async def _run_bulk(self, kind: str, plans: list[tuple[int, str, str]], retry: bool = False) -> None:
        job = self.job
        client: WasenderClient | None = None
        try:
            with session_scope() as db:
                cfg = settings_store.load(db)
            client = make_client(cfg.api_key)
            for i, (pid, name, phone) in enumerate(plans):
                if job["stop"] or self._stop.is_set():
                    job["error"] = "Aap ne rok diya."
                    break
                job["current"] = name
                self.clear_backoff(pid)
                async with self.lock(pid):
                    if retry:
                        self._reopen_failed(pid, kind)
                    out = await self._process_plan(client, pid, cfg.max_retries, force=kind)
                    self._complete_if_done(pid)
                result = out.get(kind) or "nothing"
                job["results"].append({"plan_id": pid, "name": name, "phone": phone,
                                       "result": result, "error": out.get("error")})
                job["done"] += 1
                job["sent"] += result in ("sent", "catchup")
                job["failed"] += result == "failed"
                if out.get("auth_error") or (out.get("error") or "").startswith("WhatsApp session"):
                    job["error"] = ("WhatsApp session disconnect hai, API key ghalat hai ya WasenderAPI ki payment "
                                    "baqi hai. Theek kar ke dobara button dabayein.")
                    break
                if out["sent"] and i < len(plans) - 1:
                    lo, hi = sorted((cfg.min_delay_sec, cfg.max_delay_sec))
                    end = asyncio.get_running_loop().time() + random.uniform(lo, hi)
                    while not job["stop"] and asyncio.get_running_loop().time() < end:
                        await asyncio.sleep(0.5)
        except WasenderError as exc:
            job["error"] = exc.message
        except Exception as exc:  # show it in the UI instead of failing silently
            log.exception("Bulk planner send crashed")
            job["error"] = f"Unexpected error: {exc}"
        finally:
            if client is not None:
                await client.close()
            job["running"], job["current"] = False, None
            job["finished_at"] = planner.local_now().isoformat(timespec="seconds")
            log.info("Bulk %s: %s sent, %s failed of %s", kind, job["sent"], job["failed"], job["total"])

    # ------------------------------------------------------------- v1.4: message to chosen students
    def start_broadcast(self, recipients: list[dict]) -> dict:
        """recipients: [{plan_id, name, phone, text, group}], one per phone number, already rendered.
        Sent one by one in the background with the Settings delay; progress is in self.broadcast."""
        if reason := self.busy():
            raise RuntimeError(reason)
        self.broadcast = {"running": True, "stop": False, "total": len(recipients), "done": 0, "sent": 0,
                          "failed": 0, "blocked": 0, "current": None, "results": [], "error": None,
                          "started_at": planner.local_now().isoformat(timespec="seconds"), "finished_at": None}
        self._bc_task = asyncio.create_task(self._run_broadcast(recipients), name="planner-broadcast")
        return self.broadcast

    def stop_broadcast(self) -> None:
        if self.broadcast and self.broadcast_running():
            self.broadcast["stop"] = True

    async def _run_broadcast(self, recipients: list[dict]) -> None:
        job = self.broadcast
        client: WasenderClient | None = None
        try:
            with session_scope() as db:
                cfg = settings_store.load(db)
            client = make_client(cfg.api_key)
            last_sent = False
            for r in recipients:
                if job["stop"] or self._stop.is_set():
                    job["error"] = "Aap ne rok diya."
                    break
                with session_scope() as db:
                    blocked = blocklist.is_blocked(db, r["phone"])
                result = {"plan_id": r["plan_id"], "name": r["name"], "phone": r["phone"],
                          "group": r.get("group"), "result": "blocked", "error": None}
                if not blocked:
                    if last_sent:   # random delay between two students, like every other send
                        lo, hi = sorted((cfg.min_delay_sec, cfg.max_delay_sec))
                        end = asyncio.get_running_loop().time() + random.uniform(lo, hi)
                        while not job["stop"] and asyncio.get_running_loop().time() < end:
                            await asyncio.sleep(0.5)
                        if job["stop"]:
                            job["error"] = "Aap ne rok diya."
                            break
                    job["current"] = r["name"]
                    try:
                        await deliver(client, r["phone"], r["text"])
                        result["result"] = "sent"
                        last_sent = True
                    except WasenderError as exc:
                        result["result"], result["error"] = "failed", exc.message
                        if exc.is_auth_error:
                            job["results"].append(result)
                            job["done"] += 1
                            job["failed"] += 1
                            job["error"] = ("WhatsApp session disconnect hai, API key ghalat hai ya WasenderAPI ki "
                                            "payment baqi hai. Theek kar ke dobara bhejein.")
                            break
                job["results"].append(result)
                job["done"] += 1
                job[result["result"]] += 1   # "sent" / "failed" / "blocked" counters
        except WasenderError as exc:
            job["error"] = exc.message
        except Exception as exc:  # show it in the UI instead of failing silently
            log.exception("Planner broadcast crashed")
            job["error"] = f"Unexpected error: {exc}"
        finally:
            if client is not None:
                await client.close()
            job["running"], job["current"] = False, None
            job["finished_at"] = planner.local_now().isoformat(timespec="seconds")
            log.info("Broadcast: %s sent, %s failed, %s blocked of %s",
                     job["sent"], job["failed"], job["blocked"], job["total"])

    # ------------------------------------------------------------- manual send (from the UI)
    async def send_now(self, day_id: int, kind: str) -> dict:
        """Send one day's morning message or reminder right now (the 'Send now' button)."""
        with session_scope() as db:
            day = db.get(PlanDay, day_id)
            if not day:
                raise LookupError("Day not found")
            plan = db.get(StudyPlan, day.plan_id)
            p = _PlanInfo(plan)
            cfg = settings_store.load(db)
            if blocklist.is_blocked(db, plan.phone):
                raise WasenderError("Ye number blocklist mein hai.", status_code=409)
        if kind == "reminder":
            text = planner.render_reminder(p.reminder_template, p.name, day.day, day.rows, p.columns, exam=p.exam)
        else:
            note = settings_store.active_note(cfg, planner.local_now().date())
            text = planner.render_day(p.message_template, p.name, day.day, day.rows, p.columns, exam=p.exam,
                                      note=note)
        async with self.lock(p.id):
            async with make_client(cfg.api_key) as client:
                msg_id = await deliver(client, p.phone, text)
        now = utcnow()
        today = planner.local_now().date()
        if kind == "reminder":
            self._set_days([day_id], reminder_status=SENT, reminder_sent_at=now, reminder_error=None)
        else:
            values = dict(status=SENT, sent_at=now, message_id=msg_id, error=None, late=False)
            if day.day == today and day.reminder_status in (SKIPPED, FAILED):
                values["reminder_status"] = PENDING   # tonight's reminder can still go
            self._set_days([day_id], **values)
        self._plan_error(p.id, None)
        self.clear_backoff(p.id)
        return {"ok": True, "message_id": msg_id}


class _PlanInfo:
    """Plain copy of the plan fields the sender needs (safe to use outside the DB session)."""

    def __init__(self, plan: StudyPlan) -> None:
        self.id = plan.id
        self.name = plan.student_name
        self.phone = plan.phone
        self.send_time = plan.send_time
        self.reminder_time = plan.reminder_time
        self.message_template = plan.message_template
        self.reminder_template = plan.reminder_template
        self.catchup_template = plan.catchup_template
        self.columns = list(plan.task_columns or [])
        self.exam = plan_exam(plan)


def failed_today_query(kind: str, today):
    """Plans (not paused) whose morning message / reminder of today failed: what the retry button sends."""
    query = select(StudyPlan).join(PlanDay, PlanDay.plan_id == StudyPlan.id).where(
        PlanDay.day == today, StudyPlan.status != PlanStatus.PAUSED.value)
    if kind == "reminder":
        return query.where(PlanDay.status == SENT, PlanDay.reminder_status == FAILED)
    return query.where(PlanDay.status == FAILED)


def plan_exam(plan: StudyPlan) -> "planner.Exam | None":
    """The plan's exam countdown (None when no exam date is set)."""
    if not plan.exam_date:
        return None
    start = min((d.day for d in plan.days), default=None) or plan.exam_date
    return planner.Exam(date=plan.exam_date, start=min(start, plan.exam_date))


async def deliver(client: WasenderClient, phone: str, text: str) -> str | None:
    """Send a text (split into parts if it is too long). Waits out 429 limits. Returns the last message id."""
    msg_id = None
    for i, part in enumerate(planner.split_message(text)):
        if i:
            await asyncio.sleep(random.uniform(3, 6))
        for attempt in range(4):
            try:
                res = await client.send_message(phone, text=part)
                msg_id = res.message_id
                break
            except WasenderError as exc:
                if exc.is_rate_limited and attempt < 3:
                    await asyncio.sleep((exc.retry_after or 10) + random.uniform(0.5, 2))
                    continue
                raise
    return msg_id


scheduler = PlannerScheduler()
