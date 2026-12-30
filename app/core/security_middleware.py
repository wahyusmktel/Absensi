"""
Middleware Keamanan Berlapis Standar ISO/IEC 27001:2022 & OWASP ASVS:
1. WAF (Web Application Firewall): Memblokir URL liar, path traversal, XSS, SQLi, dan skrip berbahaya.
2. Rate Limiter & Anti-Spam: Mencegah brute-force login dan spam request per IP.
3. Security Headers & CSP ketat: Anti-Clickjacking, Anti-MIME Sniffing, dan allowlist skrip sah.
4. CSRF Cookie Management: Memastikan setiap sesi browser memiliki signed CSRF cookie.
"""

import re
import time
from collections import defaultdict, deque
from typing import Deque, Dict
from urllib.parse import unquote
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.audit_context import set_actor_id
from app.core.csrf import (
    CSRF_COOKIE_NAME,
    clear_flash_toast,
    generate_csrf_token,
    read_flash_toast,
)
from app.services.audit_service import AuditService

# Pola URL / Query berbahaya (Anti-URL Liar, Path Traversal, XSS, SQLi, Probe Scanner)
_WAF_PATTERNS = re.compile(
    r"(\.\./|\.\.\\|%2e%2e|%252e|\x00|"
    r"<\s*script|javascript\s*:|vbscript\s*:|onerror\s*=|onload\s*=|"
    r"union\s+select|select\s+.*\s+from|drop\s+table|insert\s+into\s+|"
    r"'\s*or\s*'1'\s*=\s*'1|\"\s*or\s*\"1\"\s*=\s*\"1|"
    r"wp-admin|wp-login|wp-content|xmlrpc\.php|phpmyadmin|\.env|\.git/|/etc/passwd|cmd\.exe|powershell\.exe|"
    r"\.php($|\?)|\.asp($|\?)|\.aspx($|\?)|\.jsp($|\?)|eval\s*\(|document\.cookie)",
    re.IGNORECASE,
)

# Content-Security-Policy ketat: hanya izinkan skrip & aset dari domain terdaftar
_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com https://unpkg.com; "
    "font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://*.tile.openstreetmap.org https://unpkg.com; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self';"
)


class ISOSecurityMiddleware(BaseHTTPMiddleware):
    """
    Middleware keamanan berlapis yang memeriksa setiap request masuk sebelum mencapai router.
    """

    def __init__(self, app):
        super().__init__(app)
        # Penyimpanan sliding window rate limit di memori: {bucket_key: deque[timestamps]}
        self._rate_buckets: Dict[str, Deque[float]] = defaultdict(deque)

    def _get_client_ip(self, request: Request) -> str:
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _check_rate_limit(self, ip: str, path: str, method: str) -> bool:
        """
        Rate limiter sliding window 60 detik:
        - Auth POST (/login, /register, /api/v1/auth/login): maks 30 req/menit per IP
        - Mutasi POST/PUT/DELETE lainnya: maks 120 req/menit per IP
        - Request GET umum: maks 400 req/menit per IP
        """
        if path.startswith("/static/"):
            return True

        now = time.monotonic()
        window = 60.0

        if method == "POST" and path in ("/login", "/register", "/api/v1/auth/login", "/api/v1/auth/register"):
            bucket_name = f"auth:{ip}"
            limit = 30
        elif method in ("POST", "PUT", "DELETE", "PATCH"):
            bucket_name = f"mut:{ip}"
            limit = 120
        else:
            bucket_name = f"get:{ip}"
            limit = 400

        dq = self._rate_buckets[bucket_name]
        while dq and (now - dq[0]) > window:
            dq.popleft()

        if len(dq) >= limit:
            return False

        dq.append(now)
        return True

    async def dispatch(self, request: Request, call_next):
        raw_path = request.url.path or "/"
        raw_query = request.url.query or ""
        decoded_target = unquote(f"{raw_path}?{raw_query}") if raw_query else unquote(raw_path)
        client_ip = self._get_client_ip(request)

        # 1. WAF Check: Blokir URL liar, path traversal, XSS, SQLi, dan probe berbahaya
        if _WAF_PATTERNS.search(decoded_target):
            await AuditService.log_event(
                None,
                action="WAF_BLOCK",
                resource_type="security",
                request=request,
                status_code=403,
                severity="CRITICAL",
                details={"reason": "Pola URL/skrip berbahaya terdeteksi oleh WAF", "target": decoded_target[:300]},
            )
            if raw_path.startswith("/api/"):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Akses ditolak oleh sistem keamanan (WAF)."},
                )
            return HTMLResponse(
                content=(
                    "<!DOCTYPE html><html lang='id'><head><meta charset='utf-8'>"
                    "<title>403 - Akses Ditolak</title></head>"
                    "<body style='font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;"
                    "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;'>"
                    "<div style='background:#fff;border:1px solid #fecdd3;border-radius:16px;padding:32px;max-width:440px;text-align:center;'>"
                    "<h1 style='color:#e11d48;margin:0 0 8px;'>403 — Akses Ditolak</h1>"
                    "<p style='color:#475569;margin:0 0 20px;'>Permintaan Anda diblokir oleh firewall keamanan PresensiPintar (ISO/IEC 27001).</p>"
                    "<a href='/dashboard' style='display:inline-block;background:#e11d48;color:#fff;padding:10px 20px;border-radius:10px;text-decoration:none;font-weight:600;'>Kembali ke Beranda</a>"
                    "</div></body></html>"
                ),
                status_code=403,
            )

        # 2. Rate Limiting Anti-Spam & Anti-Brute-Force
        if not self._check_rate_limit(client_ip, raw_path, request.method):
            await AuditService.log_event(
                None,
                action="RATE_LIMIT_EXCEEDED",
                resource_type="security",
                request=request,
                status_code=429,
                severity="WARNING",
                details={"ip": client_ip, "path": raw_path, "method": request.method},
            )
            if raw_path.startswith("/api/"):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Terlalu banyak permintaan. Silakan coba lagi dalam 1 menit."},
                )
            return HTMLResponse(
                content=(
                    "<!DOCTYPE html><html lang='id'><head><meta charset='utf-8'>"
                    "<title>429 - Terlalu Banyak Permintaan</title></head>"
                    "<body style='font-family:system-ui,sans-serif;background:#f8fafc;color:#0f172a;"
                    "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;'>"
                    "<div style='background:#fff;border:1px solid #fecdd3;border-radius:16px;padding:32px;max-width:440px;text-align:center;'>"
                    "<h1 style='color:#e11d48;margin:0 0 8px;'>429 — Batas Permintaan Tercapai</h1>"
                    "<p style='color:#475569;margin:0 0 20px;'>Sistem mendeteksi terlalu banyak permintaan dari perangkat Anda. Mohon tunggu sebentar.</p>"
                    "<a href='/login' style='display:inline-block;background:#e11d48;color:#fff;padding:10px 20px;border-radius:10px;text-decoration:none;font-weight:600;'>Kembali</a>"
                    "</div></body></html>"
                ),
                status_code=429,
            )

        # 3. Reset actor context & siapkan token CSRF + Flash Toast untuk request ini
        set_actor_id(None)
        csrf_token = generate_csrf_token(request.cookies.get(CSRF_COOKIE_NAME))
        request.state.csrf_token = csrf_token
        flash_toast = read_flash_toast(request) if request.method == "GET" and not raw_path.startswith("/static/") else None
        request.state.flash_toast = flash_toast

        # 4. Lanjutkan eksekusi request
        response = await call_next(request)

        # Hapus cookie flash toast setelah halaman HTML merendernya (agar tampil tepat 1 kali)
        if flash_toast and response.status_code == 200 and "text/html" in response.headers.get("content-type", ""):
            clear_flash_toast(response)

        # 5. Pasang cookie CSRF jika belum ada atau diperbarui
        if not raw_path.startswith("/static/") and request.cookies.get(CSRF_COOKIE_NAME) != csrf_token:
            response.set_cookie(
                key=CSRF_COOKIE_NAME,
                value=csrf_token,
                httponly=False,  # Dibaca JS untuk X-CSRF-Token header pada fetch/AJAX
                samesite="lax",
                path="/",
                max_age=60 * 60 * 8,
            )

        # 6. Pasang Security Headers standar ISO/IEC 27001:2022 & OWASP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "0"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(self), geolocation=(self), microphone=()"
        response.headers["Content-Security-Policy"] = _CSP_HEADER
        if not raw_path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"

        return response
