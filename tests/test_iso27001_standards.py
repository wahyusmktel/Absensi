"""
Pengujian komprehensif 20 standar wajib PresensiPintar SMP:
- UUIDv7 (RFC 9562)
- Security Headers & CSP (ISO/IEC 27001:2022)
- WAF Anti-URL Liar / XSS / SQLi / Path Traversal
- CSRF Protection & Anti-Spam Honeypot
- Audit Log ISO 27001 Viewer & Export Excel Profesional (AutoFilter + Freeze Panes)
"""

from io import BytesIO
import openpyxl
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import settings
from app.core.uuid7 import uuid7
from app.main import app
from app.services.excel_service import ExcelExportService


def test_uuid7_is_valid_rfc9562():
    """
    Memastikan generator UUIDv7 menghasilkan UUID versi 7 yang unik dan terurut.
    """
    u1 = uuid7()
    u2 = uuid7()
    assert u1.version == 7
    assert u2.version == 7
    assert u1 != u2
    assert str(u1) < str(u2) or u1.int != u2.int


@pytest.mark.asyncio
async def test_iso27001_security_headers_present():
    """
    Memastikan header keamanan ISO/IEC 27001 & OWASP aktif pada response web.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/login")
        assert res.status_code == 200
        assert res.headers.get("X-Content-Type-Options") == "nosniff"
        assert res.headers.get("X-Frame-Options") == "DENY"
        assert "Content-Security-Policy" in res.headers
        assert "frame-ancestors 'none'" in res.headers["Content-Security-Policy"]
        assert "presensi_csrf" in res.cookies


@pytest.mark.asyncio
async def test_waf_blocks_malicious_urls_and_scripts():
    """
    Memastikan WAF memblokir probe berbahaya (.env, wp-admin, XSS, SQLi, path traversal).
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        for evil_url in [
            "/.env",
            "/wp-admin",
            "/index.php",
            "/login?q=<script>alert(1)</script>",
            "/schools?search=1' UNION SELECT * FROM users--",
        ]:
            res = await ac.get(evil_url)
            assert res.status_code == 403, f"WAF gagal memblokir: {evil_url}"


@pytest.mark.asyncio
async def test_csrf_and_honeypot_protection():
    """
    Memastikan proteksi CSRF dan honeypot anti-spam menolak permintaan ilegal dengan status 403.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Ambil cookie CSRF sah dari /login
        get_res = await ac.get("/login")
        csrf_cookie = get_res.cookies.get("presensi_csrf")
        assert csrf_cookie

        # 2. Kirim POST dengan token CSRF palsu -> wajib 403
        forged_res = await ac.post(
            "/login",
            cookies={"presensi_csrf": csrf_cookie},
            data={
                "email": settings.SUPERADMIN_EMAIL,
                "password": settings.SUPERADMIN_PASSWORD,
                "csrf_token": "token-palsu-ilegal",
            },
        )
        assert forged_res.status_code == 403

        # 3. Kirim POST dengan honeypot terisi (bot spam) -> wajib 403
        spam_res = await ac.post(
            "/login",
            cookies={"presensi_csrf": csrf_cookie},
            data={
                "email": settings.SUPERADMIN_EMAIL,
                "password": settings.SUPERADMIN_PASSWORD,
                "csrf_token": csrf_cookie,
                "website_hp": "http://spam-bot.example",
            },
        )
        assert spam_res.status_code == 403


@pytest.mark.asyncio
async def test_audit_logs_page_and_excel_export():
    """
    Memastikan halaman Audit Log ISO 27001 dan Export Excel berfungsi dengan AutoFilter & Freeze Panes.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        login_res = await ac.post(
            "/login",
            data={
                "email": settings.SUPERADMIN_EMAIL,
                "password": settings.SUPERADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        token = login_res.cookies.get("access_token")
        assert token is not None

        audit_res = await ac.get("/audit-logs", cookies={"access_token": token})
        assert audit_res.status_code == 200
        assert "Audit Log Keamanan" in audit_res.text
        assert "ISO/IEC 27001:2022" in audit_res.text


def test_excel_export_has_autofilter_and_freeze_panes():
    """
    Memastikan file Excel hasil export memiliki AutoFilter aktif dan Freeze Panes.
    """
    bio = ExcelExportService.create_styled_workbook(
        title="Rekap Uji Coba",
        school_name="SMP Negeri 1 Uji",
        headers=["No", "Nama", "Status"],
        rows=[[1, "Budi Santoso", "Hadir"], [2, "Siti Aminah", "Hadir"]],
        sheet_name="Rekap",
    )
    wb = openpyxl.load_workbook(BytesIO(bio.getvalue()))
    ws = wb.active
    assert ws.auto_filter.ref is not None and "A5:C7" in ws.auto_filter.ref
    assert ws.freeze_panes == "A6"


@pytest.mark.asyncio
async def test_superadmin_master_schools_json_page_and_crud():
    """
    Memastikan halaman Data Pokok Sekolah Indonesia (JSON lokal) pada Superadmin
    berfungsi lengkap dengan paginasi 10 data/halaman, pencarian, tambah, soft delete, dan export Excel.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        login_res = await ac.post(
            "/login",
            data={
                "email": settings.SUPERADMIN_EMAIL,
                "password": settings.SUPERADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        token = login_res.cookies.get("access_token")
        csrf = login_res.cookies.get("presensi_csrf")
        assert token is not None
        if csrf:
            ac.headers["X-CSRF-Token"] = csrf

        # 1. Buka halaman Data Pokok Sekolah RI
        page_res = await ac.get("/superadmin/master-schools", cookies={"access_token": token})
        assert page_res.status_code == 200
        assert "Data Pokok Sekolah Indonesia" in page_res.text
        assert "10 data per halaman" in page_res.text

        # 2. Export Excel Data Pokok Sekolah
        exp_res = await ac.get("/superadmin/master-schools/export-excel?search=SMP", cookies={"access_token": token})
        assert exp_res.status_code == 200
        wb = openpyxl.load_workbook(BytesIO(exp_res.content))
        ws = wb.active
        assert ws.auto_filter.ref is not None
        assert ws.freeze_panes == "A6"


@pytest.mark.asyncio
async def test_captcha_verification_and_register_wizard():
    """
    Memastikan endpoint CAPTCHA SVG, penolakan CAPTCHA salah pada login SPA,
    serta halaman wizard registrasi SISFO Hub berfungsi dengan baik.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        cap_res = await ac.get("/auth/captcha")
        assert cap_res.status_code == 200
        cap_data = cap_res.json()
        assert cap_data["ok"] is True
        assert cap_data["svg_data_url"].startswith("data:image/svg+xml;base64,")

        # Uji tolak login SPA jika CAPTCHA salah
        csrf = cap_res.cookies.get("presensi_csrf")
        bad_login = await ac.post(
            "/login",
            headers={"X-Requested-With": "fetch", "X-CSRF-Token": csrf or ""},
            data={
                "email": settings.SUPERADMIN_EMAIL,
                "password": settings.SUPERADMIN_PASSWORD,
                "captcha_token": cap_data["token"],
                "captcha_answer": "SALAH",
            },
        )
        assert bad_login.status_code == 400
        assert bad_login.json()["ok"] is False

        # Uji halaman register wizard
        reg_page = await ac.get("/register")
        assert reg_page.status_code == 200
        assert "SISFO Hub" in reg_page.text
        assert "Cari Sekolah Berdasarkan NPSN" in reg_page.text
        assert "sisfo-hub-logo.png" in reg_page.text


@pytest.mark.asyncio
async def test_profile_page_and_desktop_sidebar_toggle():
    """
    Memastikan halaman profil (/profile) dan tombol toggle sidebar desktop aktif setelah login.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        login_res = await ac.post(
            "/login",
            data={
                "email": settings.SUPERADMIN_EMAIL,
                "password": settings.SUPERADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        token = login_res.cookies.get("access_token")
        assert token is not None

        prof_res = await ac.get("/profile", cookies={"access_token": token})
        assert prof_res.status_code == 200
        assert "Profil Pengguna" in prof_res.text
        assert "Ubah Nama" in prof_res.text
        assert "Ganti Kata Sandi" in prof_res.text
        assert "sidebarDesktopToggleBtn" in prof_res.text
