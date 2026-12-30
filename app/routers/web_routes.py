"""
Router Web UI untuk Autentikasi, Registrasi Sekolah, Master Pendataan Awal, Jadwal Pelajaran, dan Guru Piket.
Render antarmuka pengguna berbasis template Jinja2 dan CoreUI + Font Awesome.
"""

from datetime import datetime, time
from math import ceil
from typing import List, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_from_token
from app.core.captcha import generate_captcha, verify_captcha
from app.core.csrf import (
    CSRF_COOKIE_NAME,
    sanitize_text,
    set_flash_toast,
    validate_image_upload,
    verify_csrf_request,
)
from app.core.database import get_db
from app.core.security import get_password_hash, verify_password
from app.core.uuid7 import uuid7
from app.models.models import (
    AcademicYear,
    AttendanceStatus,
    AuditLog,
    Classroom,
    DayOfWeek,
    DutyTeacher,
    Schedule,
    School,
    Student,
    Subject,
    Teacher,
    TeacherAttendance,
    User,
    UserRole,
)
from app.schemas.schemas import SchoolRegistrationRequest, LoginRequest
from app.services.academic_service import (
    AcademicYearService,
    ClassroomService,
    DutyTeacherService,
    ScheduleService,
    StudentService,
    SubjectService,
    TeacherService,
)
from app.services.attendance_service import AttendanceService
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.excel_service import ExcelExportService
from app.services.kemendikdasmen_crawler import KemendikdasmenCrawler
from app.services.master_school_service import MasterSchoolService


async def _web_security_guard(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Penjaga keamanan berlapis pada seluruh router web:
    1. Validasi CSRF Token (Double-Submit Signed Cookie) pada setiap form POST browser.
    2. Proteksi Anti-Spam Honeypot (website_hp) pada form publik/mutasi.
    3. Pencatatan otomatis Audit Log ISO/IEC 27001:2022 untuk aksi mutasi POST & export.
    """
    path = request.url.path or "/"

    if request.method in ("POST", "PUT", "DELETE"):
        form_token = None
        honeypot_val = None
        content_type = request.headers.get("content-type", "")
        if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
            try:
                form = await request.form()
                form_token = form.get("csrf_token")
                honeypot_val = form.get("website_hp")
            except Exception:
                pass

        # 1. Anti-Spam Honeypot Check
        if honeypot_val and str(honeypot_val).strip():
            await AuditService.log_event(
                None,
                action="SPAM_HONEYPOT_BLOCK",
                resource_type="security",
                request=request,
                status_code=403,
                severity="WARNING",
                details={"reason": "Bot terdeteksi mengisi field honeypot", "path": path},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permintaan ditolak oleh sistem anti-spam.",
            )

        # 2. Validasi CSRF Token jika sesi browser memiliki cookie CSRF
        if request.cookies.get(CSRF_COOKIE_NAME):
            if not verify_csrf_request(request, form_token=str(form_token) if form_token else None):
                await AuditService.log_event(
                    None,
                    action="CSRF_BLOCK",
                    resource_type="security",
                    request=request,
                    status_code=403,
                    severity="CRITICAL",
                    details={"reason": "Token CSRF tidak valid atau kadaluarsa", "path": path},
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Sesi keamanan formulir (CSRF) tidak valid. Muat ulang halaman lalu coba kembali.",
                )

        # 3. Auto-Audit Log untuk aksi mutasi selain login/register (yang dicatat eksplisit)
        if path not in ("/login", "/register"):
            token = request.cookies.get("access_token")
            actor = await get_current_user_from_token(token, db) if token else None
            if "/delete" in path:
                action_name = "SOFT_DELETE"
            elif "/import" in path:
                action_name = "IMPORT_EXCEL"
            elif "/edit" in path or "/update" in path or "/toggle" in path or "/activate" in path:
                action_name = "UPDATE"
            else:
                action_name = "CREATE"
            resource_seg = [seg for seg in path.strip("/").split("/") if seg]
            resource_type = resource_seg[0] if resource_seg else "web"
            await AuditService.log_event(
                None,
                action=action_name,
                resource_type=resource_type,
                user=actor,
                request=request,
                status_code=200,
                severity="INFO",
                details={"path": path, "method": request.method},
            )

    elif request.method == "GET" and ("export-excel" in path or "export" in path):
        token = request.cookies.get("access_token")
        actor = await get_current_user_from_token(token, db) if token else None
        resource_seg = [seg for seg in path.strip("/").split("/") if seg]
        await AuditService.log_event(
            None,
            action="EXPORT_EXCEL",
            resource_type=resource_seg[0] if resource_seg else "export",
            user=actor,
            request=request,
            status_code=200,
            severity="INFO",
            details={"path": path},
        )


router = APIRouter(dependencies=[Depends(_web_security_guard)])
templates = Jinja2Templates(directory="app/templates")


# Helper untuk memeriksa otorisasi login & tenant sekolah
async def _get_auth_context(request: Request, db: AsyncSession):
    token = request.cookies.get("access_token")
    if not token:
        return None, None
    user = await get_current_user_from_token(token, db)
    if not user:
        return None, None
    school = None
    if user.school_id:
        res = await db.execute(select(School).where(School.id == user.school_id))
        school = res.scalar_one_or_none()
    return user, school


@router.get("/", response_class=HTMLResponse)
async def root(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


# ---------------------------------------------------------
# AUTENTIKASI: CAPTCHA, Lookup NPSN, Login, Register, Logout
# ---------------------------------------------------------

@router.get("/auth/captcha")
async def auth_captcha_endpoint():
    """
    Menghasilkan CAPTCHA SVG bertanda tangan baru untuk halaman Login & Registrasi (SPA).
    """
    cap = generate_captcha()
    return JSONResponse({"ok": True, **cap})


@router.get("/auth/lookup-npsn")
async def auth_lookup_npsn(
    npsn: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Lookup identitas sekolah berdasarkan NPSN untuk Wizard Registrasi Langkah 1.
    1. Memeriksa apakah NPSN sudah terdaftar di database SISFO Hub.
    2. Mengambil data pokok dari cache JSON lokal (/superadmin/master-schools),
       dengan fallback otomatis ke server resmi Kemendikdasmen RI.
    """
    import re as _re
    clean_npsn = _re.sub(r"\D", "", npsn or "").strip()
    if len(clean_npsn) < 6:
        return JSONResponse(
            {"ok": False, "message": "Masukkan NPSN yang valid (minimal 8 digit angka)."},
            status_code=400,
        )

    existing = await db.execute(
        select(School).where(School.npsn == clean_npsn, School.deleted_at.is_(None))
    )
    if existing.scalar_one_or_none():
        return JSONResponse(
            {
                "ok": False,
                "already_registered": True,
                "message": f"Sekolah dengan NPSN {clean_npsn} sudah terdaftar di SISFO Hub. Silakan langsung masuk.",
            },
            status_code=409,
        )

    ok, msg, item = await MasterSchoolService.lookup_by_npsn(clean_npsn, fetch_remote_if_missing=True)
    if not ok or not item:
        return JSONResponse(
            {"ok": False, "message": msg or f"NPSN {clean_npsn} tidak ditemukan."},
            status_code=404,
        )

    wilayah_parts = [
        item.get("nama_desa"),
        item.get("nama_kecamatan"),
        item.get("nama_kabupaten"),
        item.get("nama_provinsi"),
    ]
    full_region = ", ".join(p for p in wilayah_parts if p)
    full_address = ", ".join(p for p in [item.get("alamat_jalan"), full_region] if p)

    return JSONResponse(
        {
            "ok": True,
            "message": "Identitas sekolah berhasil ditemukan.",
            "school": {
                "npsn": item.get("npsn") or clean_npsn,
                "nama": item.get("nama") or "",
                "bentuk_pendidikan": item.get("bentuk_pendidikan") or "SMP",
                "status_satuan_pendidikan": item.get("status_satuan_pendidikan") or "",
                "akreditasi": item.get("akreditasi") or "-",
                "alamat_jalan": item.get("alamat_jalan") or "",
                "full_address": full_address,
                "full_region": full_region,
                "nama_desa": item.get("nama_desa") or "",
                "nama_kecamatan": item.get("nama_kecamatan") or "",
                "nama_kabupaten": item.get("nama_kabupaten") or "",
                "nama_provinsi": item.get("nama_provinsi") or "",
                "nomor_telepon": item.get("nomor_telepon") or "",
                "email": item.get("email") or "",
            },
        }
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Halaman masuk (login) fullpage SISFO Hub.
    Jika pengguna sudah memiliki sesi login aktif, otomatis dialihkan ke /dashboard.
    """
    user, _ = await _get_auth_context(request, db)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)

    cap = generate_captcha()
    return templates.TemplateResponse(
        request=request,
        name="auth/login.html",
        context={
            "captcha_token": cap["token"],
            "captcha_svg": cap["svg_data_url"],
        },
    )


@router.post("/login")
async def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    captcha_token: Optional[str] = Form(None),
    captcha_answer: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    is_spa = request.headers.get("X-Requested-With") == "fetch"

    # Jika sudah login, langsung alihkan ke dashboard
    user_check, _ = await _get_auth_context(request, db)
    if user_check:
        if is_spa:
            return JSONResponse({"ok": True, "redirect": "/dashboard", "message": "Sesi aktif ditemukan."})
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    # Validasi CAPTCHA wajib untuk sesi SPA / form yang menyertakan captcha_token
    if is_spa or captcha_token is not None:
        if not verify_captcha(captcha_token, captcha_answer):
            await AuditService.log_event(
                db,
                action="CAPTCHA_FAILED",
                resource_type="auth",
                actor_email=email.strip().lower(),
                request=request,
                status_code=400,
                severity="WARNING",
                details={"reason": "Kode CAPTCHA login tidak sesuai atau kadaluarsa"},
            )
            if is_spa:
                return JSONResponse(
                    {"ok": False, "message": "Kode verifikasi CAPTCHA salah atau kadaluarsa. Silakan coba lagi."},
                    status_code=400,
                )
            cap = generate_captcha()
            return templates.TemplateResponse(
                request=request,
                name="auth/login.html",
                context={
                    "error_msg": "Kode verifikasi CAPTCHA salah atau kadaluarsa.",
                    "email": email,
                    "captcha_token": cap["token"],
                    "captcha_svg": cap["svg_data_url"],
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )

    try:
        login_data = LoginRequest(email=email, password=password)
    except ValidationError:
        if is_spa:
            return JSONResponse({"ok": False, "message": "Format email atau kata sandi tidak valid."}, status_code=400)
        cap = generate_captcha()
        return templates.TemplateResponse(
            request=request,
            name="auth/login.html",
            context={
                "error_msg": "Format email atau kata sandi tidak valid.",
                "email": email,
                "captcha_token": cap["token"],
                "captcha_svg": cap["svg_data_url"],
            },
            status_code=status.HTTP_400_BAD_REQUEST
        )

    success, msg, user, token = await AuthService.authenticate_user(db, login_data)
    if not success:
        await AuditService.log_event(
            db,
            action="LOGIN_FAILED",
            resource_type="auth",
            actor_email=email.strip().lower(),
            request=request,
            status_code=400,
            severity="WARNING",
            details={"reason": msg},
        )
        if is_spa:
            return JSONResponse({"ok": False, "message": msg}, status_code=400)
        cap = generate_captcha()
        return templates.TemplateResponse(
            request=request,
            name="auth/login.html",
            context={
                "error_msg": msg,
                "email": email,
                "captcha_token": cap["token"],
                "captcha_svg": cap["svg_data_url"],
            },
            status_code=status.HTTP_400_BAD_REQUEST
        )

    await AuditService.log_event(
        db,
        action="LOGIN_SUCCESS",
        resource_type="auth",
        resource_id=user.id,
        user=user,
        request=request,
        status_code=200,
        severity="INFO",
        details={"role": user.role.value},
    )

    if is_spa:
        response = JSONResponse(
            {"ok": True, "redirect": "/dashboard", "message": f"Selamat datang kembali, {user.full_name}!"}
        )
    else:
        response = RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
        set_flash_toast(response, f"Selamat datang kembali, {user.full_name}!", "success")

    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=False,
        samesite="lax",
        max_age=86400,
    )
    return response


@router.get("/register", response_class=HTMLResponse)
async def register_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Halaman registrasi sekolah Wizard fullpage SISFO Hub.
    Jika pengguna sudah login, otomatis diarahkan ke /dashboard.
    """
    user, _ = await _get_auth_context(request, db)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)

    cap = generate_captcha()
    return templates.TemplateResponse(
        request=request,
        name="auth/register.html",
        context={
            "form": {},
            "captcha_token": cap["token"],
            "captcha_svg": cap["svg_data_url"],
        },
    )


@router.post("/register")
async def register_submit(
    request: Request,
    school_npsn: str = Form(...),
    school_name: str = Form(...),
    school_address: Optional[str] = Form(None),
    school_phone: Optional[str] = Form(None),
    school_email: Optional[str] = Form(None),
    operator_name: str = Form(...),
    operator_email: str = Form(...),
    operator_password: str = Form(...),
    operator_phone: Optional[str] = Form(None),
    operator_nip: Optional[str] = Form(None),
    captcha_token: Optional[str] = Form(None),
    captcha_answer: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    is_spa = request.headers.get("X-Requested-With") == "fetch"
    form_data = {
        "school_npsn": school_npsn,
        "school_name": school_name,
        "school_address": school_address,
        "school_phone": school_phone,
        "school_email": school_email,
        "operator_name": operator_name,
        "operator_email": operator_email,
        "operator_phone": operator_phone,
        "operator_nip": operator_nip,
    }

    # Validasi CAPTCHA wajib pada pendaftaran tahap akhir (browser SPA / form dengan captcha_token)
    if is_spa or captcha_token is not None:
        if not verify_captcha(captcha_token, captcha_answer):
            await AuditService.log_event(
                db,
                action="CAPTCHA_FAILED",
                resource_type="school_register",
                actor_email=operator_email.strip().lower(),
                request=request,
                status_code=400,
                severity="WARNING",
                details={"reason": "Kode CAPTCHA registrasi tidak sesuai", "npsn": school_npsn},
            )
            if is_spa:
                return JSONResponse(
                    {"ok": False, "message": "Kode verifikasi CAPTCHA salah atau kadaluarsa. Silakan ulangi."},
                    status_code=400,
                )
            cap = generate_captcha()
            return templates.TemplateResponse(
                request=request,
                name="auth/register.html",
                context={
                    "error_msg": "Kode verifikasi CAPTCHA salah atau kadaluarsa.",
                    "form": form_data,
                    "captcha_token": cap["token"],
                    "captcha_svg": cap["svg_data_url"],
                },
                status_code=status.HTTP_400_BAD_REQUEST,
            )

    try:
        reg_payload = SchoolRegistrationRequest(
            school_npsn=school_npsn,
            school_name=school_name,
            school_address=school_address if school_address else None,
            school_phone=school_phone if school_phone else None,
            school_email=school_email if school_email else None,
            operator_name=operator_name,
            operator_email=operator_email,
            operator_password=operator_password,
            operator_phone=operator_phone if operator_phone else None,
            operator_nip=operator_nip if operator_nip else None,
        )
    except ValidationError as ve:
        error_first = ve.errors()[0]["msg"]
        if is_spa:
            return JSONResponse({"ok": False, "message": f"Validasi gagal: {error_first}"}, status_code=400)
        cap = generate_captcha()
        return templates.TemplateResponse(
            request=request,
            name="auth/register.html",
            context={
                "error_msg": f"Validasi gagal: {error_first}",
                "form": form_data,
                "captcha_token": cap["token"],
                "captcha_svg": cap["svg_data_url"],
            },
            status_code=status.HTTP_400_BAD_REQUEST
        )

    success, msg, school, operator = await AuthService.register_school_with_operator(db, reg_payload)
    if not success:
        await AuditService.log_event(
            db,
            action="REGISTER_FAILED",
            resource_type="school",
            actor_email=operator_email.strip().lower(),
            request=request,
            status_code=400,
            severity="WARNING",
            details={"reason": msg, "npsn": school_npsn},
        )
        if is_spa:
            return JSONResponse({"ok": False, "message": msg}, status_code=400)
        cap = generate_captcha()
        return templates.TemplateResponse(
            request=request,
            name="auth/register.html",
            context={
                "error_msg": msg,
                "form": form_data,
                "captcha_token": cap["token"],
                "captcha_svg": cap["svg_data_url"],
            },
            status_code=status.HTTP_400_BAD_REQUEST
        )

    await AuditService.log_event(
        db,
        action="REGISTER_SCHOOL",
        resource_type="school",
        resource_id=school.id if school else None,
        user=operator,
        request=request,
        status_code=201,
        severity="INFO",
        details={"school_name": school.name if school else school_name, "npsn": school_npsn},
    )

    if is_spa:
        return JSONResponse(
            {
                "ok": True,
                "message": "Pendaftaran sekolah dan akun operator berhasil!",
                "summary": {
                    "school_npsn": school.npsn if school else school_npsn,
                    "school_name": school.name if school else school_name,
                    "school_address": school.address if school else (school_address or "-"),
                    "operator_name": operator.full_name if operator else operator_name,
                    "operator_email": operator.email if operator else operator_email,
                    "operator_nip": operator.nip if operator else (operator_nip or "-"),
                    "operator_phone": operator.phone if operator else (operator_phone or "-"),
                },
            }
        )

    response = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, "Registrasi sekolah berhasil! Silakan masuk menggunakan akun operator Anda.", "success")
    return response


@router.get("/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Keluar dari sistem secara bersih tanpa query string di URL dan catat ke Audit Log ISO.
    """
    user, _ = await _get_auth_context(request, db)
    if user:
        await AuditService.log_event(
            db,
            action="LOGOUT",
            resource_type="auth",
            resource_id=user.id,
            user=user,
            request=request,
            status_code=200,
            severity="INFO",
        )

    response = RedirectResponse(
        url="/login",
        status_code=status.HTTP_303_SEE_OTHER
    )
    response.delete_cookie(key="access_token")
    set_flash_toast(response, "Anda telah keluar dari sistem dengan aman.", "info")
    return response


# ---------------------------------------------------------
# DASHBOARD
# ---------------------------------------------------------

@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = None
    today_date = datetime.now().date()
    today_dow = AttendanceService.get_today_day_of_week(today_date)
    today_day_name = today_dow.value if today_dow else "Minggu (Hari Libur)"

    context = {
        "user": user,
        "school": school,
        "active_academic_year": None,
        "active_menu": "dashboard",
        "today_day_name": today_day_name,
        "str": str,
    }

    # Data Khusus Super Admin
    if user.role == UserRole.SUPERADMIN:
        sc_res = await db.execute(select(func.count(School.id)).where(School.deleted_at.is_(None)))
        context["total_schools"] = sc_res.scalar() or 0

        tg_res = await db.execute(select(func.count(Teacher.id)).where(Teacher.deleted_at.is_(None)))
        context["total_teachers_global"] = tg_res.scalar() or 0

        stg_res = await db.execute(select(func.count(Student.id)).where(Student.deleted_at.is_(None)))
        context["total_students_global"] = stg_res.scalar() or 0

        atg_res = await db.execute(select(func.count(TeacherAttendance.id)).where(TeacherAttendance.deleted_at.is_(None)))
        context["total_attendances_global"] = atg_res.scalar() or 0

        return templates.TemplateResponse(request=request, name="dashboard.html", context=context)

    # Data untuk Pengguna di Sekolah (Operator, Kepala Sekolah, Guru, Siswa)
    if user.school_id:
        active_ay = await AcademicYearService.get_active(db, user.school_id)
        context["active_academic_year"] = active_ay
        ay_id = active_ay.id if active_ay else None

        # Data Kepala Sekolah
        if user.role == UserRole.KEPALA_SEKOLAH:
            stats = await AttendanceService.get_summary_stats(db, user.school_id, academic_year_id=ay_id, target_date=today_date)
            context["stats_today"] = stats

            # Guru piket hari ini
            if active_ay and today_dow:
                duties, _, _ = await DutyTeacherService.get_list(db, user.school_id, academic_year_id=active_ay.id, day_of_week=today_dow, limit=10)
                context["duty_teachers_today"] = duties
            else:
                context["duty_teachers_today"] = []

            # 5 Presensi terbaru hari ini
            rec_query = select(TeacherAttendance).options(
                selectinload(TeacherAttendance.teacher),
                selectinload(TeacherAttendance.schedule).selectinload(Schedule.classroom),
                selectinload(TeacherAttendance.schedule).selectinload(Schedule.subject)
            ).where(
                TeacherAttendance.school_id == user.school_id,
                TeacherAttendance.attendance_date == today_date,
                TeacherAttendance.deleted_at.is_(None)
            ).order_by(TeacherAttendance.created_at.desc()).limit(5)
            rec_res = await db.execute(rec_query)
            context["recent_attendances"] = rec_res.scalars().all()

        # Data Guru
        elif user.role == UserRole.GURU:
            curr_teacher = await AttendanceService.get_teacher_by_user_or_id(db, user.school_id, user)
            context["current_teacher"] = curr_teacher
            if curr_teacher and active_ay:
                schedules = await AttendanceService.get_schedules_for_attendance(
                    db, user.school_id, academic_year_id=active_ay.id, teacher_id=curr_teacher.id, target_date=today_date
                )
                context["teacher_today_schedules"] = schedules
            else:
                context["teacher_today_schedules"] = []

        # Data Siswa
        elif user.role == UserRole.SISWA:
            student = await StudentService.get_by_user_id(db, user.id)
            context["student"] = student
            if student and student.classroom_id and active_ay:
                student_classes = await AttendanceService.get_student_class_today(
                    db, user.school_id, classroom_id=student.classroom_id, academic_year_id=active_ay.id, target_date=today_date
                )
                context["student_today_classes"] = student_classes
            else:
                context["student_today_classes"] = []

            # Guru piket hari ini untuk siswa
            if active_ay and today_dow:
                duties, _, _ = await DutyTeacherService.get_list(db, user.school_id, academic_year_id=active_ay.id, day_of_week=today_dow, limit=10)
                context["duty_teachers_today"] = duties
            else:
                context["duty_teachers_today"] = []

        # Data Default / Operator Sekolah
        else:
            t_res = await db.execute(select(func.count(Teacher.id)).where(Teacher.school_id == user.school_id, Teacher.deleted_at.is_(None)))
            context["total_teachers"] = t_res.scalar() or 0

            st_res = await db.execute(select(func.count(Student.id)).where(Student.school_id == user.school_id, Student.deleted_at.is_(None)))
            context["total_students"] = st_res.scalar() or 0

            c_res = await db.execute(select(func.count(Classroom.id)).where(Classroom.school_id == user.school_id, Classroom.deleted_at.is_(None)))
            context["total_classrooms"] = c_res.scalar() or 0

            s_res = await db.execute(select(func.count(Subject.id)).where(Subject.school_id == user.school_id, Subject.deleted_at.is_(None)))
            context["total_subjects"] = s_res.scalar() or 0

            if active_ay:
                sch_res = await db.execute(select(func.count(Schedule.id)).where(
                    Schedule.school_id == user.school_id,
                    Schedule.academic_year_id == active_ay.id,
                    Schedule.deleted_at.is_(None)
                ))
                context["total_schedules"] = sch_res.scalar() or 0

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=context
    )


# ---------------------------------------------------------
# SUPER ADMIN: Data Sekolah
# ---------------------------------------------------------

@router.get("/schools", response_class=HTMLResponse)
async def schools_list_page(
    request: Request,
    page: int = 1,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    limit = 10
    if page < 1:
        page = 1
    offset = (page - 1) * limit

    total_res = await db.execute(select(func.count(School.id)).where(School.deleted_at.is_(None)))
    total_count = total_res.scalar() or 0
    total_pages = ceil(total_count / limit) if total_count > 0 else 1

    schools_res = await db.execute(
        select(School).where(School.deleted_at.is_(None)).order_by(School.created_at.desc()).offset(offset).limit(limit)
    )
    schools = schools_res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="schools/list.html",
        context={
            "user": user,
            "school": school,
            "schools": schools,
            "page": page,
            "total_pages": total_pages,
            "total_count": total_count,
            "active_menu": "schools",
            "str": str,
            "range": range,
        }
    )


# ---------------------------------------------------------
# 1. DATA TAHUN PELAJARAN
# ---------------------------------------------------------

@router.get("/academic-years", response_class=HTMLResponse)
async def academic_years_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    years, total_count, total_pages = await AcademicYearService.get_list(
        db, user.school_id, page=max(page, 1), limit=10, search=search
    )

    return templates.TemplateResponse(
        request=request,
        name="academic_years/list.html",
        context={
            "user": user,
            "school": school,
            "academic_years": years,
            "page": max(page, 1),
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "academic_years",
            "str": str,
            "range": range,
        }
    )


@router.post("/academic-years")
async def academic_years_create(
    request: Request,
    name: str = Form(...),
    semester: str = Form(...),
    is_active: bool = Form(False),
    start_date: Optional[str] = Form(None),
    end_date: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    s_date = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else None
    e_date = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else None

    await AcademicYearService.create(
        db=db,
        school_id=user.school_id,
        name=name,
        semester=semester,
        is_active=is_active,
        start_date=s_date,
        end_date=e_date
    )
    response = RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, f"Tahun Pelajaran {name} ({semester}) berhasil disimpan.", "success")
    return response


@router.post("/academic-years/{ay_id}/set-active")
async def academic_years_set_active(
    ay_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await AcademicYearService.set_active(db, user.school_id, ay_id)
    response = RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, "Tahun Pelajaran berhasil diaktifkan (tahun pelajaran lain otomatis dinonaktifkan).", "success")
    return response


@router.post("/academic-years/{ay_id}/set-inactive")
async def academic_years_set_inactive(
    ay_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await AcademicYearService.set_inactive(db, user.school_id, ay_id)
    response = RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, "Tahun Pelajaran berhasil dinonaktifkan.", "info")
    return response


@router.post("/academic-years/{ay_id}/delete")
async def academic_years_delete(
    ay_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await AcademicYearService.soft_delete(db, user.school_id, ay_id)
    response = RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, "Tahun Pelajaran berhasil diarsipkan (Soft Delete).", "success")
    return response


# ---------------------------------------------------------
# 2. DATA GURU
# ---------------------------------------------------------

@router.get("/teachers", response_class=HTMLResponse)
async def teachers_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    teachers, total_count, total_pages = await TeacherService.get_list(
        db, user.school_id, page=page, limit=10, search=search
    )

    return templates.TemplateResponse(
        request=request,
        name="teachers/list.html",
        context={
            "user": user,
            "school": school,
            "teachers": teachers,
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "teachers",
            "str": str,
            "range": range,
        }
    )


@router.post("/teachers")
async def teachers_create(
    request: Request,
    name: str = Form(...),
    nip: Optional[str] = Form(None),
    gender: Optional[str] = Form(None),
    employment_status: Optional[str] = Form("PNS"),
    phone: Optional[str] = Form(None),
    email: Optional[str] = Form(None),
    address: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await TeacherService.create(
        db=db,
        school_id=user.school_id,
        name=name,
        nip=nip,
        gender=gender,
        phone=phone,
        email=email,
        address=address,
        employment_status=employment_status
    )
    return RedirectResponse(url="/teachers", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/teachers/{teacher_id}/delete")
async def teachers_delete(
    teacher_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await TeacherService.soft_delete(db, user.school_id, teacher_id)
    return RedirectResponse(url="/teachers", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/teachers/sample-excel")
async def teachers_sample_excel():
    """
    Mengunduh berkas template Excel contoh untuk impor massal guru.
    """
    stream = TeacherService.generate_sample_excel()
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=Template_Impor_Guru.xlsx"}
    )


@router.post("/teachers/import")
async def teachers_import_excel(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    file_bytes = await file.read()
    await TeacherService.import_from_excel(db, user.school_id, file_bytes)
    return RedirectResponse(url="/teachers", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/teachers/export-excel")
async def teachers_export_excel(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    school_name = school.name if school else "Sekolah"
    stream = await TeacherService.export_to_excel(db, user.school_id, school_name=school_name)
    filename = f"Data_Guru_{school_name.replace(' ', '_')}.xlsx"
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


# ---------------------------------------------------------
# 3. DATA MATA PELAJARAN
# ---------------------------------------------------------

@router.get("/subjects", response_class=HTMLResponse)
async def subjects_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    subjects, total_count, total_pages = await SubjectService.get_list(
        db, user.school_id, page=page, limit=10, search=search
    )

    return templates.TemplateResponse(
        request=request,
        name="subjects/list.html",
        context={
            "user": user,
            "school": school,
            "subjects": subjects,
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "subjects",
            "str": str,
            "range": range,
        }
    )


@router.post("/subjects")
async def subjects_create(
    request: Request,
    code: str = Form(...),
    name: str = Form(...),
    grade_level: str = Form("Semua"),
    description: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await SubjectService.create(
        db=db,
        school_id=user.school_id,
        code=code,
        name=name,
        grade_level=grade_level,
        description=description
    )
    return RedirectResponse(url="/subjects", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/subjects/{subject_id}/delete")
async def subjects_delete(
    subject_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await SubjectService.soft_delete(db, user.school_id, subject_id)
    return RedirectResponse(url="/subjects", status_code=status.HTTP_303_SEE_OTHER)


# ---------------------------------------------------------
# 4. DATA KELAS (Wali Kelas dari Guru)
# ---------------------------------------------------------

@router.get("/classrooms", response_class=HTMLResponse)
async def classrooms_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    ay_id = active_ay.id if active_ay else None

    classrooms, total_count, total_pages = await ClassroomService.get_list(
        db, user.school_id, academic_year_id=ay_id, page=page, limit=10, search=search
    )
    teachers_list = await TeacherService.get_all_active(db, user.school_id)

    return templates.TemplateResponse(
        request=request,
        name="classrooms/list.html",
        context={
            "user": user,
            "school": school,
            "classrooms": classrooms,
            "teachers_list": teachers_list,
            "active_ay": active_ay,
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "classrooms",
            "str": str,
            "range": range,
        }
    )


@router.post("/classrooms")
async def classrooms_create(
    request: Request,
    name: str = Form(...),
    grade_level: str = Form(...),
    homeroom_teacher_id: Optional[str] = Form(None),
    capacity: int = Form(32),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(
            url="/academic-years",
            status_code=status.HTTP_303_SEE_OTHER
        )

    wali_id = UUID(homeroom_teacher_id) if homeroom_teacher_id else None

    await ClassroomService.create(
        db=db,
        school_id=user.school_id,
        academic_year_id=active_ay.id,
        name=name,
        grade_level=grade_level,
        homeroom_teacher_id=wali_id,
        capacity=capacity
    )
    return RedirectResponse(url="/classrooms", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/classrooms/{classroom_id}/delete")
async def classrooms_delete(
    classroom_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await ClassroomService.soft_delete(db, user.school_id, classroom_id)
    return RedirectResponse(url="/classrooms", status_code=status.HTTP_303_SEE_OTHER)


# ---------------------------------------------------------
# DATA SISWA (PESERTA DIDIK)
# ---------------------------------------------------------

@router.get("/students", response_class=HTMLResponse)
async def students_page(
    request: Request,
    page: int = 1,
    classroom_id: Optional[str] = None,
    search: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    cid = UUID(classroom_id) if classroom_id else None
    students, total_count, total_pages = await StudentService.get_list(
        db, user.school_id, classroom_id=cid, page=page, limit=10, search=search
    )

    classrooms_list = await ClassroomService.get_all_active(db, user.school_id)

    return templates.TemplateResponse(
        request=request,
        name="students/list.html",
        context={
            "user": user,
            "school": school,
            "students": students,
            "classrooms_list": classrooms_list,
            "selected_class_id": classroom_id or "",
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "active_menu": "students",
            "str": str,
            "range": range,
        }
    )


@router.post("/students")
async def students_create(
    request: Request,
    nisn: str = Form(...),
    name: str = Form(...),
    gender: str = Form("L"),
    classroom_id: Optional[str] = Form(None),
    phone: Optional[str] = Form(None),
    email: Optional[str] = Form(None),
    address: Optional[str] = Form(None),
    nis: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    cid = UUID(classroom_id) if classroom_id else None
    await StudentService.create(
        db=db,
        school_id=user.school_id,
        classroom_id=cid,
        nisn=nisn,
        name=name,
        gender=gender,
        phone=phone,
        email=email,
        address=address,
        nis=nis
    )
    return RedirectResponse(url="/students", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/students/{student_id}/delete")
async def students_delete(
    student_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await StudentService.soft_delete(db, user.school_id, student_id)
    return RedirectResponse(url="/students", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/students/sample-excel")
async def students_sample_excel():
    """
    Mengunduh berkas template Excel contoh untuk impor massal siswa.
    """
    stream = StudentService.generate_sample_excel()
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=Template_Impor_Siswa.xlsx"}
    )


@router.post("/students/import")
async def students_import_excel(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    file_bytes = await file.read()
    await StudentService.import_from_excel(db, user.school_id, file_bytes)
    return RedirectResponse(url="/students", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/students/export-excel")
async def students_export_excel(
    request: Request,
    classroom_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    school_name = school.name if school else "Sekolah"
    cid = UUID(classroom_id) if classroom_id else None
    stream = await StudentService.export_to_excel(db, user.school_id, school_name=school_name, classroom_id=cid)
    filename = f"Data_Siswa_{school_name.replace(' ', '_')}.xlsx"
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


# ---------------------------------------------------------
# 5. JADWAL PELAJARAN (Atur Jadwal & Cetak)
# ---------------------------------------------------------

@router.get("/schedules", response_class=HTMLResponse)
async def schedules_page(
    request: Request,
    page: int = 1,
    classroom_id: Optional[str] = None,
    day_of_week: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(
            url="/academic-years",
            status_code=status.HTTP_303_SEE_OTHER
        )

    cid = UUID(classroom_id) if classroom_id else None
    dow = DayOfWeek(day_of_week) if day_of_week else None

    schedules, total_count, total_pages = await ScheduleService.get_list(
        db, user.school_id, academic_year_id=active_ay.id, classroom_id=cid, day_of_week=dow, page=page, limit=10
    )

    classrooms_list = await ClassroomService.get_all_active(db, user.school_id, academic_year_id=active_ay.id)
    subjects_list = await SubjectService.get_all_active(db, user.school_id)
    teachers_list = await TeacherService.get_all_active(db, user.school_id)

    return templates.TemplateResponse(
        request=request,
        name="schedules/list.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "schedules": schedules,
            "classrooms_list": classrooms_list,
            "subjects_list": subjects_list,
            "teachers_list": teachers_list,
            "days_list": list(DayOfWeek),
            "selected_class_id": classroom_id or "",
            "selected_day": day_of_week or "",
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "schedules",
            "str": str,
            "range": range,
        }
    )


@router.post("/schedules")
async def schedules_create(
    request: Request,
    classroom_id: str = Form(...),
    subject_id: str = Form(...),
    teacher_id: str = Form(...),
    day_of_week: str = Form(...),
    start_time: str = Form(...),
    end_time: str = Form(...),
    notes: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)

    s_time = datetime.strptime(start_time, "%H:%M").time()
    e_time = datetime.strptime(end_time, "%H:%M").time()

    await ScheduleService.create(
        db=db,
        school_id=user.school_id,
        academic_year_id=active_ay.id,
        classroom_id=UUID(classroom_id),
        subject_id=UUID(subject_id),
        teacher_id=UUID(teacher_id),
        day_of_week=DayOfWeek(day_of_week),
        start_time=s_time,
        end_time=e_time,
        notes=notes
    )
    return RedirectResponse(url="/schedules", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/schedules/print", response_class=HTMLResponse)
async def schedules_print_page(
    request: Request,
    classroom_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/schedules", status_code=status.HTTP_303_SEE_OTHER)

    cid = UUID(classroom_id) if classroom_id else None
    filter_class = None
    if cid:
        c_res = await db.execute(select(Classroom).where(Classroom.id == cid))
        filter_class = c_res.scalar_one_or_none()

    schedules = await ScheduleService.get_all_for_print(
        db, user.school_id, academic_year_id=active_ay.id, classroom_id=cid
    )

    return templates.TemplateResponse(
        request=request,
        name="schedules/print.html",
        context={
            "school": school,
            "active_ay": active_ay,
            "filter_class": filter_class,
            "schedules": schedules,
        }
    )


@router.post("/schedules/{schedule_id}/delete")
async def schedules_delete(
    schedule_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await ScheduleService.soft_delete(db, user.school_id, schedule_id)
    return RedirectResponse(url="/schedules", status_code=status.HTTP_303_SEE_OTHER)


# ---------------------------------------------------------
# 6. DATA GURU PIKET (1 atau lebih guru / hari & Cetak)
# ---------------------------------------------------------

@router.get("/duty-teachers", response_class=HTMLResponse)
async def duty_teachers_page(
    request: Request,
    page: int = 1,
    day_of_week: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(
            url="/academic-years",
            status_code=status.HTTP_303_SEE_OTHER
        )

    dow = DayOfWeek(day_of_week) if day_of_week else None
    duties, total_count, total_pages = await DutyTeacherService.get_list(
        db, user.school_id, academic_year_id=active_ay.id, day_of_week=dow, page=page, limit=10
    )
    teachers_list = await TeacherService.get_all_active(db, user.school_id)

    return templates.TemplateResponse(
        request=request,
        name="duty_teachers/list.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "duty_teachers": duties,
            "teachers_list": teachers_list,
            "days_list": list(DayOfWeek),
            "selected_day": day_of_week or "",
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "duty_teachers",
            "str": str,
            "range": range,
        }
    )


@router.post("/duty-teachers")
async def duty_teachers_create(
    request: Request,
    teacher_id: str = Form(...),
    day_of_week: str = Form(...),
    duty_role: str = Form("Guru Piket Utama"),
    notes: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)

    await DutyTeacherService.create(
        db=db,
        school_id=user.school_id,
        academic_year_id=active_ay.id,
        teacher_id=UUID(teacher_id),
        day_of_week=DayOfWeek(day_of_week),
        duty_role=duty_role,
        notes=notes
    )
    return RedirectResponse(url="/duty-teachers", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/duty-teachers/print", response_class=HTMLResponse)
async def duty_teachers_print_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/duty-teachers", status_code=status.HTTP_303_SEE_OTHER)

    duties = await DutyTeacherService.get_all_for_print(db, user.school_id, academic_year_id=active_ay.id)

    return templates.TemplateResponse(
        request=request,
        name="duty_teachers/print.html",
        context={
            "school": school,
            "active_ay": active_ay,
            "duty_teachers": duties,
        }
    )


@router.post("/duty-teachers/{duty_id}/delete")
async def duty_teachers_delete(
    duty_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    await DutyTeacherService.soft_delete(db, user.school_id, duty_id)
    return RedirectResponse(url="/duty-teachers", status_code=status.HTTP_303_SEE_OTHER)


# ---------------------------------------------------------
# 7. ABSENSI GURU DI KELAS (Foto & Auto Lokasi GPS)
# ---------------------------------------------------------

@router.get("/attendance", response_class=HTMLResponse)
async def attendance_page(
    request: Request,
    teacher_id: Optional[str] = None,
    success_msg: Optional[str] = None,
    error_msg: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(
            url="/academic-years",
            status_code=status.HTTP_303_SEE_OTHER
        )

    tid = UUID(teacher_id) if teacher_id else None
    current_teacher = await AttendanceService.get_teacher_by_user_or_id(
        db, user.school_id, user, selected_teacher_id=tid
    )

    teachers_list = await TeacherService.get_all_active(db, user.school_id)
    today_date = datetime.now().date()
    today_dow = AttendanceService.get_today_day_of_week(today_date)
    today_day_name = today_dow.value if today_dow else "Minggu (Hari Libur)"

    today_schedules = []
    if current_teacher:
        today_schedules = await AttendanceService.get_schedules_for_attendance(
            db, user.school_id, academic_year_id=active_ay.id, teacher_id=current_teacher.id, target_date=today_date
        )

    return templates.TemplateResponse(
        request=request,
        name="attendance/index.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "current_teacher": current_teacher,
            "teachers_list": teachers_list,
            "today_schedules": today_schedules,
            "today_date": today_date,
            "today_day_name": today_day_name,
            "success_msg": success_msg,
            "error_msg": error_msg,
            "active_menu": "attendance",
            "str": str,
        }
    )


@router.post("/attendance/submit")
async def attendance_submit(
    request: Request,
    schedule_id: str = Form(...),
    teacher_id: str = Form(...),
    latitude: float = Form(...),
    longitude: float = Form(...),
    photo_base64: Optional[str] = Form(None),
    location_accuracy: Optional[float] = Form(None),
    attendance_status: str = Form("Hadir", alias="status"),
    teaching_material: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    device_info: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    user, _ = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/academic-years", status_code=status.HTTP_303_SEE_OTHER)

    # Validasi koordinat GPS (Wajib Aktif)
    if latitude == 0.0 or longitude == 0.0 or latitude is None or longitude is None:
        return RedirectResponse(
            url="/attendance",
            status_code=status.HTTP_303_SEE_OTHER
        )

    # Validasi Bukti Foto Kamera di Kelas
    if not photo_base64 or len(photo_base64.strip()) < 50:
        return RedirectResponse(
            url="/attendance",
            status_code=status.HTTP_303_SEE_OTHER
        )

    att_status = AttendanceStatus(attendance_status) if attendance_status in [s.value for s in AttendanceStatus] else AttendanceStatus.HADIR

    success, msg, _ = await AttendanceService.record_attendance(
        db=db,
        school_id=user.school_id,
        academic_year_id=active_ay.id,
        schedule_id=UUID(schedule_id),
        teacher_id=UUID(teacher_id),
        latitude=latitude,
        longitude=longitude,
        photo_base64=photo_base64,
        location_accuracy=location_accuracy,
        status=att_status,
        teaching_material=teaching_material,
        notes=notes,
        device_info=device_info
    )

    return RedirectResponse(url="/attendance", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/attendance/history", response_class=HTMLResponse)
async def attendance_history_page(
    request: Request,
    page: int = 1,
    filter_date: Optional[str] = None,
    teacher_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    ay_id = active_ay.id if active_ay else None

    f_date = datetime.strptime(filter_date, "%Y-%m-%d").date() if filter_date else None
    t_id = UUID(teacher_id) if teacher_id else None

    # Jika role guru biasa, otomatis batasi hanya melihat riwayat dirinya sendiri
    if user.role == UserRole.GURU:
        my_teacher = await AttendanceService.get_teacher_by_user_or_id(db, user.school_id, user)
        if my_teacher:
            t_id = my_teacher.id

    attendances, total_count, total_pages = await AttendanceService.get_history(
        db=db,
        school_id=user.school_id,
        academic_year_id=ay_id,
        teacher_id=t_id,
        filter_date=f_date,
        page=page,
        limit=10
    )

    teachers_list = await TeacherService.get_all_active(db, user.school_id)

    return templates.TemplateResponse(
        request=request,
        name="attendance/history.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "attendances": attendances,
            "teachers_list": teachers_list,
            "selected_date": filter_date or "",
            "selected_teacher_id": teacher_id or "",
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "active_menu": "attendance_history",
            "str": str,
            "range": range,
        }
    )


# ---------------------------------------------------------
# 8. LAPORAN & REKAPITULASI KEPALA SEKOLAH
# ---------------------------------------------------------

@router.get("/principal/reports", response_class=HTMLResponse)
async def principal_reports_page(
    request: Request,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Halaman Rekapitulasi Presensi Guru untuk Kepala Sekolah & Operator.
    """
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    s_date = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else None
    e_date = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else None

    reports = await AttendanceService.get_rekap_report(
        db=db,
        school_id=user.school_id,
        academic_year_id=active_ay.id,
        start_date=s_date,
        end_date=e_date
    )

    return templates.TemplateResponse(
        request=request,
        name="principal/reports.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "reports": reports,
            "start_date": start_date or "",
            "end_date": end_date or "",
            "active_menu": "principal_reports"
        }
    )


@router.get("/principal/reports/print", response_class=HTMLResponse)
async def principal_reports_print(
    request: Request,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Format Cetak Dokumen Resmi PDF / Lembar Evaluasi Presensi Guru.
    """
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    s_date = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else None
    e_date = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else None

    reports = []
    if active_ay:
        reports = await AttendanceService.get_rekap_report(
            db=db,
            school_id=user.school_id,
            academic_year_id=active_ay.id,
            start_date=s_date,
            end_date=e_date
        )

    return templates.TemplateResponse(
        request=request,
        name="principal/print_report.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "reports": reports,
            "start_date": start_date or "",
            "end_date": end_date or "",
            "now": datetime.now()
        }
    )


@router.get("/principal/reports/export-excel")
async def principal_reports_export_excel(
    request: Request,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Ekspor berkas rekapitulasi kehadiran pendidik ke format Excel rapih.
    """
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    if not active_ay:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    school_name = school.name if school else "Sekolah"
    s_date = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else None
    e_date = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else None

    reports = await AttendanceService.get_rekap_report(
        db=db,
        school_id=user.school_id,
        academic_year_id=active_ay.id,
        start_date=s_date,
        end_date=e_date
    )
    period_label = f"{start_date or 'Awal Periode'} s.d {end_date or 'Hari Ini'}"
    stream = AttendanceService.export_rekap_excel(
        school_name=school_name,
        period_label=period_label,
        rekap_data=reports
    )
    filename = f"Rekap_Presensi_Guru_{school_name.replace(' ', '_')}.xlsx"
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


# ---------------------------------------------------------
# 9. HALAMAN KHUSUS PERAN GURU
# ---------------------------------------------------------

@router.get("/teacher/my-schedules", response_class=HTMLResponse)
async def teacher_my_schedules_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Jadwal Mengajar Saya (Pribadi Guru) dalam satu minggu.
    """
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    my_teacher = await AttendanceService.get_teacher_by_user_or_id(db, user.school_id, user)

    schedules = []
    if active_ay and my_teacher:
        schedules = await ScheduleService.get_by_teacher(
            db=db,
            school_id=user.school_id,
            academic_year_id=active_ay.id,
            teacher_id=my_teacher.id
        )

    day_schedules = {d: [] for d in ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu"]}
    for s in schedules:
        dow_val = s.day_of_week.value if hasattr(s.day_of_week, "value") else str(s.day_of_week)
        if dow_val in day_schedules:
            day_schedules[dow_val].append(s)

    return templates.TemplateResponse(
        request=request,
        name="teacher/my_schedules.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "my_teacher": my_teacher,
            "schedules": schedules,
            "day_schedules": day_schedules,
            "active_menu": "my_schedules"
        }
    )


@router.get("/teacher/my-attendance", response_class=HTMLResponse)
async def teacher_my_attendance_page(
    request: Request,
    page: int = 1,
    db: AsyncSession = Depends(get_db)
):
    """
    Riwayat Presensi Pribadi Guru.
    """
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    my_teacher = await AttendanceService.get_teacher_by_user_or_id(db, user.school_id, user)

    attendances = []
    total_count = 0
    total_pages = 1

    if active_ay and my_teacher:
        attendances, total_count, total_pages = await AttendanceService.get_history(
            db=db,
            school_id=user.school_id,
            academic_year_id=active_ay.id,
            teacher_id=my_teacher.id,
            page=page,
            limit=10
        )

    return templates.TemplateResponse(
        request=request,
        name="teacher/my_attendance.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "my_teacher": my_teacher,
            "attendances": attendances,
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "active_menu": "my_attendance",
            "str": str,
            "range": range
        }
    )


# ---------------------------------------------------------
# 10. HALAMAN KHUSUS PERAN SISWA
# ---------------------------------------------------------

@router.get("/student/my-class-schedule", response_class=HTMLResponse)
async def student_my_class_schedule_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """
    Jadwal Pelajaran Kelas Saya (Pribadi Siswa) dalam satu minggu.
    """
    user, school = await _get_auth_context(request, db)
    if not user or not user.school_id:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    active_ay = await AcademicYearService.get_active(db, user.school_id)
    student = await StudentService.get_by_user_id(db, user.id)

    schedules = []
    if active_ay and student and student.classroom_id:
        schedules = await ScheduleService.get_all_for_print(
            db=db,
            school_id=user.school_id,
            academic_year_id=active_ay.id,
            classroom_id=student.classroom_id
        )

    day_schedules = {d: [] for d in ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu"]}
    for s in schedules:
        dow_val = s.day_of_week.value if hasattr(s.day_of_week, "value") else str(s.day_of_week)
        if dow_val in day_schedules:
            day_schedules[dow_val].append(s)

    return templates.TemplateResponse(
        request=request,
        name="student/schedule.html",
        context={
            "user": user,
            "school": school,
            "active_ay": active_ay,
            "student": student,
            "classroom": student.classroom if student else None,
            "schedules": schedules,
            "day_schedules": day_schedules,
            "active_menu": "student_schedule"
        }
    )


# ---------------------------------------------------------
# 11. MANAJEMEN AKUN PENGGUNA SEKOLAH
# ---------------------------------------------------------

@router.get("/school/users", response_class=HTMLResponse)
async def school_users_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    role: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Halaman Kelola Akun Pengguna Sekolah (Superadmin & Operator Sekolah).
    """
    user, school = await _get_auth_context(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    if user.role not in [UserRole.SUPERADMIN, UserRole.OPERATOR_SEKOLAH]:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    # Superadmin dapat melihat pengguna global atau spesifik sekolah
    target_school_id = None if user.role == UserRole.SUPERADMIN else user.school_id
    role_filter = UserRole(role) if role in [r.value for r in UserRole] else None

    users_list, total_count, total_pages = await AuthService.get_school_users(
        db=db,
        school_id=target_school_id,
        page=page,
        limit=10,
        search=search,
        role=role_filter
    )

    return templates.TemplateResponse(
        request=request,
        name="school_users/list.html",
        context={
            "user": user,
            "school": school,
            "users": users_list,
            "page": page,
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "selected_role": role or "",
            "roles": [UserRole.SUPERADMIN, UserRole.OPERATOR_SEKOLAH, UserRole.KEPALA_SEKOLAH, UserRole.GURU, UserRole.SISWA],
            "active_menu": "school_users",
            "str": str,
            "range": range
        }
    )


@router.post("/school/users")
async def school_users_create(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    role: str = Form(...),
    nip: Optional[str] = Form(None),
    phone: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db)
):
    """
    Menambahkan Akun Pengguna Baru ke Sekolah / Sistem.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role not in [UserRole.SUPERADMIN, UserRole.OPERATOR_SEKOLAH]:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    target_role = UserRole(role) if role in [r.value for r in UserRole] else UserRole.GURU
    target_school_id = None if (user.role == UserRole.SUPERADMIN and target_role == UserRole.SUPERADMIN) else user.school_id

    await AuthService.create_school_user(
        db=db,
        school_id=target_school_id,
        email=email,
        password=password,
        full_name=full_name,
        role=target_role,
        phone=phone,
        nip=nip
    )

    response = RedirectResponse(url="/school/users", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, "Akun pengguna baru berhasil ditambahkan.", "success")
    return response


# ---------------------------------------------------------
# AUDIT LOG ISO/IEC 27001:2022
# ---------------------------------------------------------

@router.get("/audit-logs", response_class=HTMLResponse)
async def audit_logs_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    severity: Optional[str] = None,
    action: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Halaman Pemantauan Audit Log Keamanan & Aktivitas Sistem (ISO/IEC 27001:2022).
    Paginasi 10 data per halaman + pencarian + filter severity.
    """
    user, school = await _get_auth_context(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    if user.role not in [UserRole.SUPERADMIN, UserRole.OPERATOR_SEKOLAH, UserRole.KEPALA_SEKOLAH]:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    logs, total_count = await AuditService.get_logs_paginated(
        db=db,
        user=user,
        page=max(page, 1),
        per_page=10,
        search=search,
        severity=severity,
        action=action,
    )
    total_pages = ceil(total_count / 10) if total_count > 0 else 1

    return templates.TemplateResponse(
        request=request,
        name="audit_logs/list.html",
        context={
            "user": user,
            "school": school,
            "logs": logs,
            "page": max(page, 1),
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "selected_severity": severity or "",
            "selected_action": action or "",
            "active_menu": "audit_logs",
            "str": str,
            "range": range,
        },
    )


@router.get("/audit-logs/export-excel")
async def audit_logs_export_excel(
    request: Request,
    search: Optional[str] = None,
    severity: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Ekspor Audit Log ISO/IEC 27001:2022 ke file Excel (.xlsx) terformat profesional.
    """
    user, school = await _get_auth_context(request, db)
    if not user or user.role not in [UserRole.SUPERADMIN, UserRole.OPERATOR_SEKOLAH, UserRole.KEPALA_SEKOLAH]:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    logs, _ = await AuditService.get_logs_paginated(
        db=db,
        user=user,
        page=1,
        per_page=2000,
        search=search,
        severity=severity,
    )

    headers = ["No", "Waktu (UTC)", "Aktor / Email", "Peran", "Aksi", "Sumber Daya", "Severity", "IP Address", "Path", "Status"]
    rows = [
        [
            idx,
            log.created_at.strftime("%Y-%m-%d %H:%M:%S") if log.created_at else "-",
            log.actor_email or "Sistem / Anonim",
            (log.actor_role or "-").upper(),
            log.action,
            log.resource_type,
            log.severity,
            log.ip_address or "-",
            log.request_path or "-",
            log.status_code,
        ]
        for idx, log in enumerate(logs, start=1)
    ]

    school_label = school.name if school else "Nasional (Semua Sekolah)"
    excel_io = ExcelExportService.create_styled_workbook(
        title="Laporan Audit Log Keamanan Sistem (ISO/IEC 27001:2022)",
        school_name=school_label,
        headers=headers,
        rows=rows,
        sheet_name="Audit Log ISO",
    )
    filename = f"Audit_Log_ISO27001_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        excel_io,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ---------------------------------------------------------
# SUPERADMIN: DATA POKOK SEKOLAH SE-INDONESIA (JSON LOKAL)
# ---------------------------------------------------------

@router.get("/superadmin/master-schools", response_class=HTMLResponse)
async def superadmin_master_schools_page(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    status_filter: Optional[str] = None,
    jenjang: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Halaman Superadmin untuk mengelola Data Pokok Sekolah se-Indonesia dari file JSON lokal
    yang disinkronkan dari API Dapodik (arv-fazriansyah/api-data-sekolah-indonesia).
    Paginasi 10 data per halaman + pencarian + filter jenjang & status Negeri/Swasta.
    """
    user, school = await _get_auth_context(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    if user.role != UserRole.SUPERADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Halaman Data Pokok Sekolah Nasional hanya dapat diakses oleh Super Administrator.",
        )

    items, total_count, total_pages = MasterSchoolService.list_paginated(
        page=max(page, 1),
        per_page=10,
        search=search,
        status_filter=status_filter,
        jenjang=jenjang,
    )
    stats = MasterSchoolService.get_stats()

    return templates.TemplateResponse(
        request=request,
        name="superadmin/master_schools.html",
        context={
            "user": user,
            "school": school,
            "schools": items,
            "stats": stats,
            "page": min(max(page, 1), total_pages),
            "total_count": total_count,
            "total_pages": total_pages,
            "search": search or "",
            "status_filter": status_filter or "",
            "jenjang": jenjang or "",
            "active_menu": "master_schools",
            "range": range,
        },
    )


@router.get("/superadmin/master-schools/data")
async def superadmin_master_schools_data(
    request: Request,
    page: int = 1,
    search: Optional[str] = None,
    status_filter: Optional[str] = None,
    jenjang: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Endpoint SPA JSON untuk memuat ulang tabel, paginasi 10/halaman, pencarian,
    dan statistik kartu secara instan tanpa reload halaman penuh.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    items, total_count, total_pages = MasterSchoolService.list_paginated(
        page=max(page, 1),
        per_page=10,
        search=search,
        status_filter=status_filter,
        jenjang=jenjang,
    )
    stats = MasterSchoolService.get_stats()
    return JSONResponse(
        {
            "ok": True,
            "stats": stats,
            "schools": items,
            "page": min(max(page, 1), total_pages),
            "total_count": total_count,
            "total_pages": total_pages,
        }
    )


@router.post("/superadmin/master-schools/sync-stream")
async def superadmin_master_schools_sync_stream(
    request: Request,
    mode: str = Form("region"),
    kode_prov: Optional[str] = Form(""),
    kode_kab: Optional[str] = Form(""),
    kode_kec: Optional[str] = Form(""),
    bentuk: Optional[str] = Form("SMP"),
    status_filter: Optional[str] = Form(""),
    npsn: Optional[str] = Form(""),
    include_details: Optional[str] = Form("0"),
    db: AsyncSession = Depends(get_db),
):
    """
    Endpoint Streaming Real-Time (NDJSON) untuk animasi progress crawl Kemendikdasmen RI
    tanpa reload halaman (SPA). Mengirimkan persentase, kecamatan, dan nama sekolah yang sedang diproses.
    """
    import json as _json

    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    crawl_details = str(include_details or "0").lower() in ("1", "true", "on", "yes")

    async def _event_generator():
        final_ev = None
        async for ev in MasterSchoolService.crawl_stream(
            mode=mode,
            kode_prov=kode_prov or "",
            kode_kab=kode_kab or "",
            kode_kec=kode_kec or "",
            bentuk=bentuk or "SMP",
            status_filter=status_filter or "",
            npsn=npsn or "",
            include_details=crawl_details,
            actor_id=user.id,
        ):
            if ev.get("stage") == "done":
                final_ev = ev
            yield _json.dumps(ev, ensure_ascii=False) + "\n"

        if final_ev is not None:
            await AuditService.log_event(
                None,
                action="CRAWL_KEMENDIKDASMEN_STREAM",
                resource_type="master_schools_json",
                user=user,
                request=request,
                status_code=200 if final_ev.get("ok") else 400,
                severity="INFO" if final_ev.get("ok") else "WARNING",
                details={
                    "mode": mode,
                    "kode_prov": kode_prov,
                    "kode_kab": kode_kab,
                    "kode_kec": kode_kec,
                    "bentuk": bentuk,
                    "include_details": crawl_details,
                    "added": final_ev.get("added", 0),
                    "enriched": final_ev.get("enriched", 0),
                },
            )

    return StreamingResponse(
        _event_generator(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/superadmin/master-schools/regions")
async def superadmin_master_schools_regions(
    request: Request,
    level: int = 0,
    kode: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Endpoint JSON daftar wilayah resmi langsung dari Kemendikdasmen RI:
    - level=0 : Daftar seluruh Provinsi
    - level=1 : Daftar Kabupaten/Kota berdasarkan kode Provinsi
    - level=2 : Daftar Kecamatan berdasarkan kode Kabupaten/Kota
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    try:
        if level == 0:
            items = await KemendikdasmenCrawler.fetch_provinces()
        elif level == 1 and kode:
            items = await KemendikdasmenCrawler.fetch_regencies(kode)
        elif level == 2 and kode:
            items = await KemendikdasmenCrawler.fetch_districts(kode)
        else:
            items = []
        return JSONResponse({"ok": True, "items": items})
    except Exception as exc:
        return JSONResponse({"ok": False, "items": [], "error": str(exc)}, status_code=502)


@router.post("/superadmin/master-schools/sync")
async def superadmin_master_schools_sync(
    request: Request,
    mode: str = Form("region"),
    kode_prov: Optional[str] = Form(""),
    kode_kab: Optional[str] = Form(""),
    kode_kec: Optional[str] = Form(""),
    bentuk: Optional[str] = Form("SMP"),
    status_filter: Optional[str] = Form(""),
    npsn: Optional[str] = Form(""),
    include_details: Optional[str] = Form("0"),
    db: AsyncSession = Depends(get_db),
):
    """
    Crawl data pokok sekolah langsung dari sumber resmi Kemendikdasmen RI
    (https://referensi.data.kemendikdasmen.go.id/satpen/dikdas/000000/0) ke file JSON lokal.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    crawl_details = str(include_details or "0").lower() in ("1", "true", "on", "yes")
    ok, msg, count, redirect_kw = await MasterSchoolService.crawl_from_kemendikdasmen(
        mode=mode,
        kode_prov=kode_prov or "",
        kode_kab=kode_kab or "",
        kode_kec=kode_kec or "",
        bentuk=bentuk or "SMP",
        status_filter=status_filter or "",
        npsn=npsn or "",
        include_details=crawl_details,
        actor_id=user.id,
    )
    await AuditService.log_event(
        db,
        action="CRAWL_KEMENDIKDASMEN",
        resource_type="master_schools_json",
        user=user,
        request=request,
        status_code=200 if ok else 400,
        severity="INFO" if ok else "WARNING",
        details={
            "mode": mode,
            "kode_prov": kode_prov,
            "kode_kab": kode_kab,
            "kode_kec": kode_kec,
            "bentuk": bentuk,
            "status_filter": status_filter,
            "npsn": npsn,
            "added": count,
            "ok": ok,
        },
    )
    redirect_url = "/superadmin/master-schools"
    if ok and redirect_kw:
        from urllib.parse import urlencode
        params = {"search": redirect_kw}
        if bentuk and bentuk.upper() != "ALL" and mode == "region":
            params["jenjang"] = bentuk.upper()
        redirect_url = "/superadmin/master-schools?" + urlencode(params)
    response = RedirectResponse(url=redirect_url, status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, msg, "success" if ok else "error")
    return response


@router.post("/superadmin/master-schools/save")
async def superadmin_master_schools_save(
    request: Request,
    record_id: Optional[str] = Form(None),
    npsn: str = Form(...),
    nama: str = Form(...),
    bentuk_pendidikan: str = Form("SMP"),
    status_satuan_pendidikan: str = Form("Negeri"),
    alamat_jalan: Optional[str] = Form(""),
    nama_desa: Optional[str] = Form(""),
    nama_kecamatan: Optional[str] = Form(""),
    nama_kabupaten: Optional[str] = Form(""),
    nama_provinsi: Optional[str] = Form(""),
    akreditasi: Optional[str] = Form(""),
    nomor_telepon: Optional[str] = Form(""),
    email: Optional[str] = Form(""),
    website: Optional[str] = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """
    Tambah atau ubah data pokok sekolah pada file JSON lokal.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    ok, msg, saved = MasterSchoolService.create_or_update(
        record_id=record_id.strip() if record_id else None,
        npsn=npsn,
        nama=nama,
        bentuk_pendidikan=bentuk_pendidikan,
        status_satuan_pendidikan=status_satuan_pendidikan,
        alamat_jalan=alamat_jalan or "",
        nama_desa=nama_desa or "",
        nama_kecamatan=nama_kecamatan or "",
        nama_kabupaten=nama_kabupaten or "",
        nama_provinsi=nama_provinsi or "",
        akreditasi=akreditasi or "",
        nomor_telepon=nomor_telepon or "",
        email=email or "",
        website=website or "",
        actor_id=user.id,
    )
    if request.headers.get("X-Requested-With") == "fetch":
        return JSONResponse({"ok": ok, "message": msg})
    response = RedirectResponse(url="/superadmin/master-schools", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, msg, "success" if ok else "error")
    return response


@router.post("/superadmin/master-schools/{record_id}/delete")
async def superadmin_master_schools_delete(
    record_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Soft delete 1 entri data pokok sekolah di JSON lokal.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    ok, msg = MasterSchoolService.soft_delete(record_id, actor_id=user.id)
    if request.headers.get("X-Requested-With") == "fetch":
        return JSONResponse({"ok": ok, "message": msg})
    response = RedirectResponse(url="/superadmin/master-schools", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, msg, "success" if ok else "error")
    return response


@router.post("/superadmin/master-schools/enrich/{npsn}")
async def superadmin_master_schools_enrich(
    npsn: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Lengkapi detail 1 sekolah (Provinsi, Kabupaten, Kecamatan, Akreditasi, Kontak, GPS) dari Kemendikdasmen RI.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    ok, msg, _ = await MasterSchoolService.lookup_by_npsn(npsn, fetch_remote_if_missing=True, actor_id=user.id)
    if request.headers.get("X-Requested-With") == "fetch":
        return JSONResponse({"ok": ok, "message": msg})
    response = RedirectResponse(url=f"/superadmin/master-schools?search={npsn}", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(response, msg, "success" if ok else "error")
    return response


@router.get("/superadmin/master-schools/export-excel")
async def superadmin_master_schools_export_excel(
    request: Request,
    search: Optional[str] = None,
    status_filter: Optional[str] = None,
    jenjang: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Export Data Pokok Sekolah Indonesia (JSON Lokal) ke Excel (.xlsx) dengan AutoFilter & Freeze Panes.
    """
    user, _ = await _get_auth_context(request, db)
    if not user or user.role != UserRole.SUPERADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akses ditolak.")

    items = MasterSchoolService.get_all_filtered(
        search=search,
        status_filter=status_filter,
        jenjang=jenjang,
        max_rows=5000,
    )
    headers = [
        "No", "NPSN", "Nama Sekolah", "Jenjang", "Status", "Akreditasi",
        "Alamat", "Desa / Kelurahan", "Kecamatan", "Kabupaten / Kota", "Provinsi", "Telepon", "Email"
    ]
    rows = [
        [
            idx,
            s.get("npsn") or "-",
            s.get("nama") or "-",
            s.get("bentuk_pendidikan") or "SMP",
            s.get("status_satuan_pendidikan") or "-",
            s.get("akreditasi") or "-",
            s.get("alamat_jalan") or "-",
            s.get("nama_desa") or "-",
            s.get("nama_kecamatan") or "-",
            s.get("nama_kabupaten") or "-",
            s.get("nama_provinsi") or "-",
            s.get("nomor_telepon") or "-",
            s.get("email") or "-",
        ]
        for idx, s in enumerate(items, start=1)
    ]

    excel_io = ExcelExportService.create_styled_workbook(
        title="Data Pokok Sekolah Indonesia (Referensi Dapodik Lokal)",
        school_name="Nasional — Super Administrator",
        headers=headers,
        rows=rows,
        sheet_name="Data Pokok Sekolah",
        subtitle_note=f"Filter: {search or 'Semua'} | Status: {status_filter or 'Semua'}",
    )
    filename = f"Data_Pokok_Sekolah_Indonesia_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        excel_io,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ---------------------------------------------------------
# PROFIL PENGGUNA (GANTI NAMA, FOTO & KATA SANDI)
# ---------------------------------------------------------

@router.get("/profile", response_class=HTMLResponse)
async def profile_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Halaman Profil Pengguna untuk mengubah nama lengkap, foto profil, dan kata sandi.
    Informasi lain (email, peran, NIP, telepon, sekolah) bersifat readonly.
    """
    user, school = await _get_auth_context(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    return templates.TemplateResponse(
        request=request,
        name="profile/index.html",
        context={
            "user": user,
            "school": school,
            "active_menu": "profile",
        },
    )


@router.post("/profile/update")
async def profile_update(
    request: Request,
    full_name: str = Form(...),
    avatar: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db),
):
    """
    Memperbarui nama lengkap dan foto profil pengguna (validasi anti-deface + UUIDv7).
    """
    import os as _os

    is_spa = request.headers.get("X-Requested-With") == "fetch"
    user, _ = await _get_auth_context(request, db)
    if not user:
        if is_spa:
            return JSONResponse({"ok": False, "message": "Sesi login telah berakhir."}, status_code=401)
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    clean_name = sanitize_text(full_name, 255) or ""
    if len(clean_name) < 2:
        msg = "Nama lengkap minimal 2 karakter."
        if is_spa:
            return JSONResponse({"ok": False, "message": msg}, status_code=400)
        resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
        set_flash_toast(resp, msg, "error")
        return resp

    new_avatar_url = user.avatar_url
    if avatar and avatar.filename:
        raw_bytes = await avatar.read()
        if raw_bytes:
            valid, err_msg, ext = validate_image_upload(raw_bytes, avatar.filename, max_bytes=5 * 1024 * 1024)
            if not valid:
                if is_spa:
                    return JSONResponse({"ok": False, "message": err_msg}, status_code=400)
                resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
                set_flash_toast(resp, err_msg, "error")
                return resp

            upload_dir = _os.path.join("app", "static", "uploads", "avatars")
            _os.makedirs(upload_dir, exist_ok=True)
            fname = f"avatar_{uuid7().hex}{ext}"
            fpath = _os.path.join(upload_dir, fname)
            with open(fpath, "wb") as f:
                f.write(raw_bytes)
            new_avatar_url = f"/static/uploads/avatars/{fname}"

    user.full_name = clean_name
    user.avatar_url = new_avatar_url
    user.updated_by = user.id
    await db.commit()
    await db.refresh(user)

    await AuditService.log_event(
        db,
        action="UPDATE_PROFILE",
        resource_type="user",
        resource_id=user.id,
        user=user,
        request=request,
        status_code=200,
        severity="INFO",
        details={"full_name": user.full_name, "avatar_updated": bool(avatar and avatar.filename)},
    )

    msg = "Profil berhasil diperbarui."
    if is_spa:
        return JSONResponse(
            {
                "ok": True,
                "message": msg,
                "full_name": user.full_name,
                "avatar_url": user.avatar_url or "",
            }
        )
    resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(resp, msg, "success")
    return resp


@router.post("/profile/password")
async def profile_change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    """
    Mengganti kata sandi pengguna aktif dengan validasi kata sandi lama dan kebijakan keamanan.
    """
    is_spa = request.headers.get("X-Requested-With") == "fetch"
    user, _ = await _get_auth_context(request, db)
    if not user:
        if is_spa:
            return JSONResponse({"ok": False, "message": "Sesi login telah berakhir."}, status_code=401)
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    if not verify_password(current_password, user.hashed_password):
        msg = "Kata sandi saat ini tidak sesuai."
        await AuditService.log_event(
            db,
            action="CHANGE_PASSWORD_FAILED",
            resource_type="user",
            resource_id=user.id,
            user=user,
            request=request,
            status_code=400,
            severity="WARNING",
            details={"reason": msg},
        )
        if is_spa:
            return JSONResponse({"ok": False, "message": msg}, status_code=400)
        resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
        set_flash_toast(resp, msg, "error")
        return resp

    if len(new_password) < 8:
        msg = "Kata sandi baru minimal 8 karakter."
        if is_spa:
            return JSONResponse({"ok": False, "message": msg}, status_code=400)
        resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
        set_flash_toast(resp, msg, "error")
        return resp

    if new_password != confirm_password:
        msg = "Konfirmasi kata sandi baru tidak cocok."
        if is_spa:
            return JSONResponse({"ok": False, "message": msg}, status_code=400)
        resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
        set_flash_toast(resp, msg, "error")
        return resp

    user.hashed_password = get_password_hash(new_password)
    user.updated_by = user.id
    await db.commit()

    await AuditService.log_event(
        db,
        action="CHANGE_PASSWORD",
        resource_type="user",
        resource_id=user.id,
        user=user,
        request=request,
        status_code=200,
        severity="INFO",
    )

    msg = "Kata sandi berhasil diperbarui."
    if is_spa:
        return JSONResponse({"ok": True, "message": msg})
    resp = RedirectResponse(url="/profile", status_code=status.HTTP_303_SEE_OTHER)
    set_flash_toast(resp, msg, "success")
    return resp
