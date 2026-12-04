# Changelog

## 2026-12-03

**Symptom.** No scheduled run had ever fired: the options and daily workflows only ran when started by hand (Dec 2), so the database stopped at Dec 2 and Dec 3 was never pulled. A freshness audit also found trading days missing inside the stored price history: 2026-09-22 for 5,449 tickers and 2026-09-17 for 1,108, plus scattered days. The options job skipped 799 of ~3,584 tickers on its time budget.

**Causes.**
- GitHub's scheduler never started the `0 * * * *`-minute crons (GitHub drops or delays scheduled runs at busy times, on the hour especially), and there was no fallback.
- The update only moves forward from each series' last stored date, so a day missing inside the history (from the original seed) is never fetched again.
- Each fetch starts at the registry's `last_observation_date`; if the registry ever ran ahead of the stored rows, the days between would be skipped.
- Options budget (110 min) was short of a full pass.

**Fixes.**
- `cloud/repair.py` (new daily step `repair`, 25 min budget): finds missing sessions per ticker against SPY's calendar, fetches each ticker's range once, rescales to the stored adjustment basis, inserts only missing dates, logs every tried day in `gap_repair_log`.
- `cloud/runtime.py`: before each Yahoo/FRED/BLS/BoC fetch, the registry date is pulled back to the stored max date if it is ahead.
- Schedules off the hour (options 12:17 am, daily 2:43 am) plus a 4:43 am daily backup; `toronto_guard.sh` + `other_run.py` run only the first trigger of a night; `if_missing` input for the kick-off dispatch. Options budget 150 min (timeout 190), daily timeout 300.
- `cloud/audit.py` + `audit.yml`: read-only freshness audit of MotherDuck.

Files: `cloud/repair.py`, `cloud/audit.py`, `cloud/run.py`, `cloud/runtime.py`, `cloud/settings.py`, `.github/workflows/{daily,options,audit}.yml`, `.github/scripts/{toronto_guard.sh,other_run.py}`, `README.md`.
