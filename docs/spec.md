# Study Planner — Specification (v1.3)

This document describes how the feature behaves today. Code: `app/services/planner.py`,
`app/services/planner_scheduler.py`, `app/api/planner_routes.py`, the planner section of
`static/index.html` and `static/app.js`.

## 1. Terms
- **Plan**: one student + one sheet (`StudyPlan`).
- **Day**: all rows of one date in that sheet (`PlanDay`). One day gives one morning message and one reminder.
- **Local time**: the `TIMEZONE` env value (default `Asia/Karachi`). If the tz database is missing,
  fixed UTC+5 is used. All send times are local time.

## 2. Sheet format
- `.xlsx`, `.xls` or `.csv`. Only the **first worksheet** is read. Row 1 is the header.
- **Date column**: a header containing `date`, `tareekh`, `tarikh` or `تاریخ` wins. Otherwise the
  column whose values parse as dates most often is used. A column must score at least 0.5, or the
  upload is rejected. The user can pick another column in the preview.
- **Accepted dates** (day first): real Excel dates, Excel serial numbers (30000–80000), `18-12-2026`,
  `18/12/2026`, `18.12.2026`, two-digit years, `2026-12-18`, `2026/12/18`, `18 Dec 2026`,
  `18 December 2026`, `18-Dec-26`, `Dec 18 2026`, and the same with a weekday word
  (`Friday, 18 Dec 2026`) or an ordinal (`18th`).
- **Empty date cell**: same date as the row above (merged cells). An empty date with no date above,
  and an unparseable date, are listed as invalid rows.
- **Task columns**: every column except the date column and day-name columns (`day`, `days`, `din`,
  `weekday`, `week day`, `دن`). Columns with no header are used only if they contain something.
  Extra user columns are included automatically.
- Rows with no task content are ignored. A date with no task content is not created.

### Template sheet (`GET /api/planner/template.xlsx`)
- Sheet "Study Plan": columns `Date | Day | Subject | Topic | Task | Notes`. There are 6 example rows
  over 4 dates, starting tomorrow, with the first date having 2 rows. Date cells use `DD-MM-YYYY`
  with date validation. `Day` is the formula `TEXT(A,"dddd")`. Formatting covers rows 2–200, and
  the header row is frozen.
- Sheet "Instructions": how to fill it in, in Roman Urdu.

## 3. Message formatting
`format_tasks(rows, columns)` builds the `{tasks}` text:
- For each row, the non-note values in column order: the first is **bold**, the second comes after
  ` – `, and the rest are on indented lines.
- Note columns (`note(s)`, `remark(s)`, `hint(s)`, `tip(s)`, `comment(s)`) are shown as `📝 value`.
- With 2 or more rows the list is numbered (`1.`, `2.`). A single row is not numbered.

### Templates (editable per plan, max 3000 chars; an empty template means the default)
| Template | Placeholders |
|---|---|
| Morning | `{name}` `{date}` (DD-MM-YYYY) `{day}` (English weekday) `{tasks}`, plus any task column (value from the first row of that date) |
| Reminder | same as morning |
| Apology (catch-up) | `{name}` `{missed_count}` `{missed_tasks}` `{today_tasks}` |
| All three (v1.3) | `{countdown}` `{days_left}` `{total_days}` `{exam_date}` (empty when the plan has no exam date) |

### Exam countdown (v1.3)
- `exam_date` is optional per plan. It must be today or later when it is set.
- `total_days = exam_date − first day of the plan`. `days_left = exam_date − the message's date`
  (today for the catch-up message).
- Countdown line: `days_left > 1` gives `⏳ *Paper shuru hone mein N din baqi hain*` followed by
  `(kul T din mein se · Exam: DD-MM-YYYY)`. A value of 1 gives "Kal se aap ke paper shuru hain!",
  0 gives "Aaj se aap ke paper shuru hain – Best of luck!", and below 0 there is no line.
- The line is added after a blank line at the end of the morning, reminder and catch-up messages,
  unless the template contains `{countdown}`, in which case it is placed there instead.

- `{missed_tasks}` holds one block per missed date, headed `📌 *Pichla kaam – <date> (<day>)*`.
- `{today_tasks}` is either `📅 *Aaj ka kaam – <date> (<day>)*` with today's tasks, or
  "Aaj ke liye koi naya kaam nahi hai."
- Placeholders are case-insensitive. Unknown placeholders are left as they are.
- A message longer than 4000 characters is split at blank lines (then hard-split) into several
  messages sent 3–6 s apart.

## 4. Data model
`study_plans`: `id, student_name, phone (E.164), raw_phone, send_time (HH:MM), reminder_time (HH:MM),
message_template, reminder_template, catchup_template, task_columns (JSON), source_filename,
status (active|paused|completed), last_error, created_at, exam_date (date, null), number_saved (bool),
number_saved_at`. `init_db()` adds the v1.3 columns to an existing database (`ALTER TABLE … ADD COLUMN`).

`number_saved` is a marker only: the admin ticks it when the student confirms they saved the
sender's number (WhatsApp policy). Sending does not depend on it.

`plan_days`: `id, plan_id (FK, cascade), day (date), rows (JSON list of {column: value}),
status, attempts, late (bool), message_id, error, sent_at, reminder_status, reminder_error,
reminder_sent_at`. There is a unique constraint on `(plan_id, day)`.

Day status values (used for both `status` and `reminder_status`):

| Value | Meaning |
|---|---|
| `pending` | not sent yet |
| `sent` | delivered to WasenderAPI |
| `failed` | gave up (non-retryable error, or retries used up); can be sent by hand |
| `skipped` | date before the plan was created, plan was paused, number blocklisted, or a reminder no longer relevant |
| `missed` | portal was off longer than the catch-up window, or a reminder whose day has passed |

## 5. Plan lifecycle
- **Create**: the phone must be valid; `reminder_time` must be later than `send_time`; the sheet must
  have at least one date today or later. Past dates are stored as `skipped` ("Plan banne se pehle ki
  date"). The status becomes `active`. The uploaded temp file is deleted.
- **Pause**: `active` → `paused`. Nothing is sent.
- **Resume**: `paused` → `active`. Pending days before today become `skipped` ("Plan pause tha"),
  so no apology is sent for an intentional pause.
- **Edit**: name, phone, times and templates. The same time rule applies.
- **Replace sheet**: dates from today onward are replaced by the new sheet, except a day already
  `sent` (that one is kept along with its reminder). Past days stay as they are. The new sheet must
  contain a date today or later. A `completed` plan becomes `active` again.
- **Complete**: automatically, when no day has `status` or `reminder_status` equal to `pending`.
- **Delete**: removes the plan and all its days.

## 6. Scheduler rules
The loop runs every **30 s**. Per tick:

1. Every `pending` reminder of a date before today becomes `missed`. Reminders are never sent late.
2. If Settings `planner_auto_send` is off, nothing is sent (only the "send to everyone" buttons send).
   If there is no API key and mock mode is off, nothing is sent and days stay pending.
3. Each `active` plan is processed in turn, under that plan's lock. A plan that just failed waits
   **3 min** before the next try.

### Morning (when local time ≥ `send_time`)
Due days are the `pending` days with a date ≤ today.
- If none are due, nothing is sent.
- If only today is due, the **morning template** is sent.
- If earlier dates are due too, **one apology message** is sent with the missed days (oldest first)
  plus today's work, if there is any.
  - At most **7** missed days are included. Older ones become `missed` with no message.
  - Days sent this way get `late = true`, and their reminder becomes `skipped`.
- If the number is blocklisted, all due days become `skipped`.

### Night (when local time ≥ `reminder_time`)
A reminder goes out only if today's day is `sent`, its reminder is `pending`, the number is not
blocked, and **at least 60 min** have passed since the morning message.

### Between students
After a plan that sent something, the scheduler waits a random delay between Settings
min_delay and max_delay.

### Errors
| Error | Effect |
|---|---|
| 401 / 403 (session or API key) | Day stays `pending`; `last_error` is set; retried after the backoff |
| 429 | Wait `retry_after` (+0.5–2 s) and retry, up to 3 times per part |
| Network / 5xx | `attempts += 1`; once attempts > Settings `max_retries` → `failed` (reminder `skipped`) |
| Other 4xx (e.g. number not on WhatsApp) | `failed` at once; reminder `skipped` |
| Reminder error | Non-retryable → reminder `failed`; otherwise the error is kept and retried next tick |

A successful send clears `last_error`.

### Manual send (`POST /api/planner/days/{id}/send?kind=morning|reminder`)
- Sends the normal morning or reminder text for that date right away, under the plan lock.
- It is refused for a blocklisted number.
- A morning send marks the day `sent` (with `late = false`). If the date is today, a `skipped` or
  `failed` reminder goes back to `pending`, and a `completed` plan becomes `active` again.

### "Send to everyone now" buttons (`POST /api/planner/send-all?kind=morning|reminder`)
- Runs in the background for every `active` plan, one by one, with the Settings delay between
  students who got a message. Only one run at a time (a second press gives 409).
- `morning`: the same morning logic as the scheduler (catch-up and apology included) but **without
  waiting for `send_time`**. A student who already has today `sent` is not sent again.
- `reminder`: sends today's reminder now, **without `reminder_time` and without the 60 min gap**.
  It needs today's morning to be `sent`.
- Per-student result: `sent`, `catchup`, `already`, `blocked`, `failed` (with the error), `nothing`
  (no work today), `not_ready` (reminder, but morning not sent). The run stops early on a
  401/403 session error. It can be stopped from the UI.
- `GET /api/planner/today` gives the counts shown on the card: active, morning_due, catchup_due,
  morning_sent, morning_failed, no_work, reminder_ready, reminder_sent, blocked, plus the last job.

## 7. API (`/api/planner`)
| Method | Path | Purpose |
|---|---|---|
| GET | `/template.xlsx` | download the template sheet |
| GET | `/defaults` | default templates, placeholders, timezone, catch-up limit |
| POST | `/preview` | upload a sheet (`file`, optional `date_column`) → summary + days |
| POST | `/preview/{upload_id}` | re-parse with another `date_column` |
| POST | `/render` | the 3 messages for a preview (`upload_id` or `plan_id`, name, templates) |
| POST | `/plans` | create a plan |
| GET | `/plans` | list plans with stats and the next message |
| GET | `/plans/{id}` | plan detail with all days |
| PUT | `/plans/{id}` | edit (also `exam_date`, where `null` removes it, and `number_saved`) |
| POST | `/plans/{id}/saved` | `{"number_saved": true\|false}`, the quick ✅ tick |
| POST | `/plans/{id}/pause`, `/plans/{id}/resume` | pause / resume |
| POST | `/plans/{id}/replace-sheet` | upload a new sheet for the same student |
| POST | `/days/{id}/send` | send now (`kind=morning` or `reminder`) |
| DELETE | `/plans/{id}` | delete |
| GET | `/plans/{id}/report.csv` | per-day report (UTF-8 BOM, opens in Excel) |
| GET | `/status` | active plan count, local time, last scheduler tick |
| GET | `/today` | today's counts for the buttons (incl. `not_saved`) + last bulk job |
| POST | `/send-all?kind=morning\|reminder` | send to every active student now (background job) |
| GET | `/send-all` | progress / result of the bulk job |
| POST | `/send-all/stop` | stop the bulk job after the current student |

Settings: `PUT /api/settings` accepts `planner_send_time` and `planner_reminder_time`
(HH:MM, defaults 07:00 / 21:00) and `planner_auto_send` (bool, default true).

## 8. UI
- **Today card** (top of the list): today's date and counts, **📤 Aaj ka plan sab ko bhejo (n)** and
  **🌙 Raat ka reminder sab ko (n)** with a time estimate. Pressing one asks for confirmation, then
  shows a progress bar, the current student, a Stop button, and a result table (click a name to
  open that plan).
- **List**: one card per plan with name, status, number, date range, times, the next message
  (or last error), the exam countdown (when an exam date is set) and progress; buttons Template
  sheet, Refresh, New plan. Each card has a **☐ Number saved? / ✅ Number saved** toggle that does
  not open the plan. Filter chips above the list: all / ⚠️ not saved / ✅ saved, each with a count.
  A banner shows whether automatic sending is ON or OFF. The Today card also shows
  "⚠️ Number save nahi kiya: N", which opens the "not saved" filter.
- **New plan**: (1) name, number, final exam date (optional; the last one used is pre-filled,
  with "N din baqi" shown under it) and a "student saved the number" checkbox → (2) upload the sheet, with stats, date column, task columns,
  invalid rows and a per-day table → (3) times, with "make this the default" → (4) three templates
  with placeholder chips and Default buttons. On the right, a WhatsApp-style preview
  (Morning / Night / Apology tabs), a test send of the shown preview, and **Activate**.
- **Detail**: the header has the number-saved toggle and the exam countdown (or a hint to set the
  exam date). Actions: Pause/Resume, Edit (which also sets or clears the exam date), New sheet, Report,
  Delete. It shows stats, progress,
  filters (all / upcoming / sent / failed+missed / skipped) and a day table with tasks, morning
  status (late 🙏 badge, time, error) and reminder status, plus Send now / Send again and
  "Reminder abhi" for today. It refreshes every 20 s.
- **Settings**: a "Study Planner" card with automatic sending ON/OFF and the default times.

## 9. Constants
| Name | Value | Where |
|---|---|---|
| `TICK_SECONDS` | 30 | planner_scheduler.py |
| `MAX_CATCHUP_DAYS` | 7 | planner_scheduler.py |
| `REMINDER_GAP` | 60 min | planner_scheduler.py |
| `ERROR_BACKOFF` | 3 min | planner_scheduler.py |
| `WHATSAPP_LIMIT` | 4000 chars | planner.py |
| Template max length | 3000 chars | planner_routes.py |

## 10. Known limitations
- Nothing is sent while the portal is not running.
- Day names are in English; dates are always day-first (`12/01/2027` means 12 January).
- The planner has no daily limit of its own; the volume is 2 messages per student per day.
- A crash between "sent to WhatsApp" and "saved in DB" could resend that one message after a restart
  (very rare).

## 11. v1.4 (approved 2026-12-24)
Sections 1–10 describe v1.3. All of section 11 is built (phases 10 and 11) on branch `feature/v1.4`.

### 11.1 Daily note ("Important Note / Promotion") ✅
- Settings: `planner_note` (text, max 1000 chars), `planner_note_date` (the date it applies to),
  `planner_note_mode` (`today` | `until_cleared`, default `today`).
- The note is active when it is not empty and either the mode is `until_cleared` or
  `planner_note_date` is today.
- When active, it is added to every **morning** and **catch-up** message of that day, sent by the
  scheduler, the "send to everyone" button or "Send now":
  ```
  …tasks…

  ⏳ countdown line

  📌 *Important Note:*
  <note>
  ```
  If the template contains `{note}`, the note goes there instead and is not added at the end.
  Reminders do not get the note.
- Saving an empty note removes it. The note is trimmed; max 1000 characters (422 above that).
- UI: a text box with the mode switch at the bottom of the Today card, a status pill, a sample of
  how it will look, and the note in the live previews.
- API: `GET /api/planner/note` → `{note, mode, date, active, block, today, max_length}`;
  `PUT /api/planner/note` with `{note, mode}`.

### 11.2 Message to students ✅
- Recipients: plans chosen by hand or by filter: `number_saved` (all / saved / not saved), subject,
  status (`active` by default, `paused`, or both), and a name or number search. The subject filter
  uses `subjects` from `GET /plans`: the distinct values of the `Subject` column (header names
  `subject`, `subjects`, `mazmoon`, `course`, `course code`), split on `+ , / & ; |` and "and",
  compared without case.
- Text: `message` for everyone, or also `message_not_saved` (when not blank, students without ✅
  get that one). Placeholders `{name}`, `{countdown}`, `{days_left}`, `{total_days}`,
  `{exam_date}`, filled from the student's plan; nothing is added automatically. Max 3000 chars.
- One message per phone number: if a number has more than one chosen plan, it gets one message
  (the first plan's name).
- Sending: a background job like `send-all` (one at a time with the Settings delay, blocklisted
  numbers skipped, Stop also during the delay, a per-student result `sent` / `blocked` / `failed`
  with the group). It stops early on a 401/403 session error. Only one planner job (send-all or
  broadcast) runs at a time; a second start gives 409. The job lives in memory only.
- A test send of the rendered text (with a chosen student's data) to any number first.
- API: `POST /api/planner/broadcast` (`plan_ids`, `message`, `message_not_saved`) → the job plus
  `duplicates`; `GET /api/planner/broadcast` (progress); `POST /api/planner/broadcast/stop`;
  `POST /api/planner/broadcast/render` (`plan_id`, `message` → `text`);
  `POST /api/planner/broadcast/test` (`phone`, `message`, `plan_id`).
- Messages are not stored per day and do not change any `PlanDay`.

### 11.3 Subject-wise bulk update ✅
- **Subjects**: `GET /api/planner/subjects` → `[{subject, key, plan_count, plans: [{id, name, phone,
  status, number_saved, unsent_days, alone}]}]` for active and paused plans. Cells are split as in
  11.2; `alone = false` means the plan names the subject only inside combined cells.
- **Which days change**: only days of the chosen plans whose morning `status` is `pending` or
  `failed`. Sent, skipped and missed days never change (except a future empty `skipped` day made by
  an earlier update, which can take extra sequence days). Completed plans are not changed.
- **Mode A, Find & Replace** (`mode=replace`): `find` (required, ≤500), `replace` (≤1000, may be
  empty: the text is removed; a cell left empty is removed), `columns` (comma list; empty = all
  columns except Subject), `match_case` (default off). Plain text, not a regex. Applies to every
  unsent row that names the subject, including combined cells.
- **Mode B, new sequence** (`mode=sequence`, `file`): a sheet with a Din column (`Din`, `Day`,
  `Day no`, `#`, `Sr` …; an empty Din cell = same Din as above; without a Din column every row is
  the next Din). Din numbers are used for their order only. Subject and Date columns in the sheet
  are ignored; other columns are content (matched to the plan's columns without case; new ones are
  added to the plan's task columns). The plan's dates whose rows have exactly that subject are
  ordered; Din *k* belongs to the *k*-th date. On each unsent date, that subject's rows are replaced
  (in the same place) by Din *k*'s rows, with the plan's own Subject spelling. Fewer Din than dates:
  the leftover dates lose those rows; a date left with nothing becomes `skipped` (reminder too).
  More Din than dates: the extra Din go, one per date, on the dates after the subject's last date
  (never before today) and before the exam date: a date with no day gets a new `pending` day, an
  unsent day gets the rows added, a sent day is passed over. If they do not all fit (or no room in
  366 days without an exam date), that plan is left unchanged with a message. Combined cells are
  never changed in this mode; a warning says how many such days there are.
  Template: `GET /api/planner/subject-template.xlsx`.
- **Preview**: `POST /api/planner/subject-update/preview` (form: `mode`, `subject`, `plan_ids`
  comma list, and the mode's fields) → `{preview_id, totals {plans, plans_changed, plans_skipped,
  days_changed, days_cleared, days_added, replacements}, sequence (Mode B summary), plans: [{plan_id,
  name, skipped, warnings, replacements, add_columns, changes: [{date, kind change|clear|append|new,
  old, new}]}]}`. Nothing is saved. Previews live in memory for 1 hour (last 20).
- **Apply**: `POST /api/planner/subject-update/apply` `{preview_id, notice_message}`, under each
  plan's lock. Each change is checked against the database again (same rows and status; a new date
  still free); a plan that no longer matches is skipped whole. A preview can be applied once (then
  410). Result: `{edit_id, applied, skipped, days, notice}`. With `notice_message`, the changed
  students get it as a broadcast (11.2), `{name}` and `{subject}` filled in.
- **Undo**: table `plan_edits` (`id, created_at, kind, subject, summary, data, undone_at,
  undo_result`); `data` keeps, per plan, each changed day's before and after state, the days it
  created and the task columns before and after. `POST /api/planner/subject-update/{id}/undo`
  restores a day only if it is still `pending` / `failed` / `skipped` with the rows the update
  wrote; created days are deleted on the same condition; others are listed in `undo_result.not_restored`.
  An update can be undone once (then 409). `GET /api/planner/subject-update/history` lists the last 20.

### 11.4 Safety during the update ✅
- `init_db()` copies `data/portal.db` to `data/backups/portal-<date-time>-before-update.db` (SQLite
  backup API) before it adds a table or a column. No copy is made when nothing changes.
- Only new tables and columns; nothing renamed or removed, so v1.3 code still runs on the new database.
