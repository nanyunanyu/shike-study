"""Launch a disposable browser-test service backed by a temporary SQLite database."""

from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))


def main() -> None:
    # Never inherit deployment configuration or load server.py/.env in this harness.
    for key in tuple(os.environ):
        if key.startswith('STUDY_'):
            os.environ.pop(key)
    with tempfile.TemporaryDirectory(prefix='shike-playwright-') as temp_dir:
        os.environ.update(
            STUDY_ENV='development',
            STUDY_DATA_DIR=temp_dir,
            STUDY_TIMEZONE='Asia/Shanghai',
            STUDY_ALLOWED_HOSTS='127.0.0.1,localhost',
        )
        import uvicorn

        from study.main import app
        from study.services.seed import create_user

        store = app.state.store
        store.initialize(app.state.ctx.settings.timezone)
        now = int(time.time())
        today = store.date(now).isoformat()
        with store.transaction(write=True) as db:
            for username in ('admin', 'alice', 'bob', 'tasks', 'draft', 'backup', 'theme', 'mobile'):
                create_user(
                    db,
                    username=username,
                    password='E2E-Password-123',
                    role='admin' if username == 'admin' else 'user',
                    must_change=False,
                    today=today,
                    now=now,
                )

        server = uvicorn.Server(uvicorn.Config(app, proxy_headers=False, log_level='warning', access_log=False))

        def stop_on_eof():
            # On Windows a forced process termination would skip TemporaryDirectory cleanup.
            sys.stdin.buffer.read()
            server.should_exit = True

        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            threading.Thread(target=stop_on_eof, daemon=True).start()
            print(sock.getsockname()[1], flush=True)
            server.run(sockets=[sock])


if __name__ == '__main__':
    main()
