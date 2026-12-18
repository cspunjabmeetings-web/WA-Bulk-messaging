"""Runtime settings persisted in the DB (editable from the portal UI)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from sqlalchemy.orm import Session

from app.models import Setting


@dataclass
class SendingSettings:
    api_key: str = ""                 # WasenderAPI *session* API key
    min_delay_sec: float = 8.0        # random delay between two messages (min)
    max_delay_sec: float = 15.0       # random delay between two messages (max)
    batch_size: int = 40              # after this many messages...
    batch_pause_sec: int = 180        # ...take a longer break
    daily_limit: int = 500            # hard safety cap per campaign per day (0 = off)
    max_retries: int = 3              # retries on network / 5xx errors
    planner_send_time: str = "07:00"      # default morning time for a new study plan (HH:MM)
    planner_reminder_time: str = "21:00"  # default night reminder time for a new study plan
    planner_auto_send: bool = True        # False = study plans go out only with the "send to all" button

    def masked(self) -> dict:
        d = asdict(self)
        key = d.pop("api_key")
        d["api_key_set"] = bool(key)
        d["api_key_hint"] = f"…{key[-4:]}" if len(key) >= 8 else ""
        return d


_NUMERIC = {
    "min_delay_sec": float,
    "max_delay_sec": float,
    "batch_size": int,
    "batch_pause_sec": int,
    "daily_limit": int,
    "max_retries": int,
}
_TIME = {"planner_send_time", "planner_reminder_time"}
_BOOL = {"planner_auto_send"}
TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def load(db: Session) -> SendingSettings:
    s = SendingSettings()
    for row in db.query(Setting).all():
        if row.key == "api_key":
            s.api_key = row.value
        elif row.key in _NUMERIC:
            try:
                setattr(s, row.key, _NUMERIC[row.key](row.value))
            except ValueError:
                pass
        elif row.key in _TIME and TIME_RE.fullmatch(row.value):
            setattr(s, row.key, row.value)
        elif row.key in _BOOL:
            setattr(s, row.key, row.value.strip().lower() in {"1", "true", "yes", "on"})
    return s


def save(db: Session, **values) -> SendingSettings:
    for key, value in values.items():
        if value is None or (key not in _NUMERIC and key not in _TIME and key not in _BOOL and key != "api_key"):
            continue
        if key in _TIME and not TIME_RE.fullmatch(str(value).strip()):
            continue
        row = db.get(Setting, key) or Setting(key=key)
        row.value = str(value).strip()
        db.add(row)
    db.commit()
    return load(db)
