"""
Titik Masuk Utama Aplikasi FastAPI (PresensiPintar).
Mengonfigurasi Middleware keamanan berlapis ISO/IEC 27001:2022 (WAF, Rate Limit, CSP, CSRF),
routing static assets, template engine Tailwind CSS, error handler 403/404, dan database lifecycle.
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.auth import router as api_auth_router
from app.api.v1.mobile import router as api_mobile_router
from app.core.config import settings
from app.core.init_db import init_db
from app.core.security_middleware import ISOSecurityMiddleware
from app.routers.web_routes import router as web_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Siklus hidup aplikasi: inisialisasi basis data, kolom audit, dan super admin saat dimulai.
    """
    print(f"[*] Memulai {settings.APP_NAME} v{settings.APP_VERSION}...")
    try:
        await init_db()
        print("[+] Database terinisialisasi dengan sukses (UUIDv7 + Audit Trail ISO 27001).")
    except Exception as e:
        print(f"[-] Gagal menginisialisasi database: {e}")
    yield
    print(f"[*] Menghentikan {settings.APP_NAME}...")


# Inisialisasi Aplikasi FastAPI
app = FastAPI(
    title=settings.APP_NAME,
    description=settings.APP_DESCRIPTION,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    lifespan=lifespan,
    docs_url="/api/docs" if settings.DEBUG else None,
    redoc_url="/api/redoc" if settings.DEBUG else None,
)

# Middleware Keamanan Berlapis (WAF, Rate Limit, CSP, CSRF Cookie, Security Headers)
app.add_middleware(ISOSecurityMiddleware)

# Middleware CORS untuk komunikasi API terpercaya (termasuk Flutter Web debug lokal)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)

# Template engine Jinja2
templates = Jinja2Templates(directory="app/templates")

# Mounting folder Static Files (CSS, JS tervalidasi, dan uploads)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


# Handler Kustom untuk Halaman 404 & 403
@app.exception_handler(StarletteHTTPException)
async def starlette_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """
    Menangani HTTP Exception dari Starlette/FastAPI.
    URL tidak valid -> 404 kustom; akses tidak sah -> 403 kustom.
    """
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    if exc.status_code == 404:
        return templates.TemplateResponse(
            request=request,
            name="error-pages/404.html",
            context={},
            status_code=404,
        )
    if exc.status_code == 403:
        return templates.TemplateResponse(
            request=request,
            name="error-pages/403.html",
            context={"detail": str(exc.detail or "Anda tidak memiliki izin mengakses halaman ini.")},
            status_code=403,
        )
    return HTMLResponse(content=str(exc.detail), status_code=exc.status_code)


@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    """
    Fallback handler untuk error 404 Not Found.
    """
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=404, content={"detail": "Endpoint tidak ditemukan."})
    return templates.TemplateResponse(
        request=request,
        name="error-pages/404.html",
        context={},
        status_code=404,
    )


# Registrasi Router Sah
app.include_router(web_router)
app.include_router(api_auth_router, prefix="/api/v1")
app.include_router(api_mobile_router, prefix="/api/v1")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
    )
