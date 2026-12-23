"""Fossils Studio API. Run: `python -m studio.api.main` or
`uvicorn studio.api.main:app --host 127.0.0.1 --port 8000 --reload`.

DF2: the disbursement routing endpoints under /api/v1 (studio/api/disbursement.py).
DF3: sign-in under /api/v1/auth (studio/api/auth.py). Every /api/v1 endpoint except sign-in needs a token.
Listens on 127.0.0.1 only. CORS allows the UI dev server, http://localhost:5173, and nothing else (the UI
itself calls the API through its dev and preview server's proxy, so it doesn't depend on CORS).
OpenAPI: /docs (and /openapi.json); both are public, and /docs has an Authorize button for the token.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from scripts import settings
from studio.api import auth, disbursement

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
CORS_ORIGINS = ["http://localhost:5173"]

app = FastAPI(
    title="Fossils Studio API",
    version="0.1.0",
    description=("Disbursement routing (procedure DISB-ROUTE-001 v0.1, synthetic): decisions, the rule, its "
                 "tests and the legacy comparison. Sign in first (POST /api/v1/auth/login), then send the "
                 "token as a bearer token. Contract: docs/disbursement/api-contract-v0.md."),
)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type"], allow_credentials=False)
app.include_router(auth.router)
app.include_router(disbursement.router)


def _openapi() -> dict[str, Any]:
    """The default OpenAPI, plus the DisbursementRequest schema that `evaluate` documents by reference."""
    if app.openapi_schema is None:
        from fastapi.openapi.utils import get_openapi

        schema = get_openapi(title=app.title, version=app.version, description=app.description,
                             routes=app.routes)
        schema.setdefault("components", {}).setdefault("schemas", {})["DisbursementRequest"] = (
            disbursement.DisbursementRequest.model_json_schema(ref_template="#/components/schemas/{model}"))
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _openapi  # type: ignore[method-assign]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the Fossils Studio API on 127.0.0.1.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--reload", action="store_true", help="reload on code changes (development)")
    args = ap.parse_args(argv)
    if len(settings.jwt_secret()) < auth.MIN_SECRET_LENGTH:
        print(f"warning: STUDIO_JWT_SECRET is not set (or shorter than {auth.MIN_SECRET_LENGTH} characters) "
              "in .env, so sign-in will answer 503. See .env.example.", file=sys.stderr)
    import uvicorn

    uvicorn.run("studio.api.main:app", host=HOST, port=args.port, reload=args.reload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
