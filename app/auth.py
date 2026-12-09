import hashlib
import os
import re
import secrets
import time
from collections import defaultdict, deque
from threading import Lock

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

SESSION_COOKIE = "legal_session"
CSRF_COOKIE = "legal_csrf"
SESSION_TTL_SECONDS = 60 * 60 * 12
APP_ENV = os.getenv("APP_ENV", "development").lower()
COOKIE_SECURE = os.getenv(
    "COOKIE_SECURE",
    "true" if APP_ENV == "production" else "false",
).lower() in {"1", "true", "yes", "on"}

_password_hasher = PasswordHasher()
_dummy_password_hash = _password_hasher.hash("invalid-account-" + secrets.token_urlsafe(32))
_EMAIL_PATTERN = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,189}\.[^\s@]{2,63}$")


def normalize_email(email: str) -> str:
    return email.strip().casefold()


def is_valid_email(email: str) -> bool:
    return len(email) <= 254 and _EMAIL_PATTERN.fullmatch(email) is not None


def is_valid_registration_password(password: str) -> bool:
    return 12 <= len(password) <= 128


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    stored_hash = password_hash or _dummy_password_hash
    try:
        return _password_hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_hash_needs_rehash(password_hash: str) -> bool:
    try:
        return _password_hasher.check_needs_rehash(password_hash)
    except (VerificationError, InvalidHashError):
        return True


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def csrf_token_for_session(token: str) -> str:
    # The raw cookie is HttpOnly. This derived synchronizer token is safe to
    # return to same-origin JavaScript and cannot be used to authenticate.
    return hash_session_token(token)


class LoginRateLimiter:
    """Small in-process limit: five failures per identity and twenty per IP per 15 minutes."""

    def __init__(self, limit: int = 5, ip_limit: int = 20, window_seconds: int = 900):
        self.limit = limit
        self.ip_limit = ip_limit
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _keys(self, ip_address: str, email: str) -> tuple[str, str]:
        return f"ip:{ip_address}", f"identity:{ip_address}:{email}"

    def retry_after(self, ip_address: str, email: str) -> int:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        ip_key, identity_key = self._keys(ip_address, email)
        with self._lock:
            for key in list(self._attempts):
                attempts = self._attempts[key]
                while attempts and attempts[0] <= cutoff:
                    attempts.popleft()
                if not attempts:
                    del self._attempts[key]
            retry_values = []
            for key, limit in ((ip_key, self.ip_limit), (identity_key, self.limit)):
                attempts = self._attempts.get(key, ())
                if len(attempts) >= limit:
                    retry_values.append(max(1, int(attempts[0] + self.window_seconds - now)))
            return max(retry_values, default=0)

    def record_failure(self, ip_address: str, email: str) -> None:
        now = time.monotonic()
        ip_key, identity_key = self._keys(ip_address, email)
        with self._lock:
            self._attempts[ip_key].append(now)
            self._attempts[identity_key].append(now)

    def clear_identity(self, ip_address: str, email: str) -> None:
        _ip_key, identity_key = self._keys(ip_address, email)
        with self._lock:
            self._attempts.pop(identity_key, None)


login_rate_limiter = LoginRateLimiter()
