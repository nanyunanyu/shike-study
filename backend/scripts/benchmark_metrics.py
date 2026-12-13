"""Manual service benchmark. From backend/ run: rtk uv run --locked python scripts/benchmark_metrics.py

Requires local Git history containing 428c502. No network, production data, or CI
timing thresholds. Each service pair reads the same temporary SQLite snapshot.

Reference run on Windows, Python 3.12.8, SQLite 3.45.3, seven timed runs.
All eight canonical JSON comparisons passed. Timings are illustrative.

Sessions   Query       428c502 ms   Current ms   SHA256 prefix
       0   reviews        182.831        1.901   1ac072e9901be47a
       0   stats          207.211        7.996   d79f8ca13982bcc6
       0   filtered       246.633        3.478   d7463dd6360c083d
       0   custom         198.075        8.052   9b5960b9bee1b959
    5475   reviews        228.878        2.408   0b347a550e42a681
    5475   stats          210.095       13.709   a576f5574bcf1dda
    5475   filtered       168.559        2.386   4b03b52620bed682
    5475   custom         200.082       15.060   6e7bc04d56a48b5a
"""

import argparse
import hashlib
import platform
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from study.db.codec import encode  # noqa: E402
from study.db.connection import Store  # noqa: E402
from study.db.repositories import days, focus, users  # noqa: E402
from study.schemas.days import Review  # noqa: E402
from study.services import reviews, seed, stats  # noqa: E402

BASELINE = '428c5024e88d5a2d1f8e9cf644ad220b88cd1e0f'
END = date(2026, 11, 25)
TODAY = END.isoformat()
DATES = [(END - timedelta(days=n)).isoformat() for n in range(1825)]


def load_baseline(folder):
    # Import all historical relative dependencies (including the old repositories)
    # under a separate package name, without changing the worktree or Git index.
    archive = folder / 'baseline.zip'
    git = ['rtk', 'proxy', 'git'] if shutil.which('rtk') else ['git']
    subprocess.run(
        [*git, 'archive', '--format=zip', '--prefix=baseline_study/', f'--output={archive}',
         f'{BASELINE}:backend/study'],
        cwd=BACKEND.parent, check=True,
    )
    sys.path.insert(0, str(archive))
    try:
        from baseline_study.services import reviews as old_reviews, stats as old_stats
        return old_reviews, old_stats
    finally:
        sys.path.pop(0)


def populate(db):
    uid = users.insert(
        db, username='test', password_hash='', role='user', must_change=False,
        preferences_json='{}', categories_json='[]',
    )
    plan = seed.default_tasks()
    for n, day in enumerate(DATES):
        tasks = [dict(task, done=(n + i) % 4 != 0) for i, task in enumerate(plan)]
        review = Review(
            mood=['good', 'great', None][n % 3], focus_score=n % 5 + 1, issues=['走神'],
            effective=['Focus today', 'repeat'], reflection='复盘',
        ).model_dump()
        days.upsert_full(db, uid, day, encode(tasks), encode(review), 1 if n % 6 else None)
    return uid


def add_sessions(db, uid):
    plan = seed.default_tasks()
    focus.insert_many(db, (
        (uid, f'{n}-{i}', day, n, n + 5000 + i, 5000 + i, 'stopwatch', encode(plan[i]) if i else None)
        for n, day in enumerate(DATES) for i in range(3)
    ))


def queries(db, uid, review_service, stats_service):
    return {
        'reviews': lambda: review_service.list_reviews(db, uid, TODAY),
        'stats': lambda: stats_service.get_statistics(db, uid, TODAY),
        'filtered': lambda: review_service.list_reviews(
            db, uid, TODAY, query='focus', before='2025-12-01', issue='走神', mood='good', limit=6,
        ),
        'custom': lambda: stats_service.get_statistics(
            db, uid, TODAY, END - timedelta(days=541), END - timedelta(days=501),
        ),
    }


def compare(label, old, current, runs):
    # Warm up and compare complete canonical JSON outside the timed section.
    expected, actual = encode(old()), encode(current())
    if expected != actual:
        raise SystemExit(f'{label}: response mismatch against {BASELINE}')
    digest = hashlib.sha256(actual.encode()).hexdigest()[:16]
    times = {old: [], current: []}
    for i in range(runs):
        for query in ((current, old) if i % 2 else (old, current)):
            start = perf_counter_ns()
            query()
            times[query].append((perf_counter_ns() - start) / 1_000_000)
    print(f'{label:<20} {median(times[old]):10.3f} {median(times[current]):10.3f}  {digest}  PASS', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=7, help='Timed runs per query after warmup')
    args = parser.parse_args()
    if args.runs < 1:
        parser.error('--runs must be positive')
    print(f'{platform.system()} Python {platform.python_version()} SQLite {sqlite3.sqlite_version}')
    print(f'{len(DATES)} days, {len(seed.default_tasks())} tasks/day, median of {args.runs} runs (ms)')
    print('case                    428c502    current  SHA256 prefix     parity')
    with TemporaryDirectory(prefix='shike-metrics-') as folder:
        baseline = load_baseline(Path(folder))
        store = Store(folder)
        store.initialize('Asia/Shanghai')
        with store.transaction(write=True) as db:
            uid = populate(db)
        for sessions in (0, len(DATES) * 3):
            if sessions:
                with store.transaction(write=True) as db:
                    add_sessions(db, uid)
            with store.transaction(read=True) as db:
                db.execute('PRAGMA query_only=ON')
                old = queries(db, uid, *baseline)
                current = queries(db, uid, reviews, stats)
                for name in old:
                    compare(f'{sessions} sessions/{name}', old[name], current[name], args.runs)


if __name__ == '__main__':
    main()
