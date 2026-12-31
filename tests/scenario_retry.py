"""Retry button + unpaid subscription scenario tests. Mock sender, temp database."""
import os, sys, tempfile, time
from datetime import timedelta
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="wa-test-")
os.environ["WASENDER_MOCK"] = "1"
os.environ["PORTAL_PASSWORD"] = ""
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
sys.stdout.reconfigure(encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.services import planner  # noqa: E402
from app.services.wasender import MockWasenderClient, SendResult, WasenderError  # noqa: E402

SENT: list[str] = []
FAIL: dict[str, WasenderError] = {}
PAST_DUE = "Your subscription is past due, please update your payment method"


async def fake_send(self, to, text=None, image_url=None):
    if to in FAIL:
        raise FAIL[to]
    SENT.append(to)
    return SendResult(ok=True, message_id=str(len(SENT)), raw={})


MockWasenderClient.send_message = fake_send


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    print("  ✓", label)


today = planner.local_now().date()
A, B, C = "+923001111111", "+923002222222", "+923003333333"

with TestClient(app) as c:
    c.put("/api/settings", json={"planner_auto_send": False, "min_delay_sec": 1, "max_delay_sec": 1})
    ids = {}
    for phone, days in [(A, 3), (B, 3), (C, 1)]:   # C: today is the last day
        f = Path(os.environ["DATA_DIR"]) / "s.csv"
        f.write_text("Date,Subject,Task\n" + "\n".join(
            f"{today + timedelta(days=i):%d-%m-%Y},CS101,Parhna" for i in range(days)), encoding="utf-8")
        up = c.post("/api/planner/preview", files={"file": ("s.csv", f.read_bytes(), "text/csv")}).json()
        ids[phone] = c.post("/api/planner/plans", json={"upload_id": up["upload_id"], "student_name": phone[-4:],
                                                        "phone": phone}).json()["id"]

    def run(kind, retry=False):
        SENT.clear()
        r = c.post(f"/api/planner/send-all?kind={kind}&retry={str(retry).lower()}")
        assert r.status_code == 200, r.text
        for _ in range(150):
            j = c.get("/api/planner/send-all").json()
            if not j["running"]:
                return j
            time.sleep(0.1)
        raise AssertionError("run did not finish")

    def t():
        return c.get("/api/planner/today").json()

    bad = WasenderError("Rejected", status_code=422)
    print("1. morning retry")
    FAIL.update({B: bad, C: bad})
    run("morning")
    check(SENT == [A] and t()["retry_morning"] == 2, "A sent, B + C failed (C's plan is on its last day)")
    run("morning")
    check(SENT == [], "normal button still does not touch failed ones")
    j = run("morning", True)
    check(j["failed"] == 2 and t()["retry_morning"] == 2, "retry that fails again stays retryable")
    FAIL.clear()
    j = run("morning", True)
    check(SENT == [B, C] and j["sent"] == 2 and t()["retry_morning"] == 0, "retry sends only the failed ones, not A")
    check(run("morning", True)["total"] == 0, "nothing left to retry, no duplicates")
    check(t()["reminder_ready"] == 3, "tonight's reminders are pending again")

    print("2. reminder retry")
    FAIL[B] = bad
    run("reminder")
    check(t()["retry_reminder"] == 1, "one reminder failed")
    FAIL.clear()
    run("reminder", True)
    check(SENT == [B] and t()["retry_reminder"] == 0, "only the failed reminder is sent again")

    print("3. unpaid subscription")
    for code in (400, 402, 403, 422):
        check(WasenderError(PAST_DUE, status_code=code).is_auth_error, f"past due with HTTP {code} = account error")
    check(not bad.is_auth_error, "a normal rejection is not an account error")
    from app.db import session_scope
    from app.models import PlanDay
    with session_scope() as db:
        for d in db.query(PlanDay).filter(PlanDay.day == today, PlanDay.plan_id.in_([ids[A], ids[B]])):
            d.status = "pending"
    FAIL.update({A: WasenderError(PAST_DUE, status_code=400), B: WasenderError(PAST_DUE, status_code=400)})
    j = run("morning")
    check(j["done"] == 1 and "payment" in j["error"], "run stops at the first student with a clear message")
    check(t()["morning_due"] == 2 and t()["retry_morning"] == 0, "plans stay pending")
    FAIL.clear()
    run("morning")
    check(SENT == [A, B], "after payment the normal button sends them")

print("ALL OK")
