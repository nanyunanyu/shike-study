# 测试与 v1.1 验收记录

## 本地检查

后端使用独立临时数据库，直接从 `backend/` 运行，不加载生产 `.env`，也不要通过生产容器运行测试：

```sh
uv sync --locked --all-groups
uv run ruff check server.py study tests scripts
uv run pytest -q
```

前端从 `frontend/` 运行：

```sh
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npx tsc --noEmit --strict --skipLibCheck --target es2022 --module esnext --moduleResolution bundler playwright.config.ts e2e/fixtures.ts e2e/core.spec.ts
npx playwright install chromium
npm run test:e2e
```

Linux 首次运行浏览器测试可使用 `npx playwright install --with-deps chromium` 安装系统依赖。测试 harness 为每个 worker 启动独立回环端口和临时数据库，过滤部署环境变量，不复用开发或生产服务；测试结束关闭服务并清理临时数据库。

Docker 空卷冒烟步骤见 [DEPLOY.md](DEPLOY.md)，旧数据升级及回滚步骤见 [RECOVERY.md](RECOVERY.md)。所有演练必须使用独立测试项目、临时卷或数据库副本。

## 2026-12-13 本地验收

| 检查 | 结果 |
| --- | --- |
| Windows Python 3.12.8 / Pytest | 52 项通过 |
| Linux Python 3.12.13 容器 / Pytest | 52 项通过 |
| Ruff、ESLint、Vue TypeScript、Playwright TypeScript | 通过 |
| Vitest 4.1.12 | 30 项通过 |
| Chromium Playwright | 7 条通过，覆盖账号隔离、任务、草稿恢复、备份往返、主题、双设备计时冲突、移动端 |
| Vite 生产构建、Docker 锁定依赖构建 | 通过 |
| 独立 Compose 空卷启动 | 健康接口正常，未创建账号 |
| 外部完整备份脚本 | 运行中及停服模式均通过，SHA-256 相同，拒绝覆盖已有文件 |
| V6 数据库升级至 V7 | 旧版代码生成的副本升级通过，各表计数、统计与复盘结果一致，摘要检查通过 |
| 整库回滚至 V6 | 暂存、校验、归档数据库及旁路日志后恢复成功，旧版读取与原结果一致 |

升级演练使用旧提交 `428c502` 生成的数据：2 个账号、2 份计划、14 天、39 条专注、4 个里程碑、1 条消息。未读取或修改生产卷。账号恢复事务失败、历史超限备份、计时器幂等、摘要一致性等回归由后端测试覆盖。

GitHub Actions 已配置 Linux/Windows 后端、前端、浏览器及 Docker 冒烟任务；远程工作流仍需在推送后执行。真实服务器的 Nginx HTTPS 验收留在维护窗口发布步骤。

## 性能复现

从 `backend/` 运行，需要本地 Git 历史包含 `428c502`：

```sh
uv run --locked python scripts/benchmark_metrics.py
```

脚本用同一临时 SQLite 数据集比较旧版与当前服务的完整规范 JSON，分别覆盖无专注记录和 5,475 条专注记录，包含分页、筛选、默认统计及自定义日期范围。1,825 天、每天 24 项任务，预热后交替测量 7 次取中位数。本机结果如下，CI 不使用耗时阈值：

| 专注记录数 | 查询 | 旧版 ms | v1.1 ms |
| --- | --- | ---: | ---: |
| 0 | 复盘 | 199.215 | 2.441 |
| 0 | 统计 | 307.190 | 11.757 |
| 0 | 复盘筛选 | 177.221 | 2.441 |
| 0 | 自定义统计 | 189.584 | 8.261 |
| 5,475 | 复盘 | 172.983 | 1.851 |
| 5,475 | 统计 | 214.849 | 13.043 |
| 5,475 | 复盘筛选 | 170.273 | 2.738 |
| 5,475 | 自定义统计 | 209.189 | 16.145 |

8 项完整结果比较均通过。数值是 Windows、Python 3.12.8、SQLite 3.45.3 本地测量，不代替生产机器的容量评估。

## 当前工具链提示

Pytest 有一条 Starlette 对 httpx 测试客户端的弃用提示，测试通过。此次更新后 `npm audit` 仍报告 4 项中等风险，来自测试工具的 `js-beautify` / `editorconfig` / `glob` / `minimatch` 依赖链；未进行跨主版本的强制覆盖。测试工具不包含在最终运行镜像内。
