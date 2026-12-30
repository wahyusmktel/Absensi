"""
Skrip Inisialisasi Database dan Akun Bawaan (Super Admin).
Membuat skema tabel secara otomatis, menjalankan migrasi aman kolom audit (created_by, updated_by)
pada tabel eksisting, dan memasukkan akun Super Administrator awal jika belum tersedia.
"""

from sqlalchemy import select, text
from app.core.config import settings
from app.core.database import async_engine, AsyncSessionLocal, Base
from app.core.security import get_password_hash
from app.models.models import User, UserRole

# Daftar tabel yang wajib memiliki kolom audit created_by dan updated_by
AUDIT_TABLES = [
    "schools",
    "users",
    "academic_years",
    "teachers",
    "subjects",
    "classrooms",
    "schedules",
    "duty_teachers",
    "teacher_attendances",
    "students",
    "audit_logs",
]


async def _ensure_audit_columns(conn):
    """
    Menambahkan kolom created_by dan updated_by (beserta relasi FK ke users.id) secara idempoten
    pada tabel PostgreSQL yang sudah ada sebelumnya agar data lama tetap aman.
    """
    for table in AUDIT_TABLES:
        await conn.execute(
            text(
                f"ALTER TABLE IF EXISTS {table} "
                f"ADD COLUMN IF NOT EXISTS created_by UUID REFERENCES users(id) ON DELETE SET NULL"
            )
        )
        await conn.execute(
            text(
                f"ALTER TABLE IF EXISTS {table} "
                f"ADD COLUMN IF NOT EXISTS updated_by UUID REFERENCES users(id) ON DELETE SET NULL"
            )
        )
        await conn.execute(
            text(f"CREATE INDEX IF NOT EXISTS ix_{table}_created_by ON {table} (created_by)")
        )
        await conn.execute(
            text(f"CREATE INDEX IF NOT EXISTS ix_{table}_updated_by ON {table} (updated_by)")
        )


async def init_db():
    """
    Membuat semua tabel database PostgreSQL yang terdefinisi pada Base SQLAlchemy,
    memastikan kolom audit created_by/updated_by terpasang,
    serta memasukkan akun Super Administrator awal dari konfigurasi .env.
    """
    # 1. Buat tabel baru (termasuk audit_logs) jika belum ada
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_audit_columns(conn)

    # 2. Buat akun Super Admin jika belum ada
    async with AsyncSessionLocal() as session:
        query = select(User).where(User.email == settings.SUPERADMIN_EMAIL.lower())
        result = await session.execute(query)
        superadmin = result.scalar_one_or_none()

        if not superadmin:
            superadmin = User(
                email=settings.SUPERADMIN_EMAIL.lower(),
                hashed_password=get_password_hash(settings.SUPERADMIN_PASSWORD),
                full_name=settings.SUPERADMIN_NAME,
                role=UserRole.SUPERADMIN,
                nip="000000000000000000",
                is_active=True,
            )
            session.add(superadmin)
            await session.commit()
            print(f"[INIT DB] Super Admin berhasil dibuat: {settings.SUPERADMIN_EMAIL}")
        else:
            print(f"[INIT DB] Super Admin sudah tersedia: {settings.SUPERADMIN_EMAIL}")
