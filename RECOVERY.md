# 生产数据备份、升级与恢复

本手册面向 Docker Compose、宿主机 Nginx 和 SQLite 命名卷部署。生产升级应安排维护窗口；本仓库的代码修复和 CI 不会连接或修改生产卷。

## 升级前备份

在原部署目录使用原 Compose 项目名和配置。先单独取出新版的 `scripts/export-backup.sh`，保留原配置和旧镜像，暂不构建或拉取新版。以下命令按 Linux、Bash、GNU coreutils、Docker Compose V2 编写。任一步失败都应暂停，确认原因后再继续。

```sh
docker compose ps
docker compose images
docker volume ls
app_id=$(docker compose ps -q app)
docker inspect --format '{{json .Mounts}}' "$app_id"
docker image tag "$(docker inspect --format '{{.Image}}' "$app_id")" shike-study:pre-v1.1
```

核对并记录挂载到 `/data` 的实际卷名。确保容器 `/tmp` 和宿主机备份目录各能容纳一份完整数据库。运行中通过 `docker compose exec -T app python -` 从标准输入执行独立脚本，旧镜像只需 Python 标准库。脚本只读打开 `/data/study.sqlite3`，用 SQLite Backup API 包含已提交的 WAL 数据，校验完整性和外键，再将单文件副本传至宿主机。无需启动应用或运行迁移。

```sh
umask 077
install -d -m 0700 /srv/backups/shike
bash scripts/export-backup.sh /srv/backups/shike/study-pre-v1.1.sqlite3
```

保存标准错误中的版本和账号、计划、日期、专注、里程碑、消息、会话行数，以及标准输出中的 SHA-256。脚本核对传输前后的摘要后才发布文件，拒绝覆盖已有路径。另记录关键统计页数值。旧版无需每日摘要检查。

日常外部整库备份也可用此脚本，每次指定新的绝对路径，例如 `bash scripts/export-backup.sh "/srv/backups/shike/study-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"`。脚本不上传数据。异地保存时自行加密转存并复核散列。升级前副本单独保留，不参与新版卷内 `/data/snapshots` 最近 30 份及 `/data/rollback` 每账号最近 10 份的自动清理。

## 隔离升级演练

不要在生产卷上演练。创建独立 Docker 卷，并将宿主机上的升级前副本复制到该卷：

```sh
rehearsal=$(docker volume create)
echo "$rehearsal"
docker run --rm --user 0 --entrypoint python \
  --mount "source=${rehearsal:?},target=/data,volume-nocopy" \
  --mount type=bind,source=/srv/backups/shike,target=/backup,readonly \
  shike-study:pre-v1.1 \
  -c 'import os,pwd,shutil
u = pwd.getpwnam("study")
os.chown("/data", u.pw_uid, u.pw_gid)
os.chmod("/data", 0o700)
with open("/backup/study-pre-v1.1.sqlite3", "rb") as src, open("/data/study.sqlite3", "xb") as dst:
    shutil.copyfileobj(src, dst)
    os.fchmod(dst.fileno(), 0o600)
    os.fchown(dst.fileno(), u.pw_uid, u.pw_gid)'
```

使用独立名称和端口启动旧镜像，确认副本可读；随后停止该测试容器，用新镜像挂载同一个演练卷启动。设置与正式部署相同的非密钥 Host、HTTPS Origin、可信代理和时区配置。验证健康接口、账号登录、计划、历史复盘、专注记录、每日摘要和统计；然后执行 `check-metrics` 并对比升级前后表计数与统计结果。

升级演练通过后，仅清理测试容器和上面记录的随机演练卷。执行清理前再次确认目标名称；不要对正式 Compose 项目执行 `down -v`、`--volumes` 或 `docker volume prune`。

## 正式升级与验收

1. 确认演练完成、升级前镜像标签和宿主机外部备份均可用。
2. 进入维护窗口，停止对外写入和所有共用该卷的写入进程。仍使用旧 Compose 配置和本地旧镜像，停服后用一次性容器挂载同一卷。脚本执行 `docker compose run --rm --no-deps --pull never -T --entrypoint python app -`，跳过应用入口和迁移。

   ```sh
   docker compose stop app
   docker compose ps -a
   bash scripts/export-backup.sh --stopped /srv/backups/shike/study-final-v1.1.sqlite3
   ```

   保存最终版本、行数和 SHA-256 作为回滚依据。导出失败不得继续升级。重试需使用新的文件名，并同步调整回滚路径。

3. 切换到新代码与部署配置，保持原项目名和卷名。确认配置后构建并启动新版本：

   ```sh
   docker compose config --quiet
   docker compose up -d --build --wait
   docker compose ps
   docker compose logs --tail 100 app
   docker compose exec -T app python -m study.cli check-metrics
   bash scripts/export-backup.sh /srv/backups/shike/study-after-v1.1.sqlite3
   ```

4. 验证 `/api/health`、HTTPS 登录、打卡、计时器、复盘只读历史、备份导出和备份预检。比较升级前记录的行数和关键统计；确认无误后恢复访问。
5. 保留升级前镜像和完整数据库副本，直到观察期结束且新备份校验成功。

迁移期间应用会在 SQLite 事务中升级数据库并回填每日摘要。迁移失败时事务回滚，不会只留下部分迁移；保留日志和原始备份以供排查。

## 账号备份恢复

网页支持最大 15 MiB 的 V1/V2 JSON 备份。先上传预检，再确认恢复；服务端在替换前写入该账号回滚副本。超出网页限制的文件通过维护窗口内的服务器命令恢复。

将文件复制到容器可读的临时路径，然后先执行只读预检：

```sh
docker cp ./backup.json "$(docker compose ps -q app):/tmp/backup.json"
docker compose exec -T app python -m study.cli restore-backup --username alice --file /tmp/backup.json --dry-run
```

确认账号、文件来源和预览数量无误后，停止该账号的写入并执行：

```sh
docker compose exec -T app python -m study.cli restore-backup --username alice --file /tmp/backup.json --confirm
docker compose exec -T app python -m study.cli check-metrics
```

恢复支持历史超限任务。确认数据后，可从容器 `/data/rollback` 复制恢复前账号 JSON 到数据卷外妥善保管。不要在确认恢复内容前删除回滚副本。

## 故障回滚

迁移或启动失败时，先停止新容器并保留现场日志和当前数据库副本。旧版本不能直接读取已迁移的新数据库：应使用 `shike-study:pre-v1.1` 和升级前完整 SQLite 副本恢复到原数据卷，再启动旧版本。恢复前先复制一份当前数据库到卷外；如果升级后已写入新学习记录，另行保存并核对增量，不能直接覆盖丢弃。

恢复整库前保持维护窗口，先用当前部署配置停止所有使用该卷的应用。核对实际卷名与升级前记录相同，确认最后一条命令无运行中的容器。若无法导出故障库，暂停替换，先保全整个卷。

```sh
docker compose stop app
volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$(docker compose ps -aq app)")
docker volume inspect "${volume:?}"
bash scripts/export-backup.sh --stopped /srv/backups/shike/study-before-rollback.sqlite3
docker ps --filter "volume=${volume:?}"
```

先核对最终备份的 SHA-256 与维护窗口记录一致。下列命令用旧镜像的 Python 将备份暂存到卷内，核验后把故障库和旧的 `-wal`、`-shm`、`-journal` 一起移到独立目录，再放入恢复库。不要让旧日志与恢复库混用。若中途失败，保持停服，检查归档目录和暂存文件后再处理。

```sh
sha256sum /srv/backups/shike/study-final-v1.1.sqlite3
```

```sh
docker run --rm -i --user 0 --entrypoint python \
  --mount "source=${volume:?},target=/data,volume-nocopy" \
  --mount type=bind,source=/srv/backups/shike,target=/backup,readonly \
  shike-study:pre-v1.1 - <<'PY'
import os, pwd, shutil, sqlite3, tempfile
from contextlib import closing
from pathlib import Path

root = Path("/data")
live = root / "study.sqlite3"
if not live.is_file():
    raise SystemExit("Unexpected volume: missing study.sqlite3")
user = pwd.getpwnam("study")
archive = Path(tempfile.mkdtemp(prefix="before-rollback-", dir=root))
print(archive, flush=True)
stage = archive / "restored.sqlite3"
shutil.copyfile("/backup/study-final-v1.1.sqlite3", stage)
with closing(sqlite3.connect(stage.as_uri() + "?mode=ro", uri=True)) as db:
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
        raise SystemExit("Invalid backup")
for item, mode in ((root, 0o700), (stage, 0o600)):
    os.chown(item, user.pw_uid, user.pw_gid)
    item.chmod(mode)
for suffix in ("", "-wal", "-shm", "-journal"):
    item = root / (live.name + suffix)
    if item.exists():
        item.rename(archive / item.name)
stage.rename(live)
PY
```

恢复原部署配置和项目名，保持同一数据卷。先用独立脚本复核恢复库版本和行数与最终副本一致，再通过临时 Compose 覆盖配置指定保留的旧镜像。以下以原配置文件为 `compose.yaml` 为例，若原来有多份配置，请按原顺序指定后再追加 `-f -`。

```sh
bash scripts/export-backup.sh --stopped /srv/backups/shike/study-restored-check.sqlite3
```

```sh
docker compose -f compose.yaml -f - up -d --no-build --pull never app <<'YAML'
services:
  app:
    image: shike-study:pre-v1.1
YAML
docker compose ps
docker compose logs --tail 100 app
```

核对登录和关键业务数据后再恢复流量。在下次部署前将旧镜像选择持久化，避免普通 `up` 意外启动新版。切勿删除或重建正式卷。

若只需恢复单个账号，优先使用账号 JSON 回滚文件或 CLI；整库回滚会影响全部账号和升级后数据。
