"""Supabase JWT verification helpers and FastAPI auth dependencies."""

from dataclasses import dataclass
from functools import lru_cache
import uuid

from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt import PyJWKClient

from app.core.config import Settings, get_settings

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Verified user identity extracted from a Supabase Auth JWT."""

    id: uuid.UUID
    email: str
    display_name: str


@lru_cache(maxsize=4)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    """Cache JWKS client per Supabase project URL."""
    return PyJWKClient(jwks_url, cache_keys=True)


def _extract_display_name(payload: dict[str, object], email: str) -> str:
    user_meta = payload.get("user_metadata")
    if isinstance(user_meta, dict):
        for key in ("display_name", "full_name", "name"):
            val = user_meta.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    if email and "@" in email:
        return email.split("@", 1)[0]
    return "Collaborator"


def decode_supabase_jwt(token: str, settings: Settings) -> AuthenticatedUser:
    """Verify and decode a Supabase JWT using HS256 secret or project JWKS."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
        )

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed authentication token",
        ) from exc

    alg = str(header.get("alg", ""))
    decode_options = {"verify_aud": False}

    try:
        if alg.startswith("HS"):
            if not settings.supabase_jwt_secret:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="SUPABASE_JWT_SECRET is not configured",
                )
            payload = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=[alg],
                options=decode_options,
            )
        elif alg in {"RS256", "ES256"}:
            if not settings.supabase_url:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="SUPABASE_URL is not configured for JWKS verification",
                )
            jwks_url = f"{settings.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
            signing_key = _get_jwk_client(jwks_url).get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=[alg],
                options=decode_options,
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unsupported token signing algorithm",
            )
    except HTTPException:
        raise
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc

    sub = payload.get("sub")
    if not isinstance(sub, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing subject claim",
        )

    try:
        user_id = uuid.UUID(sub)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user subject identifier",
        ) from exc

    email_raw = payload.get("email")
    email = email_raw.strip().lower() if isinstance(email_raw, str) else ""
    display_name = _extract_display_name(payload, email)
    return AuthenticatedUser(id=user_id, email=email, display_name=display_name)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUser:
    """FastAPI dependency validating Bearer JWT from the Authorization header."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer authentication token",
        )
    return decode_supabase_jwt(credentials.credentials, settings)


async def verify_ws_token(
    token: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedUser | None:
    """Validate a WebSocket query token, returning None instead of raising for clean WS close."""
    if not token:
        return None
    try:
        return decode_supabase_jwt(token, settings)
    except HTTPException:
        return None
