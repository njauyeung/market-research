"""Run a pipeline job: python -m cloud.run daily|options

daily   - update prices, economic and alternative data, EIA/JODI energy
          inventories (cloud/energy.py), run the screeners, build the HTML dashboard (then cloud.publish builds the site)
options - update the full options chain (every expiration) and implied vol

Each step runs the original script from `03. Automation` unchanged, with the
runtime patches from cloud/runtime.py installed first.
"""
import argparse
import datetime as dt
import json
import logging
import os
import runpy
import sys
import time
import traceback
import uuid

from . import settings, runtime

try:
    from dotenv import load_dotenv
    load_dotenv(settings.REPO_ROOT / '.env')
except ImportError:
    pass
from .db import Store
from .ratelimit import LIMITERS

SCRIPTS = {
    'update': 'a0_data_update.py',
    'screeners': 'a0_screener.py',
    'dashboard': 'a0_dashboard.py',
}


def _setup_logging(job):
    log_dir = settings.OUTPUTS_DIR / '00. Logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[logging.FileHandler(log_dir / f'_cloud_{job}.txt'), logging.StreamHandler(sys.stdout)],
        force=True,
    )
    # yfinance prints one line per failed ticker; keep the job log readable
    logging.getLogger('yfinance').setLevel(logging.CRITICAL)


def _run_script(step):
    path = settings.AUTOMATION_DIR / SCRIPTS[step]
    argv, cwd = sys.argv, os.getcwd()
    sys.argv = [str(path)]
    os.chdir(settings.AUTOMATION_DIR)
    try:
        runpy.run_path(str(path), run_name='__main__')
    finally:
        sys.argv = argv
        os.chdir(cwd)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('job', choices=sorted(settings.JOBS))
    parser.add_argument('--budget-min', type=int, default=None, help='override the job time budget')
    parser.add_argument('--steps', default=None, help='comma-separated subset of steps')
    args = parser.parse_args()

    job = args.job
    spec = settings.JOBS[job]
    if args.budget_min is not None:
        spec['budget_min'] = args.budget_min
    steps = args.steps.split(',') if args.steps else spec['steps']

    _setup_logging(job)
    run_id = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}-{job}-{uuid.uuid4().hex[:6]}"
    started = dt.datetime.now(dt.timezone.utc)
    logging.info(f'[run] {run_id}: steps={steps} budget={spec["budget_min"]} min')

    store = Store()
    registry = store.load_registry()
    for service, used in store.usage_today(job).items():
        LIMITERS.get(service).preload(used)
    memory = runtime.install(store, job, registry)

    timings, errors, rows_added, repair_summary, energy_summary = {}, {}, 0, None, None
    if 'update' not in steps:
        memory.widen()
    for step in steps:
        t0 = time.time()
        try:
            if step == 'quote_test':
                from . import quote_test
                quote_test.run(store)
            elif step == 'repair':
                from . import repair
                repair_summary = repair.run(store, budget_min=settings.REPAIR_BUDGET_MIN,
                                            since=settings.REPAIR_SINCE)
                rows_added += repair_summary.get('rows_synced', 0)
            elif step == 'energy':
                from . import energy
                energy_summary = energy.run(store, memory.registry)
                rows_added += energy_summary.get('rows_synced', 0)
                store.save_registry(memory.finalize())
            elif step == 'research_data':
                from . import research_data
                research_data.run_inputs()
                research_data.run_energy(store, memory)
            else:
                _run_script(step)
                if step == 'dashboard':
                    from . import energy_dashboard
                    energy_dashboard.run(store)   # adds the Energy section (cloud layer)
        except SystemExit:
            pass
        except Exception:
            errors[step] = traceback.format_exc(limit=5)
            logging.error(f'[run] step {step} failed:\n{errors[step]}')
        timings[step] = round(time.time() - t0, 1)
        logging.info(f'[run] step {step} finished in {timings[step]}s')

        if step == 'update':
            # save data + registry right after the update so later steps can't lose it
            rows_added += store.sync()
            store.save_registry(memory.finalize())
            runtime.write_registry_snapshot(memory)
            memory.widen()   # screeners/dashboard read the whole registry

    stats = LIMITERS.stats()
    store.save_usage(stats, job, run_id)
    finished = dt.datetime.now(dt.timezone.utc)
    status = 'ok' if not errors else 'error'
    store.log_run(run_id=run_id, job=job, started_at=started, finished_at=finished, status=status,
                  series_attempted=runtime.STATE['attempted'],
                  series_skipped_budget=runtime.STATE['skipped'], rows_added=rows_added,
                  details=dict(timings=timings, rate_limits=stats, errors=list(errors), repair=repair_summary,
                              energy=energy_summary))
    if 'research_data' in steps:
        from . import research_data
        research_data.run_health(store, memory)   # after log_run, so this run is included
    store.close()

    summary = dict(run_id=run_id, status=status, minutes=round((finished - started).total_seconds() / 60, 1),
                   series_attempted=runtime.STATE['attempted'], series_skipped_budget=runtime.STATE['skipped'],
                   rows_added=rows_added, repair=repair_summary, energy=energy_summary, timings_s=timings, rate_limits=stats)
    print(json.dumps(summary, indent=2, default=str))
    (settings.OUTPUTS_DIR / f'_run_summary_{job}.json').write_text(json.dumps(summary, indent=2, default=str))
    sys.exit(1 if errors else 0)


if __name__ == '__main__':
    main()
