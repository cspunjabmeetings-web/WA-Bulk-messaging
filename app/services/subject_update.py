"""v1.4 subject-wise bulk update: fix one subject in many study plans at once.

Two modes, both only touch days that have not been sent (morning status pending / failed):

* replace  - Find & Replace a piece of text in that subject's rows.
* sequence - a new day-by-day list for the subject ("Din 1, Din 2 ..."), without dates.
             The k-th date of the subject in a plan gets Din k. Days already sent keep their
             content (their Din is used up). Fewer Din than dates: the leftover dates lose the
             subject's rows (a date left empty is skipped). More Din: the extra ones go on the next
             dates after the subject's last date and before the exam; if they do not fit, the plan
             is left unchanged with a warning.

Everything here is plain computation on copies of the rows; the API applies the result and keeps the
"before" state of every changed day in PlanEdit so the update can be undone.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from app.services import planner
from app.services.contacts import ContactFileError, read_table

EDITABLE = ("pending", "failed")      # morning status of a day we may change
REUSABLE_EMPTY = "skipped"            # an empty future day (cleared by an earlier update) can take new work
MAX_EXTRA_SEARCH_DAYS = 366

DIN_HEADER_NAMES = {"din", "day", "days", "day no", "day no.", "din no", "din no.", "day #", "din #", "day number",
                    "din number", "#", "no", "no.", "sr", "sr.", "sr #", "sr no", "s.no", "s no", "دن"}
IGNORED_HEADER_NAMES = {"date", "tareekh", "tarikh", "تاریخ", "weekday", "week day"}


# ------------------------------------------------------------------ the uploaded sequence sheet
@dataclass
class Sequence:
    columns: list[str]                     # content columns, in sheet order
    din: list[list[dict]]                  # din[k] = rows of Din k+1
    din_column: str | None
    invalid: list[dict] = field(default_factory=list)

    def summary(self) -> dict:
        return {"columns": self.columns, "din_count": len(self.din), "din_column": self.din_column,
                "row_count": sum(len(r) for r in self.din), "invalid": self.invalid[:20],
                "sample": [{"din": i + 1, "tasks": planner.format_tasks(rows, self.columns)}
                           for i, rows in enumerate(self.din[:60])]}


def parse_sequence(path: Path) -> Sequence:
    """Sheet with `Din | Topic | Task | Notes`. An empty Din cell = same Din as the row above.
    Without a Din column every row is the next Din. Subject / Date columns are ignored."""
    table = read_table(path)
    norm = {c: c.strip().casefold() for c in table.columns}
    din_col = next((c for c in table.columns if norm[c] in DIN_HEADER_NAMES), None)
    columns = [c for c in table.columns
               if c != din_col and norm[c] not in IGNORED_HEADER_NAMES
               and norm[c] not in planner.SUBJECT_HEADER_NAMES
               and (not re.fullmatch(r"column_\d+", c) or any(r.get(c, "").strip() for r in table.rows))]
    if not columns:
        raise ContactFileError("Sheet mein Topic / Task jaisa koi column nahi mila.")
    groups: dict[int, list[dict]] = {}
    invalid: list[dict] = []
    current: int | None = None
    auto = 0
    for idx, row in enumerate(table.rows, start=2):
        content = {c: str(row.get(c, "")).strip() for c in columns if str(row.get(c, "")).strip()}
        if din_col:
            raw = str(row.get(din_col, "")).strip()
            if raw:
                m = re.search(r"\d+", raw)
                if not m or int(m.group()) < 1:
                    invalid.append({"row": idx, "raw": raw, "reason": "Din number samajh nahi aaya"})
                    current = None
                    continue
                current = int(m.group())
            elif current is None:
                if content:
                    invalid.append({"row": idx, "raw": "", "reason": "Din khali hai"})
                continue
        else:
            if not content:
                continue
            auto += 1
            current = auto
        if content:
            groups.setdefault(current, []).append(content)
    if not groups:
        raise ContactFileError("Sheet mein koi Din wala kaam nahi mila.")
    # Din numbers are used for their order only (1, 2, 3 ... or 5, 6, 7 ... work the same)
    return Sequence(columns=columns, din=[groups[k] for k in sorted(groups)], din_column=din_col, invalid=invalid)


def build_sequence_template() -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Subject Sequence"
    ws.append(["Din", "Topic", "Task", "Notes"])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="059669")
        cell.alignment = Alignment(horizontal="center")
    for row in [(1, "Lecture 23-24", "Lectures parhein, key points likhein", ""),
                (2, "Lecture 25-26", "MCQs solve karein", "Past papers dekhein"),
                (3, "Lecture 27-28", "Short questions yaad karein", ""),
                (None, "Revision", "Lecture 23-28 ka quiz", "Same din ka doosra kaam"),
                (4, "Lecture 29-30", "Long questions likhein", "")]:
        ws.append(list(row))
    for col, width in zip("ABCD", (8, 28, 44, 28)):
        ws.column_dimensions[col].width = width
    info = wb.create_sheet("Instructions")
    for line in ["Subject ka naya syllabus (din ba din)",
                 "",
                 "1. Date NAHI likhni. Har student ki apni dates waisi hi rahengi.",
                 "2. 'Din' = us subject ka kaun sa din (1, 2, 3 ...). Student ke plan mein is subject ki",
                 "   pehli date = Din 1, doosri date = Din 2, waghera.",
                 "3. Ek din ke do kaam hon to doosri row mein Din khali chhor dein (upar wala Din maana jayega).",
                 "4. Subject column ki zaroorat nahi; subject portal mein chuna jata hai.",
                 "5. Jo din bheje ja chuke hain wo nahi badlenge. Sirf aane wale din badlenge.",
                 "6. Portal mein: Study Planner > Subject update > subject + students > 'Naya sequence' > ye sheet."]:
        info.append([line])
    info.cell(1, 1).font = Font(bold=True, size=14, color="047857")
    info.column_dimensions["A"].width = 100
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ per-plan computation
@dataclass
class DayView:
    """Plain copy of one PlanDay."""
    id: int | None
    day: date
    rows: list[dict]
    status: str
    reminder_status: str
    error: str | None

    def snapshot(self) -> dict:
        return {"rows": self.rows, "status": self.status, "reminder_status": self.reminder_status, "error": self.error}


@dataclass
class Change:
    day_id: int | None          # None = a new day is created
    day: date
    kind: str                   # change | clear | append | new
    before: dict | None         # DayView.snapshot() (None for a new day)
    after: dict                 # {"rows", "status", "reminder_status", "error"}


@dataclass
class PlanResult:
    plan_id: int
    name: str
    changes: list[Change] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped: str | None = None          # why nothing changes in this plan
    add_columns: list[str] = field(default_factory=list)
    replacements: int = 0


def _row_has(row: dict, key: str) -> bool:
    return any(planner.subject_key(s) == key for s in planner.split_subjects(planner.row_subject(row)))


def _row_is(row: dict, key: str) -> bool:
    return planner.subject_key(planner.row_subject(row)) == key


def _subject_column(days: list[DayView], key: str) -> tuple[str, str]:
    """(column name, spelling) used for this subject in the plan."""
    for d in days:
        for row in d.rows:
            if _row_is(row, key):
                col = next(k for k in row if str(k).strip().casefold() in planner.SUBJECT_HEADER_NAMES
                           and str(row[k] or "").strip())
                return col, " ".join(str(row[col]).split())
    return "Subject", key


def find_replace(plan_id: int, name: str, columns: list[str], days: list[DayView], key: str, find: str,
                 replace: str, only_columns: list[str] | None, match_case: bool) -> PlanResult:
    res = PlanResult(plan_id, name)
    pattern = re.compile(re.escape(find), 0 if match_case else re.IGNORECASE)
    wanted = {c.casefold() for c in only_columns} if only_columns else None
    for d in days:
        if d.status not in EDITABLE:
            continue
        new_rows, changed = [], 0
        for row in d.rows:
            row = dict(row)
            if _row_has(row, key):
                for col in list(row):
                    if str(col).strip().casefold() in planner.SUBJECT_HEADER_NAMES:
                        continue
                    if wanted is not None and str(col).strip().casefold() not in wanted:
                        continue
                    value = str(row[col] or "")
                    new, n = pattern.subn(lambda _m: replace, value)
                    if n:
                        changed += n
                        new = new.strip()
                        if new:
                            row[col] = new
                        else:
                            row.pop(col)
            new_rows.append(row)
        if changed:
            res.replacements += changed
            res.changes.append(Change(d.id, d.day, "change", d.snapshot(),
                                      {**d.snapshot(), "rows": new_rows}))
    if not res.changes:
        res.skipped = "Is subject ke aane wale dinon mein ye text nahi mila."
    return res


def apply_sequence(plan_id: int, name: str, columns: list[str], days: list[DayView], key: str, seq: Sequence,
                   today: date, exam_date: date | None) -> PlanResult:
    res = PlanResult(plan_id, name)
    days = sorted(days, key=lambda d: d.day)
    subj_col, spelling = _subject_column(days, key)
    col_map: dict[str, str] = {}
    existing = {c.casefold(): c for c in columns}
    for c in seq.columns:
        if c.casefold() in existing:
            col_map[c] = existing[c.casefold()]
        else:
            col_map[c] = c
            res.add_columns.append(c)

    def mapped(din_rows: list[dict]) -> list[dict]:
        return [{subj_col: spelling, **{col_map[c]: v for c, v in r.items()}} for r in din_rows]

    subject_days = [d for d in days if any(_row_is(r, key) for r in d.rows)]
    combined = sum(1 for d in days if d.status in EDITABLE
                   and any(_row_has(r, key) and not _row_is(r, key) for r in d.rows))
    if combined:
        res.warnings.append(f"{combined} aane wale din(on) mein ye subject doosre subjects ke saath ek hi cell mein "
                            "likha hai (maslan 'CS201 + CS101') – wo rows nahi badli.")
    if not subject_days:
        res.skipped = "Is plan mein ye subject kisi din akela nahi likha (sirf doosre subjects ke saath)." \
            if combined else "Is plan mein ye subject nahi hai."
        return res

    changes: list[Change] = []
    for i, d in enumerate(subject_days):
        if d.status not in EDITABLE:
            continue                                  # sent / skipped / missed: keep, its Din is used up
        idx = next(j for j, r in enumerate(d.rows) if _row_is(r, key))
        others = [r for r in d.rows if not _row_is(r, key)]
        new = mapped(seq.din[i]) if i < len(seq.din) else []
        new_rows = others[:idx] + new + others[idx:] if idx <= len(others) else others + new
        if new_rows == d.rows:
            continue
        if new_rows:
            changes.append(Change(d.id, d.day, "change", d.snapshot(), {**d.snapshot(), "rows": new_rows}))
        else:
            changes.append(Change(d.id, d.day, "clear", d.snapshot(),
                                  {"rows": [], "status": "skipped", "reminder_status": "skipped",
                                   "error": "Subject update: is din ka kaam hat gaya"}))

    extra = seq.din[len(subject_days):]
    if extra:
        by_date = {d.day: d for d in days}
        cursor = max(subject_days[-1].day + timedelta(days=1), today)
        placed: list[Change] = []
        for _ in range(MAX_EXTRA_SEARCH_DAYS):
            if len(placed) == len(extra):
                break
            if exam_date and cursor >= exam_date:
                break
            d = by_date.get(cursor)
            rows = mapped(extra[len(placed)])
            if d is None:
                placed.append(Change(None, cursor, "new", None,
                                     {"rows": rows, "status": "pending", "reminder_status": "pending", "error": None}))
            elif d.status in EDITABLE:
                placed.append(Change(d.id, cursor, "append", d.snapshot(), {**d.snapshot(), "rows": d.rows + rows}))
            elif d.status == REUSABLE_EMPTY and not d.rows and cursor >= today:
                placed.append(Change(d.id, cursor, "new", d.snapshot(),
                                     {"rows": rows, "status": "pending", "reminder_status": "pending", "error": None}))
            cursor += timedelta(days=1)
        if len(placed) < len(extra):
            res.skipped = (f"Naye sequence ke {len(extra)} extra din exam ({planner.fmt_date(exam_date)}) se pehle "
                           "fit nahi hue – ye plan nahi badla." if exam_date else
                           f"Naye sequence ke {len(extra)} extra din ke liye jagah nahi mili – ye plan nahi badla.")
            res.add_columns = []
            return res
        changes.extend(placed)
    res.changes = changes
    if not changes:
        res.skipped = "Koi tabdeeli nahi (aane wale din pehle se isi tarah hain ya bheje ja chuke hain)."
        res.add_columns = []
    return res


# ------------------------------------------------------------------ preview payload
def change_view(c: Change, columns: list[str]) -> dict:
    return {"date": c.day.isoformat(), "date_label": planner.fmt_date(c.day), "day": planner.day_name(c.day),
            "kind": c.kind,
            "old": planner.format_tasks(c.before["rows"], columns) if c.before else "",
            "new": planner.format_tasks(c.after["rows"], columns)}
