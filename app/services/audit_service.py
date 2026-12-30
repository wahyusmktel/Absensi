"""
Layanan Audit Log Keamanan & Aktivitas Sistem sesuai standar ISO/IEC 27001:2022 (Kontrol A.8.15).
Mencatat seluruh aksi pengguna (login, logout, CRUD, soft delete, export, import) serta peristiwa keamanan
(pemblokiran WAF, pelanggaran CSRF, rate limit) ke dalam tabel audit_logs.
"""

import json
import uuid
from typing import Any, Dict, List, Optional, Tuple
from fastapi import Request
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.models.models import AuditLog, User, UserRole


def _extract_client_ip(request: Optional[Request]) -> Optional[str]:
    if not request:
        return None
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    if request.client:
        return str(request.client.host)[:64]
    return None


class AuditService:
    """
    Service terpusat untuk pencatatan dan pembacaan Audit Log ISO/IEC 27001:2022.
    """

    @staticmethod
    async def log_event(
        db: Optional[AsyncSession],
        *,
        action: str,
        resource_type: str,
        resource_id: Optional[Any] = None,
        user: Optional[User] = None,
        user_id: Optional[uuid.UUID] = None,
        school_id: Optional[uuid.UUID] = None,
        actor_email: Optional[str] = None,
        actor_role: Optional[str] = None,
        request: Optional[Request] = None,
        status_code: int = 200,
        severity: str = "INFO",
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Mencatat satu entri audit log ke tabel audit_logs secara aman.
        Tidak menggagalkan transaksi utama jika terjadi kendala penulisan log.
        """
        try:
            resolved_user_id = user.id if user else user_id
            resolved_school_id = (user.school_id if user else None) or school_id
            resolved_email = (user.email if user else None) or actor_email
            resolved_role = (
                user.role.value if (user and hasattr(user.role, "value")) else (str(user.role) if user else actor_role)
            )

            entry = AuditLog(
                school_id=resolved_school_id,
                user_id=resolved_user_id,
                actor_email=resolved_email,
                actor_role=resolved_role,
                action=action[:100],
                resource_type=resource_type[:100],
                resource_id=str(resource_id)[:100] if resource_id else None,
                ip_address=_extract_client_ip(request),
                user_agent=(request.headers.get("User-Agent", "")[:500] if request else None),
                request_method=(request.method[:10] if request else None),
                request_path=(str(request.url.path)[:500] if request else None),
                status_code=status_code,
                severity=severity[:20],
                details=json.dumps(details, default=str, ensure_ascii=False) if details else None,
                created_by=resolved_user_id,
                updated_by=resolved_user_id,
            )

            if db is not None:
                db.add(entry)
                await db.commit()
            else:
                async with AsyncSessionLocal() as new_session:
                    new_session.add(entry)
                    await new_session.commit()
        except Exception as exc:
            print(f"[AUDIT LOG WARNING] Gagal mencatat audit log ({action}): {exc}")

    @staticmethod
    async def get_logs_paginated(
        db: AsyncSession,
        user: User,
        page: int = 1,
        per_page: int = 10,
        search: Optional[str] = None,
        severity: Optional[str] = None,
        action: Optional[str] = None,
    ) -> Tuple[List[AuditLog], int]:
        """
        Mengambil daftar audit log dengan paginasi 10 data per halaman dan pencarian.
        Super Admin dapat melihat semua log; Operator/Kepala Sekolah melihat log sekolahnya.
        """
        stmt = select(AuditLog).where(AuditLog.deleted_at.is_(None))
        count_stmt = select(func.count(AuditLog.id)).where(AuditLog.deleted_at.is_(None))

        if user.role != UserRole.SUPERADMIN:
            stmt = stmt.where(AuditLog.school_id == user.school_id)
            count_stmt = count_stmt.where(AuditLog.school_id == user.school_id)

        if search and search.strip():
            term = f"%{search.strip()}%"
            cond = or_(
                AuditLog.actor_email.ilike(term),
                AuditLog.action.ilike(term),
                AuditLog.resource_type.ilike(term),
                AuditLog.request_path.ilike(term),
                AuditLog.ip_address.ilike(term),
                AuditLog.details.ilike(term),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        if severity and severity.strip():
            stmt = stmt.where(AuditLog.severity == severity.strip().upper())
            count_stmt = count_stmt.where(AuditLog.severity == severity.strip().upper())

        if action and action.strip():
            stmt = stmt.where(AuditLog.action == action.strip().upper())
            count_stmt = count_stmt.where(AuditLog.action == action.strip().upper())

        total = (await db.execute(count_stmt)).scalar() or 0
        offset = max(page - 1, 0) * per_page
        rows = (
            await db.execute(
                stmt.order_by(desc(AuditLog.created_at)).offset(offset).limit(per_page)
            )
        ).scalars().all()
        return list(rows), int(total)
