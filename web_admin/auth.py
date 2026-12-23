# coding=utf-8
"""管理台认证：密码哈希、会话、登录限速。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PBKDF2_ITERATIONS = 240_000
SESSION_TTL = 12 * 3600
SESSION_IDLE_TTL = 2 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 300
# 按用户名统计：防止攻击者轮换 IP 对同一账号暴力破解
MAX_USER_FAILURES = 10
USER_LOCK_SECONDS = 900
FAILURE_WINDOW = 900

ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_ADMIN, ROLE_VIEWER)

USERNAME_MIN = 3
USERNAME_MAX = 32
PASSWORD_MIN = 10
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def hash_password(password: str, salt: Optional[bytes] = None) -> Dict[str, object]:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return {
        "algorithm": "pbkdf2_sha256",
        "iterations": PBKDF2_ITERATIONS,
        "salt": salt.hex(),
        "hash": digest.hex(),
    }


def verify_password(password: str, record: Dict[str, object]) -> bool:
    try:
        salt = bytes.fromhex(str(record["salt"]))
        expected = bytes.fromhex(str(record["hash"]))
        iterations = int(record.get("iterations", PBKDF2_ITERATIONS))
    except (KeyError, TypeError, ValueError):
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(digest, expected)


@dataclass
class Session:
    token: str
    csrf: str
    created: float
    ip: str
    username: str = "admin"
    last_seen: float = 0.0


class SessionStore:
    """内存会话表；服务重启后需要重新登录。

    会话同时受绝对有效期（12 小时）和空闲超时（2 小时）限制。
    """

    def __init__(self) -> None:
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self, ip: str, username: str = "admin") -> Session:
        now = time.time()
        session = Session(
            token=secrets.token_urlsafe(32),
            csrf=secrets.token_urlsafe(24),
            created=now,
            ip=ip,
            username=username,
            last_seen=now,
        )
        with self._lock:
            self._prune_locked()
            self._sessions[session.token] = session
        return session

    @staticmethod
    def _expired(session: Session, now: float) -> bool:
        if now - session.created > SESSION_TTL:
            return True
        return now - (session.last_seen or session.created) > SESSION_IDLE_TTL

    def get(self, token: Optional[str]) -> Optional[Session]:
        if not token:
            return None
        now = time.time()
        with self._lock:
            session = self._sessions.get(token)
            if not session:
                return None
            if self._expired(session, now):
                self._sessions.pop(token, None)
                return None
            session.last_seen = now
            return session

    def delete(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._sessions.pop(token, None)

    def delete_all_for_ip(self, ip: str) -> None:
        with self._lock:
            for key, value in list(self._sessions.items()):
                if value.ip == ip:
                    self._sessions.pop(key, None)

    def delete_for_username(self, username: str) -> None:
        target = username.strip().lower()
        with self._lock:
            for key, value in list(self._sessions.items()):
                if value.username.strip().lower() == target:
                    self._sessions.pop(key, None)

    def _prune_locked(self) -> None:
        now = time.time()
        for key, value in list(self._sessions.items()):
            if self._expired(value, now):
                self._sessions.pop(key, None)


class LoginLimiter:
    """登录失败限速。

    同时按来源 IP 和用户名计数：
    - 同一 IP 连续失败 MAX_FAILURES 次，锁定该 IP LOCK_SECONDS 秒；
    - 同一用户名在 FAILURE_WINDOW 内累计失败 MAX_USER_FAILURES 次，
      锁定该用户名 USER_LOCK_SECONDS 秒（防止轮换 IP 暴力破解）。
    过期记录会被定期清理，避免内存无限增长。
    """

    PRUNE_EVERY = 256

    def __init__(self) -> None:
        # key -> [failures, first_failure_at, locked_until]
        self._state: Dict[str, List[float]] = {}
        self._lock = threading.Lock()
        self._ops = 0

    @staticmethod
    def _keys(ip: str, username: Optional[str]) -> List[Tuple[str, int, int]]:
        keys = [(f"ip:{ip}", MAX_FAILURES, LOCK_SECONDS)]
        name = (username or "").strip().lower()
        if name:
            keys.append((f"user:{name}", MAX_USER_FAILURES, USER_LOCK_SECONDS))
        return keys

    def is_locked(self, ip: str, username: Optional[str] = None) -> Tuple[bool, int]:
        now = time.time()
        remain = 0
        with self._lock:
            for key, _limit, _lock_seconds in self._keys(ip, username):
                entry = self._state.get(key)
                if not entry:
                    continue
                locked_until = entry[2]
                if locked_until > now:
                    remain = max(remain, int(locked_until - now) + 1)
                elif locked_until:
                    self._state.pop(key, None)
        return (remain > 0), remain

    def record_failure(self, ip: str, username: Optional[str] = None) -> None:
        now = time.time()
        with self._lock:
            for key, limit, lock_seconds in self._keys(ip, username):
                entry = self._state.get(key)
                if not entry or now - entry[1] > FAILURE_WINDOW:
                    entry = [0, now, 0.0]
                entry[0] += 1
                if entry[0] >= limit:
                    entry[2] = now + lock_seconds
                self._state[key] = entry
            self._ops += 1
            if self._ops % self.PRUNE_EVERY == 0:
                self._prune_locked(now)

    def record_success(self, ip: str, username: Optional[str] = None) -> None:
        with self._lock:
            for key, _limit, _lock_seconds in self._keys(ip, username):
                self._state.pop(key, None)

    def _prune_locked(self, now: float) -> None:
        for key, entry in list(self._state.items()):
            if entry[2] and entry[2] > now:
                continue
            if now - entry[1] > FAILURE_WINDOW:
                self._state.pop(key, None)

    def size(self) -> int:
        with self._lock:
            return len(self._state)


def load_credentials(path: Path) -> Optional[Dict[str, object]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "password" in data:
            return data
    except (OSError, ValueError):
        return None
    return None


def save_credentials(path: Path, record: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def generate_password(length: int = 16) -> str:
    alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def validate_username(username: str) -> Tuple[bool, str]:
    value = (username or "").strip()
    if len(value) < USERNAME_MIN:
        return False, f"用户名至少 {USERNAME_MIN} 位"
    if len(value) > USERNAME_MAX:
        return False, f"用户名最多 {USERNAME_MAX} 位"
    if not USERNAME_PATTERN.match(value):
        return False, "用户名只能包含字母、数字、下划线、点和短横线，并以字母或数字开头"
    return True, ""


class UserStore:
    """多用户账号存储。

    账号列表保存在 users.json；首次启动时若该文件不存在，会从旧的
    admin.json 迁移出 admin 账号，避免升级后原有密码失效。
    """

    def __init__(self, path: Path, legacy_path: Optional[Path] = None) -> None:
        self.path = Path(path)
        self.legacy_path = Path(legacy_path) if legacy_path else None
        self._lock = threading.RLock()
        self._users: List[Dict[str, object]] = []
        self._load()

    # -- 读写 ---------------------------------------------------------------

    def _load(self) -> None:
        data: object = None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = None
        raw = data.get("users") if isinstance(data, dict) else data
        users: List[Dict[str, object]] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                username = str(item.get("username") or "").strip()
                password = item.get("password")
                if not username or not isinstance(password, dict):
                    continue
                role = str(item.get("role") or ROLE_ADMIN)
                users.append(
                    {
                        "username": username,
                        "password": password,
                        "role": role if role in ROLES else ROLE_ADMIN,
                        "created_at": str(item.get("created_at") or ""),
                        "updated_at": str(item.get("updated_at") or ""),
                    }
                )
        migrated = False
        if not users and self.legacy_path is not None:
            legacy = load_credentials(self.legacy_path)
            if legacy:
                users.append(
                    {
                        "username": str(legacy.get("username") or "admin"),
                        "password": legacy.get("password"),
                        "role": ROLE_ADMIN,
                        "created_at": str(legacy.get("created_at") or ""),
                        "updated_at": str(legacy.get("updated_at") or ""),
                    }
                )
                migrated = True
        self._users = users
        if users and (migrated or not self.path.exists()):
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = {"version": 1, "users": self._users}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _find(self, username: str) -> Optional[Dict[str, object]]:
        target = (username or "").strip().lower()
        for user in self._users:
            if str(user.get("username") or "").lower() == target:
                return user
        return None

    # -- 查询 ---------------------------------------------------------------

    def count(self) -> int:
        with self._lock:
            return len(self._users)

    def public_list(self) -> List[Dict[str, str]]:
        with self._lock:
            users = sorted(
                self._users, key=lambda item: str(item.get("created_at") or "")
            )
            return [
                {
                    "username": str(item.get("username") or ""),
                    "role": str(item.get("role") or ROLE_ADMIN),
                    "created_at": str(item.get("created_at") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                }
                for item in users
            ]

    def get_role(self, username: str) -> Optional[str]:
        with self._lock:
            user = self._find(username)
            if not user:
                return None
            return str(user.get("role") or ROLE_ADMIN)

    def _admin_count_locked(self) -> int:
        return sum(
            1 for item in self._users if (item.get("role") or ROLE_ADMIN) == ROLE_ADMIN
        )

    def verify(self, username: str, password: str) -> bool:
        with self._lock:
            user = self._find(username)
            record = user.get("password") if user else None
        return isinstance(record, dict) and verify_password(password, record)

    # -- 变更 ---------------------------------------------------------------

    def add(
        self, username: str, password: str, role: str = ROLE_ADMIN
    ) -> Tuple[bool, str]:
        valid, message = validate_username(username)
        if not valid:
            return False, message
        if len(password) < PASSWORD_MIN:
            return False, f"密码至少 {PASSWORD_MIN} 位"
        if role not in ROLES:
            return False, "角色取值不合法"
        with self._lock:
            if self._find(username):
                return False, "用户名已存在"
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            self._users.append(
                {
                    "username": username.strip(),
                    "password": hash_password(password),
                    "role": role,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            self._save()
        return True, ""

    def set_role(self, username: str, role: str) -> Tuple[bool, str]:
        if role not in ROLES:
            return False, "角色取值不合法"
        with self._lock:
            user = self._find(username)
            if not user:
                return False, "用户不存在"
            current = user.get("role") or ROLE_ADMIN
            if (
                current == ROLE_ADMIN
                and role != ROLE_ADMIN
                and self._admin_count_locked() <= 1
            ):
                return False, "至少保留一个管理员账号"
            user["role"] = role
            user["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._save()
        return True, ""

    def set_password(self, username: str, password: str) -> Tuple[bool, str]:
        if len(password) < PASSWORD_MIN:
            return False, f"密码至少 {PASSWORD_MIN} 位"
        with self._lock:
            user = self._find(username)
            if not user:
                return False, "用户不存在"
            user["password"] = hash_password(password)
            user["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._save()
        return True, ""

    def delete(self, username: str) -> Tuple[bool, str]:
        with self._lock:
            user = self._find(username)
            if not user:
                return False, "用户不存在"
            if len(self._users) <= 1:
                return False, "至少保留一个账号"
            if (
                user.get("role") or ROLE_ADMIN
            ) == ROLE_ADMIN and self._admin_count_locked() <= 1:
                return False, "至少保留一个管理员账号"
            self._users.remove(user)
            self._save()
        return True, ""

    def ensure_seed(self, password_env: str = "") -> Optional[str]:
        """没有账号时创建 admin；返回自动生成的密码（使用环境变量时返回 None）。"""
        with self._lock:
            if self._users:
                return None
            env = (password_env or "").strip()
            password = env or generate_password()
            ok, message = self.add("admin", password)
            if not ok:
                raise RuntimeError(message)
            return None if env else password
