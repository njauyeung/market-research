'''
[Tool] registry_tools.py — safe, atomic operations on series_registry.json

Used by the code_data_provider onboarding skill and the code_etl_analysis daily
audit. Every write: (1) backs the registry up to 0. Metadata/History/ with a
timestamp, (2) writes atomically (temp file + replace). Dry-run by default —
pass --apply to write.

[CLI]
  python3 .claude/tools/registry_tools.py validate
  python3 .claude/tools/registry_tools.py sync-from-csv [--source yahoo] [--apply]
  python3 .claude/tools/registry_tools.py seed --uid UID --json '{"series_id": ...}' [--apply]
  python3 .claude/tools/registry_tools.py patch --filter source=usas_awards --set agency_name=DoD [--apply]
  python3 .claude/tools/registry_tools.py rewind --filter series_id=AAPL --date 2026-06-01 [--apply]

[Functions]
  load_registry(), save_registry(), sync_from_csv(), seed_entry(), patch_entries(), validate()
'''

import argparse
import datetime as dt
import json
import shutil
import sys
import uuid
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent.parent
REGISTRY_PATH = WORKSPACE / '02. Inputs' / '0. Metadata' / 'series_registry.json'
HISTORY_DIR = WORKSPACE / '02. Inputs' / '0. Metadata' / 'History'

REQUIRED_FIELDS = ['series_id', 'source', 'frequency', 'type', 'storage_path']
DATE_FIELDS = ['first_observation_date', 'last_observation_date']

# Registry storage_path values are absolute WINDOWS paths written by the
# production host (some with stale folder names). Resolve portably instead:
# map source -> workspace-relative data folder and use {series_id}.csv.
SOURCE_DIRS = {
    'yahoo': Path('02. Inputs') / 'A. Bars' / '18. 1-Day Bars',
    'options_chain': Path('02. Inputs') / 'A.1. Options' / '18. 1-Day Bars',
    'implied_volatility': Path('02. Inputs') / 'A.2. Volatility' / '18. 1-Day Bars',
    'fred': Path('02. Inputs') / 'B. Economic Data',
    'bls': Path('02. Inputs') / 'B. Economic Data',
    'boc': Path('02. Inputs') / 'B. Economic Data',
    'usda': Path('02. Inputs') / 'B. Economic Data',
    'sec': Path('02. Inputs') / 'C. Fundamentals',
    'sec_insider': Path('02. Inputs') / 'C.1 Insiders',
    'cnbc': Path('02. Inputs') / 'D. Alternative Data',
    'usas': Path('02. Inputs') / 'D. Alternative Data',
    'usas_awards': Path('02. Inputs') / 'D. Alternative Data' / '00. USA Spending',
    'cftc': Path('02. Inputs') / 'D. Alternative Data' / '01. CFTC CoT',
}


def resolve_storage_path(entry: dict) -> Path | None:
    '''Best-effort portable resolution of a series CSV location.'''
    raw = entry.get('storage_path')
    if raw:
        p = Path(str(raw).replace('\\', '/'))
        if p.exists():
            return p
    src = entry.get('source')
    sid = entry.get('series_id')
    if src in SOURCE_DIRS and sid:
        cand = WORKSPACE / SOURCE_DIRS[src] / f'{sid}.csv'
        if cand.exists():
            return cand
    return None


def load_registry(path: Path = REGISTRY_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save_registry(data: dict, path: Path = REGISTRY_PATH, backup: bool = True):
    '''Atomic write with a timestamped pre-write backup in History/.'''
    path = Path(path)
    if backup and path.exists():
        HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        shutil.copy2(path, HISTORY_DIR / f'{stamp}_registry_tools_{path.name}')
    tmp = path.with_name(f'{path.stem}_{uuid.uuid4().hex}.tmp')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding='utf-8')
    tmp.replace(path)


def csv_last_date(p: Path):
    '''Reads the last full YYYY-MM-DD date from a date-indexed CSV tail.'''
    try:
        with open(p, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 4096))
            lines = f.read().decode('utf-8', 'ignore').strip().splitlines()
        for line in reversed(lines):
            d = line.split(',')[0]
            if len(d) >= 10 and d[4:5] == '-' and d[7:8] == '-':
                return d[:10]
    except OSError:
        return None
    return None


def validate(reg: dict) -> list[str]:
    '''Returns a list of human-readable defects found in the registry.'''
    issues = []
    for uid, entry in reg.items():
        if not isinstance(entry, dict):
            issues.append(f'{uid}: entry is not a dict')
            continue
        missing = [f for f in REQUIRED_FIELDS if not entry.get(f)]
        if missing:
            issues.append(f'{uid}: missing fields {missing}')
        for f in DATE_FIELDS:
            v = entry.get(f)
            if v is not None and (len(str(v)) < 10 or str(v)[4] != '-'):
                issues.append(f'{uid}: bad {f} = {v!r}')
        if entry.get('status') not in (None, 'active', 'processed', 'error',
                                       'delisted', 'no_options'):
            issues.append(f'{uid}: unknown status {entry.get("status")!r}')
    return issues


def sync_from_csv(reg: dict, source: str = 'yahoo', apply: bool = False) -> dict:
    '''
    Re-derives last_observation_date from the actual CSV tail for every entry of
    the given source. Fixes registries frozen by the api_write=False daily path
    (7,187 yahoo entries were stuck at 2026-03-04 as of 2026-07-04). Returns a
    summary dict; mutates reg in place when differences are found.
    '''
    now = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    checked = fixed = missing_file = 0
    for uid, entry in reg.items():
        if not isinstance(entry, dict) or entry.get('source') != source:
            continue
        checked += 1
        p = resolve_storage_path(entry)
        if p is None:
            missing_file += 1
            continue
        tail = csv_last_date(p)
        if tail and tail != entry.get('last_observation_date'):
            fixed += 1
            if apply:
                entry['last_observation_date'] = tail
                entry['last_updated'] = now
    return {'checked': checked, 'mismatched': fixed,
            'missing_file': missing_file, 'applied': apply}


def seed_entry(reg: dict, uid: str, payload: dict) -> dict:
    '''
    Adds (or merges into) a registry entry for a NEW series. Existing fields are
    preserved unless the payload overrides them — safe to re-run.
    '''
    entry = reg.get(uid, {})
    entry.update(payload)
    missing = [f for f in REQUIRED_FIELDS if not entry.get(f)]
    if missing:
        raise ValueError(f'seed {uid}: payload leaves required fields empty: {missing}')
    reg[uid] = entry
    return entry


def patch_entries(reg: dict, filters: dict, updates: dict) -> int:
    '''Applies field updates to every entry matching ALL filter key=value pairs.'''
    n = 0
    for uid, entry in reg.items():
        if not isinstance(entry, dict):
            continue
        if all(str(entry.get(k)) == str(v) for k, v in filters.items()):
            entry.update(updates)
            n += 1
    return n


def _parse_kv(pairs: list[str]) -> dict:
    out = {}
    for p in pairs or []:
        k, _, v = p.partition('=')
        out[k] = v
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    sub.add_parser('validate')

    p_sync = sub.add_parser('sync-from-csv')
    p_sync.add_argument('--source', default='yahoo')
    p_sync.add_argument('--apply', action='store_true')

    p_seed = sub.add_parser('seed')
    p_seed.add_argument('--uid', required=True)
    p_seed.add_argument('--json', required=True, help='entry payload as a JSON object')
    p_seed.add_argument('--apply', action='store_true')

    p_patch = sub.add_parser('patch')
    p_patch.add_argument('--filter', action='append', required=True, help='key=value (repeatable, ANDed)')
    p_patch.add_argument('--set', action='append', required=True, help='key=value (repeatable)')
    p_patch.add_argument('--apply', action='store_true')

    p_rw = sub.add_parser('rewind')
    p_rw.add_argument('--filter', action='append', required=True)
    p_rw.add_argument('--date', required=True, help='YYYY-MM-DD to set last_observation_date to')
    p_rw.add_argument('--apply', action='store_true')

    args = ap.parse_args()
    reg = load_registry()

    if args.cmd == 'validate':
        issues = validate(reg)
        print(f'registry entries: {len(reg)}; defects: {len(issues)}')
        for i in issues[:200]:
            print(' -', i)
        sys.exit(1 if issues else 0)

    if args.cmd == 'sync-from-csv':
        res = sync_from_csv(reg, source=args.source, apply=args.apply)
        print(json.dumps(res, indent=2))
        if args.apply and res['mismatched']:
            save_registry(reg)
            print('registry saved (backup written to History/)')
        elif not args.apply:
            print('DRY RUN — re-run with --apply to write')
        return

    if args.cmd == 'seed':
        entry = seed_entry(reg, args.uid, json.loads(args.json))
        print(json.dumps({args.uid: entry}, indent=2))
        if args.apply:
            save_registry(reg)
            print('registry saved (backup written to History/)')
        else:
            print('DRY RUN — re-run with --apply to write')
        return

    if args.cmd in ('patch', 'rewind'):
        filters = _parse_kv(args.filter)
        updates = (_parse_kv(args.set) if args.cmd == 'patch'
                   else {'last_observation_date': args.date})
        n = patch_entries(reg, filters, updates)
        print(f'{n} entries matched {filters} -> {updates}')
        if args.apply and n:
            save_registry(reg)
            print('registry saved (backup written to History/)')
        elif not args.apply:
            print('DRY RUN — re-run with --apply to write')


if __name__ == '__main__':
    main()
