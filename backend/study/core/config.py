import os
import re
from dataclasses import dataclass
from ipaddress import ip_network
from pathlib import Path
from urllib.parse import urlsplit

BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
COOKIE_NAME = 'study_session'
SESSION_AGE = 7 * 86400
MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_SAFE_ID = 2**53 - 1
LOCKOUT_THRESHOLD = 5
LOCKOUT_SECONDS = 900
MAINTENANCE_INTERVAL = 15
SNAPSHOT_RETENTION = 30
DEFAULT_ALLOWED_HOSTS = ('127.0.0.1', 'localhost', '[::1]', 'testserver')
HOST_PATTERN = r'(?:[a-z0-9._-]+|\[[a-f0-9:]+\])'


def normalize_origin(value: str) -> str:
    """仅接受 HTTP(S) 来源，保留协议和非默认端口。"""
    if not re.fullmatch(rf'https?://{HOST_PATTERN}(?::[0-9]+)?/?', value, re.I | re.ASCII):
        raise ValueError('来源须为 http(s)://主机[:端口]')
    parts = urlsplit(value.lower())
    host = parts.hostname
    if not host or parts.port == 0:
        raise ValueError('来源主机或端口无效')
    if ':' in host:
        host = f'[{host}]'
    default = 443 if parts.scheme == 'https' else 80
    port = f':{parts.port}' if parts.port not in (None, default) else ''
    return f'{parts.scheme}://{host}{port}'


def _entries(key: str) -> tuple[str, ...]:
    return tuple(item.strip().lower() for item in os.getenv(key, '').split(',') if item.strip())


@dataclass(frozen=True)
class Settings:
    root_dir: Path
    data_dir: Path
    timezone: str
    allowed_hosts: tuple[str, ...]
    public_origins: frozenset[str]
    production: bool = False
    trusted_proxies: tuple[str, ...] = ()
    cookie_name: str = COOKIE_NAME
    session_age: int = SESSION_AGE
    max_body_bytes: int = MAX_BODY_BYTES
    maintenance_interval: int = MAINTENANCE_INTERVAL

    @classmethod
    def from_env(cls, directory=None) -> 'Settings':
        data_dir = Path(directory or os.environ.get('STUDY_DATA_DIR') or BACKEND_ROOT / 'data')
        environment = os.getenv('STUDY_ENV', 'development').strip().lower()
        if environment not in {'development', 'production'}:
            raise ValueError('STUDY_ENV 须为 development 或 production')
        production = environment == 'production'
        hosts = _entries('STUDY_ALLOWED_HOSTS')
        origins = _entries('STUDY_ALLOWED_ORIGINS')
        proxies = _entries('STUDY_TRUSTED_PROXIES')
        if production and not (hosts and origins and proxies):
            raise ValueError('生产环境须设置 STUDY_ALLOWED_HOSTS、STUDY_ALLOWED_ORIGINS 和 STUDY_TRUSTED_PROXIES')
        for host in hosts:
            if not re.fullmatch(HOST_PATTERN, host):
                raise ValueError('STUDY_ALLOWED_HOSTS 仅接受不含端口的主机名或 IP')
        public_origins = frozenset(normalize_origin(item) for item in origins)
        if production:
            hostnames = {urlsplit(f'https://{host}').hostname for host in hosts}
            for origin in public_origins:
                parts = urlsplit(origin)
                if parts.scheme != 'https' or parts.hostname not in hostnames:
                    raise ValueError('STUDY_ALLOWED_ORIGINS 须使用 HTTPS 且主机须在 STUDY_ALLOWED_HOSTS 中')
        for proxy in proxies:
            if ip_network(proxy).prefixlen == 0:
                raise ValueError('STUDY_TRUSTED_PROXIES 不允许信任所有地址')
        return cls(
            root_dir=BACKEND_ROOT,
            data_dir=data_dir,
            timezone=os.environ.get('STUDY_TIMEZONE', 'Asia/Shanghai'),
            allowed_hosts=hosts if production else (*DEFAULT_ALLOWED_HOSTS, *hosts),
            public_origins=public_origins,
            production=production,
            trusted_proxies=proxies,
        )

    def frontend_dist(self) -> Path:
        frontend_dir = self.root_dir.parent / 'frontend'
        candidates = (
            frontend_dir / 'webui',
            frontend_dir / 'dist',
            self.root_dir / 'webui',
            self.root_dir / 'dist',
        )
        return next((candidate for candidate in candidates if (candidate / 'index.html').is_file()), frontend_dir / 'webui')
