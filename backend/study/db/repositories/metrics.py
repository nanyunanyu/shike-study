import json
import sqlite3

from ..codec import encode, normalize_review

_INSERT = '''
    INSERT OR REPLACE INTO daily_metrics
    (user_id, date, task_count, completed_count, checked, has_review, mood, focus_score, issues, search_text)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
'''


def has_review_content(review) -> bool:
    if not isinstance(review, dict):
        return False
    if review.get('mood') is not None or review.get('focus_score') is not None:
        return True
    if any(str(item).strip() for item in review.get('effective', [])):
        return True
    if any(str(item).strip() for item in review.get('priorities', [])):
        return True
    if review.get('issues'):
        return True
    return any(str(review.get(field, '')).strip() for field in ('other', 'adjustment', 'reflection'))


def _values(row) -> tuple:
    uid, day, tasks_json, review_json, checked_at = row
    tasks = json.loads(tasks_json)
    review = normalize_review(json.loads(review_json))
    search_text = ' '.join([
        day, *review['effective'], *review['priorities'], *review['issues'],
        review['other'], review['adjustment'], review['reflection'],
    ]).lower()
    return (
        uid, day, len(tasks), sum(1 for task in tasks if task.get('done')),
        checked_at is not None, has_review_content(review), review['mood'], review['focus_score'],
        encode(review['issues']), search_text,
    )


def refresh(db: sqlite3.Connection, uid: int, day: str) -> None:
    row = db.execute(
        'SELECT user_id,date,tasks,review,checked_at FROM days WHERE user_id=? AND date=?', (uid, day)
    ).fetchone()
    if row is not None:
        db.execute(_INSERT, _values(row))


def rebuild(db: sqlite3.Connection, uid: int | None = None) -> None:
    """Recreate derived rows in the caller's write transaction, optionally for one restored account."""
    where, args = ('', ()) if uid is None else (' WHERE user_id=?', (uid,))
    db.execute('DELETE FROM daily_metrics' + where, args)
    rows = db.execute('SELECT user_id,date,tasks,review,checked_at FROM days' + where, args)
    while batch := rows.fetchmany(64):
        db.executemany(_INSERT, (_values(row) for row in batch))


def check(db: sqlite3.Connection) -> int:
    """Count each missing, stale or orphaned date once, without modifying either table."""
    rows = db.execute('''
        SELECT d.user_id,d.date,d.tasks,d.review,d.checked_at,
               m.task_count,m.completed_count,m.checked,m.has_review,m.mood,m.focus_score,m.issues,m.search_text
        FROM days d LEFT JOIN daily_metrics m USING (user_id,date)
    ''')
    mismatches = sum(_values(row[:5])[2:] != row[5:] for row in rows)
    orphans = db.execute('''
        SELECT count(*) FROM daily_metrics m LEFT JOIN days d USING (user_id,date)
        WHERE d.user_id IS NULL
    ''').fetchone()[0]
    return mismatches + orphans


def review_totals(db: sqlite3.Connection, uid: int, today: str):
    return db.execute(
        '''
        SELECT mood, count(*) AS total, coalesce(sum(focus_score),0) AS score_sum,
               count(focus_score) AS score_count
        FROM daily_metrics WHERE user_id=? AND date<=? AND has_review=1
        GROUP BY mood ORDER BY max(date) DESC
        ''',
        (uid, today),
    )


def review_page(db: sqlite3.Connection, uid: int, today: str, *, before, mood, issue, needle, limit):
    filters = ['user_id=?', 'date<=?', 'has_review=1']
    args = [uid, today]
    if before:
        filters.append('date<?')
        args.append(before)
    if mood:
        filters.append('mood=?')
        args.append(mood)
    if issue:
        filters.append('EXISTS (SELECT 1 FROM json_each(issues) WHERE value=?)')
        args.append(issue)
    if needle:
        filters.append('instr(search_text,?)>0')
        args.append(needle)
    return db.execute(
        f'''
        SELECT m.date, m.completed_count, m.task_count, d.checked_at, d.review,
               (SELECT coalesce(sum(seconds),0) FROM focus f
                WHERE f.user_id=m.user_id AND f.date=m.date) AS focus_seconds
        FROM (
            SELECT user_id,date,completed_count,task_count FROM daily_metrics
            WHERE {' AND '.join(filters)} ORDER BY date DESC LIMIT ?
        ) m JOIN days d USING (user_id,date)
        ORDER BY m.date DESC
        ''',
        (*args, limit),
    ).fetchall()


def checked_dates(db: sqlite3.Connection, uid: int, today: str):
    return db.execute(
        'SELECT date FROM daily_metrics WHERE user_id=? AND date<=? AND checked=1 ORDER BY date DESC',
        (uid, today),
    )


def lifetime_counts(db: sqlite3.Connection, uid: int, today: str):
    return db.execute(
        '''
        SELECT count(*) FILTER (WHERE checked=1 AND task_count>0 AND completed_count=task_count),
               count(*) FILTER (WHERE has_review=1)
        FROM daily_metrics WHERE user_id=? AND date<=?
        ''',
        (uid, today),
    ).fetchone()


def has_days(db: sqlite3.Connection, uid: int, start: str, end: str) -> bool:
    return db.execute(
        'SELECT 1 FROM daily_metrics WHERE user_id=? AND date BETWEEN ? AND ? LIMIT 1',
        (uid, start, end),
    ).fetchone() is not None


def calendar_days(db: sqlite3.Connection, uid: int, start: str, end: str):
    return db.execute(
        '''
        SELECT date,completed_count,task_count,checked FROM daily_metrics
        WHERE user_id=? AND date BETWEEN ? AND ?
        ''',
        (uid, start, end),
    )
