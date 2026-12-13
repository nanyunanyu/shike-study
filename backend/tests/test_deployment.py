import sqlite3
from unittest.mock import patch

import pytest
import uvicorn
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

import server
from study.core import config
from study.core.config import Settings
from tests.conftest import bootstrap_users, make_client


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv('STUDY_ENV', 'production')
    monkeypatch.setenv('STUDY_ALLOWED_HOSTS', 'study.example')
    monkeypatch.setenv('STUDY_ALLOWED_ORIGINS', 'https://Study.Example:8443/')
    monkeypatch.setenv('STUDY_TRUSTED_PROXIES', '192.0.2.1')


@pytest.mark.parametrize(('key', 'value'), [
    ('STUDY_ENV', 'prodution'),
    ('STUDY_ALLOWED_HOSTS', '*'),
    ('STUDY_ALLOWED_HOSTS', 'study.example:8443'),
    ('STUDY_ALLOWED_ORIGINS', ''),
    ('STUDY_ALLOWED_ORIGINS', 'study.example'),
    ('STUDY_ALLOWED_ORIGINS', 'http://study.example'),
    ('STUDY_ALLOWED_ORIGINS', 'https://other.example'),
    ('STUDY_ALLOWED_ORIGINS', 'https://study.example/login'),
    ('STUDY_TRUSTED_PROXIES', ''),
    ('STUDY_TRUSTED_PROXIES', '*'),
    ('STUDY_TRUSTED_PROXIES', '0.0.0.0/0'),
    ('STUDY_TRUSTED_PROXIES', '::/0'),
])
def test_invalid_production_settings(production, tmp_path, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        Settings.from_env(tmp_path)


def test_empty_production_volume_and_startup_options(production, tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'load_env_file', lambda path: None)
    monkeypatch.setenv('STUDY_DATA_DIR', str(tmp_path))
    for kind in ('ADMIN', 'MEMBER'):
        for key in ('USERNAME', 'PASSWORD'):
            monkeypatch.setenv(f'STUDY_{kind}_{key}', '')
    options = {}
    monkeypatch.setattr(uvicorn, 'run', lambda app, **kwargs: options.update(kwargs))
    server.main()
    assert options['forwarded_allow_ips'] == ['192.0.2.1']
    assert options['proxy_headers'] is True
    assert options['host'] == '0.0.0.0'
    assert (tmp_path / 'study.sqlite3').is_file()


@pytest.mark.parametrize(('status', 'code'), [(200, 0), (503, 1)])
def test_container_probe(production, monkeypatch, status, code):
    monkeypatch.setenv('PORT', '8123')
    with patch('http.client.HTTPConnection') as connection:
        probe = connection.return_value
        probe.getresponse.return_value.status = status
        assert server.healthcheck() == code
        connection.assert_called_once_with('127.0.0.1', 8123, timeout=3)
        probe.request.assert_called_once_with('GET', '/api/health', headers={'Host': 'study.example'})
        probe.close.assert_called_once()


def test_production_proxy_login_and_csrf(production, tmp_path):
    app, clock = make_client(tmp_path)
    bootstrap_users(app, clock)
    proxy = ProxyHeadersMiddleware(app, trusted_hosts=list(app.state.ctx.settings.trusted_proxies))
    origin = 'https://study.example:8443'
    headers = {'Origin': origin, 'X-Forwarded-Proto': 'https'}
    payload = {'username': 'alice', 'password': 'Password123'}
    with TestClient(proxy, base_url='http://study.example:8443', client=('192.0.2.2', 1234)) as client:
        assert client.post('/api/auth/login', json=payload, headers=headers).status_code == 403
    with TestClient(proxy, base_url='http://study.example:8443', client=('192.0.2.1', 1234)) as client:
        for host in ('testserver', 'localhost', 'other.example'):
            assert client.get('/api/status', headers={'Host': host}).status_code == 400
        for value in ('null', 'http://study.example:8443', 'https://study.example', 'https://other.example'):
            response = client.post('/api/auth/login', json=payload, headers={
                **headers, 'Origin': value, 'X-Forwarded-Host': 'other.example',
            })
            assert response.status_code == 403
        response = client.post('/api/auth/login', json=payload, headers=headers)
        assert response.status_code == 200
        cookie = response.headers['set-cookie'].lower()
        assert all(flag in cookie for flag in ('secure', 'httponly', 'samesite=strict'))
        logout = origin + '/api/auth/logout'
        assert client.post(logout, headers=headers).status_code == 403
        headers['X-CSRF-Token'] = response.json()['csrf']
        assert client.post(logout, headers=headers).status_code == 200


def test_development_same_origin_and_proxy_scope(tmp_path, monkeypatch):
    for key in ('STUDY_ENV', 'STUDY_ALLOWED_HOSTS', 'STUDY_ALLOWED_ORIGINS', 'STUDY_TRUSTED_PROXIES'):
        monkeypatch.delenv(key, raising=False)
    app, _ = make_client(tmp_path)
    assert not app.state.ctx.settings.trusted_proxies
    proxy = ProxyHeadersMiddleware(app, trusted_hosts=['192.0.2.1'])
    with TestClient(proxy, base_url='http://localhost:5173', client=('192.0.2.2', 1234)) as client:
        headers = {'Origin': 'http://localhost:5173'}
        assert client.post('/api/auth/login', headers=headers).status_code == 422
        headers.update({'Origin': 'https://localhost:5173', 'X-Forwarded-Proto': 'https'})
        assert client.post('/api/auth/login', headers=headers).status_code == 403
    with TestClient(proxy, base_url='http://localhost:5173', client=('192.0.2.1', 1234)) as client:
        assert client.post('/api/auth/login', headers=headers).status_code == 422


def test_health_checks_empty_database_and_frontend(production, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'BACKEND_ROOT', tmp_path / 'backend')
    dist = tmp_path / 'frontend' / 'webui'
    assets = dist / 'assets'
    assets.mkdir(parents=True)
    index = dist / 'index.html'
    index.write_text('<script src="/assets/app.js"></script><link href="/assets/app.css">', encoding='utf-8')
    (assets / 'app.js').write_text('ready()', encoding='utf-8')
    app, _ = make_client(tmp_path / 'data')
    with TestClient(app, base_url='http://study.example') as client:
        assert client.get('/api/health').status_code == 503
        (assets / 'app.css').write_text('body{}', encoding='utf-8')
        assert client.get('/api/status').json() == {'initialized': False}
        result = client.get('/api/health')
        assert result.status_code == 200
        assert result.json() == {'status': 'ok'}
        assert result.headers['cache-control'] == 'no-store'

        def unavailable():
            raise sqlite3.OperationalError('private database error')

        with monkeypatch.context() as patch:
            patch.setattr(app.state.store, 'connect', unavailable)
            failed = client.get('/api/health')
            assert failed.status_code == 503
            assert failed.json() == {'status': 'unavailable'}
        index.unlink()
        assert client.get('/api/health').status_code == 503
