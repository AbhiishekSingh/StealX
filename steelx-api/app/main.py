import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.routers import admin_access, admin_config, admin_market, admin_onboarding, admin_ops, admin_trade, auth, buyer, buyer_addresses, buyer_trade, company, me, signup, stockist, stockist_trade

logging.basicConfig(level=logging.INFO)


def create_app() -> FastAPI:
    s = get_settings()  # raises on unsafe production settings
    app = FastAPI(
        title="Steel Exchange API",
        version="0.1.0",
        docs_url="/api/docs" if s.env != "production" else None,
        openapi_url="/api/openapi.json" if s.env != "production" else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["content-type", "x-csrf-token", "x-client", "authorization"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cache-Control", "no-store")
        if s.cookie_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        return resp

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"detail": {"code": "invalid_input", "message": "Check the highlighted fields.",
                                "fields": [".".join(str(x) for x in e["loc"][1:]) for e in exc.errors()]}},
        )

    @app.get("/api/health")
    def health():
        return {"ok": True}

    app.include_router(auth.router)
    app.include_router(me.router)
    for r in (admin_onboarding.router, admin_access.router, admin_config.router, admin_market.router,
              admin_trade.router, admin_ops.router, admin_ops.public, stockist.router, stockist_trade.router, buyer.router, buyer_addresses.router, buyer_trade.router, company.router, company.admin, signup.router):
        app.include_router(r)
    if s.dev_tools:
        from app.routers import dev

        app.include_router(dev.router)
    return app


app = create_app()
