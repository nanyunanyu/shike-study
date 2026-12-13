import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from study import cli
from study.db import backup as backup_db
from study.db.codec import encode
from study.db.connection import Store
from study.db.repositories import days, focus, users
from study.services import stats

TODAY = '2026-11-25'


def _user(db):
    return users.insert(
        db,
        username='alice',
        password_hash='test',
        role='user',
        must_change=False,
        preferences_json='{}',
        categories_json='[]',
    )


def _make_store(path):
    store = Store(path)
    store.initialize('Asia/Shanghai')
    with store.transaction(write=True) as db:
        uid = _user(db)
    return store, uid


def test_rollback_retention_is_per_account_and_prunes_only_after_valid_save(tmp_path):
    store, uid = _make_store(tmp_path)
    second_uid = uid + 1
    folder = tmp_path / 'rollback'
    folder.mkdir()
    for account in (uid, second_uid):
        for index in range(12):
            (folder / f'2026-01-{index + 1:02d}-account-{account}-old{index}.json').write_text(
                '{}', encoding='utf-8'
            )

    with pytest.raises((json.JSONDecodeError, ValueError)):
        backup_db.save_rollback(store, uid, TODAY, b'not-json')
    assert len(list(folder.glob(f'????-??-??-account-{uid}-*.json'))) == 12

    backup_db.save_rollback(store, uid, TODAY, b'{"version":2}')
    account_files = list(folder.glob(f'????-??-??-account-{uid}-*.json'))
    assert len(account_files) == 10
    assert sum(path.name.startswith(f'{TODAY}-') for path in account_files) == 1
    assert len(list(folder.glob(f'????-??-??-account-{second_uid}-*.json'))) == 12

    with pytest.raises(ValueError, match='JSON 对象'):
        backup_db.save_rollback(store, uid, TODAY, b'[]')
    assert len(list(folder.glob(f'????-??-??-account-{uid}-*.json'))) == 10


def test_export_verifies_database_and_never_overwrites_destination(tmp_path):
    store, _ = _make_store(tmp_path / 'source')
    destination = tmp_path / 'exports' / 'study.sqlite3'
    result = backup_db.export_database(store, destination)
    assert result['version'] >= 7
    assert result['counts']['users'] == 1
    assert backup_db.verify_database(destination) == result

    with pytest.raises(FileExistsError):
        backup_db.export_database(store, destination)
    assert backup_db.verify_database(destination) == result

    corrupt = tmp_path / 'foreign-key.sqlite3'
    with sqlite3.connect(destination) as db:
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute(
            "INSERT INTO daily_metrics VALUES (999,'2026-01-01',0,0,0,0,NULL,NULL,'[]','')"
        )
    # Copy through SQLite backup so this fixture is independent of source WAL state.
    with sqlite3.connect(destination) as source, sqlite3.connect(corrupt) as target:
        source.backup(target)
    with pytest.raises(ValueError, match='外键'):
        backup_db.verify_database(corrupt)


def test_snapshot_uses_validated_export_and_prunes_only_after_success(tmp_path, monkeypatch, caplog):
    store, _ = _make_store(tmp_path)
    folder = tmp_path / 'snapshots'
    folder.mkdir()
    timestamp = int(datetime(2026, 2, 1, tzinfo=ZoneInfo('Asia/Shanghai')).timestamp())
    target_date = store.date(timestamp)
    for offset in range(31):
        old_day = (target_date - timedelta(days=offset + 1)).isoformat()
        (folder / f'{old_day}.sqlite3').write_bytes(b'old')

    real_export = backup_db.export_database

    def fail_export(*args, **kwargs):
        raise OSError('simulated snapshot export failure')

    monkeypatch.setattr(backup_db, 'export_database', fail_export)
    with pytest.raises(OSError, match='simulated'):
        store.snapshot(timestamp)
    assert len(list(folder.glob('????-??-??.sqlite3'))) == 31
    assert 'Database snapshot failed' in caplog.text

    monkeypatch.setattr(backup_db, 'export_database', real_export)
    store.snapshot(timestamp)
    snapshots = sorted(folder.glob('????-??-??.sqlite3'))
    assert len(snapshots) == 30
    target = folder / f'{target_date.isoformat()}.sqlite3'
    assert target in snapshots
    assert backup_db.verify_database(target)['counts']['users'] == 1

    # A second snapshot on the same day must capture later writes, and an export
    # failure must preserve that day's last known good database.
    digest_before = target.read_bytes()
    with store.transaction(write=True) as db:
        db.execute("INSERT INTO metadata VALUES ('snapshot-test','updated')")
    monkeypatch.setattr(backup_db, 'export_database', fail_export)
    with pytest.raises(OSError, match='simulated'):
        store.snapshot(timestamp)
    assert target.read_bytes() == digest_before

    monkeypatch.setattr(backup_db, 'export_database', real_export)
    store.snapshot(timestamp)
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT value FROM metadata WHERE key='snapshot-test'").fetchone()[0] == 'updated'


def test_cli_snapshot_and_verify_and_integrity_failure(tmp_path, monkeypatch, capsys):
    store, _ = _make_store(tmp_path / 'data')
    settings = SimpleNamespace(data_dir=store.directory)
    monkeypatch.setattr(cli.Settings, 'from_env', lambda: settings)
    exported = tmp_path / 'cli.sqlite3'

    monkeypatch.setattr(sys, 'argv', ['study.cli', 'snapshot-database', '--output', str(exported)])
    cli.main()
    assert 'counts' in capsys.readouterr().out

    monkeypatch.setattr(sys, 'argv', ['study.cli', 'verify-database', '--file', str(exported)])
    cli.main()
    assert 'counts' in capsys.readouterr().out

    invalid = tmp_path / 'invalid.sqlite3'
    with sqlite3.connect(exported) as source, sqlite3.connect(invalid) as target:
        source.backup(target)
    with sqlite3.connect(invalid) as db:
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute("INSERT INTO daily_metrics VALUES (999,'2026-01-01',0,0,0,0,NULL,NULL,'[]','')")
    monkeypatch.setattr(sys, 'argv', ['study.cli', 'verify-database', '--file', str(invalid)])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert '外键检查失败' in capsys.readouterr().err


def test_v6_upgrade_failure_rolls_back_then_preserves_counts_and_statistics(tmp_path):
    original, uid = _make_store(tmp_path / 'original')
    tasks = encode([dict(
        id='t1', title='学习', category='lecture', category_name='网课',
        start='08:00', end='09:00', note='', estimate=60, done=True, override=None, adhoc=False,
    )])
    with original.transaction(write=True) as db:
        for number in range(1, 11):
            day = (date.fromisoformat(TODAY) - timedelta(days=number - 1)).isoformat()
            review = encode({'effective': [f'复盘 {number}'], 'mood': 'good', 'focus_score': 4})
            days.upsert_full(db, uid, day, tasks, review, 100 + number)
        focus.insert_many(db, [
            (uid, f'focus-{number}', (date.fromisoformat(TODAY) - timedelta(days=number - 1)).isoformat(),
             number, number + 1200, 1200, 'stopwatch', None)
            for number in range(1, 11)
        ])
    with original.transaction(read=True) as db:
        expected_stats = stats.get_statistics(db, uid, TODAY)
        expected_counts = {
            table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in ('users', 'plans', 'days', 'focus', 'milestones', 'messages', 'sessions')
        }

    legacy_dir = tmp_path / 'legacy'
    legacy_dir.mkdir()
    legacy = Store(legacy_dir)
    with original.transaction(read=True) as source, sqlite3.connect(legacy.path) as target:
        source.backup(target)
    with sqlite3.connect(legacy.path) as db:
        db.execute('DROP TABLE daily_metrics')
        db.execute('PRAGMA user_version=6')
        db.execute("UPDATE days SET review='malformed' WHERE date=?", (TODAY,))

    with pytest.raises(json.JSONDecodeError):
        legacy.initialize('Asia/Shanghai')
    with legacy.transaction(read=True) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 6
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='daily_metrics'").fetchone()
        assert {
            table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in expected_counts
        } == expected_counts

    with sqlite3.connect(legacy.path) as db:
        db.execute("UPDATE days SET review=? WHERE date=?",
                   (encode({'effective': ['复盘 1'], 'mood': 'good', 'focus_score': 4}), TODAY))
    legacy.initialize('Asia/Shanghai')
    with legacy.transaction(read=True) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] >= 7
        assert db.execute('SELECT count(*) FROM daily_metrics').fetchone()[0] == expected_counts['days']
        assert {
            table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in expected_counts
        } == expected_counts
        assert stats.get_statistics(db, uid, TODAY) == expected_stats
