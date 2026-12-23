# coding=utf-8
"""TrendRadar 管理台 HTTP 服务。

只用 Python 标准库实现，便于在最小化 VPS 上直接运行：
- 密码登录 + 会话 + CSRF + 登录限速
- 配置读写、原始 YAML / 关键词 / 提示词编辑
- 手动运行、日志、内置 cron 调度
- 托管 output/html 下的历史报告
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import mimetypes
import os
import posixpath
import ssl
import sys
import threading
import time
import traceback
from datetime import datetime
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from . import auth, cron, runner, store, tls

STATIC_DIR = Path(__file__).resolve().parent / "static"
REPORT_ROOT = store.PROJECT_ROOT / "output" / "html"
MAX_BODY = 4 * 1024 * 1024
SESSION_COOKIE = "tr_session"
TLS_HANDSHAKE_TIMEOUT = 15.0
# 单个连接的读写超时：防止慢速连接（slowloris）长期占用工作线程
REQUEST_TIMEOUT = 30.0
# 同时处理的最大连接数，超出直接断开，避免线程无限增长
MAX_CONCURRENT_CONNECTIONS = 64
REPORT_CACHE_TTL = 10.0

# 报告里有大量第三方内容，用 CSP sandbox 把它放进独立的不透明源运行：
# 报告脚本无法携带管理台 Cookie 调用 /api/*，也读不到 CSRF token。
REPORT_CSP = (
    "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox "
    "allow-downloads allow-modals; "
    "default-src 'self' 'unsafe-inline' data: https:; "
    "script-src 'self' 'unsafe-inline' https:; "
    "img-src 'self' data: blob: https:; style-src 'self' 'unsafe-inline' https:; "
    "connect-src 'none'; frame-ancestors 'none'; form-action 'none'"
)

# 只读账号也允许调用的写接口（只涉及自己的会话/密码）
VIEWER_WRITE_ALLOWED = {"/api/logout", "/api/password"}
# 只读账号不可访问的读接口：原始配置文件里有明文密钥，用户列表属于管理信息
ADMIN_ONLY_READ = {"/api/files", "/api/file", "/api/users"}

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _normalize_ip(value: str) -> str:
    value = (value or "").strip()
    if value.startswith("::ffff:"):
        value = value[7:]
    return value


def _timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clamp_lines(values: Optional[list], default: int = 200, hi: int = 5000) -> int:
    raw = (values or [str(default)])[0] if values else str(default)
    try:
        num = int(raw or default)
    except (TypeError, ValueError):
        return default
    return max(1, min(hi, num))


def schedule_restart(delay: float = 2.0) -> None:
    """保存域名/HTTPS 配置后由 systemd 自动拉起，避免在请求线程内重启。"""

    def _exit() -> None:
        os._exit(0)

    timer = threading.Timer(delay, _exit)
    timer.daemon = True
    timer.start()


def is_supervised() -> bool:
    """是否由会自动拉起进程的守护者管理（systemd / 显式声明）。"""
    if os.environ.get("TRENDRADAR_SUPERVISED", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return True
    # systemd 启动的服务都会带 INVOCATION_ID
    return bool(os.environ.get("INVOCATION_ID"))


class AdminApp:
    def __init__(
        self, root: Path, host: str, port: int, *, tls_enabled: bool = False
    ) -> None:
        self.root = root
        self.host = host
        self.port = port
        self.tls = tls_enabled
        self.sessions = auth.SessionStore()
        self.limiter = auth.LoginLimiter()
        self.runner = runner.Runner(root)
        self.scheduler = runner.Scheduler(self.runner)
        self.users = auth.UserStore(store.USERS_FILE, store.CREDENTIALS_FILE)
        self._report_cache: Tuple[float, list] = (0.0, [])
        self._report_lock = threading.Lock()
        self._seed_users()

    # -- 账号 ---------------------------------------------------------------

    def _seed_users(self) -> None:
        generated = self.users.ensure_seed(os.environ.get("ADMIN_PASSWORD", "").strip())
        if not generated:
            return
        print("=" * 62)
        print("  首次启动，已生成管理台登录密码：")
        print("  用户名: admin")
        print(f"  密码:   {generated}")
        print(f"  账号文件: {store.USERS_FILE}")
        print("  请登录后立即修改密码。")
        print("=" * 62)

    def verify_login(self, username: str, password: str) -> bool:
        return self.users.verify(username, password)

    def update_password(self, username: str, new_password: str) -> bool:
        ok, _ = self.users.set_password(username, new_password)
        return ok

    def role_of(self, username: str) -> str:
        return self.users.get_role(username) or auth.ROLE_VIEWER

    # -- 访问控制 -----------------------------------------------------------

    def ip_allowed(self, ip: str) -> bool:
        settings = store.load_settings()
        allow = settings.get("allow_ips") or []
        if not allow:
            return True
        candidate = _normalize_ip(ip)
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            return False
        for entry in allow:
            try:
                if "/" in str(entry):
                    if address in ipaddress.ip_network(str(entry), strict=False):
                        return True
                elif address == ipaddress.ip_address(str(entry)):
                    return True
            except ValueError:
                continue
        return False

    # -- 数据 ---------------------------------------------------------------

    def overview(self) -> Dict[str, Any]:
        try:
            data = store.read_config()
            summary = {
                "timezone": store.deep_get(data, "app.timezone"),
                "platform_enabled": store.deep_get(data, "platforms.enabled", True),
                "platform_count": len(
                    store.deep_get(data, "platforms.sources", []) or []
                ),
                "rss_enabled": store.deep_get(data, "rss.enabled", True),
                "rss_count": len(store.deep_get(data, "rss.feeds", []) or []),
                "report_mode": store.deep_get(data, "report.mode"),
                "filter_method": store.deep_get(data, "filter.method"),
                "ai_analysis": store.deep_get(data, "ai_analysis.enabled", False),
                "ai_translation": store.deep_get(data, "ai_translation.enabled", False),
                "schedule_enabled": store.deep_get(data, "schedule.enabled", False),
                "schedule_preset": store.deep_get(data, "schedule.preset"),
                "notification": store.deep_get(data, "notification.enabled", True),
                "channels": self._enabled_channels(data),
            }
            notes = store.validation_summary(data)
        except Exception as exc:
            summary = {}
            notes = [{"level": "error", "text": f"读取配置失败: {exc}"}]

        status = self.runner.status()
        reports = self._list_reports()[:6]
        logs = self.runner.list_logs(6)
        settings = store.load_settings()
        if summary.get("schedule_enabled") and settings.get("run_mode") != "cron":
            notes = list(notes) + [
                {
                    "level": "warn",
                    "text": "已启用时间线调度（schedule.enabled），但管理台定时运行处于关闭状态，不会自动触发采集。",
                }
            ]
        return {
            "project": store.project_info(),
            "summary": summary,
            "status": status,
            "notes": notes,
            "reports": reports,
            "logs": logs,
            "settings": settings,
            "security": {
                "host": self.host,
                "port": self.port,
                "tls": self.tls,
                "allow_ips": settings.get("allow_ips") or [],
                "scheme": "https" if self.tls else "http",
            },
        }

    @staticmethod
    def _enabled_channels(data: Dict[str, Any]) -> list:
        labels = []
        mapping = [
            ("feishu", "飞书", ["webhook_url"]),
            ("dingtalk", "钉钉", ["webhook_url"]),
            ("wework", "企业微信", ["webhook_url"]),
            ("telegram", "Telegram", ["bot_token", "chat_id"]),
            ("email", "邮件", ["from", "password", "to"]),
            ("ntfy", "ntfy", ["topic"]),
            ("bark", "Bark", ["url"]),
            ("slack", "Slack", ["webhook_url"]),
            ("generic_webhook", "通用 Webhook", ["webhook_url"]),
        ]
        for key, label, fields in mapping:
            channel = store.deep_get(data, f"notification.channels.{key}", {}) or {}
            if any(str(channel.get(name) or "").strip() for name in fields):
                labels.append(label)
        return labels

    def config_payload(self) -> Dict[str, Any]:
        with store.CONFIG_LOCK:
            data = store.read_config()
            version = store.config_version()
            stat = store.CONFIG_FILE.stat()
        values, hints = store.collect_values(data)
        return {
            "values": values,
            "hints": hints,
            "schema": store.SCHEMA,
            "notes": store.validation_summary(data),
            "meta": {
                "path": str(store.CONFIG_FILE),
                "updated_at": datetime.fromtimestamp(stat.st_mtime).strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
                "size": stat.st_size,
                "version": version,
            },
        }

    def save_config(
        self, submitted: Dict[str, Any], base_version: str = ""
    ) -> Tuple[int, Dict[str, Any]]:
        if not isinstance(submitted, dict):
            return 400, {"error": "请求体格式错误"}
        with store.CONFIG_LOCK:
            current_version = store.config_version()
            if base_version and base_version != current_version:
                return 409, {
                    "error": "配置已被其他人或原始 YAML 编辑器修改，请刷新页面后重新修改",
                    "conflict": True,
                    "version": current_version,
                }
            base = store.read_config_roundtrip()
            data, errors = store.apply_values(base, submitted)
            if errors:
                return 400, {"error": "部分配置未通过校验", "errors": errors}
            backup = store.write_config(data)
            version = store.config_version()
        return 200, {
            "saved_at": _timestamp(),
            "backup": Path(backup).name if backup else None,
            "notes": store.validation_summary(data),
            "version": version,
        }

    # -- 报告 ---------------------------------------------------------------

    def _list_reports(self) -> list:
        """报告列表缓存 REPORT_CACHE_TTL 秒，避免概览页每次刷新都递归扫描磁盘。"""
        now = time.monotonic()
        with self._report_lock:
            cached_at, items = self._report_cache
            if items and now - cached_at < REPORT_CACHE_TTL:
                return [dict(item) for item in items]
        items = self._scan_reports()
        with self._report_lock:
            self._report_cache = (now, items)
        return [dict(item) for item in items]

    def _scan_reports(self) -> list:
        if not REPORT_ROOT.exists():
            return []
        items = []
        for path in REPORT_ROOT.rglob("*.html"):
            try:
                stat = path.stat()
            except OSError:
                continue
            rel = path.relative_to(REPORT_ROOT).as_posix()
            items.append(
                {
                    "path": rel,
                    "name": path.name,
                    "date": rel.split("/")[0] if "/" in rel else "",
                    "size": stat.st_size,
                    "updated_at": datetime.fromtimestamp(stat.st_mtime).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    "mtime": stat.st_mtime,
                }
            )
        items.sort(key=lambda item: item["mtime"], reverse=True)
        for item in items:
            item.pop("mtime", None)
        return items[:300]

    def report_file(self, rel: str) -> Optional[Path]:
        root = REPORT_ROOT.resolve()
        candidate = (root / rel).resolve()
        if root not in candidate.parents and candidate != root:
            return None
        if not candidate.is_file():
            return None
        return candidate


class AdminHandler(BaseHTTPRequestHandler):
    server_version = "TrendRadarAdmin/1.1"
    protocol_version = "HTTP/1.1"
    timeout = REQUEST_TIMEOUT

    @property
    def app(self) -> AdminApp:
        return self.server.app  # type: ignore[attr-defined]

    # -- 基础响应 -----------------------------------------------------------

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stdout.write(f"[{_timestamp()}] {self.address_string()} {fmt % args}\n")

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        self.send_header("Cache-Control", "no-store")
        if self.app.tls:
            self.send_header(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra: Optional[Dict[str, str]] = None,
    ) -> None:
        # HTTP/1.1 默认保持长连接；若请求带了请求体但因鉴权/CSRF 提前返回，
        # 未消费的字节会污染同一连接上的下一条请求，此时主动关闭连接。
        has_unread_body = not getattr(self, "_body_read", False) and (
            int(self.headers.get("Content-Length") or 0) > 0
        )
        if has_unread_body:
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if has_unread_body:
            self.send_header("Connection", "close")
        self._security_headers()
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(
        self, status: int, payload: Any, extra: Optional[Dict[str, str]] = None
    ) -> None:
        self._send(
            status, _json_bytes(payload), "application/json; charset=utf-8", extra
        )

    def send_error_json(self, status: int, message: str, **kwargs: Any) -> None:
        payload = {"ok": False, "error": message}
        payload.update(kwargs)
        self.send_json(status, payload)

    # -- 请求工具 -----------------------------------------------------------

    def client_ip(self) -> str:
        return _normalize_ip(self.client_address[0])

    def cookie_token(self) -> Optional[str]:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel else None

    def session(self):
        return self.app.sessions.get(self.cookie_token())

    def read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._body_read = True
            return {}
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        self._body_read = True
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"JSON 解析失败: {exc}")
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def require_session(self):
        session = self.session()
        if not session:
            self.send_error_json(401, "请先登录")
            return None
        if not self.app.ip_allowed(self.client_ip()):
            self.send_error_json(403, "当前 IP 不在允许范围内")
            return None
        return session

    def require_csrf(self, session) -> bool:
        token = self.headers.get("X-CSRF-Token") or ""
        if not token or not hmac.compare_digest(
            token.encode("utf-8"), session.csrf.encode("utf-8")
        ):
            self.send_error_json(403, "CSRF 校验失败，请刷新页面后重试")
            return False
        return True

    def require_role(self, session, method: str, path: str) -> bool:
        """只读账号：可以查看概览/配置/日志/报告，不能修改任何东西。"""
        if self.app.role_of(session.username) == auth.ROLE_ADMIN:
            return True
        if method == "GET" and path not in ADMIN_ONLY_READ:
            return True
        if method != "GET" and path in VIEWER_WRITE_ALLOWED:
            return True
        self.send_error_json(403, "当前账号为只读角色，无权执行该操作")
        return False

    def _session_cookie(self, token: str) -> str:
        cookie = (
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={auth.SESSION_TTL}"
        )
        if self.app.tls:
            cookie += "; Secure"
        return cookie

    # -- 路由 ---------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        self._route("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._route("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._route("DELETE")

    def _route(self, method: str) -> None:
        self._body_read = False
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        # ACME HTTP-01 校验文件不要求登录，也不能受 IP 白名单影响
        if path.startswith("/.well-known/acme-challenge/"):
            self._serve_acme_challenge(path)
            return

        if not self.app.ip_allowed(self.client_ip()):
            # 登录页也返回 JSON，前端显示为错误
            self.send_error_json(403, "当前 IP 不在允许范围内")
            return

        try:
            if path.startswith("/api/"):
                self._handle_api(method, path, query)
            elif path.startswith("/reports/"):
                self._serve_report(path)
            elif path in ("/", "/index.html"):
                self._serve_static("index.html")
            else:
                self._serve_static(path.lstrip("/"))
        except BrokenPipeError:
            pass
        except ValueError as exc:
            self.send_error_json(400, str(exc))
        except FileNotFoundError as exc:
            self.send_error_json(404, str(exc))
        except Exception as exc:
            sys.stderr.write(traceback.format_exc())
            self.send_error_json(500, f"服务器内部错误: {exc}")

    # -- API ----------------------------------------------------------------

    def _handle_api(self, method: str, path: str, query: Dict[str, list]) -> None:
        app = self.app
        if method == "GET" and path == "/api/health":
            self.send_json(
                200, {"ok": True, "service": "trendradar-admin", "time": _timestamp()}
            )
            return

        if method == "POST" and path == "/api/login":
            self._login()
            return

        if method == "GET" and path == "/api/session":
            session = self.require_session()
            if not session:
                return
            self.send_json(
                200,
                {
                    "ok": True,
                    "username": session.username,
                    "role": app.role_of(session.username),
                    "csrf": session.csrf,
                    "version": store.project_info()["version"],
                },
            )
            return

        session = self.require_session()
        if not session:
            return
        if not self.require_role(session, method, path):
            return

        if method == "POST" and path == "/api/logout":
            if not self.require_csrf(session):
                return
            app.sessions.delete(session.token)
            self.send_json(200, {"ok": True}, {"Set-Cookie": self._clear_cookie()})
            return

        if method == "GET" and path == "/api/overview":
            payload = app.overview()
            payload.setdefault("security", {})["current_ip"] = self.client_ip()
            self.send_json(200, {"ok": True, "data": payload})
            return

        if method == "GET" and path == "/api/config":
            self.send_json(200, {"ok": True, "data": app.config_payload()})
            return

        if method == "PUT" and path == "/api/config":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            status, result = app.save_config(
                body.get("values") or {}, str(body.get("base_version") or "")
            )
            self.send_json(status, {"ok": status == 200, **result})
            return

        if method == "GET" and path == "/api/files":
            items = []
            for name in store.TEXT_FILES:
                try:
                    meta = store.read_text(name)
                    items.append(
                        {
                            "name": name,
                            "label": meta["label"],
                            "kind": meta["kind"],
                            "path": meta["path"],
                            "size": meta["size"],
                            "updated_at": meta["updated_at"],
                        }
                    )
                except Exception:
                    continue
            self.send_json(200, {"ok": True, "data": items})
            return

        if method == "GET" and path == "/api/file":
            name = (query.get("name") or [""])[0]
            if name not in store.TEXT_FILES:
                self.send_error_json(400, "不允许读取该文件")
                return
            payload = store.read_text(name)
            payload["version"] = store.file_version(store.text_file_path(name))
            self.send_json(200, {"ok": True, "data": payload})
            return

        if method == "PUT" and path == "/api/file":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            name = str(body.get("name") or "")
            content = str(body.get("content") or "")
            base_version = str(body.get("base_version") or "")
            if name not in store.TEXT_FILES:
                self.send_error_json(400, "不允许编辑该文件")
                return
            if len(content) > 2_000_000:
                self.send_error_json(400, "文件内容过大")
                return
            target = store.text_file_path(name)
            with store.CONFIG_LOCK:
                current = store.file_version(target)
                if base_version and current and base_version != current:
                    self.send_error_json(
                        409,
                        "文件已被其他人修改，请重新打开后再编辑",
                        conflict=True,
                        version=current,
                    )
                    return
                backup = store.write_text(name, content)
                version = store.file_version(target)
            self.send_json(
                200,
                {
                    "ok": True,
                    "saved_at": _timestamp(),
                    "backup": Path(backup).name if backup else None,
                    "version": version,
                },
            )
            return

        if method == "GET" and path == "/api/keywords":
            self.send_json(200, {"ok": True, "data": store.read_keywords()})
            return

        if method == "PUT" and path == "/api/keywords":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            if len(json.dumps(body, ensure_ascii=False)) > 2_000_000:
                self.send_error_json(400, "内容过大")
                return
            ok, result = store.save_keywords(body)
            if not ok:
                self.send_json(
                    400, {"ok": False, "error": "关键词未通过校验", **result}
                )
            else:
                self.send_json(200, {"ok": True, **result})
            return

        if method == "POST" and path == "/api/keywords/preview":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            content = str(body.get("content") or "")
            if len(content) > 2_000_000:
                self.send_error_json(400, "内容过大")
                return
            self.send_json(200, {"ok": True, "data": store.keyword_preview(content)})
            return

        if method == "GET" and path == "/api/run/status":
            self.send_json(200, {"ok": True, "data": app.runner.status()})
            return

        if method == "POST" and path == "/api/run":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            kind = str(body.get("kind") or "run")
            try:
                result = app.runner.start(kind)
            except ValueError as exc:
                self.send_error_json(400, str(exc))
                return
            if not result.get("ok"):
                self.send_error_json(409, result.get("error", "启动失败"))
            else:
                self.send_json(200, {"ok": True, **result})
            return

        if method == "POST" and path == "/api/run/stop":
            if not self.require_csrf(session):
                return
            result = app.runner.stop()
            if not result.get("ok"):
                self.send_error_json(409, result.get("error", "停止失败"))
            else:
                self.send_json(200, {"ok": True})
            return

        if method == "GET" and path == "/api/run/log":
            lines = _clamp_lines(query.get("lines"), 200)
            self.send_json(200, {"ok": True, "data": app.runner.tail_current(lines)})
            return

        if method == "GET" and path == "/api/logs":
            self.send_json(200, {"ok": True, "data": app.runner.list_logs(60)})
            return

        if method == "GET" and path == "/api/log":
            name = (query.get("name") or [""])[0]
            lines = _clamp_lines(query.get("lines"), 500)
            self.send_json(200, {"ok": True, "data": app.runner.read_log(name, lines)})
            return

        if method == "GET" and path == "/api/reports":
            self.send_json(200, {"ok": True, "data": app._list_reports()})
            return

        if method == "GET" and path == "/api/settings":
            settings = store.load_settings()
            valid, error = cron.validate(str(settings.get("cron") or ""))
            nxt = None
            if valid:
                next_dt = cron.next_run(str(settings.get("cron")), store.now_local())
                nxt = next_dt.strftime("%Y-%m-%d %H:%M") if next_dt else None
            self.send_json(
                200,
                {
                    "ok": True,
                    "data": {
                        **settings,
                        "cron_valid": valid,
                        "cron_error": error,
                        "cron_desc": runner.Runner._describe_safely(
                            str(settings.get("cron") or "")
                        ),
                        "next_run": nxt,
                    },
                },
            )
            return

        if method == "PUT" and path == "/api/settings":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            with store.settings_lock():
                settings = store.load_settings()
                if "cron" in body:
                    expr = str(body.get("cron") or "").strip()
                    valid, error = cron.validate(expr)
                    if not valid:
                        self.send_error_json(
                            400, f"cron 表达式无效：{error}", field="cron"
                        )
                        return
                    settings["cron"] = expr
                if "run_mode" in body:
                    mode = str(body.get("run_mode") or "").strip()
                    if mode not in ("cron", "off"):
                        self.send_error_json(
                            400, "运行模式取值不合法", field="run_mode"
                        )
                        return
                    settings["run_mode"] = mode
                if "immediate_run" in body:
                    settings["immediate_run"] = bool(body.get("immediate_run"))
                if "log_retention_days" in body:
                    raw_days = body.get("log_retention_days")
                    try:
                        days = int(raw_days if raw_days not in (None, "") else 0)
                    except (TypeError, ValueError):
                        self.send_error_json(
                            400,
                            "日志保留天数必须是整数",
                            field="log_retention_days",
                        )
                        return
                    if days < 0 or days > store.LOG_RETENTION_MAX:
                        self.send_error_json(
                            400,
                            f"日志保留天数需在 0–{store.LOG_RETENTION_MAX} 之间",
                            field="log_retention_days",
                        )
                        return
                    settings["log_retention_days"] = days
                if "allow_ips" in body:
                    raw = body.get("allow_ips")
                    if isinstance(raw, str):
                        entries = [
                            item.strip() for item in raw.replace("，", ",").split(",")
                        ]
                    elif isinstance(raw, list):
                        entries = [str(item).strip() for item in raw]
                    else:
                        entries = []
                    entries = [item for item in entries if item]
                    for entry in entries:
                        try:
                            ipaddress.ip_network(entry, strict=False)
                        except ValueError:
                            self.send_error_json(
                                400, f"IP 或网段格式无效：{entry}", field="allow_ips"
                            )
                            return
                    if entries:
                        # 防止把自己锁在外面：当前 IP 必须落在白名单中
                        try:
                            current = ipaddress.ip_address(self.client_ip())
                            if not any(
                                current in ipaddress.ip_network(entry, strict=False)
                                for entry in entries
                            ):
                                self.send_error_json(
                                    400,
                                    "当前访问 IP 不在新白名单内，保存后将无法访问",
                                    field="allow_ips",
                                )
                                return
                        except ValueError:
                            pass
                    settings["allow_ips"] = entries
                store.save_settings(settings)
            if "log_retention_days" in body:
                store.cleanup_logs(
                    settings.get("log_retention_days", 0),
                    exclude=app.runner.current_log(),
                )
            nxt_dt = (
                cron.next_run(settings["cron"], store.now_local())
                if cron.validate(settings["cron"])[0]
                else None
            )
            self.send_json(
                200,
                {
                    "ok": True,
                    "saved_at": _timestamp(),
                    "settings": settings,
                    "next_run": nxt_dt.strftime("%Y-%m-%d %H:%M") if nxt_dt else None,
                },
            )
            return

        if method == "GET" and path == "/api/https":
            payload = tls.status_payload()
            payload["supervised"] = is_supervised()
            payload["task_running"] = app.runner.is_running()
            payload["current"] = {
                "scheme": "https" if app.tls else "http",
                "port": app.port,
                "host": self.headers.get("Host", ""),
            }
            self.send_json(200, {"ok": True, "data": payload})
            return

        if method == "PUT" and path == "/api/https":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            with store.settings_lock():
                settings = store.load_settings()
                enabled = bool(
                    body.get("https_enabled", settings.get("https_enabled"))
                )
                domain = tls.normalize_domain(
                    str(body.get("domain") or settings.get("domain") or "")
                )
                if enabled or domain:
                    valid_domain, domain_error = tls.validate_domain(domain)
                    if not valid_domain:
                        self.send_error_json(400, domain_error, field="domain")
                        return
                settings["domain"] = domain
                if "https_cert" in body:
                    settings["https_cert"] = str(body.get("https_cert") or "").strip()
                if "https_key" in body:
                    settings["https_key"] = str(body.get("https_key") or "").strip()
                if "https_email" in body:
                    settings["https_email"] = str(body.get("https_email") or "").strip()

                settings["https_enabled"] = enabled

                info = None
                if enabled:
                    try:
                        cert_path = tls.resolve_path(
                            str(settings.get("https_cert") or "")
                        )
                        key_path = tls.resolve_path(
                            str(settings.get("https_key") or "")
                        )
                    except ValueError as exc:
                        self.send_error_json(400, str(exc), field="https_cert")
                        return
                    valid, errors, info = tls.validate_pair(
                        cert_path, key_path, domain
                    )
                    if not valid:
                        self.send_json(
                            400,
                            {"ok": False, "error": "证书校验未通过", "errors": errors},
                        )
                        return

                store.save_settings(settings)

            apply_now = bool(body.get("apply"))
            force = bool(body.get("force"))
            restart_scheduled = False
            warning = ""
            if apply_now:
                if app.runner.is_running() and not force:
                    warning = "配置已保存；当前有采集任务正在运行，为避免中断未自动重启，请在任务完成后重启服务。"
                elif not is_supervised() and not force:
                    warning = "配置已保存；当前未检测到 systemd 守护进程，自动退出后不会重新拉起，请手动重启管理台服务。"
                else:
                    schedule_restart()
                    restart_scheduled = True
            self.send_json(
                200,
                {
                    "ok": True,
                    "saved_at": _timestamp(),
                    "restart_scheduled": restart_scheduled,
                    "warning": warning,
                    "cert": info,
                    "settings": {
                        key: settings[key]
                        for key in (
                            "domain",
                            "https_enabled",
                            "https_cert",
                            "https_key",
                            "https_email",
                        )
                    },
                },
            )
            return

        if method == "POST" and path == "/api/https/restart":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            force = bool(body.get("force"))
            if app.runner.is_running() and not force:
                self.send_error_json(
                    409,
                    "当前有采集任务正在运行，请等待任务结束或先停止任务后再重启",
                    reason="task_running",
                )
                return
            if not is_supervised() and not force:
                self.send_error_json(
                    409,
                    "当前未检测到 systemd 守护进程，请在终端手动重启管理台",
                    reason="unsupervised",
                )
                return
            schedule_restart()
            self.send_json(200, {"ok": True, "restart_scheduled": True})
            return

        if method == "POST" and path == "/api/password":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            old = str(body.get("old_password") or "")
            new = str(body.get("new_password") or "")
            if not app.users.verify(session.username, old):
                self.send_error_json(400, "原密码不正确", field="old_password")
                return
            if len(new) < 10:
                self.send_error_json(400, "新密码至少 10 位", field="new_password")
                return
            app.update_password(session.username, new)
            app.sessions.delete_for_username(session.username)
            fresh = app.sessions.create(self.client_ip(), session.username)
            self.send_json(
                200,
                {
                    "ok": True,
                    "csrf": fresh.csrf,
                    "message": "密码已更新，其他设备上的会话已失效",
                },
                {"Set-Cookie": self._session_cookie(fresh.token)},
            )
            return

        if method == "GET" and path == "/api/users":
            self.send_json(
                200,
                {
                    "ok": True,
                    "data": {
                        "users": app.users.public_list(),
                        "current": session.username,
                    },
                },
            )
            return

        if method == "POST" and path == "/api/users":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            username = str(body.get("username") or "").strip()
            password = str(body.get("password") or "")
            role = str(body.get("role") or auth.ROLE_ADMIN).strip()
            ok, message = app.users.add(username, password, role=role)
            if not ok:
                field = (
                    "username"
                    if "用户名" in message
                    else ("role" if "角色" in message else "password")
                )
                self.send_error_json(400, message, field=field)
                return
            self.send_json(
                200,
                {
                    "ok": True,
                    "message": f"用户 {username} 已创建",
                    "data": {"users": app.users.public_list()},
                },
            )
            return

        if method == "POST" and path == "/api/users/role":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            username = str(body.get("username") or "").strip()
            role = str(body.get("role") or "").strip()
            if username.lower() == session.username.lower():
                self.send_error_json(400, "不能修改当前登录账号的角色", field="role")
                return
            ok, message = app.users.set_role(username, role)
            if not ok:
                self.send_error_json(400, message, field="role")
                return
            self.send_json(
                200,
                {
                    "ok": True,
                    "message": f"用户 {username} 的角色已更新",
                    "data": {"users": app.users.public_list()},
                },
            )
            return

        if method == "POST" and path == "/api/users/password":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            username = str(body.get("username") or "").strip()
            password = str(body.get("new_password") or "")
            ok, message = app.users.set_password(username, password)
            if not ok:
                self.send_error_json(
                    400,
                    message,
                    field="new_password" if "密码" in message else "username",
                )
                return
            if username.lower() != session.username.lower():
                app.sessions.delete_for_username(username)
            self.send_json(
                200, {"ok": True, "message": f"用户 {username} 的密码已重置"}
            )
            return

        if method == "POST" and path == "/api/users/delete":
            if not self.require_csrf(session):
                return
            body = self.read_json()
            username = str(body.get("username") or "").strip()
            if username.lower() == session.username.lower():
                self.send_error_json(400, "不能删除当前登录的账号", field="username")
                return
            ok, message = app.users.delete(username)
            if not ok:
                self.send_error_json(400, message, field="username")
                return
            app.sessions.delete_for_username(username)
            self.send_json(
                200,
                {
                    "ok": True,
                    "message": f"用户 {username} 已删除",
                    "data": {"users": app.users.public_list()},
                },
            )
            return

        self.send_error_json(404, "接口不存在")

    # -- 登录 ---------------------------------------------------------------

    def _login(self) -> None:
        ip = self.client_ip()
        locked, remain = self.app.limiter.is_locked(ip)
        if locked:
            self.send_error_json(429, f"尝试次数过多，请 {remain} 秒后再试")
            return
        body = self.read_json()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        if not username:
            self.send_error_json(400, "请输入用户名")
            return
        if not password:
            self.send_error_json(400, "请输入密码")
            return
        locked, remain = self.app.limiter.is_locked(ip, username)
        if locked:
            self.send_error_json(429, f"尝试次数过多，请 {remain} 秒后再试")
            return
        if not self.app.verify_login(username, password):
            self.app.limiter.record_failure(ip, username)
            self.send_error_json(401, "用户名或密码不正确")
            return
        self.app.limiter.record_success(ip, username)
        session = self.app.sessions.create(ip, username)
        self.send_json(
            200,
            {
                "ok": True,
                "csrf": session.csrf,
                "username": session.username,
                "role": self.app.role_of(session.username),
            },
            {"Set-Cookie": self._session_cookie(session.token)},
        )

    @staticmethod
    def _clear_cookie() -> str:
        return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

    # -- ACME 校验与静态文件 ------------------------------------------------

    def _serve_acme_challenge(self, path: str) -> None:
        token = path.rsplit("/", 1)[-1]
        target = store.acme_challenge_file(token)
        if not target:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        try:
            body = target.read_bytes()
        except OSError:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        self._send(200, body, "text/plain; charset=utf-8")

    def _serve_static(self, rel: str) -> None:
        rel = posixpath.normpath("/" + rel).lstrip("/")
        if not rel or rel.startswith(".."):
            rel = "index.html"
        candidate = (STATIC_DIR / rel).resolve()
        if (
            STATIC_DIR.resolve() not in candidate.parents
            and candidate != STATIC_DIR.resolve()
        ):
            self.send_error_json(404, "文件不存在")
            return
        if not candidate.is_file():
            self.send_error_json(404, "文件不存在")
            return
        content_type = (
            CONTENT_TYPES.get(candidate.suffix.lower())
            or mimetypes.guess_type(candidate.name)[0]
            or "application/octet-stream"
        )
        body = candidate.read_bytes()
        headers = {}
        if candidate.suffix.lower() == ".html":
            headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
            )
        self._send(200, body, content_type, headers)

    def _serve_report(self, path: str) -> None:
        session = self.session()
        if not session:
            self.send_error_json(401, "请先登录")
            return
        rel = unquote(path[len("/reports/") :])
        target = self.app.report_file(rel)
        if not target:
            self.send_error_json(404, "报告不存在")
            return
        content_type = (
            CONTENT_TYPES.get(target.suffix.lower()) or "application/octet-stream"
        )
        body = target.read_bytes()
        extra = {"Content-Security-Policy": REPORT_CSP}
        self._send(200, body, content_type, extra)


class AdminServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    tls_context: Optional[ssl.SSLContext] = None

    def __init__(self, address: Tuple[str, int], app: AdminApp) -> None:
        self.app = app
        self._conn_sem = threading.BoundedSemaphore(MAX_CONCURRENT_CONNECTIONS)
        super().__init__(address, AdminHandler)

    def process_request(self, request, client_address) -> None:
        if not self._conn_sem.acquire(blocking=False):
            self.close_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._conn_sem.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()

    def finish_request(self, request, client_address) -> None:
        """在工作线程内完成 TLS 握手，避免慢连接阻塞 accept。

        直接对监听套接字做 wrap_socket 会让 accept() 在等待 ClientHello 时
        无限期阻塞：只要有一个只建连不发数据的扫描器，后续所有 HTTPS 请求
        都会堆积在 backlog 里，外部表现为 Cloudflare 522。
        """
        context = self.tls_context
        if context is not None:
            try:
                request.settimeout(TLS_HANDSHAKE_TIMEOUT)
                request = context.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                return
            request.settimeout(None)
        super().finish_request(request, client_address)


def create_server(
    app: AdminApp, host: str, port: int, cert: Optional[str], key: Optional[str]
) -> AdminServer:
    server = AdminServer((host, port), app)
    if cert and key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=cert, keyfile=key)
        server.tls_context = context
        app.tls = True
    return server
