# 生产数据备份、升级与恢复

本手册面向 Docker Compose、宿主机 Nginx 和 SQLite 命名卷部署。生产升级应安排维护窗口；本仓库的代码修复和 CI 不会连接或修改生产卷。

## 升级前备份

先在项目目录确认当前 Compose 项目、镜像、卷和健康状态。保留当前镜像，避免升级后无法启动旧版本：

```sh
docker compose ps
docker compose images
docker volume ls
docker inspect --format '{{json .Mounts}}' "$(docker compose ps -q app)"
docker image tag "$(docker compose images -q app | head -n 1)" shike-study:pre-v1.1
```

从挂载 `/data` 的运行容器通过 SQLite Backup API 创建一致性数据库副本。副本先写入容器临时目录，再复制到数据卷之外的受限目录：

```sh
docker compose exec -T app python -m study.cli snapshot-database --output /tmp/study-pre-v1.1.sqlite3
install -d -m 0700 /srv/backups/shike
docker cp "$(docker compose ps -q app):/tmp/study-pre-v1.1.sqlite3" /srv/backups/shike/study-pre-v1.1.sqlite3
chmod 0600 /srv/backups/shike/study-pre-v1.1.sqlite3
sha256sum /srv/backups/shike/study-pre-v1.1.sqlite3
docker compose exec -T app python -m study.cli verify-database --file /tmp/study-pre-v1.1.sqlite3
```

保存命令输出中的数据库版本和各表行数，并记录摘要检查结果：

```sh
docker compose exec -T app python -m study.cli check-metrics
```

确认备份文件存在于宿主机且校验成功后，再安排短暂维护窗口暂停写入。窗口开始时重新执行一次快照和校验，并用最终副本完成升级。每日快照保留在 `/data/snapshots` 最近 30 份；账号备份导入前的回滚文件保留在 `/data/rollback`，每账号最近 10 份。升级前完整副本应另外保存，不依赖这两种自动保留策略。

## 隔离升级演练

不要在生产卷上演练。创建独立 Docker 卷，并将宿主机上的升级前副本复制到该卷：

```sh
docker volume create shike-v11-rehearsal
docker run --rm --user 0 --entrypoint python \
  --mount source=shike-v11-rehearsal,target=/data \
  --mount type=bind,source=/srv/backups/shike,target=/backup,readonly \
  shike-study:pre-v1.1 \
  -c 'import os,pwd,shutil; shutil.copy2("/backup/study-pre-v1.1.sqlite3", "/data/study.sqlite3"); u=pwd.getpwnam("study"); os.chown("/data/study.sqlite3",u.pw_uid,u.pw_gid)'
```

使用独立名称和端口启动旧镜像，确认副本可读；随后停止该测试容器，用新镜像挂载同一个演练卷启动。设置与正式部署相同的非密钥 Host、HTTPS Origin、可信代理和时区配置。验证健康接口、账号登录、计划、历史复盘、专注记录、每日摘要和统计；然后执行 `check-metrics` 并对比升级前后表计数与统计结果。

升级演练通过后，仅清理名字明确为 `shike-v11-rehearsal` 的测试容器和卷。执行清理前再次确认目标名称；不要对正式 Compose 项目执行 `down -v`、`--volumes` 或 `docker volume prune`。

## 正式升级与验收

1. 确认演练完成、升级前镜像标签和宿主机外部备份均可用。
2. 进入维护窗口并停止对外写入；停止服务后生成最终 SQLite Backup API 副本并复制到数据卷外。
3. 在原 Compose 项目中构建并启动新版本：

   ```sh
   docker compose config --quiet
   docker compose up -d --build --wait
   docker compose ps
   docker compose logs --tail 100 app
   docker compose exec -T app python -m study.cli check-metrics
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

恢复整库必须先停止所有使用该卷的应用容器。在使用旧镜像的临时维护容器中，将已经校验且位于卷外的升级前数据库复制为 `/data/study.sqlite3`，并恢复该镜像中 `study` 用户的文件所有权。核对数据库校验、原账号及记录数量后，再仅使用旧镜像启动服务。Compose 项目和卷名必须与正式环境核对；切勿删除或重建正式卷。

若只需恢复单个账号，优先使用账号 JSON 回滚文件或 CLI；整库回滚会影响全部账号和升级后数据。
