"""Print 1 if another real run of this workflow started in the last 10 hours, else 0.

"Real" means its pipeline step ran (or it is running, or queued ahead of this
run). Runs the guard skipped finish as "success" too, so the step is checked.
Env: GH_TOKEN, GITHUB_REPOSITORY, GITHUB_RUN_ID, GITHUB_WORKFLOW_REF.
"""
import datetime as dt
import json
import os
import subprocess

STEP_NAMES = ('Run pipeline', 'Update options chain (every expiration)')


def api(path):
    return json.loads(subprocess.run(['gh', 'api', path], capture_output=True, text=True, check=True).stdout)


def main():
    repo, me = os.environ['GITHUB_REPOSITORY'], int(os.environ['GITHUB_RUN_ID'])
    wf = os.path.basename(os.environ['GITHUB_WORKFLOW_REF'].split('@')[0])
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=10)).strftime('%Y-%m-%dT%H:%M:%SZ')
    runs = api(f'repos/{repo}/actions/workflows/{wf}/runs?per_page=30&created=>={since}')['workflow_runs']
    mine = next((r for r in runs if r['id'] == me), None)
    for r in runs:
        if r['id'] == me or r['conclusion'] == 'cancelled':
            continue
        if r['status'] in ('queued', 'waiting', 'pending', 'requested'):
            # queued ahead of this run: it will take the night
            if mine is None or r['created_at'] < mine['created_at']:
                return 1
            continue
        for job in api(f"repos/{repo}/actions/runs/{r['id']}/jobs")['jobs']:
            for s in job.get('steps') or []:
                if s['name'] in STEP_NAMES and s.get('conclusion') != 'skipped':
                    return 1
            if job['status'] != 'completed' and not job.get('steps'):
                return 1     # started, steps not reported yet
    return 0


if __name__ == '__main__':
    try:
        print(main())
    except Exception as e:      # if the check itself fails, run rather than miss a night
        print(f'other_run check failed: {e}', file=__import__('sys').stderr)
        print(0)
