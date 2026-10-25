"""Small, file-backed account system for the shared Living Evidence UI.

The web application deliberately keeps its scientific stores independent from
its access-control database.  Accounts and sessions live in one SQLite file,
so checkpoint export/import never copies credentials into a research bundle.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import string
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 256
SESSION_IDLE_HOURS = 12
SESSION_MAX_HOURS = 24 * 7
LOGIN_WINDOW_MINUTES = 15
LOGIN_ACCOUNT_LIMIT = 10
LOGIN_ADDRESS_LIMIT = 50
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_COMMON = frozenset({
    "password123", "password1234", "changeme123", "letmein12345",
    "administrator", "admin123456", "livingevidence", "living-evidence",
})
_TEMP_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


class PasswordRejected(ValueError):
    """The proposed password does not meet the application rule."""


def password_rule_text() -> str:
    return (f"Use at least {PASSWORD_MIN_LENGTH} characters. Choose a password "
            "that differs from your name, email, and common passwords.")


def check_password(password: str, *, email: str = "", name: str = "",
                   temporary: bool = False) -> str:
    value = password or ""
    if len(value) < PASSWORD_MIN_LENGTH:
        raise PasswordRejected(f"Password must contain at least {PASSWORD_MIN_LENGTH} characters.")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise PasswordRejected(f"Password may contain at most {PASSWORD_MAX_LENGTH} characters.")
    if temporary:
        return value
    low = value.casefold().strip()
    if low in _COMMON or len(set(low)) <= 2:
        raise PasswordRejected("Choose a less common password.")
    if email:
        normalized = email.casefold().strip()
        if low in {normalized, normalized.split("@", 1)[0]}:
            raise PasswordRejected("Choose a password that differs from the email address.")
    if name and low.replace(" ", "") == name.casefold().strip().replace(" ", ""):
        raise PasswordRejected("Choose a password that differs from the account name.")
    return value


def temporary_password() -> str:
    return "-".join("".join(secrets.choice(_TEMP_ALPHABET) for _ in range(4)) for _ in range(4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N,
                            r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "$".join(("scrypt", str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P),
                     salt.hex(), digest.hex()))


def verify_password(encoded: str, password: str) -> bool:
    try:
        kind, n, r, p, salt, expected = encoded.split("$")
        if kind != "scrypt":
            return False
        actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                                n=int(n), r=int(r), p=int(p), dklen=len(bytes.fromhex(expected)))
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except (ValueError, TypeError):
        return False


def _session_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LoginResult:
    user: dict | None
    reason: str | None = None
    retry_after: int | None = None


class AuthStore:
    """SQLite-backed users, sessions, login throttles, and audit records."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin','reviewer')),
                    status TEXT NOT NULL CHECK(status IN ('active','disabled')),
                    password_hash TEXT NOT NULL,
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_login_at TEXT
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    public_id TEXT UNIQUE NOT NULL,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    max_expires_at TEXT NOT NULL,
                    ip TEXT,
                    user_agent TEXT
                );
                CREATE INDEX IF NOT EXISTS sessions_user_id ON sessions(user_id);
                CREATE TABLE IF NOT EXISTS login_failures (
                    scope TEXT NOT NULL,
                    value TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    window_started_at TEXT NOT NULL,
                    locked_until TEXT,
                    PRIMARY KEY(scope, value)
                );
                CREATE TABLE IF NOT EXISTS auth_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at TEXT NOT NULL,
                    actor_user_id TEXT,
                    action TEXT NOT NULL,
                    target_user_id TEXT,
                    detail_json TEXT NOT NULL
                );
            """)

    @staticmethod
    def normalize_email(email: str) -> str:
        return (email or "").strip().casefold()

    @staticmethod
    def public_user(row: sqlite3.Row | dict) -> dict:
        return {key: row[key] for key in (
            "id", "email", "name", "role", "status", "must_change_password",
            "created_at", "updated_at", "last_login_at")}

    def _audit(self, db: sqlite3.Connection, action: str, *, actor: str | None = None,
               target: str | None = None, detail: dict | None = None) -> None:
        db.execute("INSERT INTO auth_audit(occurred_at,actor_user_id,action,target_user_id,detail_json) "
                   "VALUES(?,?,?,?,?)", (_dt(utc_now()), actor, action, target,
                                          json.dumps(detail or {}, sort_keys=True)))

    def count_users(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])

    def create_user(self, email: str, name: str, password: str, *, role: str = "reviewer",
                    must_change_password: bool = True, actor: str | None = None) -> dict:
        normalized = self.normalize_email(email)
        if not normalized or "@" not in normalized:
            raise ValueError("Enter a valid email address.")
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Enter the person's name.")
        if role not in {"admin", "reviewer"}:
            raise ValueError("Role must be admin or reviewer.")
        check_password(password, email=normalized, name=clean_name,
                       temporary=must_change_password)
        now = _dt(utc_now())
        user_id = uuid.uuid4().hex
        with self._connect() as db:
            try:
                db.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (user_id, normalized, clean_name, role, "active",
                            hash_password(password), int(must_change_password), now, now, None))
            except sqlite3.IntegrityError as exc:
                raise ValueError("An account already uses this email address.") from exc
            self._audit(db, "user_created", actor=actor, target=user_id,
                        detail={"email": normalized, "role": role})
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return self.public_user(row)

    def get_user(self, user_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return self.public_user(row) if row else None

    def get_user_by_email(self, email: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE email=?",
                             (self.normalize_email(email),)).fetchone()
        return self.public_user(row) if row else None

    def list_users(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM users ORDER BY name COLLATE NOCASE, email").fetchall()
        return [self.public_user(row) for row in rows]

    def _lock_state(self, db: sqlite3.Connection, scope: str, value: str,
                    now: datetime) -> int | None:
        row = db.execute("SELECT locked_until FROM login_failures WHERE scope=? AND value=?",
                         (scope, value)).fetchone()
        if not row or not row["locked_until"]:
            return None
        remaining = int((_parse(row["locked_until"]) - now).total_seconds())
        return max(1, remaining) if remaining > 0 else None

    def _record_failure(self, db: sqlite3.Connection, scope: str, value: str,
                        limit: int, now: datetime) -> int | None:
        row = db.execute("SELECT * FROM login_failures WHERE scope=? AND value=?",
                         (scope, value)).fetchone()
        window = timedelta(minutes=LOGIN_WINDOW_MINUTES)
        if not row or now - _parse(row["window_started_at"]) >= window:
            count = 1
            started = now
        else:
            count = int(row["count"]) + 1
            started = _parse(row["window_started_at"])
        locked_until = now + window if count >= limit else None
        db.execute("INSERT INTO login_failures(scope,value,count,window_started_at,locked_until) "
                   "VALUES(?,?,?,?,?) ON CONFLICT(scope,value) DO UPDATE SET "
                   "count=excluded.count,window_started_at=excluded.window_started_at," 
                   "locked_until=excluded.locked_until",
                   (scope, value, count, _dt(started), _dt(locked_until) if locked_until else None))
        return int(window.total_seconds()) if locked_until else None

    def authenticate(self, email: str, password: str, ip: str = "") -> LoginResult:
        normalized = self.normalize_email(email)
        now = utc_now()
        with self._connect() as db:
            for scope, value in (("account", normalized), ("address", ip)):
                if value:
                    retry = self._lock_state(db, scope, value, now)
                    if retry:
                        self._audit(db, "login_locked", detail={"scope": scope, "ip": ip})
                        return LoginResult(None, "locked", retry)
            row = db.execute("SELECT * FROM users WHERE email=?", (normalized,)).fetchone()
            valid = bool(row and verify_password(row["password_hash"], password))
            if not valid:
                account_retry = self._record_failure(
                    db, "account", normalized, LOGIN_ACCOUNT_LIMIT, now)
                address_retry = (self._record_failure(
                    db, "address", ip, LOGIN_ADDRESS_LIMIT, now) if ip else None)
                self._audit(db, "login_failed", target=row["id"] if row else None,
                            detail={"ip": ip})
                return LoginResult(None, "locked" if account_retry or address_retry else "invalid",
                                   account_retry or address_retry)
            if row["status"] == "disabled":
                self._audit(db, "login_disabled", target=row["id"], detail={"ip": ip})
                return LoginResult(None, "disabled")
            db.execute("DELETE FROM login_failures WHERE scope='account' AND value=?", (normalized,))
            now_text = _dt(now)
            db.execute("UPDATE users SET last_login_at=?,updated_at=? WHERE id=?",
                       (now_text, now_text, row["id"]))
            self._audit(db, "login", actor=row["id"], target=row["id"], detail={"ip": ip})
            row = db.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
        return LoginResult(self.public_user(row))

    def create_session(self, user_id: str, *, ip: str = "", user_agent: str = "") -> str:
        token = secrets.token_urlsafe(32)
        now = utc_now()
        hard = now + timedelta(hours=SESSION_MAX_HOURS)
        idle = min(now + timedelta(hours=SESSION_IDLE_HOURS), hard)
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE expires_at<=? OR max_expires_at<=?", (_dt(now), _dt(now)))
            db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?)",
                       (_session_digest(token), secrets.token_hex(12), user_id, _dt(now), _dt(now),
                        _dt(idle), _dt(hard), ip or None, (user_agent or "")[:300] or None))
        return token

    def session_user(self, token: str, *, renew: bool = True) -> dict | None:
        now = utc_now()
        with self._connect() as db:
            row = db.execute("SELECT s.*,u.email,u.name,u.role,u.status,u.must_change_password,"
                             "u.updated_at,u.last_login_at FROM sessions s JOIN users u ON u.id=s.user_id "
                             "WHERE s.id=?", (_session_digest(token),)).fetchone()
            if not row or row["status"] != "active" or _parse(row["expires_at"]) <= now \
                    or _parse(row["max_expires_at"]) <= now:
                return None
            if renew and now - _parse(row["last_seen_at"]) >= timedelta(minutes=1):
                expires = min(now + timedelta(hours=SESSION_IDLE_HOURS), _parse(row["max_expires_at"]))
                db.execute("UPDATE sessions SET last_seen_at=?,expires_at=? WHERE id=?",
                           (_dt(now), _dt(expires), row["id"]))
            return {"id": row["user_id"], "email": row["email"], "name": row["name"],
                    "role": row["role"], "status": row["status"],
                    "must_change_password": bool(row["must_change_password"]),
                    "updated_at": row["updated_at"], "last_login_at": row["last_login_at"]}

    def end_session(self, token: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (_session_digest(token),))

    def end_user_sessions(self, user_id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def change_password(self, user_id: str, current: str, new: str) -> None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row or not verify_password(row["password_hash"], current):
                raise ValueError("Current password is incorrect.")
            check_password(new, email=row["email"], name=row["name"])
            now = _dt(utc_now())
            db.execute("UPDATE users SET password_hash=?,must_change_password=0,updated_at=? WHERE id=?",
                       (hash_password(new), now, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self._audit(db, "password_changed", actor=user_id, target=user_id)

    def reset_password(self, user_id: str, *, actor: str) -> str:
        password = temporary_password()
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise ValueError("Account was not found.")
            now = _dt(utc_now())
            db.execute("UPDATE users SET password_hash=?,must_change_password=1,updated_at=? WHERE id=?",
                       (hash_password(password), now, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            db.execute("DELETE FROM login_failures WHERE scope='account' AND value=?", (row["email"],))
            self._audit(db, "password_reset", actor=actor, target=user_id)
        return password

    def set_user(self, user_id: str, *, role: str | None = None, disabled: bool | None = None,
                 actor: str) -> dict:
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise ValueError("Account was not found.")
            next_role = role or row["role"]
            if next_role not in {"admin", "reviewer"}:
                raise ValueError("Role must be admin or reviewer.")
            status = ("disabled" if disabled else "active") if disabled is not None else row["status"]
            if row["role"] == "admin" and row["status"] == "active" and (
                    next_role != "admin" or status != "active"):
                remaining = db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND status='active'").fetchone()[0]
                if remaining <= 1:
                    raise ValueError("Keep at least one active administrator.")
            now = _dt(utc_now())
            db.execute("UPDATE users SET role=?,status=?,updated_at=? WHERE id=?",
                       (next_role, status, now, user_id))
            if status == "disabled":
                db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self._audit(db, "user_updated", actor=actor, target=user_id,
                        detail={"role": next_role, "status": status})
            updated = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return self.public_user(updated)

    def unlock(self, user_id: str, *, actor: str) -> None:
        with self._connect() as db:
            row = db.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise ValueError("Account was not found.")
            db.execute("DELETE FROM login_failures WHERE scope='account' AND value=?", (row["email"],))
            self._audit(db, "user_unlocked", actor=actor, target=user_id)

