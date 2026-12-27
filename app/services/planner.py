"""Study planner: read a date-wise plan sheet, build the daily WhatsApp messages, make the template sheet.

Sheet format (one student per sheet, first worksheet is read):

    Date       | Day    | Subject   | Topic      | Task                          | Notes
    18-12-2026 | Friday | Biology   | Ch 3 Cell  | Read p.45-52, MCQs 1-20       | Test on Friday
    (empty)    |        | Chemistry | Ch 2       | Exercise Q1-Q5                |      <- same date (merged cell)

* The date column is found by its header (Date / Tareekh / تاریخ) or by its values.
* An empty date cell means "same date as the row above" (merged cells in Excel).
* All rows of one date go out together in ONE message.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path

from app.config import settings
from app.services.contacts import ContactFileError, Table, read_table, render_message

# ------------------------------------------------------------------ time
try:
    from zoneinfo import ZoneInfo

    LOCAL_TZ: tzinfo = ZoneInfo(settings.timezone)
except Exception:  # Windows without tzdata: Pakistan is always UTC+5 (no daylight saving)
    LOCAL_TZ = timezone(timedelta(hours=5), "PKT")


def local_now() -> datetime:
    return datetime.now(LOCAL_TZ)


def parse_hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def fmt_date(d: date) -> str:
    return d.strftime("%d-%m-%Y")


def day_name(d: date) -> str:
    return WEEKDAYS[d.weekday()]


# ------------------------------------------------------------------ dates in the sheet
DATE_HEADER_HINTS = ("date", "tareekh", "tarikh", "تاریخ")
# Columns that only repeat the date; they are not shown in {tasks} because {day} already says it.
DAY_HEADER_NAMES = {"day", "days", "din", "weekday", "week day", "دن"}
NOTE_HEADER_NAMES = {"note", "notes", "remark", "remarks", "hint", "hints", "tip", "tips", "comment", "comments"}

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d",
    "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y", "%d.%m.%y",
    "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y", "%d-%b-%y", "%d %b %y",
    "%b %d %Y", "%B %d %Y",
)
_WEEKDAY_WORD = re.compile(
    r"\b(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(day|nesday|sday|urday)?\b\.?", re.IGNORECASE)


def parse_date(raw: str) -> date | None:
    """'18-12-2026', '18/12/2026', '2026-12-18', '18 Dec 2026', 'Friday, 18 Dec 2026', Excel serial 46374."""
    s = str(raw or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d{5}(\.0+)?", s):  # Excel date serial number (cell formatted as number)
        n = int(float(s))
        if 30000 <= n <= 80000:
            return date(1899, 12, 30) + timedelta(days=n)
        return None
    s = _WEEKDAY_WORD.sub(" ", s)
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)   # 18th Dec
    s = re.sub(r"[,]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -/")
    s = re.sub(r"\s*([-/.])\s*", r"\1", s)                               # "18 - 12 - 2026"
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def detect_date_column(table: Table) -> str:
    best, best_score = None, -1.0
    for col in table.columns:
        values = [v for v in table.column(col)[:60] if v.strip()]
        ratio = (sum(1 for v in values if parse_date(v)) / len(values)) if values else 0.0
        score = ratio + (0.5 if any(h in col.lower() for h in DATE_HEADER_HINTS) else 0.0)
        if score > best_score:
            best, best_score = col, score
    if best is None or best_score < 0.5:
        raise ContactFileError("Sheet mein Date column nahi mila. Pehle column mein dates likhein "
                               "(maslan 18-12-2026) ya Date column khud chunein.")
    return best


@dataclass
class PlanSheet:
    columns: list[str]
    date_column: str
    task_columns: list[str]
    total_rows: int
    days: dict[date, list[dict]] = field(default_factory=dict)   # date -> rows (task columns only)
    invalid: list[dict] = field(default_factory=list)            # {"row", "raw", "reason"}

    def summary(self, today: date, sample_days: int = 400) -> dict:
        ordered = sorted(self.days)
        upcoming = [d for d in ordered if d >= today]
        return {
            "columns": self.columns,
            "date_column": self.date_column,
            "task_columns": self.task_columns,
            "total_rows": self.total_rows,
            "day_count": len(ordered),
            "upcoming_count": len(upcoming),
            "past_count": len(ordered) - len(upcoming),
            "first_day": ordered[0].isoformat() if ordered else None,
            "last_day": ordered[-1].isoformat() if ordered else None,
            "invalid_count": len(self.invalid),
            "sample_invalid": self.invalid[:20],
            "days": [{"date": d.isoformat(), "date_label": fmt_date(d), "day": day_name(d),
                      "past": d < today, "row_count": len(self.days[d]),
                      "tasks": format_tasks(self.days[d], self.task_columns)}
                     for d in ordered[:sample_days]],
        }


def parse_plan_sheet(path: Path, date_column: str | None = None) -> PlanSheet:
    table = read_table(path)
    if date_column and date_column not in table.columns:
        raise ContactFileError(f"Column '{date_column}' sheet mein nahi hai.")
    date_column = date_column or detect_date_column(table)
    task_columns = [
        c for c in table.columns
        if c != date_column and c.strip().lower() not in DAY_HEADER_NAMES
        # a header-less column (column_5) only counts if something is written in it
        and (not re.fullmatch(r"column_\d+", c) or any(r.get(c, "").strip() for r in table.rows))
    ]

    sheet = PlanSheet(columns=list(table.columns), date_column=date_column, task_columns=task_columns,
                      total_rows=len(table.rows))
    current: date | None = None
    for idx, row in enumerate(table.rows, start=2):  # row 1 = header
        raw = str(row.get(date_column, "")).strip()
        content = {c: str(row.get(c, "")).strip() for c in task_columns if str(row.get(c, "")).strip()}
        if raw:
            d = parse_date(raw)
            if d is None:
                sheet.invalid.append({"row": idx, "raw": raw, "reason": "Date samajh nahi aayi"})
                current = None
                continue
            current = d
        elif current is None:
            if content:
                sheet.invalid.append({"row": idx, "raw": "", "reason": "Date khali hai"})
            continue
        if not content:
            continue  # a date with nothing to study
        sheet.days.setdefault(current, []).append(content)
    if not sheet.days:
        raise ContactFileError("Sheet mein koi date wala kaam nahi mila.")
    return sheet


# ------------------------------------------------------------------ messages
DEFAULT_MESSAGE_TEMPLATE = (
    "Assalam o Alaikum {name} 👋\n"
    "📅 *Aaj ka Study Plan – {date} ({day})*\n\n"
    "{tasks}\n\n"
    "Allah aap ko kamyab kare! 💪"
)
DEFAULT_REMINDER_TEMPLATE = (
    "Assalam o Alaikum {name} 🌙\n"
    "*Raat ka reminder – {date} ({day})*\n\n"
    "Aaj ka kaam ye tha:\n{tasks}\n\n"
    "Kya aap ne aaj ka saara kaam mukammal kar liya? ✅\n"
    "Agar kuch reh gaya hai to sone se pehle mukammal kar lein. Shab bakhair! 🤲"
)
DEFAULT_CATCHUP_TEMPLATE = (
    "Assalam o Alaikum {name} 🙏\n"
    "*Maazrat!* Technical wajah se pichle {missed_count} din ka study plan waqt par nahi bhej saka. "
    "Neeche pichla kaam bhi hai aur aaj ka bhi.\n\n"
    "{missed_tasks}\n\n"
    "{today_tasks}\n\n"
    "Pichla kaam bhi jald mukammal kar lein. Allah aap ko kamyab kare! 💪"
)
COUNTDOWN_KEYS = ["countdown", "days_left", "total_days", "exam_date"]
PLACEHOLDER_HELP = {
    "message": ["name", "date", "day", "tasks", *COUNTDOWN_KEYS, "note"],
    "reminder": ["name", "date", "day", "tasks", *COUNTDOWN_KEYS],
    "catchup": ["name", "missed_count", "missed_tasks", "today_tasks", *COUNTDOWN_KEYS, "note"],
    "broadcast": ["name", *COUNTDOWN_KEYS],
}
SUBJECT_HEADER_NAMES = {"subject", "subjects", "mazmoon", "course", "course code", "course_code", "مضمون"}
WHATSAPP_LIMIT = 4000  # WhatsApp allows 4096; keep a little room


def format_tasks(rows: list[dict], columns: list[str]) -> str:
    """Rows of one date -> numbered WhatsApp list. First value bold, second after a dash,
    the rest on their own lines, Notes/Remarks with 📝."""
    blocks = []
    for row in rows:
        main = [row[c] for c in columns if row.get(c) and c.strip().lower() not in NOTE_HEADER_NAMES]
        notes = [row[c] for c in columns if row.get(c) and c.strip().lower() in NOTE_HEADER_NAMES]
        if not main and not notes:
            continue
        lines = []
        if main:
            head = f"*{main[0]}*" + (f" – {main[1]}" if len(main) > 1 else "")
            lines.append(head)
            lines.extend(f"   {v}" for v in main[2:])
        lines.extend(f"   📝 {v}" for v in notes)
        blocks.append(lines)
    if len(blocks) == 1:
        return "\n".join(line.strip() if i else line for i, line in enumerate(blocks[0]))
    return "\n".join(f"{n}. {lines[0]}" + "".join(f"\n{l}" for l in lines[1:])
                     for n, lines in enumerate(blocks, start=1))


# ------------------------------------------------------------------ exam countdown
@dataclass(frozen=True)
class Exam:
    """Final exam date of a plan. `start` = first day of the plan, so "kul X din" is the whole prep time."""
    date: date
    start: date

    def days_left(self, on: date) -> int:
        return (self.date - on).days

    def total_days(self, on: date) -> int:
        return max((self.date - self.start).days, self.days_left(on), 0)


def countdown_line(exam: Exam | None, on: date) -> str:
    if not exam:
        return ""
    left = exam.days_left(on)
    if left > 1:
        return (f"⏳ *Paper shuru hone mein {left} din baqi hain*\n"
                f"(kul {exam.total_days(on)} din mein se · Exam: {fmt_date(exam.date)})")
    if left == 1:
        return "⏳ *Kal se aap ke paper shuru hain!* Aaj achhi tarah revision kar lein. 🤲"
    if left == 0:
        return "🎯 *Aaj se aap ke paper shuru hain* – Best of luck! 🤲"
    return ""   # exam is over: no countdown


def countdown_vars(exam: Exam | None, on: date) -> dict:
    if not exam:
        return {k: "" for k in COUNTDOWN_KEYS}
    left = exam.days_left(on)
    return {"countdown": countdown_line(exam, on), "days_left": str(max(left, 0)),
            "total_days": str(exam.total_days(on)), "exam_date": fmt_date(exam.date)}


def note_block(note: str) -> str:
    """The daily "Important Note / Promotion" as it appears in the message ('' for no note)."""
    note = (note or "").strip()
    return f"📌 *Important Note:*\n{note}" if note else ""


def _has(template: str, key: str) -> bool:
    return re.search(r"\{\s*" + key + r"\s*\}", template, re.IGNORECASE) is not None


def _finish(template: str, variables: dict) -> str:
    """Fill the template. The countdown, then the daily note, go at the end, unless the template
    places {countdown} / {note} itself."""
    variables = {**variables, "note": variables.get("note", "")}
    text = render_message(template, variables)
    line = variables.get("countdown", "")
    if line and not _has(template, "countdown"):
        text = f"{text}\n\n{line}"
    if variables["note"] and not _has(template, "note"):
        text = f"{text}\n\n{variables['note']}"
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _vars(name: str, d: date, rows: list[dict], columns: list[str], exam: Exam | None) -> dict:
    variables = dict(rows[0]) if rows else {}      # {Subject}, {Topic}... = first row of the date
    variables.update({"name": name, "date": fmt_date(d), "day": day_name(d),
                      "tasks": format_tasks(rows, columns), **countdown_vars(exam, d)})
    return variables


def render_day(template: str, name: str, d: date, rows: list[dict], columns: list[str],
               exam: Exam | None = None, note: str = "") -> str:
    template = template or DEFAULT_MESSAGE_TEMPLATE
    return _finish(template, {**_vars(name, d, rows, columns, exam), "note": note_block(note)})


def render_reminder(template: str, name: str, d: date, rows: list[dict], columns: list[str],
                    exam: Exam | None = None) -> str:
    template = template or DEFAULT_REMINDER_TEMPLATE
    return _finish(template, _vars(name, d, rows, columns, exam))


def render_catchup(template: str, name: str, missed: list[tuple[date, list[dict]]],
                   today: tuple[date, list[dict]] | None, columns: list[str],
                   exam: Exam | None = None, on: date | None = None, note: str = "") -> str:
    missed_blocks = "\n\n".join(f"📌 *Pichla kaam – {fmt_date(d)} ({day_name(d)})*\n{format_tasks(rows, columns)}"
                                for d, rows in missed)
    if today:
        d, rows = today
        today_block = f"📅 *Aaj ka kaam – {fmt_date(d)} ({day_name(d)})*\n{format_tasks(rows, columns)}"
    else:
        today_block = "📅 Aaj ke liye koi naya kaam nahi hai."
    on = on or (today[0] if today else max(d for d, _ in missed))
    return _finish(template or DEFAULT_CATCHUP_TEMPLATE, {
        "name": name, "missed_count": str(len(missed)),
        "missed_tasks": missed_blocks, "today_tasks": today_block, **countdown_vars(exam, on),
        "note": note_block(note),
    })


def render_broadcast(template: str, name: str, exam: Exam | None, on: date) -> str:
    """A one-off message to a planner student. Placeholders only where written (no automatic countdown)."""
    text = render_message(template, {"name": name, **countdown_vars(exam, on)})
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def subject_key(value) -> str:
    """'  cs101 ' and 'CS101' are the same subject."""
    return " ".join(str(value or "").split()).casefold()


def row_subject(row: dict) -> str:
    """The Subject cell of a sheet row ('' when the sheet has no Subject column)."""
    for k, v in row.items():
        if str(k).strip().casefold() in SUBJECT_HEADER_NAMES and str(v or "").strip():
            return " ".join(str(v).split())
    return ""


_SUBJECT_SPLIT = re.compile(r"\s*(?:[+,/&;|]|\band\b)\s*", re.IGNORECASE)


def split_subjects(cell: str) -> list[str]:
    """'CS201 + CS101, ENG101' -> ['CS201', 'CS101', 'ENG101'] (one cell can name several subjects)."""
    return [part for part in (" ".join(x.split()) for x in _SUBJECT_SPLIT.split(cell or "")) if part]


def plan_subjects(days_rows) -> list[str]:
    """Distinct subjects in a plan (first spelling kept), sorted. Combined cells are split."""
    seen: dict[str, str] = {}
    for rows in days_rows:
        for row in rows or []:
            for sub in split_subjects(row_subject(row)):
                seen.setdefault(subject_key(sub), sub)
    return sorted(seen.values(), key=str.casefold)


def split_message(text: str, limit: int = WHATSAPP_LIMIT) -> list[str]:
    """Split a long text at blank lines (then at lines) so every part fits in one WhatsApp message."""
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for para in text.split("\n\n"):
        pieces = [para] if len(para) <= limit else \
            [para[i:i + limit] for i in range(0, len(para), limit)]
        for piece in pieces:
            candidate = f"{current}\n\n{piece}" if current else piece
            if len(candidate) <= limit:
                current = candidate
            else:
                if current:
                    parts.append(current)
                current = piece
    if current:
        parts.append(current)
    return parts


# ------------------------------------------------------------------ template sheet
def build_template_xlsx(start: date) -> bytes:
    """A ready-to-fill Excel: example rows + instructions sheet (Roman Urdu)."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Study Plan"
    headers = ["Date", "Day", "Subject", "Topic", "Task", "Notes"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="059669")
    thin = Side(style="thin", color="D1D5DB")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22

    examples = [
        (0, "Biology", "Ch 3 – Cell Structure", "Page 45-52 parhein, MCQs 1-20 solve karein", "Friday ko test hai"),
        (0, "Chemistry", "Ch 2 – Atomic Structure", "Exercise Q1-Q5 likhein", ""),
        (1, "Physics", "Ch 4 – Motion", "Numericals 1-10 solve karein", "Formulas yaad karein"),
        (1, "English", "Essay", "'My Hobby' essay likhein (200 words)", ""),
        (2, "Biology", "Ch 3 – Revision", "Poora chapter revise karein", "Kal test hai"),
        (3, "Biology", "Ch 3 – Test", "Chapter 3 ka self-test dein", "Mistakes note karein"),
    ]
    for offset, subject, topic, task, notes in examples:
        ws.append([start + timedelta(days=offset), None, subject, topic, task, notes])
    last_row = 200
    for r in range(2, last_row + 1):
        ws.cell(r, 1).number_format = "DD-MM-YYYY"
        ws.cell(r, 2).value = f'=IF(A{r}="","",TEXT(A{r},"dddd"))'
        for c in range(1, len(headers) + 1):
            cell = ws.cell(r, c)
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            cell.alignment = Alignment(vertical="top", wrap_text=c >= 3)
    for r in range(2, 2 + len(examples)):
        for c in range(1, len(headers) + 1):
            ws.cell(r, c).fill = PatternFill("solid", fgColor="F0FDF4")
    for col, width in zip("ABCDEF", (14, 12, 16, 28, 44, 28)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2020,1,1)", allow_blank=True,
                        showErrorMessage=True, errorTitle="Date galat hai",
                        error="Date is tarah likhein: 18-12-2026")
    ws.add_data_validation(dv)
    dv.add(f"A2:A{last_row}")

    info = wb.create_sheet("Instructions")
    lines = [
        ("Study Planner sheet kaise bharein", True),
        ("", False),
        ("1. Har student ke liye alag sheet banayein (ek sheet = ek student).", False),
        ("2. 'Date' column mein din ki date likhein, maslan 18-12-2026. 'Day' khud ban jayega.", False),
        ("3. Ek din ke kayi kaam hon to har kaam alag row mein likhein. Date har row mein likhein,", False),
        ("   ya sirf pehli row mein likh kar neeche wali rows ki Date khali chhor dein (same date maani jayegi).", False),
        ("4. Subject, Topic, Task, Notes apni marzi se bharein. Khali cell message mein nahi aata.", False),
        ("5. Aap naye columns bhi bana sakte hain (maslan 'Pages'), wo bhi message mein aa jayenge.", False),
        ("6. Hari (green) example rows delete kar ke apna plan likhein.", False),
        ("7. Portal mein: Study Planner > New plan > student ka naam + number > ye sheet upload karein.", False),
        ("", False),
        ("8. Portal mein final paper ki date bhi daal dein: har message ke aakhir mein", False),
        ("   'Paper shuru hone mein X din baqi hain (kul Y din mein se)' aayega.", False),
        ("", False),
        ("Har din subah student ko us din ka kaam WhatsApp par jayega, aur raat ko reminder.", False),
        ("Agar portal kisi din band raha to agle din maazrat ke saath pichla aur aaj ka kaam dono jayenge.", False),
        ("Pehli worksheet ('Study Plan') hi parhi jaati hai, is ka naam ya tarteeb na badlein.", False),
    ]
    for text, bold in lines:
        info.append([text])
        if bold:
            info.cell(info.max_row, 1).font = Font(bold=True, size=14, color="047857")
    info.column_dimensions["A"].width = 110

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
