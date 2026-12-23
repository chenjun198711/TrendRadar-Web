# TrendRadar Web 管理台

> 在 [TrendRadar](https://github.com/sansan0/TrendRadar) 6.11.0 基础上增加的可视化管理后台：浏览器里完成配置、调度、通知、HTTPS 与多用户管理，适合长期自托管在 VPS 上。

[![License](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-v1.0.1-blue.svg)](https://github.com/chenjun198711/TrendRadar-Web/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](https://www.python.org/)
[![Upstream](https://img.shields.io/badge/upstream-TrendRadar%206.11.0-orange.svg)](https://github.com/sansan0/TrendRadar)

本项目是 **TrendRadar** 的第三方改造版，不是上游官方版本。采集、筛选、AI 分析、报告与通知逻辑沿用上游实现，新增的 `web_admin/` 提供 Web 管理台。

## 界面预览

![登录页](docs/images/login-page.png)

![用户管理](docs/images/user-management.png)

<img width="1910" height="873" alt="f7b999febf15261b88ed5701e7a0ae86" src="https://github.com/user-attachments/assets/e8829b85-ab8a-4d9c-90ec-31758c58eb83" />

> 截图中的 `editor` 为演示账号，实际部署只有首次生成的 `admin`。

## 在线演示

可以直接打开演示环境体验管理台：

| 项目 | 值 |
| --- | --- |
| 演示地址 | https://td.jassontec.com/ |
| 账号一 | `demo01` |
| 账号二 | `demo02` |
| 密码 | `Admin@123456!@#$%^` |

> **演示环境仅供体验。** 演示账号拥有完整管理权限，可以修改配置、运行任务和管理其他账号。请勿在演示环境填写真实 Webhook、API Key、邮箱密码等敏感信息，也不要修改配置或删除账号；演示数据可能随时重置，账号可能因滥用被停用。正式使用请自行部署。

## 这个项目解决什么问题

上游 TrendRadar 主要通过 YAML 配置、GitHub Actions 或 Docker 运行，改一次关键词或通知渠道就要登录服务器编辑文件。本项目把这些日常操作搬进浏览器：

- 常用配置在页面上修改，保存即生效，不需要重启
- 内置 cron 调度，不再依赖 supercronic 或 GitHub Actions
- 内置域名与 HTTPS 配置，证书可以自动续期
- 支持多用户，团队成员可以各自登录管理
- 运行状态、日志与报告统一在一个后台查看

适合拥有一台 VPS、希望长期稳定运行热点监控的个人或小团队。

## 功能特性

- **配置全覆盖**：115 个字段覆盖 `config.yaml` 的基础、调度、数据源、报告、筛选、展示、AI、通知、存储与高级配置，不需要再手写 YAML。
- **多用户与角色权限**：管理员可新增账号、删除账号、重置密码，并可在「管理员（`admin`）」与「只读访客（`viewer`）」之间切换角色；重置或删除后对应会话立即失效。
- **数据源管理**：热榜平台与 RSS 源支持增删、排序、启用与禁用，平台 ID 与期望域名均有校验。
- **关键词可视化**：按词组管理，支持组别名、`@N` 条数上限、`+` 必须词、`!` 过滤词、`/正则/`、`=>` 显示别名与全局过滤词，保存前预览校验。
- **通知渠道**：飞书、钉钉、企业微信、Telegram、邮件、ntfy、Bark、Slack、通用 Webhook，页面内置配置指南与测试发送。
- **运行控制**：立即采集 / 分析 / 推送、停止任务、配置体检、实时日志与历史日志。
- **内置调度**：5 段 cron 表达式，保存后 20 秒内生效；支持“仅手动运行”和“启动时立即运行一次”。
- **报告浏览**：运行生成的 HTML 报告可在管理台直接打开，访问需要登录。
- **域名与 HTTPS**：页面内配置域名、证书与私钥；证书无效时自动回退 HTTP，避免配置错误导致失联；支持 ACME HTTP-01 校验。
- **安全机制**：PBKDF2-HMAC-SHA256 密码哈希、CSRF 校验、登录失败限速、12 小时会话、可选 IP / CIDR 白名单、可选 TLS。
- **保存安全**：保存前做类型与跨字段校验，写入前自动备份到 `data/backups/`（保留最近 60 份），采用临时文件原子替换。

## 功能详解

### 配置管理

「基础与报告」「数据源」「筛选与展示」「关键词」「AI 能力」「推送通知」「存储」「高级设置」八个页面覆盖 115 个配置字段，保存后在下一次采集任务生效；cron、运行模式等运行参数保存后立即生效。

- 表单按配置块分组，字段带默认值、下拉选项与帮助说明，修改时不需要对照 YAML 文档。
- 敏感字段（Webhook、Bot Token、API Key、S3 密钥等）只显示“已设置 + 尾号后四位”，留空保存不会覆盖原值，需要清空时使用字段旁的「清除」按钮。
- 保存前校验时区、权重之和、平台 ID 唯一性、RSS URL、区域顺序、多账号配对等规则，错误会定位到具体字段。
- 保存流程为“备份当前文件 → 写入临时文件 → 原子替换”，避免出现写了一半的损坏配置。
- 「文件编辑」页面可以直接编辑 `config.yaml`、关键词文件、时间线、AI 提示词与兴趣描述，适合批量粘贴或结构调整。

### 数据源管理

- **热榜平台**：维护平台 ID、显示名称、期望域名与启用状态，支持上下移动调整展示顺序。平台 ID 是程序识别依据，创建后不建议修改；期望域名用于校验返回链接是否为该平台的 HTTPS 地址。
- **RSS 订阅**：维护名称、URL 与启用状态，保存时校验 URL 格式；可在「筛选与展示」中配置时效过滤，丢弃过旧条目。
- 删除数据源不会删除历史数据库，但如果它是某份报告的唯一来源，对应报告内容会变少。

### 关键词与筛选

关键词以 `config/frequency_words.txt` 保存，页面按词组展示、排序和编辑，支持以下语法：

| 语法 | 示例 | 作用 |
| --- | --- | --- |
| 普通关键词 | `华为` | 标题包含即匹配 |
| 组别名 | `[科技巨头]` | 作为词组第一行，整组显示该名称 |
| 条数上限 | `@10` | 该组最多展示 10 条 |
| 必须词 | `+发布` | 组内所有必须词都命中才算匹配 |
| 过滤词 | `!广告` | 命中则排除该条，仅对当前词组生效 |
| 正则 | `/胖东来/` | 按正则匹配，竖线可表示“或” |
| 显示别名 | `华为 => 华为动态` | 报告中显示别名而非原词 |
| 全局过滤 | `[GLOBAL_FILTER]` 下的词 | 对所有词组生效 |

```text
[GLOBAL_FILTER]
震惊
/赌博|博彩/

[WORD_GROUPS]
[科技]
@10
华为
/DeepSeek|OpenAI/ => 大模型
+发布

[社会]
+通报
```

筛选方式支持关键词与 AI 两种：关键词模式不消耗 AI 额度、规则固定；AI 模式按提示词分类，可配置批大小、批间隔、最低分与重分类阈值。区域展示顺序、独立展示区与各区域开关在「筛选与展示」中维护。

### 通知渠道

通知总开关关闭后所有渠道都不发送；开启后若同时启用时间线调度，由时段策略决定是否推送，否则每次运行都按配置推送。

| 渠道 | 必填字段 | 说明 |
| --- | --- | --- |
| 飞书 | Webhook URL | 群机器人自定义地址 |
| 钉钉 | Webhook URL | 含加签参数时需完整粘贴 |
| 企业微信 | Webhook URL、消息类型 | 群机器人或应用消息 |
| Telegram | Bot Token、Chat ID | 两项必须成对 |
| 邮件 | 发件人、授权码、收件人、SMTP | 授权码不是登录密码 |
| ntfy | 服务地址、主题、令牌 | 支持自建服务端 |
| Bark | 推送 URL | 含设备 Key |
| Slack | Webhook URL | Incoming Webhook |
| 通用 Webhook | URL、JSON 模板 | 支持 `{title}`、`{content}` 占位符 |

多账号用分号分隔，配对字段数量必须一致；邮件收件人用逗号分隔。保存后可以直接点击「发送测试通知」，页面会显示 HTTP 状态与响应片段，便于排查地址截断、机器人未入群、令牌过期等问题。

### 定时调度

调度器使用 5 段 cron（分 时 日 月 周），保存后 20 秒内重新加载，不需要重启服务：

| 表达式 | 含义 |
| --- | --- |
| `*/30 * * * *` | 每 30 分钟 |
| `0 * * * *` | 每小时整点 |
| `0 8,20 * * *` | 每天 8 点与 20 点 |
| `0 9 * * 1-5` | 工作日 9 点 |

- 「仅手动运行」停止自动触发，页面上的「立即运行」仍可使用。
- 「启动时立即运行一次」适合调试，频繁重启会重复采集。
- 时间线调度（`schedule.enabled`）是第二层控制：cron 决定多久跑一次，时间线决定这次是否推送、用哪种报告模式。两者同时开启时，可以用较高的 cron 频率采集、由时间线控制推送节奏。

### 运行、日志与报告

- 「立即运行」启动一次完整任务：抓取热榜与 RSS、筛选、AI 分析、生成报告、推送通知。
- 运行中可查看实时日志，也可以「停止任务」；停止后当前报告可能不完整，下一次运行会重新生成。
- 历史日志按运行时间保存，便于对照退出码、抓取数量、AI 调用次数与推送结果。
- 报告保存在 `output/html/日期目录/`，可在「报告」页直接打开；报告访问需要登录，链接指向原始新闻。
- 「配置体检」会检查必填项、权重、配对字段与可疑配置，适合上线前或改配置后自检。

### 用户与权限

- 管理员可以在「用户管理」中新增账号、删除账号、重置密码与切换角色。
- 用户名 3 到 32 位，可用字母、数字、下划线、点和短横线；密码至少 10 位。
- 支持两种角色：**管理员（`admin`）**拥有全部配置、运行与账号管理权限；**只读访客（`viewer`）**仅可查看概览、脱敏配置、日志与报告，无法修改配置、触发任务或读取含明文密钥的原始文件。
- 不能删除或降级当前登录账号，系统强制至少保留一个管理员账号。
- 修改密码后其他设备上的旧会话立即失效；重置或删除账号后，该账号已登录的会话立即失效；服务重启后所有会话失效，需要重新登录。

### 域名与 HTTPS

- 在「系统设置 → 域名与 HTTPS」填写域名、打开 HTTPS、确认证书与私钥路径后点击「保存并应用」，服务会在约 5 秒内重启。
- 启动时校验证书文件、私钥匹配、有效期与域名匹配；任一项失败会回退到 HTTP 并在日志中说明原因，避免配置错误导致管理台失联。
- 管理台在 `/.well-known/acme-challenge/` 路径提供校验文件，可配合 acme.sh 的 webroot 模式完成签发与续期。
- 启用 HTTPS 后，80 端口只负责 301 跳转与 ACME 校验；也可以让 Nginx 终结 TLS，管理台监听本机 8788/8789。

### 安全机制

| 机制 | 说明 |
| --- | --- |
| 密码哈希 | PBKDF2-HMAC-SHA256，240000 次迭代，每个账号独立随机盐 |
| 会话 | 内存会话，绝对有效期 12 小时、空闲超时 2 小时，Cookie 带 HttpOnly、SameSite=Lax，HTTPS 下加 Secure |
| 登录限速 | 同一 IP 连续 5 次失败锁定 5 分钟；同一用户名 15 分钟内累计 10 次失败锁定 15 分钟 |
| CSRF | 保存配置、修改密码、运行任务、用户管理等写操作需要常量时间校验的 CSRF Token |
| 报告隔离 | `/reports/*` 启用 `CSP sandbox` 隔离源并过滤非 `http(s)` 链接，防止第三方内容访问管理台会话 |
| IP 白名单 | 支持单个 IP 与 CIDR 网段，保存时校验当前访问 IP，避免把自己锁在外面 |
| 传输安全 | 可选 TLS 1.2+，启用 HTTPS 时下发 HSTS，HTTP 自动跳转 HTTPS |
| 响应头 | 设置 `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy` 等安全头 |

> 使用 Cloudflare 或反向代理时，管理台看到的对端地址是代理地址，IP 白名单应留空，访问控制放到代理侧完成。

## 技术架构

```text
浏览器 / 手机
      │ HTTPS
      ▼
web_admin（ThreadingHTTPServer，单进程）
  登录鉴权 · 配置读写 · 内置调度 · 运行控制 · 证书与 ACME
      │ 读写配置                 │ 子进程
      ▼                          ▼
config/ 与 data/            python -m trendradar
                                 │
                                 ▼
                         output/（SQLite、HTML 报告）
```

- 只用 Python 标准库与 PyYAML，不引入 Flask / FastAPI / 前端构建工具。
- 采集任务由管理台以子进程方式启动，同一时间只允许一个任务运行。
- 前端是原生 HTML / CSS / JavaScript，修改后刷新即可生效。
- 采集、AI 分析、翻译、报告与推送沿用上游 `trendradar/` 实现。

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
- 1 核 1 GB 内存可运行；低配机型建议配置 1 GB swap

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

上游官方 Docker 镜像不包含 Web 管理台；仓库内提供了 `docker/Dockerfile.web` 与 `docker/docker-compose-web.yml` 用于构建和运行管理台容器：

```bash
docker compose -f docker/docker-compose-web.yml up -d --build
```

默认监听 `8080` 端口，并挂载 `config/`、`data/` 与 `output/` 目录持久化数据。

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
| `data/logs/` | 每次采集运行的日志（默认保留 30 天，可在系统设置中调整） |
| `output/` | SQLite 数据库与 HTML 报告 |

通过页面表单保存 `config.yaml` 时使用 `ruamel.yaml` 原地更新变更字段，保留原有注释与段落结构，并检测多人并发编辑冲突（409）。

## 自动化接口

管理台页面通过一组 JSON 接口工作，也可以用脚本调用。除健康检查与登录外，接口都需要会话 Cookie；写操作还需要请求头 `X-CSRF-Token`。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 |
| POST | `/api/login` | 用户名密码登录 |
| GET | `/api/session` | 当前会话与 CSRF Token |
| GET/PUT | `/api/config` | 读取配置结构 / 保存配置 |
| GET/PUT | `/api/keywords` | 读取 / 保存关键词 |
| POST | `/api/keywords/preview` | 预览关键词解析结果 |
| GET | `/api/users` | 账号列表 |
| POST | `/api/users` | 新增账号（支持 `admin` / `viewer` 角色） |
| POST | `/api/users/role` | 切换指定账号角色 |
| POST | `/api/users/password` | 重置指定账号密码 |
| POST | `/api/users/delete` | 删除账号 |
| POST | `/api/run` | 立即运行一次 |
| GET | `/api/run/status` | 运行状态 |
| GET | `/api/reports` | 报告列表 |
| GET | `/api/logs` | 历史日志列表 |
| GET/PUT | `/api/settings` | 读取 / 保存运行设置 |
| GET/PUT | `/api/https` | 读取 / 保存域名与证书配置 |

## 域名与 HTTPS 部署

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
- 初始密码只通过可信渠道传递，登录后立即修改；演示账号不要用于正式环境。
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

**保存后 YAML 注释还在吗？** 已安装 `ruamel.yaml`（`uv sync` 默认包含）时，表单保存会保留原有注释与结构；每次保存前仍会自动备份到 `data/backups/`。

**Docker 里如何使用管理台？** 上游官方镜像不包含 `web_admin/`，请使用本仓库提供的 `docker/Dockerfile.web` 与 `docker/docker-compose-web.yml` 构建运行。

**多个账号会互相影响吗？** 管理员账号可修改配置和运行任务，并发保存配置时有版本冲突保护（409）；需要仅供查看的账号时可将其设为「只读访客（`viewer`）」。删除或重置账号会让该账号已登录的会话失效。

**演示环境可以改配置吗？** 技术上可以，但请不要修改；演示数据可能随时重置，正式使用请自行部署。

## 已知限制

- 会话保存在内存中，服务重启后需要重新登录。
- 角色权限目前区分「管理员」与「只读访客」两级，暂不支持按模块细分的自定义权限。
- 运行日志支持按天数自动清理，HTML 历史报告默认保留（可在「存储」配置中调整本地数据保留天数）。
- 未发布预构建的 Docker Hub 管理台镜像，容器化需使用 `docker/Dockerfile.web` 本地构建。

## 许可证与致谢

本项目基于 [sansan0/TrendRadar](https://github.com/sansan0/TrendRadar)（GPLv3）改造，遵循 **GNU General Public License v3.0**，完整文本见 [LICENSE](LICENSE)。

- 上游项目：https://github.com/sansan0/TrendRadar
- 上游文档：https://trendradar.sandev.cc/
- 本仓库新增内容：`web_admin/`、多用户账号体系、登录页与用户管理界面、部署脚本与相关测试
- 合规与版权检查清单：[docs/COMPLIANCE.md](docs/COMPLIANCE.md)

再分发本项目或其修改版时，请保留 LICENSE、注明来源并同样以 GPLv3 开源。

## 免责声明

本项目仅用于公开资讯的聚合与个人阅读，不存储新闻正文。使用热榜与 RSS 数据时请遵守各数据源的服务条款；因使用本项目产生的任何后果由使用者自行承担。
