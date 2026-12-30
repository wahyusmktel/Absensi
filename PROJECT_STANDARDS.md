# Standar Pengembangan & Keamanan — SISFO Hub

Dokumen ini menyimpan kriteria wajib pengembangan aplikasi **SISFO Hub** (juga terdaftar otomatis di [.agents/rules/project-standards.md](file:///c:/Projects/aplikasi-absensi-untuk-smp/.agents/rules/project-standards.md)):

1. **Audit Kolom Pengguna**: Semua tabel dan fitur menggunakan `created_by` dan `updated_by` (serta `created_at`, `updated_at`).
2. **UUIDv7 (RFC 9562)**: Semua `id` menggunakan UUID versi terbaru (UUIDv7 berbasis CSPRNG + timestamp) yang aman, anti-enumerasi, dan terurut.
3. **Relasi Database**: Relasi antar tabel (`ForeignKey` + ORM `relationship`) diterapkan pada setiap tabel database.
4. **Soft Delete**: Seluruh penghapusan data bersifat soft delete (`deleted_at`).
5. **Notifikasi Toast**: Semua notifikasi sistem menggunakan Toast (tanpa query string pesan di URL).
6. **Konfirmasi SweetAlert2**: Semua konfirmasi aksi menggunakan dialog SweetAlert2.
7. **Standar Audit ISO/IEC 27001:2022**: Keamanan sistem mengikuti standar audit keamanan informasi internasional terbaru.
8. **Anti Hacker, XSS & Anti Deface**: CSRF token pada setiap form, sanitasi input/XSS, validasi ketat file upload (magic bytes + allowlist).
9. **Kode Industri, Keamanan Berlapis & Anti Spam**: Struktur modular bersih, rate limiting, proteksi brute-force, honeypot anti-spam.
10. **Proteksi Anti Skrip & URL Liar**: WAF middleware, CSP ketat, hanya URL & skrip terdaftar yang diizinkan, halaman 403/404 kustom.
11. **Paginasi & Pencarian**: Setiap tabel menggunakan paginasi **10 data per halaman** lengkap dengan form pencarian.
12. **Modal Interaktif**: Modal dapat digeser (drag), di-maximize/restore, dan hanya bisa ditutup lewat tombol `X` atau tombol `Tutup`/`Batal`.
13. **Tailwind CSS**: Seluruh tampilan web menggunakan Tailwind CSS (melepas CoreUI/Bootstrap).
14. **Ikon Manusiawi**: Menggunakan ikon fungsional standar (Font Awesome), menghindari ikon AI dan tampilan generik AI loop.
15. **Tema Soft Light Sage Teal**: Warna utama **Putih**, palet brand **Teal/Sage/Cream** (`#659287`, `#88BDA4`, `#B1D3B9`, `#E6F2DD`), model **SPA** tanpa reload halaman, dan **CAPTCHA** pada login & registrasi tahap akhir.
16. **Font Standar**: Font sans-serif standar yang bersih dan mudah dibaca (`Inter` / system-ui).
17. **Export Excel Profesional**: Dilengkapi kop sekolah, ringkasan data, AutoFilter aktif, Freeze Panes, styling rapi, dan lebar kolom otomatis.
18. **Animasi Loading Tombol**: Setiap tombol aksi menampilkan animasi loading spinner setelah diklik (login, simpan, update, hapus).
19. **Konfirmasi Modal Penghapusan**: Setiap aksi penghapusan data (soft delete) menampilkan konfirmasi modal SweetAlert2 sebelum dieksekusi.
20. **Audit Log ISO**: Setiap tindakan sistem dicatat lengkap ke tabel `audit_logs` sesuai standar ISO/IEC 27001:2022.
