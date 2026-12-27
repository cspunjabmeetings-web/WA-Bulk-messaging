# Study Planner — Plan

Status: **v1.3 built, tested and pushed to GitHub (commit `57ee1aa`).** The owner ran a live test on
the real number with automatic sending OFF and the send-to-all button.

**v1.4 (approved 2026-12-24)**: phases 10 and 11 built and tested on `feature/v1.4`; phase 12
(release) in progress. See "Safe rollout" below.

| Version | Commit | What |
|---|---|---|
| 1.2 | `ea6ffc6` | Study Planner tab (phases 1–7 below) |
| 1.2 | `a3f7c36` | "Send to everyone" buttons, automatic sending ON/OFF (phase 8) |
| 1.3 | `57ee1aa` | Final exam countdown, "number saved" tag (phase 9) — tag `v1.3-stable` |
| 1.4 | PR #1 | Daily note, message to students (phase 10), subject-wise update (phase 11) — tag `v1.4.0` |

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
  The detail view also has a Settings card for the default times.
- Tailwind rebuilt into `static/vendor/app.css`.

### Phase 6 — Testing
- ✅ Automated scenario tests with a fake clock and mock sender: morning send, no duplicates, reminder,
  2-day downtime catch-up, auto-complete, 401 / 422 errors, send now, pause/resume, replace sheet,
  blocklist, long-message split, time validation.
- ✅ Headless browser check of every screen, with no console errors.
- ✅ **Live test with a real number** (owner): a test plan on their own number, sent with the
  button while automatic sending was OFF. The test plan was deleted afterwards.

### Phase 7 — Documentation ✅
README (v1.2 section and changelog), `docs/intent.md`, `docs/plan.md`, `docs/spec.md`.

### Phase 8 — One button for everyone + automatic ON/OFF ✅ (v1.2, `a3f7c36`)
The owner keeps the portal on their own PC and does not run it all day, so sending must also work
with one click whenever they open it.
- `POST /api/planner/send-all?kind=morning|reminder` runs a background job over all active plans,
  using the same catch-up rules and no duplicates. Live progress, Stop, and a per-student result.
- `GET /api/planner/today` gives the counts shown on the Today card.
- Setting `planner_auto_send`: when it is OFF the scheduler sends nothing by itself, and only the
  buttons send.
- Tested with a fake clock: catch-up, already sent, blocklisted, failed, a second press gives
  no duplicates, and auto OFF/ON.

### Phase 9 — Exam countdown + "number saved" tag ✅ (v1.3, `57ee1aa`)
- **Exam countdown:** `StudyPlan.exam_date`, which is optional. Every message (morning, reminder,
  apology) ends with "Paper shuru hone mein N din baqi hain (kul T din mein se · Exam: …)".
  There is a different line for "kal" and for exam day, and no line once the exam has passed.
  `{countdown}`, `{days_left}`, `{total_days}` and `{exam_date}` work as placeholders.
  The date is set on the New plan form (the last date used is remembered) or in Edit.
- **Number saved tag:** `StudyPlan.number_saved` and `number_saved_at`. A ✅ tick on every plan in
  the list and in the detail view, a checkbox on the New plan form, list filters
  (all / not saved / saved), and a "not saved" count on the Today card. It is a marker only, and
  sending does not depend on it.
- **Migration:** `db._add_missing_columns()` adds the new columns to an existing `portal.db`.
  This was tested on a copy of the real database first.
- Tests: the countdown on each day (3 days before, the day before, exam day, after the exam),
  catch-up and reminder, a past exam date is rejected, edit and clear of the date, a custom
  `{countdown}` with no duplicate line, tick/untick, the `not_saved` count, and all earlier tests
  again. Headless browser screenshots were taken with no console errors.

### Phase 10 — Daily note + message to students ✅ (v1.4, branch `feature/v1.4`)
- **Daily "Important Note / Promotion"**: a text box at the bottom of the Today card. Settings
  `planner_note`, `planner_note_date`, `planner_note_mode` (`today` = clears itself the next day,
  `until_cleared`). Added at the end of every morning and catch-up message (scheduler, "send to
  everyone" button and "Send now"), after the countdown. `{note}` places it elsewhere. Reminders
  never get it. Shown in the live previews.
- **Message to students** (`✉️ Students ko message`, a new view): every plan with checkboxes,
  "select all shown", filters (number saved / not saved, status, subject, name or number search).
  One message, or a second one for not-saved students. Placeholders `{name}`, `{countdown}`,
  `{days_left}`, `{total_days}`, `{exam_date}`. One message per phone number. A background job
  like "send to everyone" (delay, blocklist, Stop, per-student result); only one planner job runs
  at a time (409). A test send with a real student's data first.
- **Subjects per plan** (`subjects` in the plans API) for the filter. A cell such as
  `CS201 + CS101, ENG101` is split on `+ , / & ; |` and "and". Phase 11 reuses this.
- No database change in this phase (the note lives in the settings table).
- Bug found and fixed during testing: the start endpoint must be `async`, or the background task
  cannot start ("no running event loop").
- Tests: 41 scenario checks with a mock sender and a temp database (note rules, rendering,
  API validation, send-all with the note, reminders without it, broadcast split / duplicates /
  blocked / failed / Stop / 409). A headless Edge run on a copy of the real database (84 plans,
  port 8001, mock mode): note save, filter CS101, select all, two messages, send to 40, result
  table, with no console errors (except the old missing `favicon.ico`).

### Phase 11 — Subject-wise bulk update ✅ (v1.4, branch `feature/v1.4`)
- New screen **🛠 Subject update**: pick a subject (list from active + paused plans, with the
  number of students), tick the students (all / some, saved filter), choose a mode, **Preview**
  (nothing saved), then **apply**; optional notice message (`{name}`, `{subject}`) to the changed
  students; a **history** of the last 20 updates with **↩️ Wapas karein** (undo).
- **Find & Replace**: plain text, case-insensitive unless "Match case", in chosen columns or all
  (never the Subject column), in every unsent row that names the subject, also combined cells
  such as `CS201 + CS101`.
- **New sequence**: `Din | Topic | Task | Notes` sheet (template download). Only rows whose Subject
  cell is exactly that subject are replaced; combined cells are left alone and shown as a warning.
  Length rules as decided by the owner (fewer → cleared and skipped; more → next dates before the
  exam, otherwise that plan is unchanged).
- **Safety**: only `pending` / `failed` days change. On apply every day is checked again; if a plan
  changed after the preview (for example a day was sent), that plan is skipped with a message.
  A preview can be applied once, within 1 hour. Undo restores only days that are still unsent and
  unchanged since the update, and reports the others.
- **Database**: new table `plan_edits`. `init_db()` first copies `portal.db` to
  `data/backups/portal-<date>-before-update.db` whenever it is about to add a table or a column.
- Code: `app/services/subject_update.py` (logic), `app/api/subject_routes.py` (API), model
  `PlanEdit`, `db.backup_database()`.
- Tests: `tests/scenario_phase11.py`, 43 checks (subjects list, find & replace incl. match case and
  columns, apply, double apply refused, undo with a day sent in between, sequence shorter and
  longer, no room before the exam, stale preview, notice, template, bad sheet, upgrade of a copy
  of the real v1.3 database with the automatic backup). Phase 10's 41 checks still pass. Headless
  Edge on a copy of the real database: CS101, 41 students, find & replace preview (36 students,
  373 days), apply, sequence preview, undo — no console errors.

### Phase 12 — Docs and release ⏳ (v1.4)
README (v1.4 section and changelog), these docs, version 1.4.0, then the rollout below.

## Safe rollout (the portal is live)
1. **Save the current state**: commit the pending v1.3 doc changes.
2. **Rollback point**: tag the current commit `v1.3-stable` and push the tag to GitHub.
3. **Database backup**: copy `data/portal.db` and `.env` with the date in the name, to a folder
   outside the project. These two files are not on GitHub, so this copy is their only backup.
   New code also copies `portal.db` automatically before it changes the database layout.
4. **Do not touch the live copy**: work on the branch `feature/v1.4` in the separate folder
   `Documents\wa-bulk-portal-v1.4` (git worktree). Run the test copy on another port (8001) with a copy of the database and
   `WASENDER_MOCK=true`, so nothing reaches real students.
5. **Additive changes only**: new tables and columns, no renamed or removed ones. The old code can
   still run on the new database if we need to go back.
6. One commit per phase. Merge into `main` only after the tests pass. Then: stop the live portal,
   back up the database again, pull the new code, start it, and run a short live test on the
   owner's own number.
7. **Rollback**: see "Version control on GitHub" below.

## Files changed
| File | Change |
|---|---|
| `app/models.py` | `StudyPlan`, `PlanDay`, `PlanStatus`, `DayStatus`; v1.3: `exam_date`, `number_saved`, `number_saved_at` |
| `app/db.py` | v1.3: `_add_missing_columns()` (adds the new columns to an existing database) |
| `app/services/planner.py` | **new**: sheet parsing, dates, messages, template; v1.3: `Exam`, countdown line |
| `app/services/planner_scheduler.py` | **new**: background sender, bulk "send to everyone" job, `plan_exam()` |
| `app/api/planner_routes.py` | **new**: REST API; `/today`, `/send-all`; v1.3: `/plans/{id}/saved`, `exam_date` |
| `app/main.py` | include the router; start/stop the scheduler |
| `app/config.py` | `TIMEZONE` (default `Asia/Karachi`), version 1.3.0 |
| `app/services/settings_store.py` | `planner_send_time`, `planner_reminder_time`, `planner_auto_send` |
| `app/api/routes.py` | the settings API accepts the planner times and auto-send |
| `static/index.html`, `static/app.js`, `static/vendor/app.css` | new tab and settings card |
| `README.md` | feature documentation |

## Risks and how they are handled
| Risk | Handling |
|---|---|
| PC off or portal closed at send time | Catch-up message with apology at the next send time (max 7 days); a warning is shown in the UI |
| WhatsApp ban risk | One by one, random delay between students, blocklist check, low daily volume (2 messages per student), and the "number saved" tag so the owner messages only students who saved the number |
| Portal not open at send time | Automatic sending can be turned OFF and everything sent with one button whenever the portal is opened |
| Trial plan limit (1 msg/min) | 429 → wait `retry_after` and retry |
| Wrong dates in the sheet | Preview lists bad rows; past dates are shown as skipped before activation |
| Double sending | Unique date per plan, status checks, per-plan lock between the scheduler and manual sends |
| Windows without tz database | Falls back to fixed UTC+5 (Pakistan has no daylight saving) |
| v1.4: a bulk update changes the wrong rows | Preview first, only unsent days change, and undo |
| v1.4: a new release breaks the live portal | Separate branch and folder, mock tests, database backup, `v1.3-stable` tag to go back to |
| v1.4: message to students raises ban risk | Same delays and blocklist as other sends, one message per number, saved / not-saved filter |

## Decisions on the v1.4 open points (owner, 2026-12-25)
- **Mode B, different length** (default accepted): if the new sequence has fewer days, the leftover
  dates lose that subject's rows (a date with nothing left is skipped). If it has more, the extra
  days go on the next free dates after the subject's last date and before the exam; when there is
  no room, that student is shown with a warning and left unchanged.
- **Message variation** (default accepted): not in v1.4. Every chosen student gets the same text
  (apart from the placeholders).
- **Where the live portal runs**: from **this folder** (`Documents\wa-bulk-portal`) on the owner's
  PC, on branch `main`. So this folder must always stay on `main`, and v1.4 is developed in the
  separate worktree folder `Documents\wa-bulk-portal-v1.4` (branch `feature/v1.4`).

## Version control on GitHub
- `main` = what runs live. Nothing is pushed to `main` directly; every change comes through a
  pull request from a feature branch, merged only after the tests pass.
- Every stable release gets a tag: `v1.3-stable` (commit `57ee1aa`) now, `v1.4.0` when v1.4 ships.
- **Going back to v1.3 if v1.4 has a bug** (in `Documents\wa-bulk-portal`):
  1. Stop the portal.
  2. `git checkout v1.3-stable` (the folder now runs the v1.3 code; `main` on GitHub is unchanged).
  3. Copy the database backup back to `data\portal.db` (and delete `portal.db-wal` / `-shm`).
  4. Start the portal. To return to the newest code later: `git checkout main`.
- Bugs found **during** development never reach the live portal: they stay on `feature/v1.4`
  until fixed. The live folder is not touched.

## Next version (v2, deferred by the owner)
- **Host the portal on a private VPS** so active plans go out 24/7 without the PC.
- **Subject Library on the VPS**: each subject's syllabus is stored once and divided into days.
  Plans are linked to subjects; replacing a syllabus updates the upcoming days of every linked
  student by itself.
- **Daily report on WhatsApp to the admin number**: how many students got today's plan, and any errors.

## Ideas for later (not planned yet)
- A Settings option to send only to students marked "number saved".
- Master sheet with a Phone column (many students in one upload).
- Student replies "done" through the WasenderAPI webhook, to mark days complete.
- Weekly progress summary to the teacher or parent.
- Image or PDF attachment per day.
- Choose which days of the week get messages; holiday skips.
- Run as a Windows service or on a VPS so it never misses a day.
