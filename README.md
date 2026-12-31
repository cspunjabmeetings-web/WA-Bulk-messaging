# WA Bulk Portal — v1.4

A small, production-style web portal for sending WhatsApp messages (text + optional image or video) to a list of numbers from a CSV/Excel file, using **[WasenderAPI](https://wasenderapi.com/api-docs)**. It runs on your own PC like a desktop app (opens in the browser) or on a server.

## Features (v1)
- **Upload CSV / Excel** (.csv, .xlsx, .xls), drag and drop
- **Finds the phone column automatically** (you can change it), cleans numbers to international format
  (`03001234567`, `0300-1234567`, `923001234567`, `0092…` → `+923001234567`), removes duplicates, lists invalid rows
- **Personalised messages** with `{name}`, `{City}` or any column from the file, and WhatsApp formatting (`*bold*`, `_italic_`)
- **Image or video attachment** (JPG/PNG max 5 MB, MP4/3GP max 50 MB), sent with the text as its caption. It is uploaded once to WasenderAPI and re-uploaded automatically after 20 h, because their media links expire after 24 h
- **Live WhatsApp-style preview** and a **test message** to your own number
- **Safe background sending**: one message at a time, a random delay between messages, a longer break after every batch, a daily limit, automatic handling of WasenderAPI `429 retry_after`, and retries with backoff on network errors
- **Live report**: Sent / Failed / Pending counts, a progress bar, a per-number status table with search and filter, and the error reason for each failed number
- **Pause / Resume / Cancel / Retry failed**, and **Export report as CSV** (opens in Excel)
- **Survives a restart**: all progress is kept in SQLite. A campaign that was running comes back as *paused* and continues from where it stopped
- **Blocklist (do-not-contact list)**: add numbers that replied STOP or sent an abusive reply (typed in, imported from a file, or with the ⛔ Block button in the report). Blocked numbers are removed when a file is uploaded, and checked once more right before each message is sent
- Optional **password login** (needed when it runs on a server)
- **Test mode** (`WASENDER_MOCK=1`): try everything without sending real messages

## Study Planner (v1.2)
Send each student **that day's study work every morning** and a **reminder every night**, from a date-wise Excel sheet.
- **One student = one sheet.** *Study Planner → New plan →* student name + WhatsApp number + upload the sheet.
- **Template sheet**: *Study Planner → ⬇ Template sheet* gives a ready Excel (Date, Day, Subject, Topic, Task, Notes) with examples and an instructions tab.
  Any extra column you add also appears in the message. Several tasks on one date = several rows; an empty Date cell means "same date as the row above" (merged cells work).
  Dates like `18-12-2026`, `18/12/2026`, `2026-12-18`, `18 Dec 2026` and real Excel dates are all understood (day comes first, as in Pakistan).
- **Time for each student**: morning time + night reminder time per plan. The default for new plans is set in *Settings → Study Planner – default time* (or with "make this the default" on the form). Times are Pakistan time (`TIMEZONE` in `.env`).
- **Three editable messages** with a live WhatsApp preview and a test send: morning (`{name} {date} {day} {tasks}` + any column), night reminder, and the "sorry" message.
- **If the portal was off** on some days: at the next send time (or as soon as it starts, if that time has passed) the student gets **one message with an apology, the missed days' work and today's work**. At most 7 missed days are included (older ones are marked *missed*). A missed night reminder is not sent the next day.
- **One button for everyone**: *Study Planner → 📤 Aaj ka plan sab ko bhejo* sends today's plan to every active student right now (whatever their time), with live progress and a per-student result. Students who already got today's plan are skipped; missed days go with the apology. A second button sends tonight's reminder to everyone.
- **Automatic sending ON/OFF** (*Settings → Study Planner*): ON = each student gets messages at their own time while the portal is open; OFF = nothing goes out by itself, only with the two buttons.
- **Pause / Resume** (days that passed during a pause are skipped, with no apology), **Edit**, **upload a new sheet** (today and future dates are replaced, history stays), **Send now / Send again** for any day, **Report CSV**.
- **Exam countdown (v1.3)**: give a plan its final exam date (on the New plan form or with ✏️ Edit). Every message then ends with
  "⏳ *Paper shuru hone mein 23 din baqi hain* (kul 60 din mein se · Exam: 01-03-2027)". "Kul" counts from the first day of the sheet. The day before, it says "Kal se paper shuru hain"; on exam day, "Best of luck"; after that, nothing.
  Put `{countdown}` in a template to place the line yourself; `{days_left}`, `{total_days}` and `{exam_date}` also work. Leave the date empty for no countdown.
- **"Number saved" tag (v1.3)**: a ✅ tick on every plan (in the list and on the plan page) for students who confirmed they saved your number. This follows WhatsApp's policy of messaging only people who know you. Filter the list by *Number save nahi kiya*; the Today card shows how many are left. The tag is only a marker: sending does not depend on it.
- Uses the same safety as campaigns: blocklist check, random delay between students, 429 waits and retries.
- **📌 Important Note / Promotion (v1.4)**: a text box at the bottom of the Today card. What you save there is added at the end of every
  morning (and "sorry") message of that day, after the countdown, by the button and by automatic sending. "Sirf aaj" clears it the next
  day; "Jab tak main na hataun" keeps it. Night reminders never get it. `{note}` places it yourself in a template.
- **✉️ Students ko message (v1.4)**: pick planner students by hand, "select all", or with filters (number saved / not saved, status,
  subject, search) and send one message. Optionally a second message for students who have not saved your number. `{name}`,
  `{countdown}`, `{days_left}`, `{exam_date}` work. One message per number, blocklist respected, test send first, live progress and Stop.
- **🛠 Subject update (v1.4)**: fix one subject in many plans at once. Pick the subject and the students, then either
  **Find & Replace** a text in that subject's rows, or upload a **new day-by-day sequence** (`Din | Topic | Task | Notes`, no dates;
  ⬇ template on the screen) that goes onto each student's own dates. Only days not sent yet change. **Preview** first, then apply
  (with an optional notice to those students), and **↩️ Wapas karein** (undo) in the history.
- ⚠️ Messages only go out **while the portal is running** (PC on, `run.bat` open). For sending that never stops, run it on a server/VPS.

## Quick start (Windows)
1. Install **Python 3.11+** from python.org. Tick "Add Python to PATH" during install.
2. Unzip this folder and double-click **`run.bat`**. The first run installs dependencies, then opens `http://127.0.0.1:8000`.
3. In WasenderAPI: create a session → scan the QR code from WhatsApp (*Linked devices*) → copy the session's **API Key**.
4. In the portal: **Settings → paste the API key → Save → Test connection** (it should show "WhatsApp connected").
5. **New campaign** → upload the file → write the message / attach an image → *Send test* → **Start sending**.

Linux/Mac: `./run.sh`. Manual start: `pip install -r requirements.txt && python -m app.main`

> For a first try with no real sending: in `.env` set `WASENDER_MOCK=1`.

## Tech stack & structure
| Layer | Choice | Why |
|---|---|---|
| Backend | **FastAPI** (Python, async) | Fast, typed, auto API docs at `/docs` |
| Sending | asyncio background task + `httpx` | Non-blocking, one worker per campaign |
| Database | **SQLite** + SQLAlchemy 2 | No setup needed; can switch to Postgres later by changing the URL |
| Files | pandas + openpyxl, `phonenumbers` (Google's libphonenumber) | Reliable Excel/CSV parsing and number validation |
| Frontend | HTML + **Alpine.js** + **Tailwind** (bundled locally) | No build step, works offline |

```
app/
  main.py                  FastAPI app, login middleware, static files
  config.py                .env settings
  db.py, models.py         SQLite + tables (campaigns, recipients, settings, study_plans, plan_days)
  api/routes.py            REST API used by the UI
  api/planner_routes.py    REST API of the Study Planner tab
  services/
    wasender.py            WasenderAPI client (+ mock client)
    contacts.py            CSV/Excel reading, number cleaning, {placeholders}
    campaign_runner.py     background sender: delays, 429, retries, pause/resume
    settings_store.py      API key and speed settings (saved in the DB)
    blocklist.py           do-not-contact list helpers
    planner.py             study-plan sheet reading, date parsing, messages, template sheet
    planner_scheduler.py   background loop: morning plan, night reminder, "sorry" catch-up
static/                    index.html, app.js, login.html, vendor/ (alpine, css)
frontend/                  Tailwind source (rebuild only if you change the UI classes)
```

## WasenderAPI endpoints used
- `POST /api/send-message` — `{ "to": "+92…", "text": "…", "imageUrl": "…" }` (or `"videoUrl"`)
- `POST /api/upload` — base64 image or raw video file → `publicUrl` (valid for 24 h)
- `GET /api/status` — session connection status

All three use the header `Authorization: Bearer <session API key>`.

**Rate limits** (from WasenderAPI docs): Trial = **1 msg/min, 50/day**. Paid = 256/min. With *Account Protection* on = 1 msg / 5 s. If you are on the trial plan, set the minimum delay in Settings to **60 s or more**.

## Honest note on "no restrictions"
No tool can promise that WhatsApp will never restrict a number. WasenderAPI connects through WhatsApp Web (it is not Meta's official Business API), and WhatsApp bans numbers mostly because people **report or block** them. This portal lowers the risk (slow random sending, batches, daily limit, personalised text, one worker), but these habits matter most:
- Send only to people who know you or have agreed to receive messages, and add a "Reply STOP" line
- With a new number, start at 50–100 messages a day and increase slowly
- Don't send the same text to thousands of strangers

## Updating and going back (v1.4)
- `main` on GitHub is what runs. Every release is tagged (`v1.3-stable`, `v1.4.0`).
- Before an update the portal copies `data/portal.db` to `data/backups/` by itself when the database needs a new table or column.
  Also keep your own copy of `data/` and `.env` outside the folder (they are not on GitHub).
- **Back to v1.3**: close the portal, run `git checkout v1.3-stable`, put the backup copy back as `data\portal.db`
  (delete `portal.db-wal` and `portal.db-shm`), start `run.bat`. To return: `git checkout main`.
- Tests: see `tests/README.md` (mock sender, temporary database).

## Security
- Keep the `.env` file and the `data/` folder private. The API key is stored in `data/portal.db`.
- If you put the portal on a server: set `PORTAL_PASSWORD` and `SECRET_KEY`, and use HTTPS (Nginx/Caddy).

## Changelog
- **1.5** Campaigns: video attachment (MP4/3GP, max 50 MB) with the text as caption; "Send test" also sends the image / video; the media
  link is refreshed during campaigns longer than 20 h
- **1.4.1** Study Planner: 🔁 buttons send today's failed plans / reminders again; an unpaid WasenderAPI subscription now stops the
  run and keeps the messages pending instead of marking every student failed
- **1.4** Study Planner: daily Important Note / Promotion, message to chosen students (saved / not-saved filter), subject-wise bulk
  update (find & replace or new sequence) with preview and undo; automatic database backup before a database upgrade (`data/backups/`)
- **1.3** Study Planner: final exam countdown at the end of every message; "number saved" tag with a filter
- **1.2** Study Planner tab: date-wise plan per student, morning message + night reminder, apology catch-up after downtime, template sheet, default times in Settings
- **1.1** Blocklist tab, 'Skipped' count in reports, phone search accepts 03xx format, uvicorn without extras (Python 3.15 install fix)
- **1.0** First release

## Ideas for v2
Auto-add to the blocklist when someone replies STOP (WasenderAPI webhook) · one combined daily limit for the whole number · Multiple users/roles · scheduled campaigns · several WhatsApp numbers · contact lists/groups with an opt-out list · delivery/read receipts through the WasenderAPI webhook · video/PDF attachments · message templates · dashboard charts · Docker + Postgres · a real desktop installer (.exe) using PyInstaller or Tauri
