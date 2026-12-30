"""
Crawler Resmi Data Pokok Satuan Pendidikan dari Kemendikdasmen RI:
https://referensi.data.kemendikdasmen.go.id/satpen/dikdas/000000/0

Hierarki resmi yang di-crawl langsung dari halaman HTML publik:
- Level 0 (Nasional)       : /satpen/dikdas/000000/0  -> Daftar Provinsi
- Level 1 (Provinsi)       : /satpen/dikdas/{kode}/1  -> Daftar Kabupaten/Kota
- Level 2 (Kabupaten/Kota) : /satpen/dikdas/{kode}/2  -> Daftar Kecamatan
- Level 3 (Kecamatan)      : /satpen/dikdas/{kode}/3  -> Daftar Sekolah (NPSN, Nama, Bentuk, Status, Alamat, Desa)
- Detail Satpen (NPSN)     : /satpen/detail/{npsn}    -> Detail Lengkap (Akreditasi, Email, Telp, Website, GPS)
"""

import asyncio
import re
from html import unescape
from typing import Dict, List, Optional, Tuple

import httpx

BASE_DOMAIN = "https://referensi.data.kemendikdasmen.go.id"
DIKDAS_ROOT = f"{BASE_DOMAIN}/satpen/dikdas/000000/0"
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
}


def _strip_tags(raw_html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw_html or "")
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _normalize_status(val: str) -> str:
    v = (val or "").strip().lower()
    if v == "negeri":
        return "Negeri"
    if v == "swasta":
        return "Swasta"
    return (val or "").strip()


class KemendikdasmenCrawler:
    """
    Crawler asynchronous untuk mengambil daftar wilayah dan satuan pendidikan langsung
    dari situs resmi referensi.data.kemendikdasmen.go.id.
    """

    _provinces_cache: Optional[List[Dict[str, str]]] = None
    _regencies_cache: Dict[str, List[Dict[str, str]]] = {}
    _districts_cache: Dict[str, List[Dict[str, str]]] = {}

    @classmethod
    async def fetch_provinces(cls) -> List[Dict[str, str]]:
        """
        Mengambil daftar seluruh Provinsi dari halaman nasional /satpen/dikdas/000000/0.
        """
        if cls._provinces_cache:
            return cls._provinces_cache

        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0) as client:
            resp = await client.get(DIKDAS_ROOT)
            resp.raise_for_status()
            matches = re.findall(r'href="/satpen/dikdas/(\d{6})/1[^"]*"[^>]*>([^<]+)<', resp.text)
            seen = set()
            items = []
            for kode, nama in matches:
                clean_name = _strip_tags(nama)
                if kode not in seen and clean_name:
                    seen.add(kode)
                    items.append({"kode": kode, "nama": clean_name})
            cls._provinces_cache = items
            return items

    @classmethod
    async def fetch_regencies(cls, kode_prov: str) -> List[Dict[str, str]]:
        """
        Mengambil daftar seluruh Kabupaten/Kota dalam satu Provinsi (/satpen/dikdas/{kode_prov}/1).
        """
        kode = re.sub(r"\D", "", kode_prov or "")
        if len(kode) != 6:
            return []
        if kode in cls._regencies_cache:
            return cls._regencies_cache[kode]

        url = f"{BASE_DOMAIN}/satpen/dikdas/{kode}/1?jalur=jf&status=all"
        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            matches = re.findall(r'href="/satpen/dikdas/(\d{6})/2[^"]*"[^>]*>([^<]+)<', resp.text)
            seen = set()
            items = []
            for k, nama in matches:
                clean_name = _strip_tags(nama)
                if k not in seen and clean_name:
                    seen.add(k)
                    items.append({"kode": k, "nama": clean_name})
            cls._regencies_cache[kode] = items
            return items

    @classmethod
    async def fetch_districts(cls, kode_kab: str) -> List[Dict[str, str]]:
        """
        Mengambil daftar seluruh Kecamatan dalam satu Kabupaten/Kota (/satpen/dikdas/{kode_kab}/2).
        """
        kode = re.sub(r"\D", "", kode_kab or "")
        if len(kode) != 6:
            return []
        if kode in cls._districts_cache:
            return cls._districts_cache[kode]

        url = f"{BASE_DOMAIN}/satpen/dikdas/{kode}/2?jalur=jf&status=all"
        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            matches = re.findall(r'href="/satpen/dikdas/(\d{6})/3[^"]*"[^>]*>([^<]+)<', resp.text)
            seen = set()
            items = []
            for k, nama in matches:
                clean_name = _strip_tags(nama)
                if k not in seen and clean_name:
                    seen.add(k)
                    items.append({"kode": k, "nama": clean_name})
            cls._districts_cache[kode] = items
            return items

    @staticmethod
    def _parse_district_table(
        html: str,
        *,
        kode_prov: str,
        nama_prov: str,
        kode_kab: str,
        nama_kab: str,
        kode_kec: str,
        nama_kec: str,
    ) -> List[dict]:
        """
        Mem-parsing tabel HTML daftar sekolah di halaman kecamatan /satpen/dikdas/{kode_kec}/3.
        Kolom resmi: [No, NPSN, Nama sekolah, Bentuk, Status, Alamat, Desa/Kelurahan]
        """
        tbody_match = re.search(r"<tbody[^>]*>(.*?)</tbody>", html, re.S | re.I)
        if not tbody_match:
            return []

        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", tbody_match.group(1), re.S | re.I)
        results = []
        for row_html in rows:
            tds = [_strip_tags(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S | re.I)]
            if len(tds) < 7:
                continue
            npsn = re.sub(r"\s+", "", tds[1])
            if not npsn or not npsn.isdigit():
                continue
            results.append(
                {
                    "npsn": npsn,
                    "nama": tds[2],
                    "bentuk_pendidikan": tds[3].upper() if tds[3] else "SMP",
                    "status_satuan_pendidikan": _normalize_status(tds[4]),
                    "alamat_jalan": tds[5],
                    "nama_desa": tds[6],
                    "nama_kecamatan": nama_kec,
                    "nama_kabupaten": nama_kab,
                    "nama_provinsi": nama_prov,
                    "kode_kecamatan": kode_kec,
                    "kode_kabupaten": kode_kab,
                    "kode_provinsi": kode_prov,
                    "source_url": f"{BASE_DOMAIN}/satpen/detail/{npsn}",
                }
            )
        return results

    @classmethod
    async def crawl_schools_by_region(
        cls,
        *,
        kode_prov: str,
        kode_kab: Optional[str] = None,
        kode_kec: Optional[str] = None,
        bentuk: str = "SMP",
        status_filter: str = "",
        concurrency: int = 12,
    ) -> Tuple[List[dict], str]:
        """
        Melakukan crawl satuan pendidikan langsung dari situs Kemendikdasmen RI
        berdasarkan hierarki wilayah:
        - Hanya kode_prov             : Crawl seluruh kecamatan di semua kabupaten pada 1 Provinsi
        - kode_prov + kode_kab        : Crawl seluruh kecamatan pada 1 Kabupaten/Kota
        - kode_prov + kode_kab + kec  : Crawl 1 Kecamatan spesifik
        """
        provs = await cls.fetch_provinces()
        prov_obj = next((p for p in provs if p["kode"] == kode_prov), None)
        if not prov_obj:
            raise ValueError(f"Kode provinsi '{kode_prov}' tidak ditemukan di Kemendikdasmen.")
        nama_prov = prov_obj["nama"]

        # Siapkan daftar target kecamatan yang akan di-crawl
        district_targets: List[Tuple[str, str, str, str]] = []  # (kode_kab, nama_kab, kode_kec, nama_kec)

        if kode_kab and kode_kab.strip():
            kabs = await cls.fetch_regencies(kode_prov)
            kab_obj = next((k for k in kabs if k["kode"] == kode_kab.strip()), None)
            if not kab_obj:
                raise ValueError(f"Kode kabupaten/kota '{kode_kab}' tidak ditemukan pada {nama_prov}.")
            kecs = await cls.fetch_districts(kab_obj["kode"])
            if kode_kec and kode_kec.strip():
                kec_obj = next((kc for kc in kecs if kc["kode"] == kode_kec.strip()), None)
                if not kec_obj:
                    raise ValueError(f"Kode kecamatan '{kode_kec}' tidak ditemukan pada {kab_obj['nama']}.")
                district_targets.append((kab_obj["kode"], kab_obj["nama"], kec_obj["kode"], kec_obj["nama"]))
                scope_label = f"{kec_obj['nama']}, {kab_obj['nama']}, {nama_prov}"
            else:
                for kc in kecs:
                    district_targets.append((kab_obj["kode"], kab_obj["nama"], kc["kode"], kc["nama"]))
                scope_label = f"{kab_obj['nama']}, {nama_prov}"
        else:
            # 1 Provinsi penuh: ambil seluruh kabupaten lalu seluruh kecamatan paralel
            kabs = await cls.fetch_regencies(kode_prov)
            sem_kab = asyncio.Semaphore(10)

            async def _get_kecs_for_kab(kab_item: dict):
                async with sem_kab:
                    kecs_list = await cls.fetch_districts(kab_item["kode"])
                    return [(kab_item["kode"], kab_item["nama"], kc["kode"], kc["nama"]) for kc in kecs_list]

            nested = await asyncio.gather(*[_get_kecs_for_kab(kb) for kb in kabs])
            for group in nested:
                district_targets.extend(group)
            scope_label = nama_prov

        # Crawl semua halaman kecamatan secara paralel dengan batasan concurrency sopan
        sem = asyncio.Semaphore(concurrency)
        bentuk_clean = (bentuk or "").strip().upper()
        status_clean = (status_filter or "").strip().lower()

        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0) as client:
            async def _crawl_one_district(item: Tuple[str, str, str, str]) -> List[dict]:
                k_kab, n_kab, k_kec, n_kec = item
                url = f"{BASE_DOMAIN}/satpen/dikdas/{k_kec}/3?jalur=jf&status=all"
                async with sem:
                    try:
                        r = await client.get(url)
                        if r.status_code != 200:
                            return []
                        return cls._parse_district_table(
                            r.text,
                            kode_prov=kode_prov,
                            nama_prov=nama_prov,
                            kode_kab=k_kab,
                            nama_kab=n_kab,
                            kode_kec=k_kec,
                            nama_kec=n_kec,
                        )
                    except Exception:
                        return []

            batches = await asyncio.gather(*[_crawl_one_district(t) for t in district_targets])

        collected: List[dict] = []
        for batch in batches:
            for s in batch:
                if bentuk_clean and bentuk_clean != "ALL" and (s.get("bentuk_pendidikan") or "").upper() != bentuk_clean:
                    continue
                if status_clean and (s.get("status_satuan_pendidikan") or "").lower() != status_clean:
                    continue
                collected.append(s)

        return collected, scope_label

    @staticmethod
    def _parse_detail_html(html: str, clean_npsn: str, url: str) -> Optional[dict]:
        """
        Mem-parsing halaman HTML detail resmi /satpen/detail/{npsn} menjadi dict terstruktur.
        """
        pairs = re.findall(
            r'<div[^>]*class="[^"]*detail-label[^"]*"[^>]*>(.*?)</div>\s*<div[^>]*class="[^"]*detail-value[^"]*"[^>]*>(.*?)</div>',
            html,
            re.S | re.I,
        )
        info: Dict[str, str] = {}
        for lbl_html, val_html in pairs:
            lbl = _strip_tags(lbl_html).lower()
            val = _strip_tags(val_html)
            val = re.sub(r"\s*↗.*$", "", val).strip()
            if lbl and lbl not in info:
                info[lbl] = val

        nama_sekolah = info.get("nama", "").strip()
        if not nama_sekolah:
            sub_match = re.search(r"<p[^>]*>([^<]+?)\s*[·•]\s*NPSN\s*" + re.escape(clean_npsn), html, re.S | re.I)
            if sub_match:
                nama_sekolah = _strip_tags(sub_match.group(1))
        if not nama_sekolah or "tidak ditemukan" in nama_sekolah.lower():
            return None

        def _to_float(v: Optional[str]) -> Optional[float]:
            if not v:
                return None
            try:
                return float(v.replace(",", "."))
            except ValueError:
                return None

        akreditasi_raw = info.get("akreditasi", "")
        akreditasi = akreditasi_raw.split()[0] if akreditasi_raw else ""
        if not akreditasi:
            akr_match = re.search(
                r'title="Lihat informasi akreditasi di BAN-PDM"[^>]*>\s*([A-Za-z0-9\-]+)',
                html,
                re.S | re.I,
            )
            if akr_match:
                akreditasi = akr_match.group(1).strip().upper()

        website = info.get("website", "")
        if website in ("http://", "https://", "-"):
            website = ""

        return {
            "npsn": clean_npsn,
            "nama": nama_sekolah,
            "bentuk_pendidikan": (info.get("bentuk pendidikan") or info.get("jenjang") or "SMP").upper(),
            "status_satuan_pendidikan": _normalize_status(info.get("status sekolah") or info.get("status") or ""),
            "alamat_jalan": info.get("alamat", ""),
            "nama_desa": info.get("desa/kelurahan", "") or info.get("kelurahan", ""),
            "nama_kecamatan": info.get("kecamatan", ""),
            "nama_kabupaten": info.get("kabupaten/kota", ""),
            "nama_provinsi": info.get("provinsi", ""),
            "akreditasi": akreditasi,
            "nomor_telepon": info.get("telepon", "") if info.get("telepon", "") != "-" else "",
            "email": info.get("email", "") if info.get("email", "") != "-" else "",
            "website": website,
            "lintang": _to_float(info.get("lintang")),
            "bujur": _to_float(info.get("bujur")),
            "source_url": url,
        }

    @classmethod
    async def fetch_school_detail_by_npsn(cls, npsn: str) -> Optional[dict]:
        """
        Crawl halaman detail resmi 1 sekolah dari:
        https://referensi.data.kemendikdasmen.go.id/satpen/detail/{npsn}
        """
        clean_npsn = re.sub(r"\D", "", npsn or "")
        if not clean_npsn:
            return None

        url = f"{BASE_DOMAIN}/satpen/detail/{clean_npsn}"
        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            return cls._parse_detail_html(resp.text, clean_npsn, url)

    @classmethod
    async def enrich_schools_details(
        cls,
        schools: List[dict],
        concurrency: int = 15,
    ) -> Tuple[List[dict], int]:
        """
        Melengkapi detail lengkap (Akreditasi, Telepon, Email, Website, Lintang, Bujur)
        untuk sekumpulan sekolah secara paralel menggunakan koneksi HTTP pooled.
        Mengembalikan: (daftar_sekolah_terperbarui, jumlah_detail_berhasil)
        """
        if not schools:
            return schools, 0

        sem = asyncio.Semaphore(concurrency)
        limits = httpx.Limits(max_connections=concurrency + 5, max_keepalive_connections=concurrency)
        enriched_count = 0

        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0, limits=limits) as client:
            async def _fetch_one(item: dict) -> bool:
                clean_npsn = re.sub(r"\D", "", str(item.get("npsn") or ""))
                if not clean_npsn:
                    return False
                url = f"{BASE_DOMAIN}/satpen/detail/{clean_npsn}"
                async with sem:
                    try:
                        resp = await client.get(url)
                        if resp.status_code != 200:
                            return False
                        detail = cls._parse_detail_html(resp.text, clean_npsn, url)
                        if not detail:
                            return False
                        for k in (
                            "akreditasi", "nomor_telepon", "email", "website",
                            "lintang", "bujur", "alamat_jalan", "nama_desa",
                            "nama_kecamatan", "nama_kabupaten", "nama_provinsi",
                        ):
                            if detail.get(k) not in (None, ""):
                                item[k] = detail[k]
                        return True
                    except Exception:
                        return False

            results = await asyncio.gather(*[_fetch_one(s) for s in schools])
            enriched_count = sum(1 for ok in results if ok)

        return schools, enriched_count

    @classmethod
    async def crawl_region_stream(
        cls,
        *,
        kode_prov: str,
        kode_kab: Optional[str] = None,
        kode_kec: Optional[str] = None,
        bentuk: str = "SMP",
        status_filter: str = "",
        include_details: bool = True,
        concurrency: int = 12,
    ):
        """
        Async generator yang mengalirkan event progress real-time saat crawl Kemendikdasmen RI:
        - stage='regions'   : Memetakan daftar kecamatan
        - stage='districts' : Crawl daftar sekolah per kecamatan (progress 10% -> 45%)
        - stage='details'   : Crawl detail lengkap + Akreditasi + GPS per sekolah (progress 45% -> 95%)
        - stage='collected' : Hasil akhir (schools, scope_label, enriched_count)
        """
        yield {
            "stage": "regions",
            "percent": 5,
            "message": "Menghubungi referensi.data.kemendikdasmen.go.id & memetakan wilayah...",
        }

        provs = await cls.fetch_provinces()
        prov_obj = next((p for p in provs if p["kode"] == kode_prov), None)
        if not prov_obj:
            raise ValueError(f"Kode provinsi '{kode_prov}' tidak ditemukan di Kemendikdasmen.")
        nama_prov = prov_obj["nama"]

        district_targets: List[Tuple[str, str, str, str]] = []
        if kode_kab and kode_kab.strip():
            kabs = await cls.fetch_regencies(kode_prov)
            kab_obj = next((k for k in kabs if k["kode"] == kode_kab.strip()), None)
            if not kab_obj:
                raise ValueError(f"Kode kabupaten/kota '{kode_kab}' tidak ditemukan pada {nama_prov}.")
            kecs = await cls.fetch_districts(kab_obj["kode"])
            if kode_kec and kode_kec.strip():
                kec_obj = next((kc for kc in kecs if kc["kode"] == kode_kec.strip()), None)
                if not kec_obj:
                    raise ValueError(f"Kode kecamatan '{kode_kec}' tidak ditemukan pada {kab_obj['nama']}.")
                district_targets.append((kab_obj["kode"], kab_obj["nama"], kec_obj["kode"], kec_obj["nama"]))
                scope_label = f"{kec_obj['nama']}, {kab_obj['nama']}, {nama_prov}"
            else:
                for kc in kecs:
                    district_targets.append((kab_obj["kode"], kab_obj["nama"], kc["kode"], kc["nama"]))
                scope_label = f"{kab_obj['nama']}, {nama_prov}"
        else:
            kabs = await cls.fetch_regencies(kode_prov)
            yield {
                "stage": "regions",
                "percent": 8,
                "message": f"Memuat daftar kecamatan dari {len(kabs)} Kabupaten/Kota di {nama_prov}...",
            }
            sem_kab = asyncio.Semaphore(10)

            async def _get_kecs_for_kab(kab_item: dict):
                async with sem_kab:
                    kecs_list = await cls.fetch_districts(kab_item["kode"])
                    return [(kab_item["kode"], kab_item["nama"], kc["kode"], kc["nama"]) for kc in kecs_list]

            nested = await asyncio.gather(*[_get_kecs_for_kab(kb) for kb in kabs])
            for group in nested:
                district_targets.extend(group)
            scope_label = nama_prov

        total_districts = max(len(district_targets), 1)
        yield {
            "stage": "districts",
            "percent": 10,
            "current": 0,
            "total": total_districts,
            "found": 0,
            "message": f"Ditemukan {total_districts} kecamatan di {scope_label}. Memulai crawl daftar sekolah...",
        }

        bentuk_clean = (bentuk or "").strip().upper()
        status_clean = (status_filter or "").strip().lower()
        collected: List[dict] = []
        done_districts = 0
        sem = asyncio.Semaphore(concurrency)
        limits = httpx.Limits(max_connections=concurrency + 5, max_keepalive_connections=concurrency)

        async with httpx.AsyncClient(headers=HTTP_HEADERS, follow_redirects=True, timeout=25.0, limits=limits) as client:
            async def _crawl_one(item: Tuple[str, str, str, str]):
                k_kab, n_kab, k_kec, n_kec = item
                url = f"{BASE_DOMAIN}/satpen/dikdas/{k_kec}/3?jalur=jf&status=all"
                async with sem:
                    try:
                        r = await client.get(url)
                        if r.status_code != 200:
                            return n_kec, []
                        parsed = cls._parse_district_table(
                            r.text,
                            kode_prov=kode_prov,
                            nama_prov=nama_prov,
                            kode_kab=k_kab,
                            nama_kab=n_kab,
                            kode_kec=k_kec,
                            nama_kec=n_kec,
                        )
                        return n_kec, parsed
                    except Exception:
                        return n_kec, []

            district_tasks = [asyncio.create_task(_crawl_one(t)) for t in district_targets]
            district_end_pct = 45 if include_details else 92

            for fut in asyncio.as_completed(district_tasks):
                n_kec, parsed_rows = await fut
                done_districts += 1
                for s in parsed_rows:
                    if bentuk_clean and bentuk_clean != "ALL" and (s.get("bentuk_pendidikan") or "").upper() != bentuk_clean:
                        continue
                    if status_clean and (s.get("status_satuan_pendidikan") or "").lower() != status_clean:
                        continue
                    collected.append(s)

                pct = 10 + int((done_districts / total_districts) * (district_end_pct - 10))
                yield {
                    "stage": "districts",
                    "percent": pct,
                    "current": done_districts,
                    "total": total_districts,
                    "found": len(collected),
                    "current_item": n_kec,
                    "message": f"Crawl {n_kec} ({done_districts}/{total_districts} kecamatan) — {len(collected)} sekolah ditemukan",
                }

            # Tahap 2: Crawl Detail Lengkap Paralel (Akreditasi, Kontak, GPS)
            enriched_count = 0
            if include_details and collected:
                total_schools = len(collected)
                done_schools = 0
                yield {
                    "stage": "details",
                    "percent": 46,
                    "current": 0,
                    "total": total_schools,
                    "message": f"Mengambil detail lengkap (Akreditasi, Kontak & GPS) untuk {total_schools} sekolah...",
                }

                async def _enrich_one(item: dict):
                    clean_npsn = re.sub(r"\D", "", str(item.get("npsn") or ""))
                    if not clean_npsn:
                        return item, False
                    url = f"{BASE_DOMAIN}/satpen/detail/{clean_npsn}"
                    async with sem:
                        try:
                            resp = await client.get(url)
                            if resp.status_code != 200:
                                return item, False
                            detail = cls._parse_detail_html(resp.text, clean_npsn, url)
                            if not detail:
                                return item, False
                            for k in (
                                "akreditasi", "nomor_telepon", "email", "website",
                                "lintang", "bujur", "alamat_jalan", "nama_desa",
                                "nama_kecamatan", "nama_kabupaten", "nama_provinsi",
                            ):
                                if detail.get(k) not in (None, ""):
                                    item[k] = detail[k]
                            return item, True
                        except Exception:
                            return item, False

                detail_tasks = [asyncio.create_task(_enrich_one(s)) for s in collected]
                # Kirim update tiap selesai (atau throttle ringan bila > 100 sekolah agar UI tetap mulus)
                step_emit = 1 if total_schools <= 100 else max(total_schools // 60, 2)

                for fut in asyncio.as_completed(detail_tasks):
                    item, ok = await fut
                    done_schools += 1
                    if ok:
                        enriched_count += 1
                    if done_schools % step_emit == 0 or done_schools == total_schools:
                        pct = 46 + int((done_schools / total_schools) * 48)
                        yield {
                            "stage": "details",
                            "percent": pct,
                            "current": done_schools,
                            "total": total_schools,
                            "enriched": enriched_count,
                            "current_item": f"{item.get('nama', '')} ({item.get('npsn', '')})",
                            "message": f"Detail & GPS: {item.get('nama', '')} ({done_schools}/{total_schools})",
                        }

        yield {
            "stage": "collected",
            "percent": 96,
            "schools": collected,
            "scope_label": scope_label,
            "enriched_count": enriched_count,
        }
