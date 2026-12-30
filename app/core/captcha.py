"""
Modul CAPTCHA SVG Kriptografis Mandiri (Self-Hosted) untuk SISFO Hub.
- Tidak bergantung pada layanan eksternal (100% berjalan mulus di lokal maupun production).
- Token challenge ditandatangani dengan itsdangerous (TTL 5 menit) dan anti-replay (sekali pakai).
- Menggunakan karakter bebas ambigu (tanpa 0/O/1/I/L) dengan palet Sage Teal SISFO Hub.
"""

import base64
import secrets
from collections import deque
from typing import Deque, Dict, Optional, Set
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.core.config import settings

_CAPTCHA_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CAPTCHA_TTL_SECONDS = 300  # 5 menit
_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="sisfo-hub-captcha-v1")

# Anti-replay cache terbatas untuk nonce yang sudah pernah digunakan
_used_nonces: Set[str] = set()
_used_queue: Deque[str] = deque()
_MAX_USED_NONCES = 2000


def _mark_nonce_used(nonce: str) -> None:
    _used_nonces.add(nonce)
    _used_queue.append(nonce)
    while len(_used_queue) > _MAX_USED_NONCES:
        old = _used_queue.popleft()
        _used_nonces.discard(old)


def generate_captcha(length: int = 5) -> Dict[str, str]:
    """
    Menghasilkan pasangan CAPTCHA baru:
    - token        : token bertanda tangan (dikirim sebagai hidden field)
    - svg_data_url : data:image/svg+xml;base64,... siap dipasang di <img src="...">
    """
    code = "".join(secrets.choice(_CAPTCHA_ALPHABET) for _ in range(length))
    nonce = secrets.token_urlsafe(12)
    token = _serializer.dumps({"c": code, "n": nonce})

    # Bangun SVG bergaya Soft Light Sage Teal (#E6F2DD / #B1D3B9 / #659287 / #3F6259)
    width = 180
    height = 54
    palette = ["#3F6259", "#517A70", "#2F4F47", "#659287"]
    noise_lines = []
    for _ in range(5):
        x1 = secrets.randbelow(40)
        y1 = secrets.randbelow(height)
        x2 = 140 + secrets.randbelow(40)
        y2 = secrets.randbelow(height)
        cx = 50 + secrets.randbelow(80)
        cy = secrets.randbelow(height)
        noise_lines.append(
            f'<path d="M {x1} {y1} Q {cx} {cy} {x2} {y2}" stroke="#88BDA4" stroke-width="1.3" fill="none" opacity="0.55"/>'
        )

    dots = []
    for _ in range(18):
        dx = secrets.randbelow(width)
        dy = secrets.randbelow(height)
        r = 1 + (secrets.randbelow(10) / 10.0)
        dots.append(f'<circle cx="{dx}" cy="{dy}" r="{r:.1f}" fill="#659287" opacity="0.35"/>')

    chars_svg = []
    start_x = 22
    step_x = 30
    for idx, ch in enumerate(code):
        x = start_x + idx * step_x + secrets.randbelow(5) - 2
        y = 35 + secrets.randbelow(8) - 4
        rot = secrets.randbelow(28) - 14
        color = palette[idx % len(palette)]
        chars_svg.append(
            f'<text x="{x}" y="{y}" fill="{color}" font-family="Inter,Segoe UI,Arial,sans-serif" '
            f'font-size="25" font-weight="800" transform="rotate({rot} {x} {y})">{ch}</text>'
        )

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<rect width="{width}" height="{height}" rx="10" fill="#E6F2DD"/>'
        f'{"".join(noise_lines)}{"".join(dots)}{"".join(chars_svg)}'
        f"</svg>"
    )
    svg_b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return {
        "token": token,
        "svg_data_url": f"data:image/svg+xml;base64,{svg_b64}",
    }


def verify_captcha(token: Optional[str], answer: Optional[str]) -> bool:
    """
    Memverifikasi jawaban CAPTCHA terhadap token bertanda tangan (case-insensitive & anti-replay).
    """
    if not token or not answer:
        return False
    try:
        payload = _serializer.loads(token, max_age=_CAPTCHA_TTL_SECONDS)
    except (BadSignature, SignatureExpired):
        return False

    nonce = str(payload.get("n") or "")
    expected = str(payload.get("c") or "").strip().upper()
    provided = str(answer).strip().upper()

    if not nonce or nonce in _used_nonces:
        return False

    _mark_nonce_used(nonce)
    return secrets.compare_digest(expected, provided)
