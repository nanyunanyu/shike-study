import sqlite3


def list_by_day(db: sqlite3.Connection, uid: int, day: str):
    return db.execute(
        'SELECT * FROM focus WHERE user_id=? AND date=? ORDER BY started_at DESC,id',
        (uid, day),
    ).fetchall()


def category_sessions(db: sqlite3.Connection, uid: int, start: str, end: str):
    return db.execute(
        'SELECT date,seconds,task FROM focus WHERE user_id=? AND date BETWEEN ? AND ? ORDER BY date,ended_at',
        (uid, start, end),
    )


def list_all(db: sqlite3.Connection, uid: int):
    return db.execute('SELECT * FROM focus WHERE user_id=? ORDER BY started_at,id', (uid,)).fetchall()


def sum_for_day(db: sqlite3.Connection, uid: int, day: str) -> int:
    return db.execute(
        'SELECT coalesce(sum(seconds),0) FROM focus WHERE user_id=? AND date=?', (uid, day)
    ).fetchone()[0]


def daily_totals(db: sqlite3.Connection, uid: int, today: str):
    return db.execute(
        'SELECT date,sum(seconds),count(*) FROM focus WHERE user_id=? AND date<=? GROUP BY date',
        (uid, today),
    )


def sum_active_users_by_date(db: sqlite3.Connection, start_date: str, end_date: str) -> dict[str, int]:
    return dict(
        db.execute(
            '''
            SELECT f.date, sum(f.seconds) FROM focus f JOIN users u ON f.user_id=u.id
            WHERE f.date BETWEEN ? AND ? AND u.role='user' AND u.active=1 GROUP BY f.date
            ''',
            (start_date, end_date),
        )
    )


def insert_ignore(
    db: sqlite3.Connection,
    uid: int,
    focus_id: str,
    day: str,
    started_at: int,
    ended_at: int,
    seconds: int,
    mode: str,
    task_json: str | None,
) -> bool:
    return db.execute(
        'INSERT OR IGNORE INTO focus VALUES (?,?,?,?,?,?,?,?)',
        (uid, focus_id, day, started_at, ended_at, seconds, mode, task_json),
    ).rowcount == 1


def insert_many(db: sqlite3.Connection, rows) -> None:
    db.executemany('INSERT INTO focus VALUES (?,?,?,?,?,?,?,?)', rows)


def exists_request_or_focus(db: sqlite3.Connection, uid: int, request_id: str) -> bool:
    return (
        db.execute(
            'SELECT 1 FROM timer_requests WHERE user_id=? AND id=? '
            'UNION ALL SELECT 1 FROM focus WHERE user_id=? AND id=?',
            (uid, request_id, uid, request_id),
        ).fetchone()
        is not None
    )
