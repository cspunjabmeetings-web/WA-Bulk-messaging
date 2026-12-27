# Study Planner — Intent

## Why this exists
The portal already sends one-off bulk WhatsApp campaigns. Teachers and academies also need something
recurring: every student has a **date-wise study plan** (what to study on which day), and the student
should be reminded **every day, automatically**, without the teacher sending anything by hand.

The Study Planner tab turns one Excel sheet per student into a daily WhatsApp routine:

- **Morning:** "Today's study plan" with that date's work.
- **Night:** a reminder asking whether today's work is done.

## Who uses it
- **Teacher / academy owner** (the portal user): builds a plan sheet for each student, uploads it,
  sets times, and checks the report.
- **Student** (the message receiver): only receives WhatsApp messages and has nothing to install.

## Decisions made by the owner (2026-12-18)
1. **One student = one sheet.** No master sheet with many students (that may come later).
2. **Time per student.** A default time is set once (Settings) and pre-filled on every new plan;
   each plan can change it to fit that student.
3. **When the portal was off:** at the next send time the student gets an **apology** together with
   **the missed days' work and today's work**.
4. **The night reminder is required** for every day that has work.
5. **A downloadable template sheet** that the teacher fills in for each student.

### Later decisions
- **2026-12-18 (deployment):** the portal stays on the owner's local PC for now. Hosting it on the web,
  plus a daily report to the admin's WhatsApp number, is postponed to the next version.
- **2026-12-18 (one button):** when the owner opens the portal, **one button** sends today's plan to
  every student. Automatic sending at each student's own time can be turned **ON/OFF** in Settings.
- **2026-12-18 (v1.3, exam campaign):** for the free Final/Annual exam campaign, each plan can have
  the **final exam date**, and every message ends with how many days are left out of the total.
  This keeps the student aware of the time left.
- **2026-12-18 (v1.3, WhatsApp policy):** the owner asks each student to save their number and
  **ticks "number saved"** in the planner for those who confirm. This lowers the risk of the number
  being reported or banned. The tick is a marker: it does not block sending.
- **2026-12-24 (v1.4, fixing mistakes):** plans often contain mistakes, for example a subject's
  final term syllabus written wrongly. With many plans, fixing them one by one with "Replace sheet"
  is too slow. The owner wants to **pick one subject, pick the students (one, some or all), and fix
  that subject in all of them at once**, in two ways:
  1. **Find & Replace** a piece of text in that subject's rows.
  2. **Upload a new day-by-day sequence** for that subject (no dates). Each student keeps their own
     dates; only the content of that subject's unsent days changes.
- **2026-12-24 (v1.4, message to students):** the owner wants to send **one message to selected
  active planner students**: hand-picked (10, 5…), all, or by filter. The main filter is
  **number saved / not saved**, so that saved students can get one message and not-saved students
  a different one.
- **2026-12-24 (v1.4, daily note):** next to the daily send buttons there is a text box
  **"Important Note / Promotion"**. Whatever is written there is added at the end of that day's
  plan message for every active student, in the same format.
- **2026-12-24 (future, v2):** the owner will rent a **private VPS**. Each subject's syllabus will
  live there once (a **Subject Library**), divided into days. Plans will be linked to subjects, so
  when a syllabus is replaced, every linked student's upcoming days update by themselves. Until
  then, the v1.4 tools above are the way to fix mistakes.
- **2026-12-24 (safety):** the portal is live and the code is on GitHub. New work must never break
  the running portal, and there must always be a working backup (code and database) to go back to.

## Goals
- No daily manual work after a plan is uploaded.
- Never send the same day twice; never lose progress after a restart.
- Safe for the WhatsApp number: messages go one by one with delays, and the blocklist is respected.
- Simple for a non-technical teacher: plain Excel, a live preview, a test send, and messages in Roman Urdu.
- Students feel the deadline: a countdown to the final exam in every message.
- Respect WhatsApp's policy: the owner can see who has saved the number.
- A mistake in one subject can be fixed in many plans at once, with a preview first and an undo.
- The owner can reach selected students, or add a note to everyone's daily message, without
  leaving the planner.
- Updates never break the live portal: there is always a backup to go back to.

## Non-goals (for now)
- Several students in one sheet, or one plan shared by a group.
- Reading student replies (for example "done") or tracking completion from replies.
- Images or PDFs in planner messages.
- Sending while the portal is not running. The portal runs on the user's PC; for 24/7 sending
  it must be hosted on a server (planned for the next version).
- Checking automatically whether a student really saved the number (WhatsApp does not tell us).
  The tick is set by hand.

## Success looks like
A teacher uploads a 30-day plan once. For 30 days the student gets the right work every morning and
a reminder every night. If the PC was off for a day, the student gets one polite catch-up message,
and the teacher can see each day's status in one table and export it.
