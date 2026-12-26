"""Administrator login. Passwords are compared in constant time and sessions expire."""

from __future__ import annotations

import hmac
import secrets
import threading
import time

from .config import PROJECT_ROOT, Settings
from .errors import NotAuthorised

MAX_FAILURES, LOCK_SECONDS = 5, 60


class AdminAuth:
    def __init__(self, settings: Settings):
        self._password = settings.admin_password
        self._lifetime = settings.session_minutes * 60
        self._sessions: dict[str, float] = {}
        self._failures: list[float] = []
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._password)

    def login(self, password: str) -> str:
        if not self.configured:
            raise NotAuthorised("No administrator password is set. Run: python -m arthanetra init")
        with self._lock:
            now = time.monotonic()
            self._failures = [t for t in self._failures if now - t < LOCK_SECONDS]
            if len(self._failures) >= MAX_FAILURES:
                raise NotAuthorised("Too many wrong passwords. Wait one minute and try again.")
            if not hmac.compare_digest(password.encode(), self._password.encode()):
                self._failures.append(now)
                raise NotAuthorised("That password is not correct.")
            token = secrets.token_urlsafe(32)
            self._sessions[token] = now + self._lifetime
            return token

    def check(self, token: str | None) -> None:
        with self._lock:
            expires = self._sessions.get(token or "", 0.0)
            if expires < time.monotonic():
                self._sessions.pop(token or "", None)
                raise NotAuthorised("Please sign in as an administrator.")

    def logout(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)


def ensure_password(settings: Settings) -> str | None:
    """Create a random password in .env on first run. Returns it if it is new."""
    if settings.admin_password:
        return None
    password = secrets.token_urlsafe(12)
    path = PROJECT_ROOT / ".env"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    path.write_text(existing + f"ARTHANETRA_ADMIN_PASSWORD={password}\n", encoding="utf-8")
    path.chmod(0o600)
    settings.admin_password = password
    return password
