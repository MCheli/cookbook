"""Password hashing, API key hashing and JWT helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import bcrypt
import jwt

from app.config import BCRYPT_MAX_PASSWORD_BYTES, settings

# bcrypt only, called directly (passlib 1.7 can't load bcrypt >= 4.1). Hashes written by passlib
# are plain "$2b$" (or older "$2a$") bcrypt strings, so they verify unchanged.
#
# bcrypt reads at most 72 bytes and bcrypt 5 raises on longer input instead of truncating it.
# A new password over the limit is refused with a clear error; checking one is a plain non-match.


def hash_password(password: str) -> str:
    secret = password.encode()
    if len(secret) > BCRYPT_MAX_PASSWORD_BYTES:
        raise ValueError(f"Password is longer than {BCRYPT_MAX_PASSWORD_BYTES} bytes.")
    return bcrypt.hashpw(secret, bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    if not hashed:
        return False
    secret = password.encode()
    if len(secret) > BCRYPT_MAX_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(secret, hashed.encode())
    except ValueError:
        # Malformed hash, etc.
        return False


# --- API keys ----------------------------------------------------------------------------------
#
# An API key is a 256-bit random token (ApiKey.generate_key) that agents send as X-API-Key. It is
# stored the way a password is: PBKDF2-HMAC-SHA256 with a random per-key salt, the server pepper
# (COOKBOOK_API_KEY_PEPPER) mixed into the salt, in a self-describing "$pbkdf2-sha256$<iterations>$
# <salt>$<hash>" string. Rows written before this scheme hold the hex HMAC-SHA256 of the key under
# the pepper; verify_api_key still accepts those and asks for a rehash, which happens on first use.
#
# The iteration count is a trade-off: the token already has 256 bits of entropy, so the stretch
# buys little, while every API request pays for it (about 10 ms here, in a worker thread).

API_KEY_HASH_SCHEME = "pbkdf2-sha256"
API_KEY_HASH_ITERATIONS = 100_000
_API_KEY_SALT_BYTES = 16


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _pepper() -> bytes:
    return settings.API_KEY_PEPPER.encode()


def _stretch(raw: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", raw.encode(), salt + _pepper(), iterations)


def hash_api_key(raw: str) -> str:
    """The string to store for a new API key (a fresh random salt each time)."""
    salt = secrets.token_bytes(_API_KEY_SALT_BYTES)
    digest = _stretch(raw, salt, API_KEY_HASH_ITERATIONS)
    return f"${API_KEY_HASH_SCHEME}${API_KEY_HASH_ITERATIONS}${_b64(salt)}${_b64(digest)}"


def _legacy_api_key_hash(raw: str) -> str:
    """Rows from before the salted scheme (2026-12). Remove once every api_keys.key_hash starts
    with "$": each key is rewritten the current way the first time it is used."""
    return hmac.new(_pepper(), raw.encode(), hashlib.sha256).hexdigest()


def verify_api_key(raw: str, stored: str) -> tuple[bool, bool]:
    """(matches, needs_rehash). needs_rehash is True for a legacy row or an old iteration count."""
    if stored.startswith(f"${API_KEY_HASH_SCHEME}$"):
        try:
            _, _scheme, iterations_text, salt_text, digest_text = stored.split("$")
            iterations = int(iterations_text)
            salt = _unb64(salt_text)
        except ValueError:
            return False, False
        digest = _stretch(raw, salt, iterations)
        matches = hmac.compare_digest(_b64(digest).encode(), digest_text.encode())
        return matches, iterations != API_KEY_HASH_ITERATIONS
    return hmac.compare_digest(_legacy_api_key_hash(raw).encode(), stored.encode()), True


@dataclass(frozen=True)
class SessionToken:
    user_id: UUID
    issued_at: int
    expires_at: int
    auth_time: int  # when the user signed in; refreshes keep it


def _expiry(now: int, auth_time: int) -> int:
    return min(
        now + int(timedelta(days=settings.JWT_EXPIRE_DAYS).total_seconds()),
        auth_time + int(timedelta(days=settings.JWT_MAX_SESSION_DAYS).total_seconds()),
    )


def create_access_token(user_id: UUID, auth_time: int | None = None) -> str:
    now = int(datetime.now(UTC).timestamp())
    auth_time = now if auth_time is None else auth_time
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": _expiry(now, auth_time),
        "auth_time": auth_time,
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_session_token(token: str) -> SessionToken | None:
    """Return the token's claims, or None if invalid/expired."""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        issued_at = int(payload["iat"])
        return SessionToken(
            user_id=UUID(payload["sub"]),
            issued_at=issued_at,
            expires_at=int(payload["exp"]),
            # Tokens from before auth_time existed: treat the issue time as the sign-in time.
            auth_time=int(payload.get("auth_time", issued_at)),
        )
    except (jwt.PyJWTError, ValueError, KeyError, TypeError):
        return None


def decode_access_token(token: str) -> UUID | None:
    """Return the user_id encoded in the token, or None if invalid/expired."""
    session = decode_session_token(token)
    return session.user_id if session else None


def refreshed_access_token(session: SessionToken) -> str | None:
    """Return a renewed token for this session, or None if it isn't due or can't be extended."""
    now = int(datetime.now(UTC).timestamp())
    refresh_after = int(timedelta(hours=settings.JWT_REFRESH_AFTER_HOURS).total_seconds())
    if now - session.issued_at < refresh_after:
        return None
    if _expiry(now, session.auth_time) <= session.expires_at:
        return None  # already at the session's hard limit
    return create_access_token(session.user_id, auth_time=session.auth_time)
