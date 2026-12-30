"""
Konteks Audit Pengguna (Actor Tracking) berbasis ContextVar & SQLAlchemy Event Listener.
Secara otomatis mengisi kolom created_by dan updated_by (UUID FK ke users.id) pada setiap
operasi INSERT, UPDATE, dan SOFT DELETE di seluruh tabel database.
"""

from contextvars import ContextVar
from typing import Optional
from uuid import UUID
from sqlalchemy import event
from sqlalchemy.orm import Session

# Menyimpan ID pengguna aktif pada request saat ini secara thread/async-safe
_current_actor_id: ContextVar[Optional[UUID]] = ContextVar("current_actor_id", default=None)


def set_actor_id(actor_id: Optional[UUID]) -> None:
    """
    Menetapkan UUID pengguna yang sedang mengeksekusi aksi.
    """
    _current_actor_id.set(actor_id)


def get_actor_id() -> Optional[UUID]:
    """
    Mengambil UUID pengguna aktif pada konteks request saat ini.
    """
    return _current_actor_id.get()


def register_audit_listeners() -> None:
    """
    Mendaftarkan event listener SQLAlchemy before_flush untuk mengisi created_by & updated_by
    secara otomatis dan konsisten pada semua model yang memiliki kolom tersebut.
    """

    @event.listens_for(Session, "before_flush")
    def _stamp_audit_fields(session: Session, flush_context, instances):
        actor_id = get_actor_id()
        if not actor_id:
            return

        # 1. Data baru (INSERT)
        for obj in session.new:
            if hasattr(obj, "created_by") and getattr(obj, "created_by", None) is None:
                setattr(obj, "created_by", actor_id)
            if hasattr(obj, "updated_by") and getattr(obj, "updated_by", None) is None:
                setattr(obj, "updated_by", actor_id)

        # 2. Data diubah / Soft Delete (UPDATE)
        for obj in session.dirty:
            if session.is_modified(obj, include_collections=False):
                if hasattr(obj, "updated_by"):
                    setattr(obj, "updated_by", actor_id)
