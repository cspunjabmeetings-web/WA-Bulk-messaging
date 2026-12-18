# Study Planner — Plan

Status: **v1.2 built, tested in mock mode, pushed to GitHub (commit `ea6ffc6`).**
Next step: a live test with a real WhatsApp number (see "Phase 6").

## Approach
Reuse what the portal already has instead of building it again:

| Existing piece | Reused for |
|---|---|
| `contacts.read_table`, `normalize_phone`, `render_message` | reading the sheet, cleaning the number, `{placeholders}` |
| `wasender.WasenderClient` / mock client | sending, and test mode |
| `blocklist.is_blocked` | skipping blocked numbers |
| `settings_store` | default planner times, delays, retries |
| `routes._save_upload`, `_upload_path` | the upload → preview → create flow |
| `main.lifespan` | starting and stopping the scheduler |

New code is kept in separate files so the campaign feature is untouched.

## Phases

### Phase 1 — Data model ✅
- `StudyPlan` and `PlanDay` in `app/models.py`. `init_db()` creates the new tables on startup, so no
  migration is needed.
- `UNIQUE(plan_id, day)` so a date can never be stored or sent twice.

### Phase 2 — Sheet and messages (`app/services/planner.py`) ✅
- Find the date column; parse many date formats; an empty date cell means "same date as the row above".
- Group the rows of one date; format them as a numbered WhatsApp list.
- Default templates (morning, reminder, apology) in Roman Urdu.
- Split messages longer than 4000 characters.
- Generate the template `.xlsx` with examples and an instructions tab.

### Phase 3 — Scheduler (`app/services/planner_scheduler.py`) ✅
- An asyncio loop that runs every 30 s, started from `lifespan`.
- Morning message, catch-up with apology, night reminder, completion of finished plans.
- Error handling: 401/403 keep the day pending; 429 waits; other errors are retried, then marked failed.
- `send_now()` for the "Send now" buttons, with a lock per plan so it never races the loop.

### Phase 4 — API (`app/api/planner_routes.py`) ✅
Preview, render, create, list, detail, edit, pause, resume, replace sheet, send now, delete,
report CSV, template, defaults, status. See `spec.md` §7.

### Phase 5 — UI (`static/index.html`, `static/app.js`) ✅
- Study Planner tab with three views: list, new plan, and plan detail (with an edit panel).
- Settings card for the default times.
- Tailwind rebuilt into `static/vendor/app.css`.

### Phase 6 — Testing
- ✅ Automated scenario tests with a fake clock and mock sender: morning send, no duplicates, reminder,
  2-day downtime catch-up, auto-complete, 401 / 422 errors, send now, pause/resume, replace sheet,
  blocklist, long-message split, time validation.
- ✅ Headless browser check of every screen, with no console errors.
- ⏳ **Live test with a real number** (owner):
  1. Download the template, set the dates to today and the next days.
  2. Create a plan for your own number with a morning time a few minutes ahead.
  3. Send a test of all three previews.
  4. Check the morning message arrives, then use "Reminder abhi".
  5. Delete the test plan afterwards.

### Phase 7 — Documentation ✅
README (v1.2 section and changelog), `docs/intent.md`, `docs/plan.md`, `docs/spec.md`.

## Files changed
| File | Change |
|---|---|
| `app/models.py` | `StudyPlan`, `PlanDay`, `PlanStatus`, `DayStatus` |
| `app/services/planner.py` | **new**: sheet parsing, dates, messages, template |
| `app/services/planner_scheduler.py` | **new**: background sender |
| `app/api/planner_routes.py` | **new**: REST API |
| `app/main.py` | include the router; start/stop the scheduler |
| `app/config.py` | `TIMEZONE` (default `Asia/Karachi`), version 1.2.0 |
| `app/services/settings_store.py` | `planner_send_time`, `planner_reminder_time` |
| `app/api/routes.py` | settings API accepts the two planner times |
| `static/index.html`, `static/app.js`, `static/vendor/app.css` | new tab and settings card |
| `README.md` | feature documentation |

## Risks and how they are handled
| Risk | Handling |
|---|---|
| PC off or portal closed at send time | Catch-up message with apology at the next send time (max 7 days); a warning is shown in the UI |
| WhatsApp ban risk | One by one, random delay between students, blocklist check, low daily volume (2 messages per student) |
| Trial plan limit (1 msg/min) | 429 → wait `retry_after` and retry |
| Wrong dates in the sheet | Preview lists bad rows; past dates are shown as skipped before activation |
| Double sending | Unique date per plan, status checks, per-plan lock between the scheduler and manual sends |
| Windows without tz database | Falls back to fixed UTC+5 (Pakistan has no daylight saving) |

## Ideas for later (not planned yet)
- Master sheet with a Phone column (many students in one upload).
- Student replies "done" through the WasenderAPI webhook, to mark days complete.
- Weekly progress summary to the teacher or parent.
- Image or PDF attachment per day.
- Choose which days of the week get messages; holiday skips.
- Run as a Windows service or on a VPS so it never misses a day.
