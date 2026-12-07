# TrendRadar Web 管理台

> 在 [TrendRadar](https://github.com/sansan0/TrendRadar) 6.11.0 基础上增加的可视化管理后台：浏览器里完成配置、调度、通知、HTTPS 与多用户管理，适合长期自托管在 VPS 上。

[![License](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-v1.0.0-blue.svg)](https://github.com/chenjun198711/TrendRadar-Web/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](https://www.python.org/)
[![Upstream](https://img.shields.io/badge/upstream-TrendRadar%206.11.0-orange.svg)](https://github.com/sansan0/TrendRadar)

本项目是 **TrendRadar** 的第三方改造版，不是上游官方版本。采集、筛选、AI 分析、报告与通知逻辑沿用上游实现，新增的 `web_admin/` 提供 Web 管理台。

## 界面预览

![登录页](docs/images/login-page.png)

![用户管理](docs/images/user-management.png)

> 截图中的 `editor` 为演示账号，实际部署只有首次生成的 `admin`。

## 这个项目解决什么问题

上游 TrendRadar 主要通过 YAML 配置、GitHub Actions 或 Docker 运行，改一次关键词或通知渠道就要登录服务器编辑文件。本项目把这些日常操作搬进浏览器：

- 常用配置在页面上修改，保存即生效，不需要重启
- 内置 cron 调度，不再依赖 supercronic 或 GitHub Actions
- 内置域名与 HTTPS 配置，证书可以自动续期
- 支持多用户，团队成员可以各自登录管理

适合拥有一台 VPS、希望长期稳定运行热点监控的个人或小团队。

## 功能特性

- **配置全覆盖**：115 个字段覆盖 `config.yaml` 的基础、调度、数据源、报告、筛选、展示、AI、通知、存储与高级配置。
- **多用户管理**：管理员可新增账号、删除账号、重置密码；账号权限一致，重置或删除后对应会话立即失效。
- **数据源管理**：热榜平台与 RSS 源支持增删、排序、启用与禁用。
- **关键词可视化**：按词组管理，支持组别名、`@N` 条数上限、`+` 必须词、`!` 过滤词、`/正则/`、`=>` 显示别名与全局过滤词，保存前预览校验。
- **通知渠道**：飞书、钉钉、企业微信、Telegram、邮件、ntfy、Bark、Slack、通用 Webhook，页面内置配置指南与测试发送。
- **运行控制**：立即采集 / 分析 / 推送、停止任务、配置体检、实时日志与历史日志。
- **内置调度**：5 段 cron 表达式，保存后 20 秒内生效；支持“仅手动运行”和“启动时立即运行一次”。
- **报告浏览**：运行生成的 HTML 报告可在管理台直接打开，访问需要登录。
- **域名与 HTTPS**：页面内配置域名、证书与私钥；证书无效时自动回退 HTTP，避免配置错误导致失联；支持 ACME HTTP-01 校验。
- **安全机制**：PBKDF2-HMAC-SHA256 密码哈希、CSRF 校验、登录失败限速、12 小时会话、可选 IP / CIDR 白名单、可选 TLS。
- **保存安全**：保存前做类型与跨字段校验，写入前自动备份到 `data/backups/`（保留最近 60 份），采用临时文件原子替换。

## 与上游的差异

| 方面 | 上游 TrendRadar | 本项目 |
| --- | --- | --- |
| 配置方式 | 编辑 YAML / 可视化编辑器 | 浏览器内表单，覆盖 115 个字段 |
| 调度 | GitHub Actions / supercronic | 内置 cron 调度器 |
| 账号 | 单账号（或上游方案） | 多用户，管理员可增删账号 |
| HTTPS | 由外部反代或平台提供 | 管理台内置 HTTPS 与证书校验回退 |
| 报告访问 | 静态文件 | 登录后在线浏览 |
| 通知配置 | 手写 YAML | 页面表单 + 配置指南 + 测试发送 |

未改动的部分：抓取、筛选、AI 分析、翻译、报告生成与推送的核心逻辑；原有 `python -m trendradar`、`--doctor`、`--test-notification`、`--show-schedule` 等命令保持可用。

## 环境要求

- Python **3.12+**（`pyproject.toml` 要求 `>=3.12`）
- [uv](https://docs.astral.sh/uv/)（推荐，用于安装 Python 与依赖）
- 管理台自身只依赖标准库与 `PyYAML`
- 采集程序依赖 `requests`、`feedparser`、`litellm`、`boto3` 等，由 `uv sync` 安装

## 快速开始

### 方式一：VPS 一键部署（Ubuntu / Debian）

```bash
# 上传代码到服务器
tar --exclude='.venv' --exclude='__pycache__' -czf trendradar.tar.gz .
scp trendradar.tar.gz root@your-server:/root/

# 服务器上解压并部署
mkdir -p /opt/trendradar
tar -xzf /root/trendradar.tar.gz -C /opt/trendradar
cd /opt/trendradar
sudo ADMIN_PASSWORD='你的强密码' bash deploy-vps.sh
```

脚本会安装 uv 与 Python 3.12、同步依赖、创建 `trendradar` 运行用户、写入 systemd 服务并启动。默认安装到 `/opt/trendradar`，可用 `APP_DIR` 与 `PORT` 覆盖：

```bash
sudo APP_DIR=/srv/trendradar PORT=8080 ADMIN_PASSWORD='你的强密码' bash deploy-vps.sh
```

启动后访问 `http://服务器IP/`，使用 `admin` 与设置的密码登录。

### 方式二：本地运行

```bash
python -m pip install pyyaml
ADMIN_PASSWORD='本地测试密码' python -m web_admin --port 8080
```

打开 `http://127.0.0.1:8080/`。首次运行会在 `data/users.json` 生成 `admin` 账号；未提供 `ADMIN_PASSWORD` 时会随机生成并打印在终端。

### 方式三：Docker

项目保留原有 Docker 文件，可用于只运行采集与推送。注意：**官方镜像不包含 Web 管理台**，容器启动的是原有 Web 服务器与 supercronic。如需在容器中使用管理台，需要自行构建镜像并把 `web_admin/` 打入镜像，以 `python -m web_admin` 作为主进程。

## 首次使用

1. 用 `admin` 和初始密码登录，进入「系统设置 → 当前账号密码」修改密码。
2. 打开「用户管理」新增账号；新账号与管理员权限一致，可登录并操作全部配置。
3. 打开「AI 能力」填写 API Key；没有 Key 时关键词筛选与报告仍可正常使用。
4. 打开「推送通知」，按页面配置指南填写至少一个渠道，保存后点「发送测试通知」。
5. 打开「关键词」维护关注主题，保存前会做语法预览。
6. 在「数据源」确认平台与 RSS 源，按需增删。
7. 在「系统设置」确认 cron（默认每 30 分钟）与时区。
8. 回「概览」点「立即运行」，确认日志无报错、报告可打开。

## 目录结构

```text
.
├── web_admin/            # Web 管理台（HTTP 服务、鉴权、配置读写、调度）
│   ├── static/           # 前端页面、样式与脚本
│   ├── auth.py           # 密码哈希、会话、登录限速、多用户存储
│   ├── server.py         # 路由、API、TLS 处理
│   ├── store.py          # 配置结构、校验、备份与写入
│   ├── cron.py           # cron 解析与下次运行时间
│   ├── runner.py         # 采集任务子进程与调度器
│   ├── redirect.py       # HTTP → HTTPS 跳转与 ACME 校验
│   └── tls.py            # 证书校验与域名匹配
├── trendradar/           # 上游采集、分析、报告与推送
├── mcp_server/           # MCP Server（可选）
├── config/               # 默认配置模板
├── tests/                # 单元测试
├── docker/               # 上游 Docker 文件
├── DEPLOY.md             # 部署与运维细节
├── deploy-vps.sh         # VPS 一键部署脚本
└── pyproject.toml
```

## 配置与数据

| 路径 | 说明 |
| --- | --- |
| `config/config.yaml` | 主配置；页面保存后会重写，原文件备份在 `data/backups/` |
| `config/frequency_words.txt` | 关键词规则 |
| `config/timeline.yaml` | 时间线模板 |
| `config/*.txt` | AI 兴趣描述与提示词 |
| `data/users.json` | 多用户账号与密码哈希（PBKDF2，权限 600） |
| `data/settings.json` | cron、运行模式、IP 白名单、域名与证书路径 |
| `data/backups/` | 配置保存前自动备份，保留最近 60 份 |
| `data/logs/` | 每次采集运行的日志 |
| `output/` | SQLite 数据库与 HTML 报告 |

页面保存 YAML 会重写整个文件，原有注释不会保留。需要保留注释版时，请在本地维护副本，页面只做临时调整。

## 域名与 HTTPS

1. 域名 A 记录指向服务器公网 IP；使用 Cloudflare 时首次签发证书可先关闭代理。
2. 登录管理台，进入「系统设置 → 域名与 HTTPS」，填写域名，打开 HTTPS，确认证书路径为 `data/tls/fullchain.pem`、私钥路径为 `data/tls/privkey.pem`。
3. 点击「保存并应用」，服务会在约 5 秒内重启，之后用域名访问。
4. 证书缺失、过期或域名不匹配时，服务会回退到 HTTP 并在日志中给出原因，不会直接失联。

使用 acme.sh 签发与自动续期：

```bash
/root/.acme.sh/acme.sh --issue --server letsencrypt -d td.example.com \
  --webroot /opt/trendradar/data/acme --keylength ec-256

/root/.acme.sh/acme.sh --install-cert -d td.example.com --ecc \
  --key-file /opt/trendradar/data/tls/privkey.pem \
  --fullchain-file /opt/trendradar/data/tls/fullchain.pem \
  --reloadcmd "chown -R trendradar:trendradar /opt/trendradar/data/tls && systemctl restart trendradar-web"
```

管理台已在 `/.well-known/acme-challenge/` 路径提供校验文件，续期不需要停服务。

## 安全建议

- 不要把管理台直接暴露在公网明文 HTTP 下，优先启用 HTTPS。
- 初始密码只通过可信渠道传递，登录后立即修改。
- 使用 Cloudflare 或反向代理时，管理台看到的对端地址是代理地址，「IP 白名单」应留空，访问控制放在代理侧完成。
- 不要把 80/443 以外的管理端口暴露到公网；本地调试用 SSH 隧道。
- 定期检查「运行与日志」中的失败记录与 `data/backups/` 占用。
- 密钥、Webhook、API Key 不要写进脚本或提交到仓库。

## 开发与测试

```bash
# 安装依赖
uv sync --frozen

# 管理台语法检查
python -m py_compile web_admin/*.py

# 账号与登录相关单元测试
python -m unittest tests.test_web_admin tests.test_web_users -v
```

前端为原生 HTML / CSS / JavaScript，无构建步骤，修改 `web_admin/static/` 后刷新即可生效。

## 常见问题

**打不开页面，连接被拒绝？** 检查 `systemctl status trendradar-web`、端口监听与安全组。

**HTTPS 打不开，HTTP 正常？** 查看 `journalctl -u trendradar-web` 中的证书回退原因。

**登录提示用户名或密码错误？** 同一 IP 连续 5 次失败会锁定 5 分钟；可在服务器执行 `python -m web_admin --set-password '新密码'` 重设 `admin` 密码。

**收不到通知？** 先在「推送通知」页发送测试通知；确认总开关、渠道字段与时间线调度。

**保存后 YAML 注释没了？** 表单驱动配置会重写文件，属于预期行为，可从 `data/backups/` 恢复。

**Docker 里没有管理台？** 官方镜像不包含 `web_admin/`，需要自建镜像。

## 已知限制

- 会话保存在内存中，服务重启后需要重新登录。
- 所有账号权限一致，暂不支持只读或分级角色。
- 配置文件保存后会丢失注释与空行。
- 报告与运行日志默认永久保留，需自行制定清理策略。

## 许可证与致谢

本项目基于 [sansan0/TrendRadar](https://github.com/sansan0/TrendRadar)（GPLv3）改造，遵循 **GNU General Public License v3.0**，完整文本见 [LICENSE](LICENSE)。

- 上游项目：https://github.com/sansan0/TrendRadar
- 上游文档：https://trendradar.sandev.cc/
- 本仓库新增内容：`web_admin/`、多用户账号体系、登录页与用户管理界面、部署脚本与相关测试

再分发本项目或其修改版时，请保留 LICENSE、注明来源并同样以 GPLv3 开源。

## 免责声明

本项目仅用于公开资讯的聚合与个人阅读，不存储新闻正文。使用热榜与 RSS 数据时请遵守各数据源的服务条款；因使用本项目产生的任何后果由使用者自行承担。