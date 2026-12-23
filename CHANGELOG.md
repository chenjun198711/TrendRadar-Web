# 更新日志

## v1.0.1（2026-12-23）

安全加固、稳定性提升与工程化完善版本（第三方改造版，非上游官方版本）。

### 新增

- **账号分级角色（`admin` / `viewer`）**：支持创建或切换「管理员」与「只读访客」角色（`POST /api/users/role`）；只读账号可查看概览、脱敏配置、日志与报告，禁止修改配置、触发任务、查看用户列表或读取含明文密钥的原始文件，且系统强制至少保留一个管理员账号。
- **配置保存保留 YAML 注释**：引入 `ruamel.yaml` round-trip 模式，通过网页表单保存 `config.yaml` 时原地更新变更字段，保留原有注释与段落结构。
- **多人编辑冲突保护（409）**：配置表单与文件编辑器携带内容指纹 `base_version`，检测到并发修改时返回 `409` 提示刷新，避免静默覆盖。
- **运行日志自动清理**：系统设置新增「运行日志保留天数」（默认 30 天，0 为永久保留），调度器每日自动清理过期日志并跳过当前运行日志。
- **Web 管理台容器化与 CI**：新增 `docker/Dockerfile.web`、`docker/docker-compose-web.yml` 与 GitHub Actions 自动测试工作流（`.github/workflows/ci.yml`）；`pyproject.toml` 补齐 `web_admin` 打包配置与 `trendradar-web` 命令入口；`deploy-vps.sh` 新增 `--set-password-env` 环境变量注入初始密码。
- 新增安全、并发、YAML 注释保留、角色隔离与 HTTP 接口集成测试（共 58 项测试）。

### 安全加固

- **历史报告沙箱隔离与协议过滤**：`/reports/*` 启用 `CSP sandbox`（不含 `allow-same-origin`，禁止 `connect-src`），与管理台会话隔离；报告渲染增加 `safe_url()`，仅放行 `http/https` 链接，阻断 `javascript:` / `data:` 协议。
- **登录限速与会话增强**：登录失败同时按 IP 与用户名双维度限速并自动清理过期记录；会话新增 2 小时空闲超时；修改密码后自动注销其他设备会话并轮换当前会话与 CSRF Token。
- **传输与连接防护**：HTTPS 模式启用 `Strict-Transport-Security`（HSTS）；CSRF 校验改用常量时间比较；新增单连接读写超时（30 秒）与最大并发连接数上限（64）。
- **部署最小权限**：`deploy-vps.sh` 将代码目录设为 `root:trendradar` 只读，仅开放 `config/`、`data/`、`output/` 可写，并在 systemd 中启用 `ProtectSystem=strict`。

### 修复与优化

- 修复 `SIGTERM` / `SIGINT` 信号处理器在主线程内直接调用 `server.shutdown()` 导致 `systemctl restart` 死锁等待 90 秒超时的问题，现在可在 1 秒内优雅退出。
- 修复 `state.json`、`settings.json` 与 `config.yaml` 多线程并发「读-改-写」无锁竞争问题。
- 修复 HTTP/1.1 请求携带请求体但因 401/403 提前返回时未关闭连接导致后续请求解析错位的问题。
- 修复 Windows 环境缺少系统 `tzdata` 时配置时区校验失败的问题（自动回退 `pytz`）。
- 优化 `cron.next_run()` 算法：按天/小时/分钟逐级跳过并缓存解析结果，消除极端表达式下的 CPU 峰值；内置调度统一按 `app.timezone` 时区计算；报告列表增加短时缓存；HTTPS 应用重启前检测运行中任务与守护进程状态。

## v1.0.0（2026-12-07）

首个公开版本，基于 TrendRadar 6.11.0 改造。

### 新增

- 新增 `web_admin/` Web 管理台：浏览器内完成配置、运行、日志与报告查看。
- 配置表单覆盖 115 个字段，支持数据源增删排序、关键词词组管理与通知渠道配置。
- 内置 5 段 cron 调度器，支持仅手动运行与启动时立即运行一次。
- 多用户账号体系：管理员可新增、删除账号并重置密码，重置或删除后对应会话立即失效。
- 登录页与用户管理页；登录卡片下方预留站点推广位。
- 域名与 HTTPS 管理：页面内配置证书，证书无效时自动回退 HTTP，支持 ACME HTTP-01 校验。
- 通知渠道配置指南与测试发送，覆盖飞书、钉钉、企业微信、Telegram、邮件、ntfy、Bark、Slack 与通用 Webhook。
- 部署脚本 `deploy-vps.sh` 与部署说明 `DEPLOY.md`。
- 账号存储与登录逻辑单元测试。

### 修复

- 修复 HTTPS 监听在 `accept()` 阶段执行 TLS 握手导致慢连接阻塞 443 的问题：握手移入工作线程并设置 15 秒超时。
- 修复配置表单未提交布尔字段时把平台误判为禁用的问题。
- 修复关键词预览对组别名与正则别名的误报。

### 说明

- 采集、筛选、AI 分析与推送逻辑沿用上游实现。
- Docker 官方镜像不包含 Web 管理台，容器化使用需自行构建镜像。