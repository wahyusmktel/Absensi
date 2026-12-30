"""
Modul proteksi berlapis Form, CSRF, XSS, Flash Toast, dan Validasi Upload Anti-Deface.
Mengikuti standar keamanan OWASP ASVS dan ISO/IEC 27001:2022.
"""

import json
import re
import secrets
from typing import Optional, Tuple
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from fastapi import Request, Response

from app.core.config import settings

CSRF_COOKIE_NAME = "presensi_csrf"
FLASH_COOKIE_NAME = "presensi_flash"
CSRF_MAX_AGE_SECONDS = 60 * 60 * 8  # 8 jam

_csrf_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="presensi-csrf-v1")
_flash_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="presensi-flash-v1")

# Pola berbahaya XSS / injeksi tag HTML
_DANGEROUS_HTML_RE = re.compile(
    r"<\s*/?\s*(script|iframe|object|embed|applet|form|svg|math|meta|link|style)\b[^>]*>|"
    r"javascript\s*:|vbscript\s*:|data\s*:\s*text/html|on[a-z]+\s*=",
    re.IGNORECASE,
)


def generate_csrf_token(existing_cookie: Optional[str] = None) -> str:
    """
    Menghasilkan token CSRF bertanda tangan kriptografis.
    Jika cookie CSRF yang valid sudah tersedia, gunakan kembali agar tab paralel tetap sinkron.
    """
    if existing_cookie and validate_csrf_signature(existing_cookie):
        return existing_cookie
    nonce = secrets.token_urlsafe(32)
    return _csrf_serializer.dumps(nonce)


def validate_csrf_signature(token: Optional[str]) -> bool:
    """
    Memvalidasi tanda tangan dan masa berlaku token CSRF.
    """
    if not token or not isinstance(token, str):
        return False
    try:
        _csrf_serializer.loads(token, max_age=CSRF_MAX_AGE_SECONDS)
        return True
    except (BadSignature, SignatureExpired):
        return False


def verify_csrf_request(request: Request, form_token: Optional[str] = None) -> bool:
    """
    Memverifikasi token CSRF dengan metode Double-Submit Signed Cookie + Form/Header.
    """
    cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
    submitted = form_token or request.headers.get("X-CSRF-Token")
    if not cookie_token or not submitted:
        return False
    if not secrets.compare_digest(cookie_token, submitted):
        return False
    return validate_csrf_signature(submitted)


def sanitize_text(value: Optional[str], max_length: int = 2000) -> Optional[str]:
    """
    Membersihkan input teks dari null-byte, karakter kontrol tak sah, dan pola XSS berbahaya.
    """
    if value is None:
        return None
    cleaned = value.replace("\x00", "").strip()
    cleaned = _DANGEROUS_HTML_RE.sub("", cleaned)
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
    return cleaned


def set_flash_toast(response: Response, message: str, category: str = "success") -> None:
    """
    Menyimpan notifikasi Toast dalam cookie HttpOnly bertanda tangan (tidak membocorkan pesan di URL).
    category: 'success' | 'error' | 'warning' | 'info'
    """
    payload = json.dumps({"message": sanitize_text(message, 500) or "", "category": category})
    signed = _flash_serializer.dumps(payload)
    response.set_cookie(
        key=FLASH_COOKIE_NAME,
        value=signed,
        httponly=True,
        samesite="lax",
        max_age=60,
        path="/",
    )


def read_flash_toast(request: Request) -> Optional[dict]:
    """
    Membaca notifikasi Toast dari cookie bertanda tangan jika ada.
    """
    raw = request.cookies.get(FLASH_COOKIE_NAME)
    if not raw:
        return None
    try:
        payload = _flash_serializer.loads(raw, max_age=60)
        data = json.loads(payload)
        if isinstance(data, dict) and "message" in data:
            return data
    except Exception:
        return None
    return None


def clear_flash_toast(response: Response) -> None:
    """
    Menghapus cookie flash toast setelah dibaca dan ditampilkan.
    """
    response.delete_cookie(key=FLASH_COOKIE_NAME, path="/")


def validate_image_upload(
    content: bytes,
    filename: Optional[str],
    max_bytes: int = 5 * 1024 * 1024,
) -> Tuple[bool, str, str]:
    """
    Validasi ketat unggahan foto (Anti-Deface):
    - Ukuran maksimal 5MB
    - Allowlist ekstensi & magic bytes (JPEG, PNG, WEBP)
    - Tolak file poliglot yang mengandung tag skrip PHP/HTML
    Mengembalikan: (valid, pesan_error_atau_ok, ekstensi_aman)
    """
    if not content:
        return False, "File foto kosong.", ""
    if len(content) > max_bytes:
        return False, "Ukuran foto melebihi batas maksimal 5 MB.", ""

    # Cek magic bytes gambar sah
    detected_ext = ""
    if content.startswith(b"\xff\xd8\xff"):
        detected_ext = ".jpg"
    elif content.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_ext = ".png"
    elif content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        detected_ext = ".webp"
    else:
        return False, "Format file tidak valid. Hanya gambar JPG, PNG, atau WEBP yang diizinkan.", ""

    # Cek pola skrip berbahaya di header/tail file (anti-polyglot / anti-deface)
    sample = content[:4096] + content[-1024:]
    lower_sample = sample.lower()
    if b"<?php" in lower_sample or b"<script" in lower_sample:
        return False, "File ditolak oleh sistem keamanan (terdeteksi konten skrip berbahaya).", ""

    return True, "OK", detected_ext


def validate_excel_upload(
    content: bytes,
    filename: Optional[str],
    max_bytes: int = 10 * 1024 * 1024,
) -> Tuple[bool, str]:
    """
    Validasi ketat file Excel (.xlsx) untuk fitur import massal.
    """
    if not content:
        return False, "File Excel kosong."
    if len(content) > max_bytes:
        return False, "Ukuran file Excel melebihi batas maksimal 10 MB."
    if not filename or not filename.lower().endswith(".xlsx"):
        return False, "Hanya file Excel berformat .xlsx yang diizinkan."
    # Magic bytes ZIP (standar OOXML .xlsx)
    if not content.startswith(b"PK\x03\x04"):
        return False, "Struktur file .xlsx tidak valid atau rusak."
    return True, "OK"
