"""Phase 10 scenario tests: daily note + message to students. Mock sender, temp database."""
import os, sys, tempfile, time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="wa-test-")
os.environ["WASENDER_MOCK"] = "1"
os.environ["PORTAL_PASSWORD"] = ""
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.services import planner, settings_store  # noqa: E402
from app.services.wasender import MockWasenderClient, SendResult, WasenderError  # noqa: E402
from app.services.settings_store import SendingSettings, active_note  # noqa: E402

SENT: list[tuple[str, str]] = []
FAIL_PHONES: set[str] = set()


async def fake_send(self, to, text=None, image_url=None):
    if to in FAIL_PHONES:
        raise WasenderError("The number is not on WhatsApp (simulated)", status_code=422)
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

print("1. active_note rules")
s = SendingSettings(planner_note="Hello", planner_note_date=today.isoformat(), planner_note_mode="today")
check(active_note(s, today) == "Hello", "today mode, saved today -> active")
check(active_note(s, today + timedelta(days=1)) == "", "today mode, next day -> gone")
s.planner_note_mode = "until_cleared"
check(active_note(s, today + timedelta(days=5)) == "Hello", "until_cleared -> still active later")
s.planner_note = "   "
check(active_note(s, today) == "", "blank note -> nothing")

print("2. rendering")
rows = [{"Subject": "CS101", "Topic": "Lecture 1"}]
exam = planner.Exam(date=today + timedelta(days=10), start=today)
plain = planner.render_day("", "Ali", today, rows, ["Subject", "Topic"], exam=exam)
withn = planner.render_day("", "Ali", today, rows, ["Subject", "Topic"], exam=exam, note="New batch kal se")
check(withn.startswith(plain), "note does not change the message before it")
check(withn.endswith("📌 *Important Note:*\nNew batch kal se"), "note block is at the very end")
check(withn.index("Paper shuru") < withn.index("Important Note"), "countdown first, then note")
custom = planner.render_day("Salam {name}\n{note}\n{tasks}", "Ali", today, rows, ["Subject", "Topic"], note="X")
check(custom.count("Important Note") == 1 and custom.index("Important") < custom.index("CS101"), "{note} placeholder places it, no duplicate")
nonote = planner.render_day("Salam {name} {note}", "Ali", today, rows, ["Subject", "Topic"])
check("{note}" not in nonote, "{note} with no note -> empty, not shown raw")
rem = planner.render_reminder("", "Ali", today, rows, ["Subject", "Topic"], exam=exam)
check("Important" not in rem, "reminder never has the note")
cu = planner.render_catchup("", "Ali", [(today - timedelta(days=1), rows)], (today, rows), ["Subject", "Topic"], note="Y")
check(cu.endswith("📌 *Important Note:*\nY"), "catch-up message gets the note")
b = planner.render_broadcast("Salam {name}, {days_left} din baqi. {countdown}", "Sara", exam, today)
check(b.startswith("Salam Sara, 10 din baqi.") and "Paper shuru" in b, "broadcast placeholders")
check(planner.render_broadcast("Hi {name}", "Sara", exam, today) == "Hi Sara", "broadcast: no automatic countdown")
check(planner.plan_subjects([[{"Subject": " cs101 "}, {"subject": "CS101"}], [{"Subject": "MTH202"}], [{"Topic": "x"}]]) == ["cs101", "MTH202"],
      "subjects: case/space-insensitive, sorted")


def sheet_csv(path: Path, subject: str) -> Path:
    lines = ["Date,Subject,Topic,Task"]
    for i in range(0, 5):
        d = today + timedelta(days=i)
        lines.append(f"{d:%d-%m-%Y},{subject},Topic {i+1},Parhna")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


with TestClient(app) as c:
    c.put("/api/settings", json={"planner_auto_send": False, "min_delay_sec": 1, "max_delay_sec": 1})
    print("3. note API")
    r = c.get("/api/planner/note").json()
    check(r["active"] is False and r["note"] == "", "no note at start")
    check(c.put("/api/planner/note", json={"note": "x", "mode": "bad"}).status_code == 422, "bad mode -> 422")
    check(c.put("/api/planner/note", json={"note": "x" * 1001}).status_code == 422, "1001 chars -> 422")
    r = c.put("/api/planner/note", json={"note": "  📢 New batch kal se!  ", "mode": "today"}).json()
    check(r["active"] and r["note"] == "📢 New batch kal se!" and r["date"] == today.isoformat(), "saved, trimmed, dated today")
    check(c.get("/api/settings").json().get("planner_auto_send") is False, "other settings untouched")

    print("4. plans")
    tmp = Path(os.environ["DATA_DIR"])
    ids = {}
    for name, phone, subj, saved in [("Ali", "03001111111", "CS101", True), ("Sara", "03002222222", "MTH202", False),
                                     ("Ali 2nd", "03001111111", "ENG201", True), ("Bilal", "03003333333", "CS101", False),
                                     ("Fail", "03004444444", "CS101", True)]:
        with open(sheet_csv(tmp / f"{name}.csv", subj), "rb") as f:
            up = c.post("/api/planner/preview", files={"file": (f"{name}.csv", f, "text/csv")}).json()
        p = c.post("/api/planner/plans", json={"upload_id": up["upload_id"], "student_name": name, "phone": phone,
                                               "number_saved": saved, "exam_date": (today + timedelta(days=20)).isoformat()}).json()
        ids[name] = p["id"]
    c.post("/api/blocklist", json={"numbers": "03003333333", "reason": "stop"})
    lst = {p["student_name"]: p for p in c.get("/api/planner/plans").json()}
    check(lst["Ali"]["subjects"] == ["CS101"] and lst["Sara"]["subjects"] == ["MTH202"], "plan list has subjects")
    check(lst["Bilal"]["blocked"] is True, "Bilal is blocklisted")

    rend = c.post("/api/planner/render", json={"plan_id": ids["Ali"], "student_name": "Ali"}).json()
    check(rend["message"].endswith("New batch kal se!") and "Important" not in rend["reminder"] and "Important" in rend["catchup"],
          "live preview shows the note (morning + catch-up only)")

    print("5. send-all morning carries the note")
    FAIL_PHONES.add("+923004444444")
    SENT.clear()
    c.post("/api/planner/send-all?kind=morning")
    for _ in range(100):
        j = c.get("/api/planner/send-all").json()
        if not j["running"]:
            break
        time.sleep(0.2)
    check(len(SENT) == 3 and all(t.endswith("📢 New batch kal se!") for _, t in SENT), "3 morning messages, each ends with the note")
    SENT.clear()
    c.post("/api/planner/send-all?kind=reminder")
    for _ in range(100):
        if not c.get("/api/planner/send-all").json()["running"]:
            break
        time.sleep(0.2)
    check(SENT and all("Important" not in t for _, t in SENT), "reminders have no note")

    print("6. note cleared")
    r = c.put("/api/planner/note", json={"note": "", "mode": "today"}).json()
    check(not r["active"] and r["date"] is None, "empty note = removed")
    rend = c.post("/api/planner/render", json={"plan_id": ids["Ali"], "student_name": "Ali"}).json()
    check("Important" not in rend["message"], "preview without note again")

    print("7. broadcast")
    r = c.post("/api/planner/broadcast/render", json={"plan_id": ids["Sara"], "message": "Salam {name}! {days_left} din"}).json()
    check(r["text"] == "Salam Sara! 20 din", "render endpoint")
    r = c.post("/api/planner/broadcast/test", json={"phone": "03009999999", "message": "Hi {name}", "plan_id": ids["Sara"]})
    check(r.status_code == 200 and SENT[-1] == ("+923009999999", "Hi Sara"), "test send to own number")
    check(c.post("/api/planner/broadcast", json={"plan_ids": [], "message": "x"}).status_code == 422, "no students -> 422")
    check(c.post("/api/planner/broadcast", json={"plan_ids": [ids["Ali"]], "message": "  "}).status_code == 422, "empty message -> 422")
    SENT.clear()
    order = [ids[n] for n in ("Ali", "Sara", "Ali 2nd", "Bilal", "Fail")]
    rr = c.post("/api/planner/broadcast", json={"plan_ids": order, "message": "Saved {name}",
                                               "message_not_saved": "Please save, {name}"}); j = rr.json()
    check(j["total"] == 4 and j["duplicates"] == 1, "5 plans -> 4 numbers (Ali's number once)")
    busy = c.post("/api/planner/send-all?kind=morning")
    check(busy.status_code == 409, "send-all refused while broadcast runs")
    for _ in range(100):
        j = c.get("/api/planner/broadcast").json()
        if not j["running"]:
            break
        time.sleep(0.2)
    res = {r["name"]: r for r in j["results"]}
    check(("+923001111111", "Saved Ali") in SENT and ("+923002222222", "Please save, Sara") in SENT, "saved / not-saved get their own text")
    check(res["Bilal"]["result"] == "blocked" and res["Fail"]["result"] == "failed" and "Ali 2nd" not in res, "blocked, failed, duplicate skipped")
    check((j["sent"], j["failed"], j["blocked"], j["done"]) == (2, 1, 1, 4), "counters")
    check(len(SENT) == 2, "exactly 2 real sends")
    SENT.clear()
    j = c.post("/api/planner/broadcast", json={"plan_ids": [ids["Sara"], ids["Ali"]], "message": "Same for all {name}",
                                               "message_not_saved": "   "}).json()
    for _ in range(100):
        j = c.get("/api/planner/broadcast").json()
        if not j["running"]:
            break
        time.sleep(0.2)
    check(sorted(t for _, t in SENT) == ["Same for all Ali", "Same for all Sara"], "blank second message -> same text for all")
    # stop
    SENT.clear()
    c.put("/api/settings", json={"min_delay_sec": 5, "max_delay_sec": 5})
    FAIL_PHONES.clear()
    c.post("/api/planner/broadcast", json={"plan_ids": [ids["Ali"], ids["Sara"], ids["Fail"]], "message": "Stop test"})
    time.sleep(1)
    c.post("/api/planner/broadcast/stop")
    for _ in range(100):
        j = c.get("/api/planner/broadcast").json()
        if not j["running"]:
            break
        time.sleep(0.2)
    check(j["error"] == "Aap ne rok diya." and len(SENT) == 1, "Stop works during the delay")

    print("8. older endpoints still fine")
    check(c.get("/api/planner/today").status_code == 200, "/today")
    check(c.get(f"/api/planner/plans/{ids['Ali']}").status_code == 200, "plan detail")
    check(c.get("/").status_code == 200, "index page")

print(f"\nALL {ok} CHECKS PASSED")
