import json

import pytest
from fastapi.testclient import TestClient

from study.bootstrap import prepare
from study.cli import restore_backup
from study.db.connection import Store
from study.services import backup
from tests.conftest import Clock, bootstrap_users, login, make_client


def test_restore_legacy_and_reject_overflow(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr('study.cli.time', type('Fixed', (), {'time': clock}))
    app, _ = make_client(tmp_path, clock)
    bootstrap_users(app, clock)
    with TestClient(app) as client:
        h = {'X-CSRF-Token': login(client, 'alice')}
        url = '/api/days/2026-11-25'
        item = dict(title='T', start='08:30', category='practice')
        assert client.post(url + '/tasks', headers=h, json=item).status_code == 201
        data = client.get('/api/backup').json()
        tasks = [dict(item, id=f't{i}') for i in range(200)]
        plan = dict(base=data['plans'][-1]['id'], tasks=tasks)
        assert client.put('/api/plan', headers=h, json=plan).status_code == 422
        assert client.get('/api/backup').json() == data
        day = data['days'][0]
        day['tasks'] = [t for t in day['tasks'] if t['adhoc']]
        day['tasks'].extend(dict(t, category_name='练习') for t in tasks)
        path = tmp_path / 'legacy.json'
        path.write_text(json.dumps(data), encoding='utf-8')
        store = app.state.store
        restore_backup(store, 'alice', path, dry_run=True)
        assert not (tmp_path / 'rollback').exists()
        restore_backup(store, 'alice', path, dry_run=False)
        saved = client.get('/api/backup').json()
        assert len(saved['days'][0]['tasks']) == 201
        token = client.post('/api/backup/preview', headers=h, json=saved).json()['token']
        assert client.put('/api/backup', headers=h, json=dict(token=token, backup=saved)).is_success
        assert client.get('/api/backup').json() == saved
        assert client.post(url + '/tasks', headers=h, json=item).status_code == 422
        assert client.put('/api/plan', headers=h, json=dict(plan, tasks=tasks[:1])).is_success
        reduced = client.get('/api/backup').json()
        assert len(reduced['days'][0]['tasks']) == 2

        def fail(*_):
            raise RuntimeError('rollback')

        monkeypatch.setattr(backup.milestones_repo, 'replace_all', fail)
        with pytest.raises(RuntimeError, match='rollback'):
            restore_backup(store, 'alice', path, dry_run=False)
        assert client.get('/api/backup').json() == reduced


def test_stale_timer_and_midnight(tmp_path):
    clock = Clock('2026-11-25T23:59:50+08:00')
    app, _ = make_client(tmp_path, clock)
    bootstrap_users(app, clock)
    with TestClient(app) as client:
        h = {'X-CSRF-Token': login(client, 'alice')}
        start = dict(id='run', date='2026-11-25', mode='stopwatch')
        client.post('/api/timer/start', headers=h, json=start)
        clock.advance(30)

        def action(name, rev):
            return client.post('/api/timer/action', headers=h, json=dict(id='run', revision=rev, action=name)).json()

        assert action('pause', 0)['applied']
        stale = action('finish', 0)
        assert stale['reason'] == 'version_conflict' and not stale['recorded']
        assert action('pause', 1)['reason'] == 'invalid_action'
        assert action('finish', 1)['recorded']
        assert action('finish', 1)['reason'] == 'already_finished'
        assert client.get('/api/days/2026-11-25').json()['focus_seconds'] == 30
        assert client.get('/api/days/2026-11-26').json()['focus_seconds'] == 0


def test_deleted_account_stays_deleted(tmp_path, monkeypatch):
    for role in ('ADMIN', 'MEMBER'):
        monkeypatch.setenv(f'STUDY_{role}_USERNAME', role)
        monkeypatch.setenv(f'STUDY_{role}_PASSWORD', 'test-pass')
    prepare(tmp_path)
    store = Store(tmp_path)
    with store.transaction(write=True) as db:
        db.execute("DELETE FROM users WHERE role='user'")
        db.execute("DELETE FROM metadata WHERE key='bootstrap_completed'")
    prepare(tmp_path)
    monkeypatch.delenv('STUDY_MEMBER_PASSWORD')
    prepare(tmp_path)
    with store.transaction(read=True) as db:
        assert db.execute('SELECT count(*) FROM users').fetchone()[0] == 1
