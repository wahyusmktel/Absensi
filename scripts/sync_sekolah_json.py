"""
Skrip pengunduh data pokok sekolah SMP se-Indonesia dari API Dapodik
(https://github.com/arv-fazriansyah/api-data-sekolah-indonesia)
ke file JSON lokal: app/data/sekolah_indonesia.json.

Dapat dijalankan ulang kapan saja untuk menambah/memperbarui data lokal:
    .\venv\Scripts\python.exe scripts/sync_sekolah_json.py --pages 100
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import httpx

# Pastikan root proyek ada di sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.core.uuid7 import uuid7

API_BASE_URL = "https://api-data-sekolah-indonesia.vercel.app/api/sekolah"
DATA_FILE = ROOT_DIR / "app" / "data" / "sekolah_indonesia.json"


def _normalize_item(raw: dict, now_iso: str) -> dict:
    """
    Menormalkan objek sekolah dari response API menjadi struktur JSON standar PresensiPintar
    lengkap dengan UUIDv7 dan kolom audit trail.
    """
    npsn = str(raw.get("npsn") or "").strip()
    return {
        "id": str(uuid7()),
        "satuan_pendidikan_id": raw.get("satuanPendidikanId") or "",
        "npsn": npsn,
        "nama": (raw.get("nama") or raw.get("name") or "").strip(),
        "bentuk_pendidikan": (raw.get("bentukPendidikan") or "SMP").strip(),
        "bentuk_pendidikan_group": (raw.get("bentukPendidikanGroup") or "SMP Sederajat").strip(),
        "status_satuan_pendidikan": (raw.get("statusSatuanPendidikan") or "").strip(),
        "jenis_pendidikan": (raw.get("jenisPendidikan") or "").strip(),
        "alamat_jalan": (raw.get("alamatJalan") or "").strip(),
        "nama_desa": (raw.get("namaDesaDagri") or raw.get("namaDesa") or "").strip(),
        "nama_kecamatan": (raw.get("namaKecamatanDagri") or raw.get("namaKecamatan") or "").strip(),
        "nama_kabupaten": (raw.get("namaKabupatenDagri") or raw.get("namaKabupaten") or "").strip(),
        "nama_provinsi": (raw.get("namaProvinsiDagri") or raw.get("namaProvinsi") or "").strip(),
        "akreditasi": (raw.get("akreditasi") or "").strip(),
        "nomor_telepon": (raw.get("nomorTelepon") or "").strip(),
        "email": (raw.get("email") or "").strip(),
        "website": (raw.get("website") or "").strip(),
        "lintang": raw.get("lintang"),
        "bujur": raw.get("bujur"),
        "created_at": now_iso,
        "updated_at": now_iso,
        "deleted_at": None,
        "created_by": None,
        "updated_by": None,
    }


async def _fetch_page(client: httpx.AsyncClient, sem: asyncio.Semaphore, offset: int, limit: int = 20) -> List[dict]:
    path_val = f"search?bentukPendidikan=smp&limit={limit}&offset={offset}"
    async with sem:
        try:
            resp = await client.get(
                API_BASE_URL,
                params={"path": path_val, "case": "title"},
                timeout=20.0,
            )
            if resp.status_code == 200:
                payload = resp.json()
                return payload.get("data") or []
        except Exception as exc:
            print(f"[WARN] Gagal mengambil offset={offset}: {exc}")
        return []


async def sync_smp_schools(pages: int = 100, start_offset: int = 0, concurrency: int = 20) -> int:
    """
    Mengunduh data sekolah SMP dari API secara paralel (async) lalu menggabungkannya
    ke app/data/sekolah_indonesia.json tanpa menduplikasi NPSN yang sudah ada.
    """
    os.makedirs(DATA_FILE.parent, exist_ok=True)
    now_iso = datetime.now(timezone.utc).isoformat()

    existing_map: Dict[str, dict] = {}
    if DATA_FILE.exists():
        try:
            old_data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            for item in old_data.get("schools", []):
                if item.get("npsn"):
                    existing_map[str(item["npsn"])] = item
        except Exception:
            pass

    sem = asyncio.Semaphore(concurrency)
    total_remote = 0
    async with httpx.AsyncClient(headers={"User-Agent": "PresensiPintar-SMP/1.0"}) as client:
        # Ambil halaman pertama untuk mengetahui total remote
        first_resp = await client.get(
            API_BASE_URL,
            params={"path": f"search?bentukPendidikan=smp&limit=20&offset={start_offset}", "case": "title"},
            timeout=20.0,
        )
        first_items = []
        if first_resp.status_code == 200:
            fp = first_resp.json()
            total_remote = int((fp.get("meta") or {}).get("total") or 0)
            first_items = fp.get("data") or []

        for raw in first_items:
            npsn = str(raw.get("npsn") or "").strip()
            if npsn and npsn not in existing_map:
                existing_map[npsn] = _normalize_item(raw, now_iso)

        offsets = [start_offset + (i * 20) for i in range(1, pages)]
        tasks = [_fetch_page(client, sem, off) for off in offsets]
        results = await asyncio.gather(*tasks)

        added = 0
        for batch in results:
            for raw in batch:
                npsn = str(raw.get("npsn") or "").strip()
                if not npsn:
                    continue
                if npsn not in existing_map:
                    existing_map[npsn] = _normalize_item(raw, now_iso)
                    added += 1

    schools_list = sorted(existing_map.values(), key=lambda x: (x.get("nama") or "").lower())
    output_payload = {
        "meta": {
            "source": "https://github.com/arv-fazriansyah/api-data-sekolah-indonesia",
            "api_endpoint": API_BASE_URL,
            "last_synced_at": now_iso,
            "total_remote_smp": total_remote,
            "total_local": len(schools_list),
        },
        "schools": schools_list,
    }
    DATA_FILE.write_text(json.dumps(output_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Tersimpan {len(schools_list)} data sekolah SMP ke {DATA_FILE} (total remote: {total_remote}, baru ditambahkan: {added}).")
    return len(schools_list)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Unduh data pokok sekolah SMP Indonesia ke JSON lokal.")
    parser.add_argument("--pages", type=int, default=100, help="Jumlah halaman (20 sekolah/halaman).")
    parser.add_argument("--start-offset", type=int, default=0, help="Offset awal pengambilan data.")
    args = parser.parse_args()
    asyncio.run(sync_smp_schools(pages=args.pages, start_offset=args.start_offset))
