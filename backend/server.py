"""托管部署入口。开发环境默认只监听本机，生产环境由反向代理接入。"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_env_file(path: Path) -> None:
    """轻量 .env 加载：支持 KEY=VALUE 与 # 注释，不覆盖已有的环境变量。"""
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value = line.partition('=')
        key = key.strip()
        if key:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))


def load_environment() -> None:
    # 与 Compose 共用项目根目录配置，旧部署仅在根文件不存在时回退。
    env_file = ROOT.parent / '.env'
    load_env_file(env_file if env_file.is_file() else ROOT / '.env')
    # Compose 对可选的初始化变量传入空字符串，bootstrap 用缺省值表示未配置。
    for prefix in ('STUDY_ADMIN', 'STUDY_MEMBER'):
        for suffix in ('USERNAME', 'PASSWORD'):
            key = f'{prefix}_{suffix}'
            if os.environ.get(key) == '':
                del os.environ[key]


def healthcheck() -> int:
    """容器内探针：连接本机，但使用显式允许的 Host。"""
    from http.client import HTTPConnection

    host = next((v.strip() for v in os.getenv('STUDY_ALLOWED_HOSTS', '').split(',') if v.strip()), '127.0.0.1')
    conn = HTTPConnection('127.0.0.1', int(os.environ.get('PORT', '8000')), timeout=3)
    try:
        conn.request('GET', '/api/health', headers={'Host': host})
        return 0 if conn.getresponse().status == 200 else 1
    finally:
        conn.close()


def main() -> None:
    import uvicorn

    from study.bootstrap import prepare
    from study.core.config import Settings

    load_environment()
    settings = Settings.from_env()
    prepare()
    uvicorn.run(
        'study.main:app',
        host='0.0.0.0' if settings.production else '127.0.0.1',
        port=int(os.environ.get('PORT', '8000')),
        proxy_headers=bool(settings.trusted_proxies),
        forwarded_allow_ips=list(settings.trusted_proxies),
    )


if __name__ == '__main__':
    if sys.argv[1:] == ['--healthcheck']:
        sys.exit(healthcheck())
    main()
