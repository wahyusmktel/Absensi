"""
Layanan Pengelolaan Data Pokok Sekolah Indonesia (JSON Lokal: app/data/sekolah_indonesia.json).
Sumber Resmi: Kemendikdasmen RI (https://referensi.data.kemendikdasmen.go.id/satpen/dikdas/000000/0).
Mendukung:
- Crawl langsung per Provinsi, Kabupaten/Kota, atau Kecamatan & per Jenjang (SMP/MTs/SD/MI/Semua)
- Crawl detail resmi per NPSN (Akreditasi, Email, Telepon, Website, Lintang, Bujur)
- Pembacaan cepat dengan cache memori, pencarian multi-kolom, paginasi 10 data/halaman
- Tambah, Ubah, Soft Delete (deleted_at, created_by, updated_by, UUIDv7), dan Kosongkan Cache
"""

import json
import os
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from uuid import UUID

from app.core.csrf import sanitize_text
from app.core.uuid7 import uuid7
from app.services.kemendikdasmen_crawler import DIKDAS_ROOT, KemendikdasmenCrawler

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "sekolah_indonesia.json"


class MasterSchoolService:
    """
    Repository & service terstruktur untuk mengelola data pokok sekolah se-Indonesia
    berbasis JSON lokal yang di-crawl langsung dari referensi.data.kemendikdasmen.go.id.
    """

    _cache_mtime: float = -1.0
    _cache_data: Optional[dict] = None

    @classmethod
    def _default_payload(cls) -> dict:
        return {
            "meta": {
                "source": DIKDAS_ROOT,
                "source_name": "Kemendikdasmen RI (Data Referensi Pendidikan)",
                "last_synced_at": None,
                "total_local": 0,
            },
            "schools": [],
        }

    @classmethod
    def _load(cls) -> dict:
        if not DATA_FILE.exists():
            return cls._default_payload()
        mtime = DATA_FILE.stat().st_mtime
        if cls._cache_data is not None and cls._cache_mtime == mtime:
            return cls._cache_data
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "schools" not in data:
                data = cls._default_payload()
        except Exception:
            data = cls._default_payload()
        cls._cache_data = data
        cls._cache_mtime = mtime
        return data

    @classmethod
    def _save(cls, data: dict) -> None:
        os.makedirs(DATA_FILE.parent, exist_ok=True)
        active_count = sum(1 for s in data.get("schools", []) if not s.get("deleted_at"))
        data.setdefault("meta", {})
        data["meta"]["source"] = DIKDAS_ROOT
        data["meta"]["source_name"] = "Kemendikdasmen RI (Data Referensi Pendidikan)"
        data["meta"]["total_local"] = active_count
        tmp_path = DATA_FILE.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, DATA_FILE)
        cls._cache_data = data
        cls._cache_mtime = DATA_FILE.stat().st_mtime

    @staticmethod
    def _normalize_crawled(raw: dict, now_iso: str, actor_id: Optional[UUID] = None) -> dict:
        actor_str = str(actor_id) if actor_id else None
        return {
            "id": str(uuid7()),
            "npsn": sanitize_text(str(raw.get("npsn") or ""), 20) or "",
            "nama": sanitize_text(str(raw.get("nama") or ""), 255) or "",
            "bentuk_pendidikan": sanitize_text(str(raw.get("bentuk_pendidikan") or "SMP"), 50) or "SMP",
            "status_satuan_pendidikan": sanitize_text(str(raw.get("status_satuan_pendidikan") or ""), 30) or "",
            "alamat_jalan": sanitize_text(str(raw.get("alamat_jalan") or ""), 500) or "",
            "nama_desa": sanitize_text(str(raw.get("nama_desa") or ""), 120) or "",
            "nama_kecamatan": sanitize_text(str(raw.get("nama_kecamatan") or ""), 120) or "",
            "nama_kabupaten": sanitize_text(str(raw.get("nama_kabupaten") or ""), 120) or "",
            "nama_provinsi": sanitize_text(str(raw.get("nama_provinsi") or ""), 120) or "",
            "kode_kecamatan": sanitize_text(str(raw.get("kode_kecamatan") or ""), 20) or "",
            "kode_kabupaten": sanitize_text(str(raw.get("kode_kabupaten") or ""), 20) or "",
            "kode_provinsi": sanitize_text(str(raw.get("kode_provinsi") or ""), 20) or "",
            "akreditasi": sanitize_text(str(raw.get("akreditasi") or ""), 20) or "",
            "nomor_telepon": sanitize_text(str(raw.get("nomor_telepon") or ""), 50) or "",
            "email": sanitize_text(str(raw.get("email") or ""), 255) or "",
            "website": sanitize_text(str(raw.get("website") or ""), 255) or "",
            "lintang": raw.get("lintang"),
            "bujur": raw.get("bujur"),
            "source_url": sanitize_text(str(raw.get("source_url") or ""), 300) or "",
            "created_at": now_iso,
            "updated_at": now_iso,
            "deleted_at": None,
            "created_by": actor_str,
            "updated_by": actor_str,
        }

    @classmethod
    def get_stats(cls) -> dict:
        data = cls._load()
        active = [s for s in data.get("schools", []) if not s.get("deleted_at")]
        negeri = sum(1 for s in active if (s.get("status_satuan_pendidikan") or "").lower() == "negeri")
        swasta = sum(1 for s in active if (s.get("status_satuan_pendidikan") or "").lower() == "swasta")
        provinces_covered = len({(s.get("nama_provinsi") or "").strip() for s in active if s.get("nama_provinsi")})
        meta = data.get("meta", {})
        file_size_kb = round(DATA_FILE.stat().st_size / 1024, 1) if DATA_FILE.exists() else 0.0
        return {
            "total_active": len(active),
            "total_negeri": negeri,
            "total_swasta": swasta,
            "provinces_covered": provinces_covered,
            "last_synced_at": meta.get("last_synced_at") or "-",
            "source": meta.get("source") or DIKDAS_ROOT,
            "source_name": meta.get("source_name") or "Kemendikdasmen RI",
            "file_size_kb": file_size_kb,
        }

    @classmethod
    def list_paginated(
        cls,
        page: int = 1,
        per_page: int = 10,
        search: Optional[str] = None,
        status_filter: Optional[str] = None,
        jenjang: Optional[str] = None,
    ) -> Tuple[List[dict], int, int]:
        """
        Mengambil daftar sekolah aktif (deleted_at is None) dengan pencarian, filter jenjang/status,
        dan paginasi 10 data/halaman.
        """
        data = cls._load()
        items = [s for s in data.get("schools", []) if not s.get("deleted_at")]

        if jenjang and jenjang.strip():
            jf = jenjang.strip().lower()
            items = [s for s in items if (s.get("bentuk_pendidikan") or "").lower() == jf]

        if status_filter and status_filter.strip():
            sf = status_filter.strip().lower()
            items = [s for s in items if (s.get("status_satuan_pendidikan") or "").lower() == sf]

        if search and search.strip():
            q = search.strip().lower()
            items = [
                s for s in items
                if q in (s.get("npsn") or "").lower()
                or q in (s.get("nama") or "").lower()
                or q in (s.get("alamat_jalan") or "").lower()
                or q in (s.get("nama_desa") or "").lower()
                or q in (s.get("nama_kecamatan") or "").lower()
                or q in (s.get("nama_kabupaten") or "").lower()
                or q in (s.get("nama_provinsi") or "").lower()
            ]

        total_count = len(items)
        total_pages = ceil(total_count / per_page) if total_count > 0 else 1
        safe_page = min(max(page, 1), total_pages)
        start = (safe_page - 1) * per_page
        return items[start : start + per_page], total_count, total_pages

    @classmethod
    def get_all_filtered(
        cls,
        search: Optional[str] = None,
        status_filter: Optional[str] = None,
        jenjang: Optional[str] = None,
        max_rows: int = 10000,
    ) -> List[dict]:
        items, _, _ = cls.list_paginated(
            page=1,
            per_page=max_rows,
            search=search,
            status_filter=status_filter,
            jenjang=jenjang,
        )
        return items

    @classmethod
    def create_or_update(
        cls,
        *,
        record_id: Optional[str] = None,
        npsn: str,
        nama: str,
        bentuk_pendidikan: str = "SMP",
        status_satuan_pendidikan: str = "Negeri",
        alamat_jalan: str = "",
        nama_desa: str = "",
        nama_kecamatan: str = "",
        nama_kabupaten: str = "",
        nama_provinsi: str = "",
        akreditasi: str = "",
        nomor_telepon: str = "",
        email: str = "",
        website: str = "",
        actor_id: Optional[UUID] = None,
    ) -> Tuple[bool, str, Optional[dict]]:
        """
        Menambah atau memperbarui 1 data pokok sekolah di JSON lokal dengan UUIDv7 & audit trail.
        """
        clean_npsn = sanitize_text(npsn, 20) or ""
        clean_nama = sanitize_text(nama, 255) or ""
        if not clean_npsn or not clean_nama:
            return False, "NPSN dan Nama Sekolah wajib diisi.", None

        data = cls._load()
        schools = data.setdefault("schools", [])
        now_iso = datetime.now(timezone.utc).isoformat()
        actor_str = str(actor_id) if actor_id else None

        target = None
        if record_id:
            for item in schools:
                if item.get("id") == record_id and not item.get("deleted_at"):
                    target = item
                    break

        for item in schools:
            if not item.get("deleted_at") and item.get("npsn") == clean_npsn:
                if target is None or item.get("id") != target.get("id"):
                    return False, f"NPSN {clean_npsn} sudah terdaftar pada data pokok lokal.", None

        fields = {
            "npsn": clean_npsn,
            "nama": clean_nama,
            "bentuk_pendidikan": (sanitize_text(bentuk_pendidikan, 50) or "SMP").upper(),
            "status_satuan_pendidikan": sanitize_text(status_satuan_pendidikan, 30) or "Negeri",
            "alamat_jalan": sanitize_text(alamat_jalan, 500) or "",
            "nama_desa": sanitize_text(nama_desa, 120) or "",
            "nama_kecamatan": sanitize_text(nama_kecamatan, 120) or "",
            "nama_kabupaten": sanitize_text(nama_kabupaten, 120) or "",
            "nama_provinsi": sanitize_text(nama_provinsi, 120) or "",
            "akreditasi": sanitize_text(akreditasi, 20) or "",
            "nomor_telepon": sanitize_text(nomor_telepon, 50) or "",
            "email": sanitize_text(email, 255) or "",
            "website": sanitize_text(website, 255) or "",
            "updated_at": now_iso,
            "updated_by": actor_str,
        }

        if target is not None:
            target.update(fields)
            cls._save(data)
            return True, f"Data sekolah {clean_nama} berhasil diperbarui.", target

        new_item = {
            "id": str(uuid7()),
            "kode_kecamatan": "",
            "kode_kabupaten": "",
            "kode_provinsi": "",
            "lintang": None,
            "bujur": None,
            "source_url": f"https://referensi.data.kemendikdasmen.go.id/satpen/detail/{clean_npsn}",
            "created_at": now_iso,
            "deleted_at": None,
            "created_by": actor_str,
            **fields,
        }
        schools.insert(0, new_item)
        cls._save(data)
        return True, f"Data sekolah {clean_nama} berhasil ditambahkan ke JSON lokal.", new_item

    @classmethod
    def soft_delete(cls, record_id: str, actor_id: Optional[UUID] = None) -> Tuple[bool, str]:
        """
        Soft Delete 1 entri data sekolah di JSON lokal (deleted_at & updated_by).
        """
        data = cls._load()
        now_iso = datetime.now(timezone.utc).isoformat()
        for item in data.get("schools", []):
            if item.get("id") == record_id and not item.get("deleted_at"):
                item["deleted_at"] = now_iso
                item["updated_at"] = now_iso
                item["updated_by"] = str(actor_id) if actor_id else None
                cls._save(data)
                return True, f"Data sekolah {item.get('nama', '')} berhasil diarsipkan (Soft Delete)."
        return False, "Data sekolah tidak ditemukan."

    @classmethod
    async def lookup_by_npsn(
        cls,
        npsn: str,
        fetch_remote_if_missing: bool = True,
        actor_id: Optional[UUID] = None,
    ) -> Tuple[bool, str, Optional[dict]]:
        """
        Mencari data sekolah berdasarkan NPSN di JSON lokal.
        Jika belum ada atau detail (akreditasi/koordinat/kontak) belum lengkap,
        otomatis crawl langsung ke https://referensi.data.kemendikdasmen.go.id/satpen/detail/{npsn}
        dan menyimpannya ke JSON lokal.
        """
        clean_npsn = sanitize_text(npsn, 20) or ""
        if not clean_npsn:
            return False, "NPSN tidak boleh kosong.", None

        data = cls._load()
        existing = next(
            (s for s in data.get("schools", []) if not s.get("deleted_at") and s.get("npsn") == clean_npsn),
            None,
        )
        if existing and not fetch_remote_if_missing:
            return True, "Data ditemukan pada JSON lokal.", existing

        try:
            detail = await KemendikdasmenCrawler.fetch_school_detail_by_npsn(clean_npsn)
            if not detail:
                if existing:
                    return True, "Menggunakan data lokal.", existing
                return False, f"NPSN {clean_npsn} tidak ditemukan pada server resmi Kemendikdasmen.", None

            now_iso = datetime.now(timezone.utc).isoformat()
            normalized = cls._normalize_crawled(detail, now_iso, actor_id=actor_id)

            if existing:
                # Pertahankan ID, created_at, created_by, serta kode wilayah lama bila ada
                normalized["id"] = existing["id"]
                normalized["created_at"] = existing.get("created_at") or now_iso
                normalized["created_by"] = existing.get("created_by")
                for k_wil in ("kode_kecamatan", "kode_kabupaten", "kode_provinsi"):
                    if not normalized.get(k_wil) and existing.get(k_wil):
                        normalized[k_wil] = existing[k_wil]
                existing.update(normalized)
                result_item = existing
            else:
                data.setdefault("schools", []).insert(0, normalized)
                result_item = normalized

            data.setdefault("meta", {})["last_synced_at"] = now_iso
            cls._save(data)
            return True, f"Detail resmi {result_item['nama']} berhasil diambil dari Kemendikdasmen RI.", result_item
        except Exception as exc:
            if existing:
                return True, "Menggunakan data lokal (server Kemendikdasmen tidak terjangkau).", existing
            return False, f"Gagal menghubungi server resmi Kemendikdasmen: {exc}", None

    @classmethod
    async def crawl_from_kemendikdasmen(
        cls,
        *,
        mode: str = "region",
        kode_prov: str = "",
        kode_kab: str = "",
        kode_kec: str = "",
        bentuk: str = "SMP",
        status_filter: str = "",
        npsn: str = "",
        include_details: bool = True,
        actor_id: Optional[UUID] = None,
    ) -> Tuple[bool, str, int, str]:
        """
        Menjalankan crawl resmi langsung dari referensi.data.kemendikdasmen.go.id:
        - mode='npsn'   : Crawl detail lengkap 1 sekolah dari /satpen/detail/{npsn}
        - mode='region' : Crawl daftar sekolah per Provinsi / Kabupaten / Kecamatan & Jenjang,
                          dan bila include_details=True sekaligus crawl detail lengkap (Akreditasi, Kontak, GPS) paralel.
        Mengembalikan: (ok, pesan, jumlah_ditambah, kata_kunci_redirect)
        """
        if mode == "npsn":
            ok, msg, item = await cls.lookup_by_npsn(npsn, fetch_remote_if_missing=True, actor_id=actor_id)
            return ok, msg, (1 if ok else 0), (item.get("npsn", "") if item else "")

        if not kode_prov or not kode_prov.strip():
            return False, "Silakan pilih Provinsi terlebih dahulu.", 0, ""

        try:
            crawled, scope_label = await KemendikdasmenCrawler.crawl_schools_by_region(
                kode_prov=kode_prov.strip(),
                kode_kab=kode_kab.strip() if kode_kab else None,
                kode_kec=kode_kec.strip() if kode_kec else None,
                bentuk=bentuk or "SMP",
                status_filter=status_filter or "",
            )
        except Exception as exc:
            return False, f"Gagal melakukan crawl Kemendikdasmen: {exc}", 0, ""

        enriched_count = 0
        if include_details and crawled:
            crawled, enriched_count = await KemendikdasmenCrawler.enrich_schools_details(crawled, concurrency=15)

        data = cls._load()
        schools = data.setdefault("schools", [])
        existing_map: Dict[str, dict] = {
            str(s["npsn"]): s for s in schools if s.get("npsn") and not s.get("deleted_at")
        }
        now_iso = datetime.now(timezone.utc).isoformat()
        added = 0
        updated = 0

        for raw in crawled:
            npsn_val = str(raw.get("npsn") or "").strip()
            if not npsn_val:
                continue
            normalized = cls._normalize_crawled(raw, now_iso, actor_id=actor_id)
            if npsn_val not in existing_map:
                schools.insert(0, normalized)
                existing_map[npsn_val] = normalized
                added += 1
            else:
                ex = existing_map[npsn_val]
                for key in (
                    "nama", "bentuk_pendidikan", "status_satuan_pendidikan",
                    "alamat_jalan", "nama_desa", "nama_kecamatan", "nama_kabupaten", "nama_provinsi",
                    "kode_kecamatan", "kode_kabupaten", "kode_provinsi", "source_url",
                    "akreditasi", "nomor_telepon", "email", "website", "lintang", "bujur",
                ):
                    if normalized.get(key) not in (None, ""):
                        ex[key] = normalized[key]
                ex["updated_at"] = now_iso
                ex["updated_by"] = str(actor_id) if actor_id else ex.get("updated_by")
                updated += 1

        data.setdefault("meta", {})["last_synced_at"] = now_iso
        cls._save(data)

        jenjang_label = "Semua Dikdas" if (bentuk or "").upper() in ("", "ALL") else bentuk.upper()
        redirect_kw = scope_label.split(",")[0].replace("Kec. ", "").replace("Kab. ", "").replace("Kota ", "").replace("Prov. ", "").strip()
        detail_note = f", {enriched_count} detail lengkap (Akreditasi, Kontak & GPS) berhasil diambil" if include_details else ""
        return (
            True,
            f"Crawl resmi Kemendikdasmen selesai! Wilayah {scope_label} ({jenjang_label}): {added} baru, {updated} diperbarui{detail_note}.",
            added,
            redirect_kw,
        )

    @classmethod
    async def crawl_stream(
        cls,
        *,
        mode: str = "region",
        kode_prov: str = "",
        kode_kab: str = "",
        kode_kec: str = "",
        bentuk: str = "SMP",
        status_filter: str = "",
        npsn: str = "",
        include_details: bool = True,
        actor_id: Optional[UUID] = None,
    ):
        """
        Async generator yang mengalirkan JSON progress real-time selama crawl Kemendikdasmen RI,
        lalu menyimpan hasil ke app/data/sekolah_indonesia.json dan mengirim event 'done'.
        """
        if mode == "npsn":
            yield {"stage": "details", "percent": 30, "message": f"Mengambil detail resmi NPSN {npsn} dari Kemendikdasmen..."}
            ok, msg, item = await cls.lookup_by_npsn(npsn, fetch_remote_if_missing=True, actor_id=actor_id)
            yield {
                "stage": "done",
                "percent": 100,
                "ok": ok,
                "added": 1 if ok else 0,
                "updated": 0,
                "enriched": 1 if ok else 0,
                "redirect_kw": item.get("npsn", "") if item else "",
                "message": msg,
            }
            return

        if not kode_prov or not kode_prov.strip():
            yield {"stage": "done", "percent": 100, "ok": False, "message": "Silakan pilih Provinsi terlebih dahulu."}
            return

        crawled = []
        scope_label = ""
        enriched_count = 0

        try:
            async for ev in KemendikdasmenCrawler.crawl_region_stream(
                kode_prov=kode_prov.strip(),
                kode_kab=kode_kab.strip() if kode_kab else None,
                kode_kec=kode_kec.strip() if kode_kec else None,
                bentuk=bentuk or "SMP",
                status_filter=status_filter or "",
                include_details=include_details,
            ):
                if ev.get("stage") == "collected":
                    crawled = ev.get("schools", [])
                    scope_label = ev.get("scope_label", "")
                    enriched_count = ev.get("enriched_count", 0)
                else:
                    yield ev
        except Exception as exc:
            yield {"stage": "done", "percent": 100, "ok": False, "message": f"Gagal crawl Kemendikdasmen: {exc}"}
            return

        yield {
            "stage": "saving",
            "percent": 97,
            "message": f"Menyimpan {len(crawled)} data sekolah ke JSON lokal...",
        }

        data = cls._load()
        schools = data.setdefault("schools", [])
        existing_map: Dict[str, dict] = {
            str(s["npsn"]): s for s in schools if s.get("npsn") and not s.get("deleted_at")
        }
        now_iso = datetime.now(timezone.utc).isoformat()
        added = 0
        updated = 0

        for raw in crawled:
            npsn_val = str(raw.get("npsn") or "").strip()
            if not npsn_val:
                continue
            normalized = cls._normalize_crawled(raw, now_iso, actor_id=actor_id)
            if npsn_val not in existing_map:
                schools.insert(0, normalized)
                existing_map[npsn_val] = normalized
                added += 1
            else:
                ex = existing_map[npsn_val]
                for key in (
                    "nama", "bentuk_pendidikan", "status_satuan_pendidikan",
                    "alamat_jalan", "nama_desa", "nama_kecamatan", "nama_kabupaten", "nama_provinsi",
                    "kode_kecamatan", "kode_kabupaten", "kode_provinsi", "source_url",
                    "akreditasi", "nomor_telepon", "email", "website", "lintang", "bujur",
                ):
                    if normalized.get(key) not in (None, ""):
                        ex[key] = normalized[key]
                ex["updated_at"] = now_iso
                ex["updated_by"] = str(actor_id) if actor_id else ex.get("updated_by")
                updated += 1

        data.setdefault("meta", {})["last_synced_at"] = now_iso
        cls._save(data)

        jenjang_label = "Semua Dikdas" if (bentuk or "").upper() in ("", "ALL") else bentuk.upper()
        redirect_kw = scope_label.split(",")[0].replace("Kec. ", "").replace("Kab. ", "").replace("Kota ", "").replace("Prov. ", "").strip()
        detail_note = f", {enriched_count} detail lengkap (Akreditasi, Kontak & GPS)" if include_details else ""
        yield {
            "stage": "done",
            "percent": 100,
            "ok": True,
            "added": added,
            "updated": updated,
            "enriched": enriched_count,
            "redirect_kw": redirect_kw,
            "jenjang": "" if (bentuk or "").upper() in ("", "ALL") else bentuk.upper(),
            "message": f"Crawl selesai! Wilayah {scope_label} ({jenjang_label}): {added} baru, {updated} diperbarui{detail_note}.",
        }
