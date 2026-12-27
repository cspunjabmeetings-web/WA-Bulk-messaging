"""Phase 11 scenario tests: subject-wise bulk update. Mock sender, temp database."""
import os, shutil, sys, tempfile, time
from datetime import timedelta
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
REAL_COPY = Path(sys.argv[2]) if len(sys.argv) > 2 else None
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="wa-test11-")
os.environ["WASENDER_MOCK"] = "1"
os.environ["PORTAL_PASSWORD"] = ""
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models import PlanDay  # noqa: E402
from app.services import planner  # noqa: E402
from app.services.wasender import MockWasenderClient, SendResult  # noqa: E402

SENT = []


async def fake_send(self, to, text=None, image_url=None):
    SENT.append((to, text))
    return SendResult(ok=True, message_id=str(len(SENT)), raw={})


MockWasenderClient.send_message = fake_send
ok = 0


def check(cond, label):
    global ok
    if not cond:
        raise AssertionError(label)
    ok += 1
    print("  ✓", label)


today = planner.local_now().date()
tmp = Path(os.environ["DATA_DIR"])


def d(i):
    return today + timedelta(days=i)


def write_csv(name, lines):
    p = tmp / name
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def make_plan(c, name, phone, rows, exam=None, saved=True):
    path = write_csv(f"{name}.csv", ["Date,Subject,Topic,Task"] + rows)
    with open(path, "rb") as f:
        up = c.post("/api/planner/preview", files={"file": (path.name, f, "text/csv")}).json()
    body = {"upload_id": up["upload_id"], "student_name": name, "phone": phone, "number_saved": saved}
    if exam:
        body["exam_date"] = exam.isoformat()
    r = c.post("/api/planner/plans", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def days_of(pid):
    with session_scope() as db:
        return {x.day: (list(x.rows), x.status, x.reminder_status) for x in
                db.query(PlanDay).filter(PlanDay.plan_id == pid).order_by(PlanDay.day)}


def mark_sent(pid, day):
    with session_scope() as db:
        x = db.query(PlanDay).filter(PlanDay.plan_id == pid, PlanDay.day == day).one()
        x.status = "sent"


def preview(c, **form):
    files = None
    if "file" in form:
        path = form.pop("file")
        files = {"file": (path.name, open(path, "rb"), "text/csv")}
    return c.post("/api/planner/subject-update/preview", data=form, files=files)


def fmt(i):
    return f"{d(i):%d-%m-%Y}"


with TestClient(app) as c:
    c.put("/api/settings", json={"planner_auto_send": False, "min_delay_sec": 1, "max_delay_sec": 1})
    # Ali: CS101 on days 0..3 (day 0 already sent), MTH on 1, exam day 10
    ali = make_plan(c, "Ali", "03001111111", [
        f"{fmt(0)},CS101,Lecture 1-2,Parhna", f"{fmt(1)},MTH202,Ch 1,Exercise",
        f",CS101,Lecture 3-4,Parhna", f"{fmt(2)},CS101,Lecture 5-6,Parhna", f"{fmt(3)},cs101 ,Lecture 7-8,Parhna",
        f"{fmt(4)},CS201 + CS101,Mixed revision,Quiz"], exam=d(10))
    # Sara: CS101 on days 0..1, exam day 3 (little room)
    sara = make_plan(c, "Sara", "03002222222", [f"{fmt(0)},CS101,Lecture 1-2,Parhna",
                                                f"{fmt(1)},CS101,Lecture 3-4,Parhna"], exam=d(3), saved=False)
    # Hina: no CS101
    hina = make_plan(c, "Hina", "03003333333", [f"{fmt(0)},ENG201,Essay,Likhna"])
    mark_sent(ali, d(0))

    print("1. subjects list")
    subs = {s["key"]: s for s in c.get("/api/planner/subjects").json()}
    cs = subs["cs101"]
    check(cs["plan_count"] == 2 and {p["name"] for p in cs["plans"]} == {"Ali", "Sara"}, "CS101 in Ali + Sara only")
    ali_info = next(p for p in cs["plans"] if p["name"] == "Ali")
    check(ali_info["unsent_days"] == 4, "Ali: 4 unsent CS101 days (day 1-4, incl. combined cell)")
    check("cs201" in subs and "mth202" in subs and "eng201" in subs, "other subjects listed, combined cell split")

    print("2. Find & Replace")
    r = preview(c, mode="replace", subject="CS101", plan_ids=f"{ali},{sara},{hina}", find="lecture", replace="Lec")
    check(r.status_code == 200, "preview ok")
    p = r.json()
    byname = {x["name"]: x for x in p["plans"]}
    check(len(byname["Ali"]["changes"]) == 3, "Ali: 3 unsent days changed (sent day 0 untouched)")
    check(byname["Ali"]["replacements"] == 3 and "Lec 3-4" in byname["Ali"]["changes"][0]["new"], "case-insensitive replace")
    check("Ch 1" in byname["Ali"]["changes"][0]["new"], "other subject (MTH202) row kept on the same day")
    check(byname["Hina"]["skipped"], "Hina skipped (no match)")
    check(days_of(ali)[d(1)][0][1]["Topic"] == "Lecture 3-4", "preview saved nothing")
    r2 = preview(c, mode="replace", subject="CS101", plan_ids=f"{ali}", find="lecture", replace="Lec", match_case="true")
    check(r2.json()["totals"]["days_changed"] == 0, "match case: 'lecture' does not match 'Lecture'")
    r3 = preview(c, mode="replace", subject="CS101", plan_ids=f"{ali}", find="Parhna", replace="Read", columns="Topic")
    check(r3.json()["totals"]["days_changed"] == 0, "only chosen columns are searched")
    check(preview(c, mode="replace", subject="CS101", plan_ids=f"{ali}", find=" ").status_code == 422, "empty find -> 422")
    check(preview(c, mode="replace", subject="CS101", plan_ids="", find="x").status_code == 422, "no students -> 422")

    a = c.post("/api/planner/subject-update/apply", json={"preview_id": p["preview_id"]}).json()
    check(a["edit_id"] and a["days"] == 5 and len(a["applied"]) == 2, "applied to Ali (3) + Sara (2)")
    dd = days_of(ali)
    check(dd[d(0)][0][0]["Topic"] == "Lecture 1-2", "sent day not changed")
    check(dd[d(1)][0][1]["Topic"] == "Lec 3-4" and dd[d(4)][0][0]["Topic"] == "Mixed revision", "rows updated")
    check(c.post("/api/planner/subject-update/apply", json={"preview_id": p["preview_id"]}).status_code == 410,
          "same preview cannot be applied twice")

    print("3. undo")
    mark_sent(ali, d(1))   # day 1 goes out after the update -> must not be undone
    u = c.post(f"/api/planner/subject-update/{a['edit_id']}/undo").json()
    dd = days_of(ali)
    check(dd[d(2)][0][0]["Topic"] == "Lecture 5-6", "unsent day restored")
    check(dd[d(1)][0][1]["Topic"] == "Lec 3-4", "day sent after the update is kept")
    check(u["undo_result"]["restored"] == 4 and len(u["undo_result"]["not_restored"]) == 1, "undo report: 4 restored, 1 not")
    check(c.post(f"/api/planner/subject-update/{a['edit_id']}/undo").status_code == 409, "second undo -> 409")
    hist = c.get("/api/planner/subject-update/history").json()
    check(hist[0]["undone_at"] and hist[0]["summary"]["days"] == 5, "history shows the undone update")

    print("4. sequence: fewer Din than dates")
    seq_short = write_csv("short.csv", ["Din,Topic,Task,Notes", "1,New A,Read A,", "2,New B,Read B,Note B",
                                        ",New B2,Quiz B,"])
    p = preview(c, mode="sequence", subject="cs101", plan_ids=f"{ali}", file=seq_short).json()
    ch = {x["date"]: x for x in p["plans"][0]["changes"]}
    # Ali CS101 dates: day0 (sent, Din1), day1 (sent, Din2), day2 -> Din3 (missing -> clear), day3 -> Din4 (clear)
    check(p["sequence"]["din_count"] == 2, "sheet read: 2 Din (empty Din = same as above)")
    check(set(ch) == {d(2).isoformat(), d(3).isoformat()} and all(x["kind"] == "clear" for x in ch.values()),
          "sent dates use up Din 1-2; leftover dates are cleared")
    check(any("doosre subjects" in w for w in p["plans"][0]["warnings"]), "warning about the combined 'CS201 + CS101' row")
    a = c.post("/api/planner/subject-update/apply", json={"preview_id": p["preview_id"]}).json()
    dd = days_of(ali)
    check(dd[d(2)] == ([], "skipped", "skipped") and dd[d(4)][0][0]["Topic"] == "Mixed revision", "cleared day skipped; combined row untouched")
    u = c.post(f"/api/planner/subject-update/{a['edit_id']}/undo").json()
    check(days_of(ali)[d(2)][1] == "pending" and days_of(ali)[d(2)][0][0]["Topic"] == "Lecture 5-6", "undo brings the cleared day back")

    print("5. sequence: more Din than dates")
    seq_long = write_csv("long.csv", ["Din,Topic,Task"] + [f"{i},Topic {i},Task {i}" for i in range(1, 8)])
    p = preview(c, mode="sequence", subject="CS101", plan_ids=f"{ali},{sara},{hina}", file=seq_long).json()
    byname = {x["name"]: x for x in p["plans"]}
    kinds = [x["kind"] for x in byname["Ali"]["changes"]]
    # Ali: 4 CS101 dates (0,1 sent; 2,3 -> Din 3,4); extra Din 5,6,7 -> day 4 (append, has CS201+CS101 row), 5, 6 (new)
    check(kinds == ["change", "change", "append", "new", "new"], f"Ali: 2 changed, extra on next dates (got {kinds})")
    check("Topic 3" in byname["Ali"]["changes"][0]["new"], "Din 3 goes to the 3rd CS101 date")
    check(byname["Sara"]["skipped"] and "fit nahi" in byname["Sara"]["skipped"], "Sara: extra Din do not fit before exam -> unchanged")
    check(byname["Hina"]["skipped"] == "Is plan mein ye subject nahi hai.", "Hina: no subject")
    a = c.post("/api/planner/subject-update/apply", json={"preview_id": p["preview_id"]}).json()
    dd = days_of(ali)
    check(dd[d(5)][0] == [{"Subject": "CS101", "Topic": "Topic 6", "Task": "Task 6"}] and dd[d(5)][1] == "pending",
          "new day created with subject spelling of the plan")
    check(len(dd[d(4)][0]) == 2, "Din 5 appended to day 4")
    check(days_of(sara)[d(0)][0][0]["Topic"] == "Lecture 1-2", "Sara not changed")
    u = c.post(f"/api/planner/subject-update/{a['edit_id']}/undo").json()
    dd = days_of(ali)
    check(d(5) not in dd and d(6) not in dd and len(dd[d(4)][0]) == 1, "undo removes created days and the appended row")

    print("6. preview goes stale")
    p = preview(c, mode="replace", subject="CS101", plan_ids=f"{ali}", find="Lecture", replace="L").json()
    mark_sent(ali, d(2))
    a = c.post("/api/planner/subject-update/apply", json={"preview_id": p["preview_id"]}).json()
    check(a["edit_id"] is None and a["skipped"] and "Dobara preview" in a["skipped"][0]["reason"],
          "plan changed after preview -> skipped, nothing written")

    print("7. notice message")
    SENT.clear()
    p = preview(c, mode="replace", subject="CS101", plan_ids=f"{ali},{sara}", find="Parhna", replace="Parhein").json()
    a = c.post("/api/planner/subject-update/apply",
               json={"preview_id": p["preview_id"], "notice_message": "{name}, aap ke {subject} plan mein tabdeeli hui hai."}).json()
    for _ in range(100):
        if not c.get("/api/planner/broadcast").json()["running"]:
            break
        time.sleep(0.2)
    check(sorted(t for _, t in SENT) == ["Ali, aap ke CS101 plan mein tabdeeli hui hai.",
                                         "Sara, aap ke CS101 plan mein tabdeeli hui hai."], "notice sent with {name} and {subject}")

    print("8. template + bad sheet")
    t = c.get("/api/planner/subject-template.xlsx")
    check(t.status_code == 200 and t.content[:2] == b"PK", "template xlsx")
    bad = write_csv("bad.csv", ["Din,Subject", "1,CS101"])
    check(preview(c, mode="sequence", subject="CS101", plan_ids=f"{ali}", file=bad).status_code == 422, "sheet without content column -> 422")

    print("9. older endpoints")
    check(c.get(f"/api/planner/plans/{ali}").status_code == 200 and c.get("/api/planner/today").status_code == 200, "plan detail + today")

if REAL_COPY:
    print("10. upgrade of a v1.3 database copy")
    import subprocess
    work = Path(tempfile.mkdtemp(prefix="wa-upg-"))
    shutil.copy(REAL_COPY, work / "portal.db")
    code = ("from app.db import init_db, engine; from sqlalchemy import inspect; init_db(); "
            "print(inspect(engine).has_table('plan_edits'))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         env={**os.environ, "DATA_DIR": str(work)})
    backups = list((work / "backups").glob("portal-*-before-update.db"))
    check(out.stdout.strip() == "True", "plan_edits table added")
    check(len(backups) == 1 and backups[0].stat().st_size > 1000, "automatic backup made before the change")
    out2 = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "DATA_DIR": str(work)})
    check(len(list((work / "backups").glob("*.db"))) == 1, "no second backup when nothing changes")

print(f"\nALL {ok} CHECKS PASSED")
