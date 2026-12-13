import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from study.db.codec import encode
from study.db.connection import Store
from study.db.repositories import days, focus, metrics, users
from study.services import reviews, stats
from tests.conftest import bootstrap_users, login, make_client

TODAY = '2026-11-25'
TASK = dict(category='lecture', category_name='网课', done=True)


def _user(db, name='alice'):
    return users.insert(
        db, username=name, password_hash='', role='user', must_change=False,
        preferences_json='{}', categories_json='[]',
    )


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    store.initialize('Asia/Shanghai')
    return store


def test_v6_upgrade_is_atomic_and_backfills_legacy_days(tmp_path):
    store = Store(tmp_path)
    migrations = Path(__file__).parents[1] / 'study' / 'db' / 'migrations'
    with store.transaction() as db:
        for sql in sorted(migrations.glob('*.sql'))[:6]:
            db.executescript(sql.read_text(encoding='utf-8'))
        db.execute('PRAGMA user_version=6')
        uid = _user(db)
        db.executemany(
            'INSERT INTO days VALUES (?,?,?,?,?)',
            ((uid, (date(2024, 1, 1) + timedelta(days=i)).isoformat(), '[{}]',
              encode({'effective': ['旧复盘']}), None) for i in range(130)),
        )
        db.execute('INSERT INTO days VALUES (?,?,?,?,?)', (uid, TODAY, '[]', 'bad-json', 0))
        focus.insert_many(db, [(uid, 'kept', TODAY, 0, 30, 30, 'stopwatch', None)])

    with pytest.raises(json.JSONDecodeError):
        store.initialize('Asia/Shanghai')
    with store.transaction(write=True) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 6
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='daily_metrics'").fetchone()
        db.execute("UPDATE days SET review='{}' WHERE date=?", (TODAY,))
        original = days.list_all(db, uid)

    store.initialize('Asia/Shanghai')
    store.initialize('Asia/Shanghai')
    with store.transaction(read=True) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] >= 7
        assert metrics.check(db) == 0
        assert days.list_all(db, uid) == original
        assert focus.sum_for_day(db, uid, TODAY) == 30
        assert reviews.list_reviews(db, uid, TODAY)['summary']['total_reviews'] == 130
        assert stats.get_statistics(db, uid, TODAY)['streak'] == 1


def test_check_counts_missing_stale_and_orphan_rows_then_rebuilds(store):
    with store.transaction(write=True) as db:
        uid = _user(db)
        for day in ('2026-11-23', '2026-11-24', TODAY):
            days.insert_ignore(db, uid, day, '[]', '{}')
        db.execute('DELETE FROM daily_metrics WHERE date=?', (TODAY,))
        db.execute("UPDATE daily_metrics SET task_count=9,search_text='stale' WHERE date='2026-11-23'")
    with store.transaction() as db:
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute("DELETE FROM days WHERE date='2026-11-24'")
    with store.transaction(read=True) as db:
        db.execute('PRAGMA query_only=ON')
        assert metrics.check(db) == 3
    with store.transaction(write=True) as db:
        metrics.rebuild(db)
        assert metrics.check(db) == 0
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_day_writes_and_replacement_keep_accounts_isolated_and_roll_back(store):
    with store.transaction(write=True) as db:
        uid, other = _user(db), _user(db, 'bob')
        days.insert_ignore(db, uid, TODAY, '[]', '{}')
        days.insert_ignore(db, other, TODAY, '[]', encode({'focus_score': 5}))
        days.update_tasks(db, uid, TODAY, encode([TASK]))
        days.update_review(db, uid, TODAY, encode({'mood': 'good'}))
        days.set_checked_at_if_null(db, uid, TODAY, 42)
        days.insert_ignore(db, uid, TODAY, '[]', '{}')
        assert metrics.check(db) == 0
        days.clear_checked_at(db, uid, TODAY)
        assert metrics.check(db) == 0
        focus.insert_many(db, [(uid, 'keep', TODAY, 0, 60, 60, 'stopwatch', None)])
        days.upsert_full(db, uid, TODAY, encode([TASK]), '{}', 77)
        assert focus.sum_for_day(db, uid, TODAY) == 60
        assert metrics.check(db) == 0

    with pytest.raises(RuntimeError, match='abort'):
        with store.transaction(write=True) as db:
            days.replace_all(db, uid, [(uid, '2026-11-24', '[]', encode({'reflection': 'old'}), None)])
            assert metrics.check(db) == 0
            assert reviews.list_reviews(db, uid, TODAY)['items'][0]['date'] == '2026-11-24'
            assert reviews.list_reviews(db, other, TODAY)['summary']['avg_focus_score'] == 5
            raise RuntimeError('abort')
    with store.transaction(write=True) as db:
        assert focus.sum_for_day(db, uid, TODAY) == 60
        assert stats.get_statistics(db, uid, TODAY)['calendar'][-1]['completed'] == 1
        days.replace_all(db, uid, [])
        assert metrics.check(db) == 0
        assert db.execute('SELECT user_id FROM daily_metrics').fetchone()[0] == other
        users.delete(db, other)
        assert not db.execute('SELECT 1 FROM daily_metrics').fetchone()


def test_review_filters_cursor_literal_search_and_global_summary(store):
    with store.transaction(write=True) as db:
        uid = _user(db)
        match = dict(mood='good', issues=['走神'], priorities=['Élan%_'], focus_score=4)
        for number, review in [
            (26, match), (25, match), (24, {'issues': ['其他'], 'focus_score': 2}),
            (23, match), (22, {'effective': ['  ']}), (21, {'mood': 'great'}),
        ]:
            days.upsert_full(db, uid, f'2026-11-{number}', encode([TASK, {}]), encode(review), None)
        focus.insert_many(db, [(uid, str(i), TODAY, 0, i, i, 'stopwatch', None) for i in (30, 60)])
        filters = dict(mood='good', issue='走神', query=' éLAN%_ ', limit=1)
        page = reviews.list_reviews(db, uid, TODAY, **filters)
        assert page['summary'] == dict(total_reviews=4, avg_focus_score=3.3, mood_counts={'good': 2, 'great': 1})
        assert page['next_before'] == TODAY
        assert page['items'][0]['focus_seconds'] == 90
        assert page['items'][0]['rate'] == 0.5
        next_page = reviews.list_reviews(db, uid, TODAY, before=page['next_before'], **filters)
        assert next_page['summary'] == page['summary']
        assert [item['date'] for item in next_page['items']] == ['2026-11-23']
        assert next_page['next_before'] is None
        assert reviews.list_reviews(db, uid, TODAY, query='2026-11-24')['items'][0]['review']['issues'] == ['其他']
        assert reviews.list_reviews(db, uid, TODAY, query='Élan%%')['items'] == []


def test_historical_stats_custom_ranges_and_achievement_totals(store):
    with store.transaction(write=True) as db:
        uid = _user(db)
        for day in ('2023-02-27', '2023-02-28', '2023-03-01', '2026-11-23', '2026-11-24', '2026-11-26'):
            days.upsert_full(db, uid, day, encode([TASK]), encode({'mood': 'good'}), 1)
        days.insert_ignore(db, uid, TODAY, '[]', '{}')
        focus.insert_many(db, [
            (uid, 'previous', '2023-02-27', 0, 10, 10, 'stopwatch', None),
            (uid, 'bound', '2023-03-01', 0, 6000, 6000, 'stopwatch', encode(dict(TASK, category_name='旧称'))),
            (uid, 'unbound', '2023-03-01', 0, 5000, 5000, 'stopwatch', None),
            (uid, 'future', '2026-11-26', 0, 5000, 5000, 'stopwatch', None),
        ])
        result = stats.get_statistics(db, uid, TODAY, date(2023, 2, 28), date(2023, 3, 2))
        assert (result['streak'], result['longest_streak'], result['checkins']) == (2, 3, 5)
        assert result['reviews_count'] == 5
        assert result['seconds'] == 11010
        assert len(result['calendar']) == 365
        assert result['calendar'][-1]['rate'] is None
        assert result['calendar'][-1]['seconds'] == 0
        assert result['custom_range']['has_previous']
        assert result['custom_range']['previous_seconds'] == 10
        assert [day['seconds'] for day in result['custom_range']['days']] == [0, 11000, None]
        assert result['categories'] == [
            dict(id='lecture', name='网课', completed=2, total=2, seconds=6000, rate=1),
            dict(id='@unbound', name='未绑定任务', completed=0, total=0, seconds=5000, rate=None),
        ]
        progress = {a['id']: a['progress'] for a in result['achievements']}
        assert (progress['goal_days_7'], progress['sessions_30'], progress['perfect_day']) == (1, 3, 1)
        days.clear_checked_at(db, uid, '2026-11-24')
        assert stats.get_statistics(db, uid, TODAY)['streak'] == 0


def test_today_summary_matches_plan_and_stats_without_materializing_today(tmp_path):
    app, clock = make_client(tmp_path)
    bootstrap_users(app, clock)
    with TestClient(app) as client:
        assert client.get('/api/today/summary').status_code == 401
        headers = {'X-CSRF-Token': login(client, 'alice')}
        categories = client.get('/api/plan').json()['categories']
        assert client.get('/api/today/summary').json() == dict(
            today=TODAY, focus_seconds=0, streak=0, categories=categories, pinned_milestones=[],
        )
        assert not client.get(f'/api/days/{TODAY}').json()['exists']
        for i in range(4):
            payload = dict(title=f'目标{i}', target_date=f'2026-12-0{i + 1}', pinned=True)
            assert client.post('/api/milestones', headers=headers, json=payload).status_code == 201
        assert client.post(f'/api/days/{TODAY}/check-in', headers=headers).status_code == 200
        with app.state.store.transaction(write=True) as db:
            uid = users.get_by_username(db, 'alice')['id']
            focus.insert_many(db, [(uid, 'today', TODAY, clock() - 90, clock(), 90, 'stopwatch', None)])
        summary = client.get('/api/today/summary').json()
        assert summary['focus_seconds'] == 90
        assert summary['streak'] == 1
        assert len(summary['pinned_milestones']) == 3
        assert summary['pinned_milestones'] == client.get('/api/statistics').json()['pinned_milestones']
        clock.advance(86400)
        tomorrow = client.get('/api/today/summary').json()
        assert (tomorrow['today'], tomorrow['streak'], tomorrow['focus_seconds']) == ('2026-11-26', 1, 0)
