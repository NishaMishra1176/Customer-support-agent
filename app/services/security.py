"""
Cryptographic security utilities for password hashing and JWT token management.
"""

from datetime import datetime, timedelta, timezone
import base64
from typing import Any
import bcrypt
import jwt

from app.config import settings


def hash_password(password: str) -> str:
    """
    Hashes a plaintext password using bcrypt with a generated salt.
    Never stores or logs plaintext passwords.
    """
    password_bytes = password.encode("utf-8")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verifies a plaintext password against a stored bcrypt password hash.
    Returns True if matched, False otherwise.
    """
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8"),
        )
    except Exception:
        return False


def create_access_token(
    subject: str | int,
    extra_claims: dict[str, Any] | None = None,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """
    Generates a signed JWT access token.
    Uses JWT_SECRET_KEY and JWT_ALGORITHM loaded from configuration / .env.

    Returns:
        tuple[str, int]: (token_string, expires_in_seconds)
    """
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
        expires_in = int(expires_delta.total_seconds())
    else:
        expires_minutes = settings.ACCESS_TOKEN_EXPIRE_MINUTES
        expire = now + timedelta(minutes=expires_minutes)
        expires_in = expires_minutes * 60

    payload: dict[str, Any] = {
        "sub": str(subject),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }

    if extra_claims:
        payload.update(extra_claims)

    encoded_jwt = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    return encoded_jwt, expires_in


def _get_candidate_keys() -> list[bytes | str]:
    """
    Returns candidate HMAC keys matching both Spring Boot's JwtTokenProvider
    (Base64 decode first, padded to 32 bytes) and raw UTF-8 secret strings.
    """
    secret = settings.JWT_SECRET_KEY
    keys: list[bytes | str] = []

    try:
        decoded = base64.b64decode(secret, validate=True)
        if decoded:
            if len(decoded) < 32:
                decoded = decoded.ljust(32, b"\x00")
            keys.append(decoded)
    except Exception:
        pass

    keys.append(secret)
    return keys


def decode_access_token(token: str) -> dict[str, Any]:
    """
    Decodes and validates a signed JWT access token.
    Supports HS256, HS384, and HS512 tokens signed by FastAPI or Spring Boot
    (jjwt automatically picks HS384 for 48-byte Base64-decoded keys).

    Raises:
        jwt.ExpiredSignatureError: If the token has expired.
        jwt.InvalidTokenError: If the token signature is invalid or malformed.
    """
    allowed_algs = list(dict.fromkeys([settings.JWT_ALGORITHM, "HS256", "HS384", "HS512"]))
    last_exc: Exception | None = None
    for key in _get_candidate_keys():
        try:
            return jwt.decode(
                token,
                key,
                algorithms=allowed_algs,
            )
        except jwt.ExpiredSignatureError:
            raise
        except jwt.InvalidTokenError as exc:
            last_exc = exc

    if last_exc is not None:
        raise last_exc
    raise jwt.InvalidTokenError("Token validation failed.")
