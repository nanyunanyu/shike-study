# Docker 部署

部署使用 Docker Compose、现有 Nginx 和 SQLite。应用默认只在服务器本机 `127.0.0.1:18765` 提供服务，由宿主机 Nginx 代理 HTTPS。SQLite 保存在 Compose 项目卷 `<项目名>_study-data`，挂载到 `/data`。已有部署请保持原项目名，升级和恢复参见 [RECOVERY.md](RECOVERY.md)。

Compose 固定使用 `STUDY_ENV=production`，显式传入配置。镜像用 `npm ci` 构建前端，用 `uv sync --locked --no-dev` 安装后端依赖，以非 root 用户运行。直接运行 `python backend/server.py` 默认使用 development，仅监听本机。启动时进程环境变量优先，其次是项目根目录的 `.env`，根文件不存在才读取旧的 `backend/.env`。Compose 只使用根文件或指定的 `--env-file`。

## 首次部署

1. 将域名 `study.yuyi.asia` 的 DNS A 记录指向服务器公网 IPv4。若配置了 AAAA 记录，也要确保服务器 IPv6 可从公网访问。
2. 确认服务器的 Nginx、Docker Engine 和 Docker Compose 插件已安装，并允许公网访问 TCP 80、443。
3. 将项目代码放到服务器。
4. 在项目根目录从 `.env.example` 复制创建 `.env`，限制为仅所有者可读写，填写管理员账号和密码。学习账号可选，用户名和密码成对配置。不要提交或公开此文件。
5. 在项目根目录启动应用，核实代理的来源地址。

   ```sh
   docker compose config --quiet
   docker compose up -d --build --wait
   docker inspect --format '{{range .NetworkSettings.Networks}}{{.Gateway}}{{end}}' "$(docker compose ps -q app)"
   curl -fsS -H 'Host: study.yuyi.asia' http://127.0.0.1:18765/api/health
   docker compose logs --tail 20 app
   ```

   初始配置只信任容器回环地址。核对日志中宿主机请求的来源 IP，通常是上面查询到的 Docker 网桥网关。将 `STUDY_TRUSTED_PROXIES` 改成核实后的单个地址，再执行 `docker compose up -d --wait`。网络重建后重新核对。生产写请求必须使用 HTTPS，代理 IP 不匹配时即使健康检查正常，登录也会返回 403。不要信任所有地址。

   更换域名时同步修改 `STUDY_ALLOWED_HOSTS`（不含端口）、`STUDY_ALLOWED_ORIGINS`（完整 HTTPS 来源，含非默认端口）和 Nginx 配置。多个值用逗号分隔。

6. 添加 Nginx 站点配置 `/etc/nginx/sites-available/study.yuyi.asia`：

   ```nginx
   server {
       listen 80;
       listen [::]:80;
       server_name study.yuyi.asia;
       client_max_body_size 16m;

       location / {
           proxy_pass http://127.0.0.1:18765;
           proxy_http_version 1.1;
           proxy_set_header Host $http_host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $remote_addr;
           proxy_set_header X-Forwarded-Host "";
           proxy_set_header X-Forwarded-Proto $scheme;
           proxy_read_timeout 120s;
       }
   }
   ```

   启用站点并检查 Nginx：

   ```sh
   ln -s /etc/nginx/sites-available/study.yuyi.asia /etc/nginx/sites-enabled/study.yuyi.asia
   nginx -t && systemctl reload nginx
   certbot --nginx --redirect -d study.yuyi.asia
   ```

7. 访问 <https://study.yuyi.asia>。验证 HTTP 跳转、HTTPS 登录、会话 Cookie 的 Secure 属性和退出登录。网页备份文件限制为 15 MiB，Nginx 和应用请求体上限均为 16 MiB。

初始学习账号首次登录后需要修改密码。确认账号创建成功后，可删除四项初始账号变量并执行 `docker compose up -d --wait` 以重建容器。再次启动不会覆盖已有账号密码。

## 独立空卷冒烟测试

在干净的 Linux CI 环境中从项目根目录运行。使用唯一项目名、独立的本机端口和空账号变量。显式指定 Compose 文件和样例环境，避免读取项目的私有配置。先确认 28765 端口未占用。

```sh
set -eu
project="shike-smoke-$(date +%s)-$$"
export STUDY_HOST_PORT=28765 STUDY_ALLOWED_HOSTS=smoke.test
export STUDY_ALLOWED_ORIGINS=https://smoke.test STUDY_TRUSTED_PROXIES=127.0.0.1
export STUDY_ADMIN_USERNAME='' STUDY_ADMIN_PASSWORD='' STUDY_MEMBER_USERNAME='' STUDY_MEMBER_PASSWORD=''
smoke_compose() {
    docker compose -f compose.yaml --env-file .env.example -p "$project" "$@"
}
trap 'smoke_compose down --volumes' EXIT
smoke_compose config --quiet
smoke_compose up -d --build --wait --wait-timeout 120
curl -fsS -H 'Host: smoke.test' http://127.0.0.1:28765/api/health
curl -fsS -H 'Host: smoke.test' http://127.0.0.1:28765/api/status
```

预期分别返回 `{"status":"ok"}` 和 `{"initialized":false}`。探针检查 SQLite 用户表可读、前端入口及其引用的 JS/CSS 文件可用，失败时返回 503。脚本退出时仅清理本次临时项目。生产项目严禁使用删除卷的参数。

## 更新

按 [RECOVERY.md](RECOVERY.md) 完成现有数据备份和升级检查后，在项目根目录执行：

```sh
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
docker compose logs --tail 100 app
```

确认健康状态以及站点登录、打卡和计时可用。配置无效或镜像启动失败时暂停升级流程，按 RECOVERY.md 的恢复方案处理。不要对包含真实数据的项目执行 `docker compose down -v`、`--volumes` 或 `-v`。

## 查看状态与日志

```sh
docker compose ps
docker compose logs -f app
```
