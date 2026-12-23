"""DF3: Fossils Studio sign-in (studio/api/auth.py): mock users, 24-hour JWT, refresh, protected endpoints."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scripts import settings
from studio.api import auth
from studio.api import main as api_main

SECRET = "test-secret-for-pytest-only-0123456789abcdef"
LOGIN = "/api/v1/auth/login"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("STUDIO_JWT_SECRET", SECRET)
    return TestClient(api_main.app)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def b64(obj: Any) -> str:
    raw = obj if isinstance(obj, bytes) else json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def forge(header: dict[str, Any], claims: dict[str, Any], secret: str = SECRET) -> str:
    signing_input = f"{b64(header)}.{b64(claims)}"
    sig = hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{b64(sig)}"


def claims_for(username: str = "runner1", **changes: Any) -> dict[str, Any]:
    now = int(time.time())
    return {"iss": "fossils-studio", "sub": username, "role": "runner", "iat": now, "exp": now + 3600,
            **changes}


# ---------------------------------------------------------------- sign-in

def test_sign_in_options_are_public_and_come_from_config(client: TestClient) -> None:
    r = client.get(LOGIN)
    assert r.status_code == 200
    users = r.json()["users"]
    assert [u["username"] for u in users] == [u["username"] for u in settings.load_users()]
    assert [u["role_label"] for u in users] == ["Runner", "SME Reviewer", "General"]
    assert all(set(u) == {"username", "display", "role", "role_label"} for u in users)


@pytest.mark.parametrize("username", ["runner1", "sme1", "viewer1"])
def test_login_gives_a_24_hour_token(client: TestClient, username: str) -> None:
    before = int(time.time())
    r = client.post(LOGIN, json={"username": username})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["user"]["username"] == username
    claims = auth.verify_token(body["access_token"])
    assert claims["sub"] == username and claims["exp"] - claims["iat"] == 24 * 3600
    assert before <= claims["iat"] <= int(time.time())
    assert body["expires_at"] == datetime.fromtimestamp(claims["exp"], UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    me = client.get("/api/v1/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200 and me.json() == {"user": body["user"], "expires_at": body["expires_at"]}


def test_token_header_is_hs256_jwt(client: TestClient) -> None:
    token = client.post(LOGIN, json={"username": "sme1"}).json()["access_token"]
    header = json.loads(base64.urlsafe_b64decode(token.split(".")[0] + "=="))
    assert header == {"alg": "HS256", "typ": "JWT"}


@pytest.mark.parametrize(("body", "status"), [
    ({"username": "nobody"}, 401),
    ({"username": ""}, 422),
    ({}, 422),
    ({"username": "runner1", "password": "x"}, 422),
])
def test_bad_sign_in(client: TestClient, body: dict, status: int) -> None:
    assert client.post(LOGIN, json=body).status_code == status


def test_refresh_gives_a_fresh_token_for_the_same_user(client: TestClient) -> None:
    old, _ = auth.issue_token("runner1", now=int(time.time()) - 3600)
    r = client.post("/api/v1/auth/refresh", headers=bearer(old))
    assert r.status_code == 200
    new = r.json()["access_token"]
    assert new != old and r.json()["user"]["username"] == "runner1"
    assert auth.verify_token(new)["exp"] > auth.verify_token(old)["exp"]


# ---------------------------------------------------------------- every endpoint except sign-in needs a token

def _protected_operations(client: TestClient) -> list[tuple[str, str]]:
    paths = client.get("/openapi.json").json()["paths"]
    return sorted((m.upper(), p) for p, ms in paths.items() for m in ms if p != LOGIN)


def test_every_api_endpoint_except_sign_in_needs_a_token(client: TestClient) -> None:
    ops = _protected_operations(client)
    assert ("POST", "/api/v1/decisions/disbursement-routing/evaluate") in ops and len(ops) >= 7
    for method, path in ops:
        r = client.request(method, path, json={})
        assert r.status_code == 401, (method, path)
        assert r.headers["www-authenticate"] == "Bearer" and "Sign in" in r.json()["detail"]
    token = client.post(LOGIN, json={"username": "viewer1"}).json()["access_token"]
    for method, path in ops:
        assert client.request(method, path, headers=bearer(token), json={}).status_code != 401, (method, path)


def test_the_openapi_marks_protected_endpoints(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    for method, path in _protected_operations(client):
        assert spec["paths"][path][method.lower()].get("security") == [{"HTTPBearer": []}], (method, path)
    assert "security" not in spec["paths"][LOGIN]["post"] and "security" not in spec["paths"][LOGIN]["get"]


# ---------------------------------------------------------------- bad tokens

def _rules_with(client: TestClient, token: str) -> Any:
    return client.get("/api/v1/rules", headers=bearer(token))


def test_expired_token_is_refused_and_cannot_be_refreshed(client: TestClient) -> None:
    token, _ = auth.issue_token("runner1", now=int(time.time()) - 24 * 3600 - 1)
    r = _rules_with(client, token)
    assert r.status_code == 401 and r.json()["detail"] == "Your session has ended. Sign in again."
    assert client.post("/api/v1/auth/refresh", headers=bearer(token)).status_code == 401


@pytest.mark.parametrize("token", [
    "not-a-token",
    "a.b",
    "a.b.c",
    "!!!.???.***",
    forge({"alg": "none", "typ": "JWT"}, claims_for()).rsplit(".", 1)[0] + ".",
    forge({"alg": "HS512", "typ": "JWT"}, claims_for()),
    forge({"alg": "HS256", "typ": "JWT"}, claims_for(), secret="another-secret-0123456789abcdef012345"),
    forge({"alg": "HS256", "typ": "JWT"}, claims_for(iss="someone-else")),
    forge({"alg": "HS256", "typ": "JWT"}, claims_for("intruder")),
    forge({"alg": "HS256", "typ": "JWT"}, claims_for(exp="tomorrow")),
    forge({"alg": "HS256", "typ": "JWT"}, claims_for(iat=int(time.time()) + 3600)),
    forge({"alg": "HS256", "typ": "JWT"}, {k: v for k, v in claims_for().items() if k != "exp"}),
])
def test_bad_tokens_are_refused(client: TestClient, token: str) -> None:
    r = _rules_with(client, token)
    assert r.status_code == 401 and "Sign in again" in r.json()["detail"]


HS256 = {"alg": "HS256", "typ": "JWT"}
SIGNED_PART = forge(HS256, claims_for()).rsplit(".", 1)[0]
LONG_INTEGER_IAT = b64(b'{"iat": ' + b"9" * 5000 + b"}")
LONG_INTEGER_ALG = b64(b'{"alg": ' + b"9" * 5000 + b"}")


@pytest.mark.parametrize("raw", [
    SIGNED_PART + ".\xe9",                                    # non-ASCII signature
    SIGNED_PART + ".sig\xe9nature",
    f"{b64(HS256)}.{LONG_INTEGER_IAT}.sig",                   # integer too long to read
    f"{LONG_INTEGER_ALG}.{b64(claims_for())}.sig",
])
def test_malformed_tokens_are_401_not_a_server_error(client: TestClient, raw: str) -> None:
    """These used to raise inside verify_token (TypeError from compare_digest, ValueError from
    json.loads) and give a 500 (D70). The header is sent as Latin-1 bytes, as a browser could."""
    r = client.get("/api/v1/rules", headers={"Authorization": b"Bearer " + raw.encode("latin-1")})
    assert r.status_code == 401 and "Sign in again" in r.json()["detail"]
    with pytest.raises(auth.InvalidToken):
        auth.verify_token(raw)


def test_tampered_payload_is_refused(client: TestClient) -> None:
    token = client.post(LOGIN, json={"username": "viewer1"}).json()["access_token"]
    head, _, sig = token.split(".")
    tampered = f"{head}.{b64(claims_for('runner1'))}.{sig}"
    assert _rules_with(client, tampered).status_code == 401


def test_user_and_role_come_from_config_not_from_the_token(client: TestClient) -> None:
    token = forge({"alg": "HS256", "typ": "JWT"}, claims_for("viewer1", role="admin"))
    me = client.get("/api/v1/auth/me", headers=bearer(token)).json()
    assert me["user"]["role"] == "general" and me["user"]["role_label"] == "General"


def test_a_user_removed_from_config_loses_access(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    token = client.post(LOGIN, json={"username": "runner1"}).json()["access_token"]
    users = [u for u in settings.load_users() if u["username"] != "runner1"]
    monkeypatch.setattr(settings, "load_users", lambda: users)
    assert _rules_with(client, token).status_code == 401


# ---------------------------------------------------------------- the secret

@pytest.mark.parametrize("secret", ["", "too-short"])
def test_without_a_proper_secret_sign_in_is_503(client: TestClient, monkeypatch: pytest.MonkeyPatch,
                                                secret: str) -> None:
    token = client.post(LOGIN, json={"username": "runner1"}).json()["access_token"]
    monkeypatch.setenv("STUDIO_JWT_SECRET", secret)
    r = client.post(LOGIN, json={"username": "runner1"})
    assert r.status_code == 503 and "STUDIO_JWT_SECRET" in r.json()["detail"]
    assert _rules_with(client, token).status_code == 503


def test_the_secret_is_never_shown(client: TestClient) -> None:
    assert settings.summary()["STUDIO_JWT_SECRET"] == "set"
    body = client.post(LOGIN, json={"username": "runner1"}).text
    assert SECRET not in body and SECRET not in client.get("/openapi.json").text


def test_env_example_documents_the_secret() -> None:
    text = (settings.REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "STUDIO_JWT_SECRET=" in text
