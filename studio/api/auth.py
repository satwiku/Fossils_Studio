"""Fossils Studio sign-in (DF3, DECISIONS D65): mock users, a 24-hour token, a manual refresh.

- `GET  /api/v1/auth/login`: who can sign in (the mock users in config/users.yaml). Public, like the
  sign-in itself: the sign-in screen needs it before there is a token. No passwords (demo only).
- `POST /api/v1/auth/login` `{"username": "runner1"}`: a signed token that lasts 24 hours.
- `GET  /api/v1/auth/me`: the signed-in user and when the session ends.
- `POST /api/v1/auth/refresh`: a fresh 24-hour token for a session that hasn't ended yet.

Every other /api/v1 endpoint depends on `require_user` and answers 401 without a valid token.

The token is a JWT (RFC 7519) signed with HMAC-SHA256, built here with the standard library (hmac,
hashlib, base64), so no new dependency. The checks are strict: the header must be exactly
`{"alg": "HS256", "typ": "JWT"}` (so `alg: none` and other algorithms are refused), the signature is
compared in constant time, and `iss`, `iat`, `exp` and `sub` are all required. The user's name and role
are read from config/users.yaml on every request, never trusted from the token.

The secret is `STUDIO_JWT_SECRET` in `.env` (at least 32 characters). Without it, sign-in and every
protected endpoint answer 503 with a message saying so. The secret is never logged or returned.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from scripts import settings

TOKEN_HOURS = 24
TOKEN_SECONDS = TOKEN_HOURS * 3600
ISSUER = "fossils-studio"
MIN_SECRET_LENGTH = 32
CLOCK_SKEW_SECONDS = 60
HEADER: dict[str, str] = {"alg": "HS256", "typ": "JWT"}
ROLE_LABELS: dict[str, str] = {"runner": "Runner", "sme": "SME Reviewer", "general": "General"}
_B64URL = re.compile(r"[A-Za-z0-9_-]+")

router = APIRouter(prefix="/api/v1/auth", tags=["sign-in"])
bearer = HTTPBearer(auto_error=False, description="The access_token from POST /api/v1/auth/login")


class AuthNotConfigured(RuntimeError):
    """STUDIO_JWT_SECRET is missing or too short."""


class InvalidToken(ValueError):
    """The token is malformed, wrongly signed, expired, or names no known user."""


# ---------------------------------------------------------------- tokens

def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(part: str) -> bytes:
    if not _B64URL.fullmatch(part):
        raise InvalidToken("malformed token")
    try:
        return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    except (binascii.Error, ValueError):
        raise InvalidToken("malformed token") from None


def _secret() -> bytes:
    secret = settings.jwt_secret()
    if len(secret) < MIN_SECRET_LENGTH:
        raise AuthNotConfigured(
            f"Sign-in is not set up: STUDIO_JWT_SECRET in .env must be at least {MIN_SECRET_LENGTH} "
            "characters (see .env.example).")
    return secret.encode("utf-8")


def _sign(signing_input: bytes) -> str:
    return _b64url(hmac.new(_secret(), signing_input, hashlib.sha256).digest())


def _compact(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def issue_token(username: str, now: int | None = None) -> tuple[str, int]:
    """A signed token for `username` and its expiry (Unix seconds). The user must exist."""
    user = find_user(username)
    if user is None:
        raise InvalidToken(f"unknown user {username!r}")
    iat = int(time.time()) if now is None else now
    exp = iat + TOKEN_SECONDS
    claims = {"iss": ISSUER, "sub": user["username"], "role": user["role"], "iat": iat, "exp": exp}
    signing_input = f"{_b64url(_compact(HEADER))}.{_b64url(_compact(claims))}"
    return f"{signing_input}.{_sign(signing_input.encode('ascii'))}", exp


def verify_token(token: str, now: int | None = None) -> dict[str, Any]:
    """The token's claims, or InvalidToken saying why not. Raises AuthNotConfigured without a secret."""
    secret_check = _secret()  # first: a missing secret is a server problem, not the caller's
    parts = token.split(".")
    if len(parts) != 3:
        raise InvalidToken("malformed token")
    header_b64, payload_b64, signature = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
    except ValueError:  # bad JSON or UTF-8, or an integer too long to read (InvalidToken is one too)
        raise InvalidToken("malformed token") from None
    if header != HEADER:
        raise InvalidToken("unsupported token type or algorithm")
    expected = _b64url(hmac.new(secret_check, f"{header_b64}.{payload_b64}".encode("ascii"),
                                hashlib.sha256).digest())
    # compare_digest raises TypeError on non-ASCII text, so check the characters first (D70)
    if not _B64URL.fullmatch(signature) or not hmac.compare_digest(expected, signature):
        raise InvalidToken("bad signature")
    if not isinstance(claims, dict) or claims.get("iss") != ISSUER:
        raise InvalidToken("not a Fossils Studio token")
    iat, exp = claims.get("iat"), claims.get("exp")
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (iat, exp)):
        raise InvalidToken("malformed token")
    current = int(time.time()) if now is None else now
    if iat > current + CLOCK_SKEW_SECONDS:
        raise InvalidToken("token issued in the future")
    if current >= exp:
        raise InvalidToken("expired")
    if not isinstance(claims.get("sub"), str) or find_user(claims["sub"]) is None:
        raise InvalidToken("unknown user")
    return claims


# ---------------------------------------------------------------- users

def find_user(username: str) -> dict[str, Any] | None:
    for user in settings.load_users():
        if user.get("username") == username:
            return user
    return None


def public_user(user: dict[str, Any]) -> dict[str, str]:
    role = str(user["role"])
    return {"username": str(user["username"]), "display": str(user["display"]), "role": role,
            "role_label": ROLE_LABELS.get(role, role)}


def iso_utc(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class SignedIn:
    user: dict[str, str]
    expires_at: int


def require_user(credentials: HTTPAuthorizationCredentials | None = Security(bearer)) -> SignedIn:
    """FastAPI dependency: the signed-in user, or 401 (no or bad token) / 503 (sign-in not set up)."""
    challenge = {"WWW-Authenticate": "Bearer"}
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Sign in first: this needs a session token.",
                            headers=challenge)
    try:
        claims = verify_token(credentials.credentials)
    except AuthNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except InvalidToken as exc:
        detail = ("Your session has ended. Sign in again." if str(exc) == "expired"
                  else f"Your session is not valid ({exc}). Sign in again.")
        raise HTTPException(status_code=401, detail=detail, headers=challenge) from None
    user = find_user(claims["sub"])
    assert user is not None  # verify_token checked it
    return SignedIn(user=public_user(user), expires_at=claims["exp"])


# ---------------------------------------------------------------- schemas and endpoints

class User(BaseModel):
    username: str
    display: str
    role: str
    role_label: str = Field(description="The role in plain words: Runner, SME Reviewer or General")


class SignInOptions(BaseModel):
    users: list[User]


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"username": "runner1"}]})
    username: str = Field(min_length=1, description="One of the usernames from GET /api/v1/auth/login")


class Session(BaseModel):
    access_token: str = Field(description="Send as `Authorization: Bearer <token>` on every other call")
    token_type: Literal["bearer"]
    expires_at: str = Field(description="UTC, ISO 8601; 24 hours after sign-in or the last refresh")
    user: User


class Me(BaseModel):
    user: User
    expires_at: str


def _session(username: str) -> dict[str, Any]:
    try:
        token, exp = issue_token(username)
    except AuthNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except InvalidToken:
        raise HTTPException(status_code=401, detail=f"Unknown user {username!r}.",
                            headers={"WWW-Authenticate": "Bearer"}) from None
    user = find_user(username)
    assert user is not None
    return {"access_token": token, "token_type": "bearer", "expires_at": iso_utc(exp),
            "user": public_user(user)}


@router.get("/login", response_model=SignInOptions, summary="Who can sign in (public; mock users)")
def sign_in_options() -> Any:
    return {"users": [public_user(u) for u in settings.load_users()]}


@router.post("/login", response_model=Session, summary="Sign in as a mock user (no password); 24-hour token",
             responses={401: {"description": "Unknown user"}, 503: {"description": "Sign-in not set up"}})
def login(body: LoginRequest) -> Any:
    return _session(body.username)


@router.get("/me", response_model=Me, summary="The signed-in user and when the session ends")
def me(signed_in: SignedIn = Security(require_user)) -> Any:
    return {"user": signed_in.user, "expires_at": iso_utc(signed_in.expires_at)}


@router.post("/refresh", response_model=Session,
             summary="A fresh 24-hour token, for a session that hasn't ended yet")
def refresh(signed_in: SignedIn = Security(require_user)) -> Any:
    return _session(signed_in.user["username"])
