# coding=utf-8
"""多用户账号存储的离线单元测试。"""

import json
import tempfile
import unittest
from pathlib import Path

from web_admin import auth


class UserStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.path = root / "users.json"
        self.legacy = root / "admin.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_migrates_legacy_admin_account(self):
        self.legacy.write_text(
            json.dumps(
                {
                    "username": "admin",
                    "password": auth.hash_password("legacy-pass-123"),
                    "created_at": "2026-01-01 00:00:00",
                }
            ),
            encoding="utf-8",
        )
        users = auth.UserStore(self.path, self.legacy)
        self.assertEqual(users.count(), 1)
        self.assertTrue(users.verify("admin", "legacy-pass-123"))
        self.assertTrue(self.path.exists())

    def test_add_user_and_verify(self):
        users = auth.UserStore(self.path)
        ok, message = users.add("ops", "strong-pass-123")
        self.assertTrue(ok, message)
        self.assertTrue(users.verify("ops", "strong-pass-123"))
        self.assertFalse(users.verify("ops", "wrong-pass-123"))

    def test_username_is_case_insensitive(self):
        users = auth.UserStore(self.path)
        self.assertTrue(users.add("Ops", "strong-pass-123")[0])
        self.assertFalse(users.add("ops", "strong-pass-456")[0])
        self.assertTrue(users.verify("OPS", "strong-pass-123"))

    def test_weak_password_rejected(self):
        users = auth.UserStore(self.path)
        ok, message = users.add("ops", "123456789")
        self.assertFalse(ok)
        self.assertIn("10", message)
        self.assertEqual(users.count(), 0)

    def test_invalid_username_rejected(self):
        users = auth.UserStore(self.path)
        self.assertFalse(users.add("ab", "strong-pass-123")[0])
        self.assertFalse(users.add("-ops", "strong-pass-123")[0])
        self.assertFalse(users.add("ops space", "strong-pass-123")[0])

    def test_delete_keeps_at_least_one_account(self):
        users = auth.UserStore(self.path)
        users.add("admin", "strong-pass-123")
        ok, message = users.delete("admin")
        self.assertFalse(ok)
        self.assertIn("至少保留", message)

    def test_reset_password_and_remove_user(self):
        users = auth.UserStore(self.path)
        users.add("admin", "strong-pass-123")
        users.add("ops", "strong-pass-123")
        self.assertTrue(users.set_password("ops", "another-pass-456")[0])
        self.assertTrue(users.verify("ops", "another-pass-456"))
        self.assertTrue(users.delete("ops")[0])
        self.assertEqual(users.count(), 1)

    def test_public_list_has_no_hash(self):
        users = auth.UserStore(self.path)
        users.add("admin", "strong-pass-123")
        record = users.public_list()[0]
        self.assertEqual(
            set(record), {"username", "role", "created_at", "updated_at"}
        )
        self.assertEqual(record["role"], auth.ROLE_ADMIN)

    def test_roles_and_last_admin_protection(self):
        users = auth.UserStore(self.path)
        users.add("admin", "strong-pass-123", role=auth.ROLE_ADMIN)
        ok, _ = users.add("demo", "strong-pass-123", role=auth.ROLE_VIEWER)
        self.assertTrue(ok)
        self.assertEqual(users.get_role("demo"), auth.ROLE_VIEWER)
        # 唯一管理员不能降级为只读，也不能在存在只读账号时被删除
        self.assertFalse(users.set_role("admin", auth.ROLE_VIEWER)[0])
        self.assertFalse(users.delete("admin")[0])
        # 提升 demo 为管理员后，原 admin 即可降级
        self.assertTrue(users.set_role("demo", auth.ROLE_ADMIN)[0])
        self.assertTrue(users.set_role("admin", auth.ROLE_VIEWER)[0])

    def test_ensure_seed_generates_admin_once(self):
        users = auth.UserStore(self.path)
        generated = users.ensure_seed()
        self.assertTrue(generated)
        self.assertTrue(users.verify("admin", generated))
        self.assertIsNone(users.ensure_seed())


if __name__ == "__main__":
    unittest.main()
