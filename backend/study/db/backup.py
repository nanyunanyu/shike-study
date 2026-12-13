"""Consistent SQLite exports and bounded account rollback files."""
import json
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from ..core.security import new_key

log = logging.getLogger(__name__)
TABLES = ('users', 'plans', 'days', 'focus', 'milestones', 'messages', 'sessions')


def verify_database(path: Path) -> dict:
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('SQLite 完整性检查失败')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('SQLite 外键检查失败')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        counts = {name: db.execute(f'SELECT count(*) FROM {name}').fetchone()[0] for name in TABLES}
    return dict(version=version, counts=counts)


def export_database(store, destination: Path) -> dict:
    destination = destination.resolve()
    if not store.path.is_file():
        raise FileNotFoundError('数据库不存在')
    if destination.exists() or destination == store.path.resolve():
        raise FileExistsError('备份目标已存在，请使用新的文件名')
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = destination.parent / f'.{new_key()}.tmp'
    try:
        temporary.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(store.path.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(temporary)) as target:
                source.backup(target)
                target.execute('PRAGMA journal_mode=DELETE')
        result = verify_database(temporary)
        # Publish atomically without clobbering a destination created concurrently.
        os.link(temporary, destination)
        log.info('SQLite backup completed: %s %s', destination.name, result)
        return result
    except Exception:
        log.exception('SQLite backup failed: %s', destination.name)
        raise
    finally:
        temporary.unlink(missing_ok=True)


def save_rollback(store, user_id: int, today: str, content: bytes) -> None:
    # Validate before publishing a new backup or removing any older file.
    if not isinstance(json.loads(content), dict):
        raise ValueError('回滚备份必须是 JSON 对象')
    name = f'{today}-account-{user_id}-{new_key()}.json'
    try:
        store.write_private('rollback', name, content)
    except OSError:
        log.exception('Account rollback backup failed: account=%s', user_id)
        raise
    log.info('Account rollback saved: account=%s file=%s', user_id, name)
    folder = store.directory / 'rollback'
    # UUID filenames do not encode creation order. Use mtime, with a stable tie breaker.
    files = sorted(folder.glob(f'????-??-??-account-{user_id}-*.json'),
                   key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    for old in files[10:]:
        try:
            old.unlink()
            log.info('Expired account rollback removed: %s', old.name)
        except OSError:
            log.exception('Cannot remove expired rollback: %s', old.name)
