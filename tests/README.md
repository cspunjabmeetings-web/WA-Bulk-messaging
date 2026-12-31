# Scenario tests (v1.4)

These run the real app with a **temporary database** and the **mock sender** (no real WhatsApp
message is sent, the real `data/portal.db` is not touched).

```
.venv\Scripts\python.exe tests\scenario_phase10.py .
.venv\Scripts\python.exe tests\scenario_retry.py .
.venv\Scripts\python.exe tests\scenario_video.py .
.venv\Scripts\python.exe tests\scenario_phase11.py . "<path to a copy of portal.db>"
```

The second argument of phase 11 is optional: with a copy of a v1.3 database it also checks the
upgrade (new `plan_edits` table + automatic backup). Run both before every release.
