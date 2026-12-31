"""Campaign video scenario tests: a fake WasenderAPI on the HTTP level, temp database, no real message."""
import json, os, sys, tempfile, time
from datetime import timedelta
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="wa-test-")
os.environ["WASENDER_MOCK"] = "0"
os.environ["PORTAL_PASSWORD"] = ""
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
sys.stdout.reconfigure(encoding="utf-8")

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models import Campaign  # noqa: E402
from app.services import campaign_runner, wasender  # noqa: E402

UPLOADS: list[dict] = []
SENDS: list[dict] = []
upload_errors: list = []   # taken one by one before an upload works
send_timeout = False
AGE_AFTER_FIRST = False


async def fake_api(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/upload":
        body = await request.aread()
        if upload_errors:
            err = upload_errors.pop(0)
            if isinstance(err, Exception):
                raise err
            return httpx.Response(err, json={"message": "rejected"})
        UPLOADS.append({"type": request.headers["content-type"], "len": len(body),
                        "declared": request.headers.get("content-length"), "te": request.headers.get("transfer-encoding")})
        return httpx.Response(200, json={"success": True, "publicUrl": f"https://media.test/{len(UPLOADS)}"})
    if request.url.path == "/api/send-message":
        SENDS.append(json.loads(await request.aread()))
        if send_timeout:
            raise httpx.ReadTimeout("slow")
        if AGE_AFTER_FIRST and len(SENDS) == 1:
            with session_scope() as db:
                for c in db.query(Campaign):
                    if c.image_uploaded_at:
                        c.image_uploaded_at -= timedelta(hours=21)
        return httpx.Response(200, json={"success": True, "data": {"msgId": len(SENDS)}})
    return httpx.Response(404, json={"message": "?"})


real_init = wasender.WasenderClient.__init__


def init(self, api_key, base_url=None, timeout=30.0):
    real_init(self, api_key, base_url, timeout)
    self._client = httpx.AsyncClient(base_url=self.base_url, headers=self._client.headers,
                                     transport=httpx.MockTransport(fake_api))


wasender.WasenderClient.__init__ = init


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    print("  ✓", label)


def mp4(size=2000, brand=b"isom"):
    return b"\x00\x00\x00\x18ftyp" + brand + b"\0" * (size - 12)


MB = 1024 * 1024
with TestClient(app) as c:
    c.put("/api/settings", json={"api_key": "k", "planner_auto_send": False, "min_delay_sec": 1, "max_delay_sec": 1,
                                 "max_retries": 2})

    def create(name, data, mime, message="Salam {name}", numbers=("03001111111", "03002222222")):
        SENDS.clear(), UPLOADS.clear()
        csv = "phone,name\n" + "\n".join(f"{n},S{i}" for i, n in enumerate(numbers))
        up = c.post("/api/contacts/preview", files={"file": ("a.csv", csv.encode(), "text/csv")}).json()
        return c.post("/api/campaigns", files={"image": (name, data, mime)} if name else None,
                      data={"name": "t", "upload_id": up["upload_id"], "phone_column": "phone", "message": message})

    def wait(r, status="completed"):
        assert r.status_code == 200, r.text
        for _ in range(250):
            d = c.get(f"/api/campaigns/{r.json()['id']}").json()
            if d["status"] == status and not d["is_active"]:
                return d
            time.sleep(0.1)
        raise AssertionError(d)

    print("1. video campaign")
    d = wait(create("Ad.MP4", mp4(3 * MB), "video/mp4"))
    check(d["stats"]["sent"] == 2 and d["has_video"] and not d["has_image"], "both numbers sent, marked as video")
    check(len(UPLOADS) == 1, "video uploaded once for all numbers")
    check(UPLOADS[0] == {"type": "video/mp4", "len": 3 * MB, "declared": str(3 * MB), "te": None},
          "raw file, complete, with its real size and type")
    check(SENDS[0] == {"to": "+923001111111", "text": "Salam S0", "videoUrl": "https://media.test/1"}
          and SENDS[1]["text"] == "Salam S1", "videoUrl + personal caption, no imageUrl")
    check(d["last_error"] is None, "upload note is gone afterwards")

    print("2. image and text still the same")
    wait(create("a.png", b"\x89PNG123", "image/png"))
    check(UPLOADS[0]["type"] == "application/json" and SENDS[0]["imageUrl"] and "videoUrl" not in SENDS[0], "image")
    wait(create(None, None, None))
    check(not UPLOADS and set(SENDS[0]) == {"to", "text"}, "text only")

    print("3. limits")
    check(create("a.mp4", mp4(50 * MB), "video/mp4", numbers=("bad",)).status_code == 422, "no valid number -> 422")
    d = wait(create("a.3gp", mp4(50 * MB, b"3gp4"), "video/3gpp", message="", numbers=("03001111111",)))
    check(UPLOADS[0]["len"] == 50 * MB and UPLOADS[0]["type"] == "video/3gpp" and "text" not in SENDS[0],
          "exactly 50 MB 3GP without text")
    check(create("a.mp4", mp4(50 * MB + 1), "video/mp4").status_code == 413, "over 50 MB -> 413")
    check(create("a.jpg", b"x" * (5 * MB + 1), "image/jpeg").status_code == 413, "image limit is still 5 MB")
    check(create("a.mov", mp4(), "video/quicktime").status_code == 400, "MOV -> 400")
    check(create("a.mp4", mp4(brand=b"qt  "), "video/mp4").status_code == 422, "renamed MOV -> 422")
    check(create("a.mp4", b"not a video at all", "video/mp4").status_code == 422, "not a video -> 422")

    print("4. problems")
    campaign_runner.CampaignRunner._sleep_interruptible, real_sleep = (
        lambda self, cid, s: real_sleep(self, cid, min(s, 0.2))), campaign_runner.CampaignRunner._sleep_interruptible
    upload_errors[:] = [httpx.WriteTimeout("weak net"), 502]
    d = wait(create("a.mp4", mp4(), "video/mp4"))
    check(d["stats"]["sent"] == 2 and len(UPLOADS) == 1, "upload works on the third try")
    upload_errors[:] = [422]
    d = wait(create("a.mp4", mp4(), "video/mp4"), "paused")
    check(not SENDS and "upload nahi hui" in d["last_error"] and d["stats"]["pending"] == 2,
          "upload refused -> paused with the reason, nobody gets text without the video")
    c.post(f"/api/campaigns/{d['id']}/start")
    for _ in range(100):
        if c.get(f"/api/campaigns/{d['id']}").json()["status"] == "completed":
            break
        time.sleep(0.1)
    check(len(SENDS) == 2, "Resume sends it")
    AGE_AFTER_FIRST = True
    d = wait(create("a.mp4", mp4(), "video/mp4"))
    check([s["videoUrl"][-1] for s in SENDS] == ["1", "2"], "old link -> uploaded again in the middle of the run")
    AGE_AFTER_FIRST = False
    send_timeout = True
    d = wait(create("a.mp4", mp4(), "video/mp4"))
    check(len(SENDS) == 2 and d["stats"]["failed"] == 2, "no answer for a video -> not sent twice, shown as failed")
    send_timeout = False

    print("5. test to one number")
    SENDS.clear(), UPLOADS.clear()
    before = len(list((Path(os.environ["DATA_DIR"]) / "uploads").iterdir()))
    r = c.post("/api/test-media", data={"phone": "03001234567", "message": "Hi"}, files={"image": ("a.mp4", mp4(), "video/mp4")})
    check(r.status_code == 200 and SENDS == [{"to": "+923001234567", "text": "Hi", "videoUrl": "https://media.test/1"}],
          "video + caption to the test number")
    check(len(list((Path(os.environ["DATA_DIR"]) / "uploads").iterdir())) == before, "temporary file removed")
    upload_errors[:] = [402]
    r = c.post("/api/test-media", data={"phone": "03001234567"}, files={"image": ("a.mp4", mp4(), "video/mp4")})
    check(r.status_code == 402 and len(SENDS) == 1, "error is shown")

print("ALL OK")
