# coding=utf-8
"""Web 管理台安全、并发、调度、配置注释保留与 HTTP 接口测试。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock

from trendradar.report.helpers import safe_url
from web_admin import auth, cron, server, store, tls


class KeywordAndDomainTests(unittest.TestCase):
    def test_keyword_roundtrip_preserves_groups_filters_and_syntax(self):
        content = """[GLOBAL_FILTER]
广告

[WORD_GROUPS]
[科技]
@5
AI
/DeepSeek|OpenAI/ => 大模型

[社会]
+通报
"""
        parsed = store.parse_keywords(content)
        self.assertEqual(len(parsed["groups"]), 2)
        self.assertEqual(parsed["groups"][0]["alias"], "科技")
        self.assertEqual(parsed["groups"][0]["max_count"], 5)
        self.assertEqual(parsed["global_filters"], ["广告"])

        serialized = store.serialize_keywords(
            parsed["groups"], parsed["global_filters"]
        )
        again = store.parse_keywords(serialized)
        self.assertEqual(again["groups"], parsed["groups"])
        self.assertEqual(again["global_filters"], parsed["global_filters"])

    def test_invalid_regex_and_count_marker_rejected(self):
        normalized, errors, _ = store.normalize_keywords(
            {"groups": [{"alias": "科技", "items": ["/(/"]}], "global_filters": []}
        )
        self.assertIsNone(normalized)
        self.assertIn("groups.0.items", errors)

        normalized, errors, _ = store.normalize_keywords(
            {"groups": [{"alias": "科技", "items": ["@5"]}], "global_filters": []}
        )
        self.assertIsNone(normalized)
        self.assertIn("groups.0.items", errors)

    def test_password_hash_and_domain_validation(self):
        record = auth.hash_password("correct horse battery staple")
        self.assertTrue(auth.verify_password("correct horse battery staple", record))
        self.assertFalse(auth.verify_password("wrong password", record))

        self.assertTrue(tls.validate_domain("td.example.com")[0])
        self.assertFalse(tls.validate_domain("bad_domain")[0])
        self.assertEqual(
            tls.normalize_domain("https://TD.Example.com:443/path"), "td.example.com"
        )


class SafeUrlTests(unittest.TestCase):
    def test_allows_http_and_https(self):
        self.assertEqual(safe_url("https://example.com/a?b=1"), "https://example.com/a?b=1")
        self.assertEqual(safe_url("  http://example.com/path "), "http://example.com/path")

    def test_blocks_dangerous_schemes_and_control_char_bypass(self):
        self.assertEqual(safe_url("javascript:alert(1)"), "")
        self.assertEqual(safe_url("JAVASCRIPT:fetch('/api/session')"), "")
        self.assertEqual(safe_url("java\t\nscript:alert(1)"), "")
        self.assertEqual(safe_url("data:text/html,<script>alert(1)</script>"), "")
        self.assertEqual(safe_url("//evil.example.com/x"), "")
        self.assertEqual(safe_url(None), "")


class CronTests(unittest.TestCase):
    def test_next_run_basic_and_weekday(self):
        base = datetime(2026, 12, 23, 10, 15, 42)  # 周三
        self.assertEqual(
            cron.next_run("*/30 * * * *", base), datetime(2026, 12, 23, 10, 30)
        )
        self.assertEqual(
            cron.next_run("0 9 * * 1", base), datetime(2026, 12, 28, 9, 0)
        )

    def test_next_run_impossible_date_returns_fast(self):
        started = time.perf_counter()
        result = cron.next_run("0 0 30 2 *", datetime(2026, 1, 1, 0, 0))
        elapsed = time.perf_counter() - started
        self.assertIsNone(result)
        # 按天跳过后只需检查 367 天，应在几十毫秒内完成
        self.assertLess(elapsed, 0.2)

    def test_dom_and_dow_or_semantics(self):
        parsed = cron.parse("0 8 15 * 1")  # 每月 15 号 或 每周一 08:00
        self.assertTrue(cron.matches(datetime(2026, 12, 15, 8, 0), parsed))  # 周二 15 号
        self.assertTrue(cron.matches(datetime(2026, 12, 21, 8, 0), parsed))  # 周一 21 号
        self.assertFalse(cron.matches(datetime(2026, 12, 16, 8, 0), parsed))


class AuthSecurityTests(unittest.TestCase):
    def test_login_limiter_locks_ip_and_username_independently(self):
        limiter = auth.LoginLimiter()
        for _ in range(auth.MAX_FAILURES):
            limiter.record_failure("198.51.100.1", "alice")
        self.assertTrue(limiter.is_locked("198.51.100.1", "bob")[0])
        # 换 IP 攻击同一用户名，累计达到 MAX_USER_FAILURES 后按用户名锁定
        for idx in range(auth.MAX_USER_FAILURES):
            limiter.record_failure(f"203.0.113.{idx + 1}", "target_admin")
        locked, remain = limiter.is_locked("192.0.2.99", "target_admin")
        self.assertTrue(locked)
        self.assertGreater(remain, 0)
        # 其他用户名从新 IP 登录不受影响
        self.assertFalse(limiter.is_locked("192.0.2.99", "other_user")[0])

    def test_session_idle_expiry(self):
        sessions = auth.SessionStore()
        sess = sessions.create("127.0.0.1", "admin")
        sess.last_seen -= auth.SESSION_IDLE_TTL + 5
        self.assertIsNone(sessions.get(sess.token))


class StoreConcurrencyAndYamlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_dir = self.root / "config"
        self.data_dir = self.root / "data"
        self.config_dir.mkdir()
        self.data_dir.mkdir()
        self.patches = [
            mock.patch.object(store, "PROJECT_ROOT", self.root),
            mock.patch.object(store, "CONFIG_DIR", self.config_dir),
            mock.patch.object(store, "DATA_DIR", self.data_dir),
            mock.patch.object(store, "CONFIG_FILE", self.config_dir / "config.yaml"),
            mock.patch.object(store, "SETTINGS_FILE", self.data_dir / "settings.json"),
            mock.patch.object(store, "STATE_FILE", self.data_dir / "state.json"),
            mock.patch.object(store, "BACKUP_DIR", self.data_dir / "backups"),
            mock.patch.object(store, "LOG_DIR", self.data_dir / "logs"),
            mock.patch.object(store, "USERS_FILE", self.data_dir / "users.json"),
            mock.patch.object(store, "CREDENTIALS_FILE", self.data_dir / "admin.json"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_preserves_yaml_comments_on_form_save(self):
        if store._RuamelYAML is None:
            self.skipTest("ruamel.yaml 未安装")
        template = Path(__file__).resolve().parent.parent / "config" / "config.yaml"
        raw = template.read_text(encoding="utf-8")
        commented = (
            "# === 自定义顶部注释：基础设置说明 ===\n"
            + raw.replace(
                "report:", "# --- 报告模式段落注释 ---\nreport:", 1
            )
        )
        store.CONFIG_FILE.write_text(commented, encoding="utf-8")
        base = store.read_config_roundtrip()
        updated, errors = store.apply_values(
            base, {"app.show_version_update": False, "report.mode": "incremental"}
        )
        self.assertEqual(errors, {})
        store.write_config(updated)
        saved_text = store.CONFIG_FILE.read_text(encoding="utf-8")
        # 顶层与段落注释仍然保留
        self.assertIn("自定义顶部注释：基础设置说明", saved_text)
        self.assertIn("报告模式段落注释", saved_text)
        reloaded = store.read_config()
        self.assertIs(store.deep_get(reloaded, "app.show_version_update"), False)
        self.assertEqual(store.deep_get(reloaded, "report.mode"), "incremental")

    def test_concurrent_state_updates_do_not_clobber_each_other(self):
        def write_runner():
            for i in range(25):
                store.update_state(lambda s, i=i: s.__setitem__("last_run", {"seq": i}))

        def write_scheduler():
            for i in range(25):
                store.update_state(
                    lambda s, i=i: s.__setitem__("scheduler", {"tick": i})
                )

        t1 = threading.Thread(target=write_runner)
        t2 = threading.Thread(target=write_scheduler)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        final = store.load_state()
        self.assertEqual(final.get("last_run"), {"seq": 24})
        self.assertEqual(final.get("scheduler"), {"tick": 24})

    def test_cleanup_logs_respects_retention_and_excludes_active(self):
        store.LOG_DIR.mkdir(parents=True, exist_ok=True)
        old_log = store.LOG_DIR / "20200101-000000-run.log"
        active_log = store.LOG_DIR / "20200101-000001-run.log"
        fresh_log = store.LOG_DIR / "20261223-100000-run.log"
        for p in (old_log, active_log, fresh_log):
            p.write_text("ok\n", encoding="utf-8")
        ancient = time.time() - 40 * 86400
        os.utime(old_log, (ancient, ancient))
        os.utime(active_log, (ancient, ancient))

        removed = store.cleanup_logs(30, exclude=active_log)
        self.assertEqual(removed, 1)
        self.assertFalse(old_log.exists())
        self.assertTrue(active_log.exists())
        self.assertTrue(fresh_log.exists())


class AdminHttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        config_dir = self.root / "config"
        data_dir = self.root / "data"
        report_dir = self.root / "output" / "html" / "2026-12-23"
        config_dir.mkdir(parents=True)
        data_dir.mkdir(parents=True)
        report_dir.mkdir(parents=True)
        template = Path(__file__).resolve().parent.parent / "config" / "config.yaml"
        shutil.copy2(template, config_dir / "config.yaml")
        (report_dir / "10-00.html").write_text("<h1>report</h1>", encoding="utf-8")

        self.patches = [
            mock.patch.object(store, "PROJECT_ROOT", self.root),
            mock.patch.object(store, "CONFIG_DIR", config_dir),
            mock.patch.object(store, "DATA_DIR", data_dir),
            mock.patch.object(store, "CONFIG_FILE", config_dir / "config.yaml"),
            mock.patch.object(store, "SETTINGS_FILE", data_dir / "settings.json"),
            mock.patch.object(store, "STATE_FILE", data_dir / "state.json"),
            mock.patch.object(store, "BACKUP_DIR", data_dir / "backups"),
            mock.patch.object(store, "LOG_DIR", data_dir / "logs"),
            mock.patch.object(store, "USERS_FILE", data_dir / "users.json"),
            mock.patch.object(store, "CREDENTIALS_FILE", data_dir / "admin.json"),
            mock.patch.object(server, "REPORT_ROOT", self.root / "output" / "html"),
            mock.patch.dict(
                os.environ,
                {"ADMIN_PASSWORD": "AdminPassword123!", "INVOCATION_ID": ""},
                clear=False,
            ),
        ]
        for p in self.patches:
            p.start()

        self.app = server.AdminApp(self.root, "127.0.0.1", 0)
        self.httpd = server.create_server(self.app, "127.0.0.1", 0, None, None)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        cookie: str = "",
        csrf: str = "",
    ):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = raw.decode("utf-8", errors="replace")
        return resp.status, data, resp_headers

    def _login(self, username: str, password: str):
        status, data, headers = self._request(
            "POST", "/api/login", {"username": username, "password": password}
        )
        self.assertEqual(status, 200, data)
        cookie = headers["set-cookie"].split(";", 1)[0]
        return cookie, data["csrf"], data

    def test_report_sandbox_csp_and_path_traversal_blocked(self):
        cookie, _csrf, _ = self._login("admin", "AdminPassword123!")
        status, body, headers = self._request(
            "GET", "/reports/2026-12-23/10-00.html", cookie=cookie
        )
        self.assertEqual(status, 200)
        self.assertIn("<h1>report</h1>", body)
        csp = headers.get("content-security-policy", "")
        self.assertIn("sandbox allow-scripts", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertIn("connect-src 'none'", csp)

        status, _, _ = self._request(
            "GET", "/reports/../../config/config.yaml", cookie=cookie
        )
        self.assertEqual(status, 404)

    def test_csrf_and_config_optimistic_concurrency(self):
        cookie, csrf, _ = self._login("admin", "AdminPassword123!")
        status, cfg, _ = self._request("GET", "/api/config", cookie=cookie)
        self.assertEqual(status, 200)
        version = cfg["data"]["meta"]["version"]
        self.assertTrue(version)

        # 缺少 CSRF 被拒绝
        status, _, _ = self._request(
            "PUT",
            "/api/config",
            {"values": {"app.show_version_update": False}, "base_version": version},
            cookie=cookie,
        )
        self.assertEqual(status, 403)

        # 正常保存成功，且版本发生变化
        status, saved, _ = self._request(
            "PUT",
            "/api/config",
            {"values": {"app.show_version_update": False}, "base_version": version},
            cookie=cookie,
            csrf=csrf,
        )
        self.assertEqual(status, 200, saved)
        self.assertNotEqual(saved["version"], version)

        # 用旧版本号再次提交触发 409 冲突保护
        status, conflict, _ = self._request(
            "PUT",
            "/api/config",
            {"values": {"app.show_version_update": True}, "base_version": version},
            cookie=cookie,
            csrf=csrf,
        )
        self.assertEqual(status, 409)
        self.assertTrue(conflict.get("conflict"))

    def test_password_change_invalidates_other_sessions(self):
        cookie_a, csrf_a, _ = self._login("admin", "AdminPassword123!")
        cookie_b, _csrf_b, _ = self._login("admin", "AdminPassword123!")

        status, updated, headers = self._request(
            "POST",
            "/api/password",
            {
                "old_password": "AdminPassword123!",
                "new_password": "NewAdminPassword456!",
            },
            cookie=cookie_a,
            csrf=csrf_a,
        )
        self.assertEqual(status, 200, updated)
        rotated_cookie = headers["set-cookie"].split(";", 1)[0]

        # 另一台设备上的旧会话立即失效
        status_b, _, _ = self._request("GET", "/api/session", cookie=cookie_b)
        self.assertEqual(status_b, 401)
        # 当前设备旋转后的会话仍然可用
        status_a, _, _ = self._request("GET", "/api/session", cookie=rotated_cookie)
        self.assertEqual(status_a, 200)

    def test_viewer_role_cannot_modify_or_read_secrets(self):
        admin_cookie, admin_csrf, _ = self._login("admin", "AdminPassword123!")
        status, _, _ = self._request(
            "POST",
            "/api/users",
            {
                "username": "demo01",
                "password": "ViewerPassword123!",
                "role": "viewer",
            },
            cookie=admin_cookie,
            csrf=admin_csrf,
        )
        self.assertEqual(status, 200)

        viewer_cookie, viewer_csrf, login_info = self._login(
            "demo01", "ViewerPassword123!"
        )
        self.assertEqual(login_info["role"], "viewer")

        # 只读账号可看概览和脱敏配置
        self.assertEqual(
            self._request("GET", "/api/overview", cookie=viewer_cookie)[0], 200
        )
        self.assertEqual(
            self._request("GET", "/api/config", cookie=viewer_cookie)[0], 200
        )
        # 但不能读取原始配置文件（含明文密钥）、不能看用户列表、不能改配置或触发运行
        self.assertEqual(
            self._request("GET", "/api/file?name=config.yaml", cookie=viewer_cookie)[0],
            403,
        )
        self.assertEqual(
            self._request("GET", "/api/users", cookie=viewer_cookie)[0], 403
        )
        self.assertEqual(
            self._request(
                "PUT",
                "/api/config",
                {"values": {}},
                cookie=viewer_cookie,
                csrf=viewer_csrf,
            )[0],
            403,
        )
        self.assertEqual(
            self._request(
                "POST",
                "/api/run",
                {"kind": "run"},
                cookie=viewer_cookie,
                csrf=viewer_csrf,
            )[0],
            403,
        )

    def test_unsupervised_restart_is_guarded(self):
        cookie, csrf, _ = self._login("admin", "AdminPassword123!")
        status, data, _ = self._request(
            "POST", "/api/https/restart", {}, cookie=cookie, csrf=csrf
        )
        self.assertEqual(status, 409)
        self.assertEqual(data.get("reason"), "unsupervised")


if __name__ == "__main__":
    unittest.main()
