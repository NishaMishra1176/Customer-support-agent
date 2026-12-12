"""
Reusable authentication dependency for FastAPI routes.
Validates signed JWT tokens and resolves the current authenticated user.
"""

import logging
import secrets
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
import jwt

from app.config import settings
from app.database import get_db
from app.models.user import User
from app.services.auth_service import get_user_by_id
from app.services.security import decode_access_token, hash_password

logger = logging.getLogger(__name__)

# Standard HTTPBearer scheme: shows a single "Value: [token]" input box in Swagger UI
security = HTTPBearer(
    description="Enter JWT Bearer token obtained from POST /api/v1/auth/login",
)


def _resolve_external_service_user(db: Session, payload: dict) -> User:
    """
    Resolves or auto-provisions a shadow local User record for JWT tokens
    issued by Spring Boot's user-policy-service so chat history & uploads persist.
    """
    raw_sub = payload.get("sub")
    email = (payload.get("email") or "").strip().lower()
    if not email:
        fallback_key = str(payload.get("userId") or raw_sub or "member").strip().lower()
        email = fallback_key if "@" in fallback_key else f"{fallback_key}@spring.local"

    user = db.query(User).filter(User.email == email).first()
    if user is not None:
        return user

    display_name = str(raw_sub or email.split("@")[0])[:100]
    shadow_user = User(
        name=display_name,
        email=email,
        password_hash=hash_password(secrets.token_hex(16)),
    )
    db.add(shadow_user)
    db.commit()
    db.refresh(shadow_user)
    logger.info("Auto-provisioned shadow user profile for Spring Boot member '%s'", email)
    return shadow_user


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    """
    FastAPI dependency that extracts, verifies, and decodes the JWT access token,
    and returns the authenticated User instance.

    Raises:
        HTTPException(401): On missing, expired, or invalid token, or deleted user.
    """
    token = credentials.credentials
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        logger.warning("Access rejected: JWT token has expired.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.InvalidTokenError as exc:
        logger.warning("Access rejected: Invalid JWT token - %s", exc)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    request.state.bearer_token = token
    request.state.jwt_claims = payload

    is_external_token = (
        payload.get("iss") == settings.JWT_ISSUER
        or "userId" in payload
        or "roles" in payload
    )
    if is_external_token:
        return _resolve_external_service_user(db, payload)

    user_id_str: str | None = payload.get("sub")
    if not user_id_str:
        logger.warning("Access rejected: JWT payload missing subject claim ('sub').")
        raise credentials_exception

    try:
        user_id = int(user_id_str)
    except (ValueError, TypeError) as exc:
        logger.warning("Access rejected: JWT 'sub' claim is not a valid integer id.")
        raise credentials_exception from exc

    user = get_user_by_id(db, user_id=user_id)
    if user is None:
        logger.warning("Access rejected: User ID %s not found in database.", user_id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account no longer exists.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user
