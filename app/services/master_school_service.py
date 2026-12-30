"""
Layanan Pengelolaan Data Pokok Sekolah Indonesia (JSON Lokal: app/data/sekolah_indonesia.json).
Sumber API: https://github.com/arv-fazriansyah/api-data-sekolah-indonesia
Mendukung:
- Pembacaan cepat dengan cache memori & pencarian multi-kolom (NPSN, nama, alamat, wilayah)
- Paginasi standar 10 data per halaman
- Tambah, Ubah, dan Soft Delete (deleted_at, created_by, updated_by, UUIDv7)
- Sinkronisasi langsung dari API Dapodik (berdasarkan NPSN, kata kunci/wilayah, atau batch massal)
- Lookup NPSN instan (lokal -> fallback live API + auto-simpan ke JSON lokal)
"""

import asyncio
import json
import os
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from uuid import UUID

import httpx

from app.core.csrf import sanitize_text
from app.core.uuid7 import uuid7

API_BASE_URL = "https://api-data-sekolah-indonesia.vercel.app/api/sekolah"
DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "sekolah_indonesia.json"


class MasterSchoolService:
    """
    Repository & service terstruktur untuk mengelola data pokok sekolah se-Indonesia berbasis JSON lokal.
    """

    _cache_mtime: float = -1.0
    _cache_data: Optional[dict] = None

    @classmethod
    def _default_payload(cls) -> dict:
        return {
            "meta": {
                "source": "https://github.com/arv-fazriansyah/api-data-sekolah-indonesia",
                "api_endpoint": API_BASE_URL,
                "last_synced_at": None,
                "total_remote_smp": 0,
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
        data["meta"]["total_local"] = active_count
        tmp_path = DATA_FILE.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, DATA_FILE)
        cls._cache_data = data
        cls._cache_mtime = DATA_FILE.stat().st_mtime

    @staticmethod
    def _normalize_remote(raw: dict, now_iso: str, actor_id: Optional[UUID] = None) -> dict:
        actor_str = str(actor_id) if actor_id else None
        return {
            "id": str(uuid7()),
            "satuan_pendidikan_id": raw.get("satuanPendidikanId") or "",
            "npsn": sanitize_text(str(raw.get("npsn") or ""), 20) or "",
            "nama": sanitize_text(str(raw.get("nama") or raw.get("name") or ""), 255) or "",
            "bentuk_pendidikan": sanitize_text(str(raw.get("bentukPendidikan") or "SMP"), 50) or "SMP",
            "bentuk_pendidikan_group": sanitize_text(str(raw.get("bentukPendidikanGroup") or "SMP Sederajat"), 100) or "",
            "status_satuan_pendidikan": sanitize_text(str(raw.get("statusSatuanPendidikan") or ""), 30) or "",
            "jenis_pendidikan": sanitize_text(str(raw.get("jenisPendidikan") or ""), 100) or "",
            "alamat_jalan": sanitize_text(str(raw.get("alamatJalan") or ""), 500) or "",
            "nama_desa": sanitize_text(str(raw.get("namaDesaDagri") or raw.get("namaDesa") or ""), 120) or "",
            "nama_kecamatan": sanitize_text(str(raw.get("namaKecamatanDagri") or raw.get("namaKecamatan") or ""), 120) or "",
            "nama_kabupaten": sanitize_text(str(raw.get("namaKabupatenDagri") or raw.get("namaKabupaten") or ""), 120) or "",
            "nama_provinsi": sanitize_text(str(raw.get("namaProvinsiDagri") or raw.get("namaProvinsi") or ""), 120) or "",
            "akreditasi": sanitize_text(str(raw.get("akreditasi") or ""), 20) or "",
            "nomor_telepon": sanitize_text(str(raw.get("nomorTelepon") or ""), 50) or "",
            "email": sanitize_text(str(raw.get("email") or ""), 255) or "",
            "website": sanitize_text(str(raw.get("website") or ""), 255) or "",
            "lintang": raw.get("lintang"),
            "bujur": raw.get("bujur"),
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
        meta = data.get("meta", {})
        file_size_kb = round(DATA_FILE.stat().st_size / 1024, 1) if DATA_FILE.exists() else 0.0
        return {
            "total_active": len(active),
            "total_negeri": negeri,
            "total_swasta": swasta,
            "total_remote_smp": meta.get("total_remote_smp", 0),
            "last_synced_at": meta.get("last_synced_at") or "-",
            "source": meta.get("source") or "https://github.com/arv-fazriansyah/api-data-sekolah-indonesia",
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
        max_rows: int = 5000,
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

        # Cek duplikasi NPSN pada entri lain
        for item in schools:
            if not item.get("deleted_at") and item.get("npsn") == clean_npsn:
                if target is None or item.get("id") != target.get("id"):
                    return False, f"NPSN {clean_npsn} sudah terdaftar pada data pokok lokal.", None

        fields = {
            "npsn": clean_npsn,
            "nama": clean_nama,
            "bentuk_pendidikan": sanitize_text(bentuk_pendidikan, 50) or "SMP",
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
            "satuan_pendidikan_id": "",
            "bentuk_pendidikan_group": "SMP Sederajat",
            "jenis_pendidikan": "Pendidikan Dasar",
            "lintang": None,
            "bujur": None,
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
        Melakukan Soft Delete (mengisi deleted_at & updated_by) tanpa menghapus permanen dari JSON.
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
        Mencari data sekolah berdasarkan NPSN di JSON lokal terlebih dahulu.
        Jika belum ada (atau detail belum lengkap) dan fetch_remote_if_missing=True,
        otomatis mengambil detail lengkap dari API Dapodik lalu menyimpannya ke JSON lokal.
        """
        clean_npsn = sanitize_text(npsn, 20) or ""
        if not clean_npsn:
            return False, "NPSN tidak boleh kosong.", None

        data = cls._load()
        existing = next(
            (s for s in data.get("schools", []) if not s.get("deleted_at") and s.get("npsn") == clean_npsn),
            None,
        )
        if existing and existing.get("nama_provinsi"):
            return True, "Data ditemukan pada basis data lokal.", existing

        if not fetch_remote_if_missing:
            if existing:
                return True, "Data ditemukan pada basis data lokal.", existing
            return False, f"NPSN {clean_npsn} tidak ditemukan di data lokal.", None

        # Ambil detail lengkap dari API Dapodik
        try:
            async with httpx.AsyncClient(headers={"User-Agent": "PresensiPintar-SMP/1.0"}) as client:
                resp = await client.get(
                    API_BASE_URL,
                    params={"npsn": clean_npsn, "case": "title"},
                    timeout=20.0,
                )
            if resp.status_code != 200:
                if existing:
                    return True, "Menggunakan data lokal.", existing
                return False, f"NPSN {clean_npsn} tidak ditemukan pada server Dapodik.", None

            payload = resp.json()
            raw = payload.get("satuanPendidikan") or payload
            if not raw or not raw.get("npsn"):
                if existing:
                    return True, "Menggunakan data lokal.", existing
                return False, f"Data untuk NPSN {clean_npsn} tidak valid.", None

            now_iso = datetime.now(timezone.utc).isoformat()
            normalized = cls._normalize_remote(raw, now_iso, actor_id=actor_id)

            if existing:
                normalized["id"] = existing["id"]
                normalized["created_at"] = existing.get("created_at") or now_iso
                normalized["created_by"] = existing.get("created_by")
                existing.update(normalized)
                result_item = existing
            else:
                data.setdefault("schools", []).insert(0, normalized)
                result_item = normalized

            data.setdefault("meta", {})["last_synced_at"] = now_iso
            cls._save(data)
            return True, f"Data sekolah {result_item['nama']} berhasil disinkronkan dari API Dapodik.", result_item
        except Exception as exc:
            if existing:
                return True, "Menggunakan data lokal (server pusat tidak terjangkau).", existing
            return False, f"Gagal menghubungi API Data Sekolah Indonesia: {exc}", None

    @classmethod
    async def sync_from_api(
        cls,
        mode: str = "region_jenjang",
        query_value: str = "",
        pages: int = 10,
        jenjang: str = "smp",
        status_filter: str = "",
        actor_id: Optional[UUID] = None,
    ) -> Tuple[bool, str, int]:
        """
        Sinkronisasi data dari API Data Sekolah Indonesia ke JSON lokal:
        - mode='region_jenjang' : Tarik seluruh sekolah berdasarkan Jenjang (smp/mts/sd/sma/smk/dll) & Wilayah (Kabupaten/Kota/Provinsi)
        - mode='npsn'           : Tarik 1 sekolah lengkap berdasarkan NPSN
        - mode='keyword'        : Tarik sekolah berdasarkan kata kunci nama sekolah
        - mode='batch'          : Tarik batch lanjutan per jenjang se-Indonesia (maks 50 halaman / 1.000 sekolah per aksi)
        """
        if mode == "npsn":
            ok, msg, item = await cls.lookup_by_npsn(query_value, fetch_remote_if_missing=True, actor_id=actor_id)
            return ok, msg, 1 if ok else 0

        data = cls._load()
        schools = data.setdefault("schools", [])
        existing_map: Dict[str, dict] = {
            str(s["npsn"]): s for s in schools if s.get("npsn")
        }
        now_iso = datetime.now(timezone.utc).isoformat()
        added = 0
        updated_existing = 0
        total_remote = data.get("meta", {}).get("total_remote_smp", 0)
        clean_jenjang = (sanitize_text(jenjang, 20) or "").strip().lower()
        clean_status = (sanitize_text(status_filter, 20) or "").strip().lower()

        try:
            async with httpx.AsyncClient(headers={"User-Agent": "PresensiPintar-SMP/1.0"}) as client:
                if mode == "region_jenjang":
                    clean_wilayah = (sanitize_text(query_value, 100) or "").strip()
                    if not clean_wilayah:
                        return False, "Nama wilayah (Kabupaten/Kota/Provinsi) wajib diisi.", 0

                    from urllib.parse import urlencode

                    def _build_search_path(off: int) -> str:
                        qs = {"keyword": clean_wilayah, "limit": 20, "offset": off}
                        if clean_jenjang:
                            qs["bentukPendidikan"] = clean_jenjang
                        return f"search?{urlencode(qs)}"

                    # Ambil halaman pertama untuk tahu total sekolah pada wilayah & jenjang tersebut
                    first_resp = await client.get(
                        API_BASE_URL,
                        params={"path": _build_search_path(0), "case": "title"},
                        timeout=20.0,
                    )
                    if first_resp.status_code != 200:
                        return False, f"Gagal mengambil data wilayah '{clean_wilayah}' dari API Dapodik.", 0

                    first_payload = first_resp.json()
                    total_found = int((first_payload.get("meta") or {}).get("total") or 0)
                    if total_found == 0:
                        j_label = clean_jenjang.upper() if clean_jenjang else "Semua Jenjang"
                        return False, f"Tidak ditemukan data {j_label} untuk wilayah '{clean_wilayah}'.", 0

                    # Tarik hingga maksimal 100 halaman (2.000 sekolah) secara paralel agar cepat
                    total_pages_needed = min(ceil(total_found / 20), 100)
                    all_batches = [first_payload.get("data") or []]

                    if total_pages_needed > 1:
                        sem = asyncio.Semaphore(20)

                        async def _fetch_region_page(off: int):
                            async with sem:
                                r = await client.get(
                                    API_BASE_URL,
                                    params={"path": _build_search_path(off), "case": "title"},
                                    timeout=20.0,
                                )
                                return (r.json().get("data") or []) if r.status_code == 200 else []

                        more_batches = await asyncio.gather(
                            *[_fetch_region_page(i * 20) for i in range(1, total_pages_needed)]
                        )
                        all_batches.extend(more_batches)

                    for batch in all_batches:
                        for raw in batch:
                            if clean_status and (raw.get("statusSatuanPendidikan") or "").strip().lower() != clean_status:
                                continue
                            npsn = str(raw.get("npsn") or "").strip()
                            if not npsn:
                                continue
                            if npsn not in existing_map:
                                new_obj = cls._normalize_remote(raw, now_iso, actor_id=actor_id)
                                # Simpan penanda wilayah pencarian bila field kabupaten/provinsi dari search masih kosong
                                if not new_obj.get("nama_kabupaten") and not new_obj.get("nama_provinsi"):
                                    new_obj["nama_kabupaten"] = clean_wilayah
                                schools.insert(0, new_obj)
                                existing_map[npsn] = new_obj
                                added += 1
                            else:
                                # Jika sudah ada namun wilayah belum terisi, lengkapi penanda wilayah
                                existing_obj = existing_map[npsn]
                                if not existing_obj.get("nama_kabupaten") and not existing_obj.get("nama_provinsi"):
                                    existing_obj["nama_kabupaten"] = clean_wilayah
                                    existing_obj["updated_at"] = now_iso
                                    updated_existing += 1

                    data.setdefault("meta", {})["last_synced_at"] = now_iso
                    cls._save(data)
                    j_label = clean_jenjang.upper() if clean_jenjang else "Semua Jenjang"
                    return (
                        True,
                        f"Berhasil menarik data {j_label} wilayah '{clean_wilayah}' (ditemukan {total_found} sekolah di Dapodik: {added} baru ditambahkan, {updated_existing} diperbarui).",
                        added,
                    )

                elif mode == "keyword":
                    clean_kw = sanitize_text(query_value, 100) or ""
                    if not clean_kw:
                        return False, "Kata kunci pencarian/sekolah wajib diisi.", 0
                    resp = await client.get(
                        API_BASE_URL,
                        params={"keyword": clean_kw, "case": "title"},
                        timeout=20.0,
                    )
                    if resp.status_code != 200:
                        return False, "Gagal mengambil data dari API untuk kata kunci tersebut.", 0
                    items = resp.json().get("data") or []
                    for raw in items:
                        if clean_status and (raw.get("statusSatuanPendidikan") or "").strip().lower() != clean_status:
                            continue
                        npsn = str(raw.get("npsn") or "").strip()
                        if npsn and npsn not in existing_map:
                            new_obj = cls._normalize_remote(raw, now_iso, actor_id=actor_id)
                            schools.insert(0, new_obj)
                            existing_map[npsn] = new_obj
                            added += 1
                else:
                    # Batch massal per jenjang se-Indonesia (lanjut dari offset saat ini)
                    safe_pages = min(max(int(pages or 10), 1), 50)
                    target_jenjang = clean_jenjang or "smp"
                    start_offset = sum(
                        1 for s in schools
                        if not s.get("deleted_at") and (s.get("bentuk_pendidikan") or "").lower() == target_jenjang
                    )
                    sem = asyncio.Semaphore(15)

                    async def _get_batch(off: int):
                        async with sem:
                            r = await client.get(
                                API_BASE_URL,
                                params={"path": f"search?bentukPendidikan={target_jenjang}&limit=20&offset={off}", "case": "title"},
                                timeout=20.0,
                            )
                            return r.json() if r.status_code == 200 else {}

                    tasks = [_get_batch(start_offset + i * 20) for i in range(safe_pages)]
                    results = await asyncio.gather(*tasks)
                    for payload in results:
                        if target_jenjang == "smp" and payload.get("meta", {}).get("total"):
                            total_remote = int(payload["meta"]["total"])
                        for raw in payload.get("data") or []:
                            if clean_status and (raw.get("statusSatuanPendidikan") or "").strip().lower() != clean_status:
                                continue
                            npsn = str(raw.get("npsn") or "").strip()
                            if npsn and npsn not in existing_map:
                                new_obj = cls._normalize_remote(raw, now_iso, actor_id=actor_id)
                                schools.append(new_obj)
                                existing_map[npsn] = new_obj
                                added += 1

            data.setdefault("meta", {})
            data["meta"]["last_synced_at"] = now_iso
            if total_remote:
                data["meta"]["total_remote_smp"] = total_remote
            cls._save(data)
            return True, f"Sinkronisasi selesai! {added} sekolah baru berhasil ditambahkan ke JSON lokal.", added
        except Exception as exc:
            return False, f"Gagal melakukan sinkronisasi API: {exc}", 0
