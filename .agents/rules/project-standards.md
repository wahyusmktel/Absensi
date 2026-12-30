---
trigger: always_on
---

# Standar Wajib Pengembangan SISFO Hub

Aturan ini **WAJIB** diterapkan secara konsisten pada seluruh fitur yang sudah ada maupun yang akan dikembangkan hingga proyek selesai:

## 1. Basis Data & Integritas Data
1. **Audit Trail Pengguna**: Setiap tabel wajib memiliki `created_by` dan `updated_by` (UUID FK ke `users.id`), selain `created_at` dan `updated_at`.
2. **Primary Key UUIDv7**: Seluruh `id` wajib menggunakan **UUIDv7 (RFC 9562)** berbasis `os.urandom` + timestamp milidetik (`app.core.uuid7.uuid7`) agar aman secara kriptografis, anti-enumerasi, dan terurut untuk performa indeks PostgreSQL. UUID tidak perlu ditampilkan di antarmuka web.
3. **Relasi Antar Tabel**: Setiap tabel wajib memiliki relasi `ForeignKey` dan SQLAlchemy `relationship()` yang eksplisit dan konsisten.
4. **Soft Delete**: Seluruh penghapusan data wajib menggunakan mekanisme **Soft Delete** (`deleted_at`), tidak menghapus baris secara permanen dari database, dan seluruh query pembacaan wajib memfilter `deleted_at IS NULL`.

## 2. Keamanan Berlapis & Standar ISO/IEC 27001:2022
5. **Audit Standar ISO**: Terapkan kontrol keamanan sesuai standar internasional **ISO/IEC 27001:2022** dan **OWASP ASVS** (security headers, least privilege RBAC, session security, password hashing bcrypt, audit trail).
6. **Proteksi Form, XSS & Anti-Deface**:
   - Wajib validasi **CSRF Token** bertanda tangan pada setiap form `POST`/`PUT`/`DELETE`.
   - Sanitasi input dan escaping output ketat untuk mencegah **XSS** dan **SQL Injection**.
   - Validasi file upload ketat (magic bytes, ekstensi & MIME allowlist, batas ukuran, penamaan ulang UUIDv7) untuk mencegah **deface** dan eksekusi skrip.
7. **Arsitektur Industri & Anti-Spam**:
   - Penulisan kode terstruktur, modular, tidak berulang (DRY), komentar berbahasa Indonesia, konfigurasi dinamis di `.env`.
   - Terapkan **Rate Limiting** per IP/endpoint, proteksi brute-force login, dan field **honeypot anti-spam** pada form publik.
8. **Proteksi Anti Skrip & URL Liar**:
   - WAF Middleware wajib memblokir pola berbahaya (`../`, `<script`, `javascript:`, SQLi probes, `.env`, `.php`, `wp-admin`, null byte).
   - Hanya URL dan skrip sah terdaftar yang boleh diakses; URL tidak valid dialihkan ke halaman 404 kustom, akses ilegal ke 403.
   - Terapkan **Content-Security-Policy (CSP)** ketat serta `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`.
9. **Audit Log ISO**: Setiap tindakan penting sistem (login sukses/gagal, logout, registrasi, create, update, soft delete, export, import, pemblokiran WAF/CSRF) wajib dicatat ke tabel `audit_logs`.

## 3. UI/UX Modern (Tailwind CSS — Soft Light Sage Teal & Cream, SPA)
10. **Framework UI & SPA**: Gunakan **Tailwind CSS** murni (lepas CoreUI/Bootstrap) dengan model **SPA (Single Page Application)** tanpa reload halaman.
11. **Identitas & Palet Warna Wajib**:
    - Nama aplikasi: **SISFO Hub**, logo: `/static/assets/brand/sisfo-hub-logo.png`.
    - Konsep desain: Soft, Light, smooth, bersih, manusiawi; warna utama **Putih** (`#FFFFFF` / `#F7FAF5`), palet brand **Teal & Sage Pastel**: `#659287` (primary), `#88BDA4` (secondary), `#B1D3B9` (border/soft accent), `#E6F2DD` (soft cream surface).
12. **Tipografi & Ikon**: Gunakan font standar yang mudah dibaca (`Inter` / system-ui sans-serif). Hindari ikon AI dan desain "UI AI loop"; gunakan ikon fungsional standar (Font Awesome 6) sesuai fungsinya.
13. **Notifikasi Toast & CAPTCHA**: Setiap notifikasi hasil aksi wajib menggunakan **Toast** (tanpa membocorkan pesan di query URL). Halaman login dan registrasi tahap akhir wajib dilengkapi verifikasi **CAPTCHA**.
14. **Konfirmasi SweetAlert2**: Setiap aksi konfirmasi (terutama **soft delete**, logout, perubahan status) wajib menggunakan dialog **SweetAlert2**.
15. **Modal Interaktif**: Setiap modal aksi wajib mendukung:
    - Bisa digeser (**draggable** melalui header modal),
    - Bisa di-**maximize / restore**,
    - **Hanya bisa ditutup melalui tombol X atau tombol Tutup/Batal** (tidak tertutup oleh klik backdrop atau tombol Escape).
16. **Animasi Loading Tombol**: Setiap tombol submit/aksi (validasi login, simpan, update, hapus, export) wajib menampilkan animasi loading spinner dan menonaktifkan tombol sementara untuk mencegah klik ganda.
17. **Tabel Standar**: Setiap tabel data wajib memiliki **paginasi 10 data per halaman** dan **form pencarian data**.

## 4. Export Laporan Excel
18. **Desain Excel Profesional**: Setiap file export Excel (`.xlsx`) wajib memiliki tampilan bersih bertema **SISFO Hub** (Putih & Sage Teal `#659287` / `#E6F2DD`), kop sekolah, ringkasan/statistik, **AutoFilter aktif**, **Freeze Panes**, border rapi, zebra striping, dan auto-fit lebar kolom agar mudah dianalisa.
