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

## Goals
- No daily manual work after a plan is uploaded.
- Never send the same day twice; never lose progress after a restart.
- Safe for the WhatsApp number: messages go one by one with delays, and the blocklist is respected.
- Simple for a non-technical teacher: plain Excel, a live preview, a test send, and messages in Roman Urdu.

## Non-goals (for now)
- Several students in one sheet, or one plan shared by a group.
- Reading student replies (for example "done") or tracking completion from replies.
- Images or PDFs in planner messages.
- Sending while the portal is not running. The portal runs on the user's PC; for 24/7 sending
  it must be hosted on a server.

## Success looks like
A teacher uploads a 30-day plan once. For 30 days the student gets the right work every morning and
a reminder every night. If the PC was off for a day, the student gets one polite catch-up message,
and the teacher can see each day's status in one table and export it.
