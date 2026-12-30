"""
Layanan Utilitas Ekspor File Excel (.xlsx) Profesional bertema Putih & Merah Cerah.
Dilengkapi:
- Kop Institusi & Judul Laporan
- Baris Ringkasan Statistik (Total Data & Waktu Cetak)
- AutoFilter aktif pada seluruh kolom tabel agar mudah dianalisa
- Freeze Panes pada baris header tabel
- Zebra striping lembut (putih & soft rose), border tipis, auto-fit lebar kolom, dan page setup cetak.
"""

from datetime import datetime
from io import BytesIO
from typing import Any, List, Optional
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


class ExcelExportService:
    """
    Generator file Excel profesional dengan tampilan bersih, informatif, dan siap analisa.
    """

    @staticmethod
    def create_styled_workbook(
        title: str,
        school_name: str,
        headers: List[str],
        rows: List[List[Any]],
        sheet_name: str = "Data",
        subtitle_note: Optional[str] = None,
    ) -> BytesIO:
        """
        Membuat workbook Excel (.xlsx) dengan tema Putih & Merah Cerah,
        AutoFilter aktif, Freeze Panes, ringkasan statistik, dan auto-fit lebar kolom.
        """
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_name[:31]

        # Aktifkan gridlines & pengaturan halaman cetak landscape
        ws.views.sheetView[0].showGridLines = True
        ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True

        # Palet Warna Soft Light Putih & Merah Cerah
        crimson_dark_fill = PatternFill(start_color="BE123C", end_color="BE123C", fill_type="solid")
        crimson_header_fill = PatternFill(start_color="E11D48", end_color="E11D48", fill_type="solid")
        rose_summary_fill = PatternFill(start_color="FFF1F2", end_color="FFF1F2", fill_type="solid")
        zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
        white_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")

        # Tipografi standar yang bersih dan mudah dibaca
        title_font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
        sub_font = Font(name="Calibri", size=10, italic=False, color="FFE4E6")
        summary_font = Font(name="Calibri", size=10, bold=True, color="9F1239")
        header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        data_font = Font(name="Calibri", size=10, color="1E293B")
        footer_font = Font(name="Calibri", size=9, italic=True, color="64748B")

        # Border tabel rapi
        thin_side = Side(border_style="thin", color="E2E8F0")
        header_bottom = Side(border_style="medium", color="9F1239")
        border_data = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
        border_header = Border(left=thin_side, right=thin_side, top=thin_side, bottom=header_bottom)

        num_cols = max(len(headers), 1)
        last_col_letter = get_column_letter(num_cols)

        # 1. Kop Sekolah (Baris 1)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=num_cols)
        top_cell = ws.cell(row=1, column=1, value=f"PRESENSIPINTAR SMP  |  {school_name.upper()}")
        top_cell.font = title_font
        top_cell.fill = crimson_dark_fill
        top_cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 30

        # 2. Judul Dokumen (Baris 2)
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=num_cols)
        sub_cell = ws.cell(row=2, column=1, value=title.upper())
        sub_cell.font = sub_font
        sub_cell.fill = crimson_dark_fill
        sub_cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[2].height = 20

        # 3. Ringkasan / Info Analisa (Baris 3)
        ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=num_cols)
        printed_at = datetime.now().strftime("%d-%m-%Y %H:%M WIB")
        extra_info = f"  |  {subtitle_note}" if subtitle_note else ""
        summary_text = f"Total Data: {len(rows)} baris  |  Dicetak: {printed_at}{extra_info}  |  Gunakan tombol panah di header kolom untuk Filter & Sortir"
        sum_cell = ws.cell(row=3, column=1, value=summary_text)
        sum_cell.font = summary_font
        sum_cell.fill = rose_summary_fill
        sum_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[3].height = 22

        # Baris kosong pemisah (Baris 4)
        ws.row_dimensions[4].height = 8

        # 4. Header Tabel Kolom (Baris 5)
        header_row = 5
        ws.row_dimensions[header_row].height = 26
        for col_idx, h_text in enumerate(headers, start=1):
            cell = ws.cell(row=header_row, column=col_idx, value=h_text)
            cell.font = header_font
            cell.fill = crimson_header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border_header

        # 5. Baris Data (Mulai Baris 6)
        curr_row = 6
        for r_idx, r_data in enumerate(rows):
            ws.row_dimensions[curr_row].height = 21
            row_fill = zebra_fill if r_idx % 2 == 1 else white_fill
            for c_idx, val in enumerate(r_data, start=1):
                cell = ws.cell(row=curr_row, column=c_idx, value=val)
                cell.font = data_font
                cell.fill = row_fill
                cell.border = border_data

                if c_idx == 1 or isinstance(val, (int, float)):
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            curr_row += 1

        last_data_row = max(curr_row - 1, header_row)

        # 6. Aktifkan AutoFilter pada seluruh area tabel agar mudah difilter & dianalisa
        ws.auto_filter.ref = f"A{header_row}:{last_col_letter}{last_data_row}"

        # 7. Freeze Panes tepat di bawah header tabel
        ws.freeze_panes = f"A{header_row + 1}"

        # 8. Footer ringkasan bawah tabel
        footer_row = last_data_row + 2
        ws.merge_cells(start_row=footer_row, start_column=1, end_row=footer_row, end_column=num_cols)
        f_cell = ws.cell(
            row=footer_row,
            column=1,
            value=f"Dokumen resmi dihasilkan oleh PresensiPintar SMP ({school_name}) — Standar Audit ISO/IEC 27001:2022",
        )
        f_cell.font = footer_font
        f_cell.alignment = Alignment(horizontal="right", vertical="center")

        # 9. Auto-fit Lebar Kolom secara proporsional
        for col_idx in range(1, num_cols + 1):
            col_letter = get_column_letter(col_idx)
            max_len = len(str(headers[col_idx - 1])) if col_idx <= len(headers) else 10
            for r_idx in range(header_row + 1, last_data_row + 1):
                val = ws.cell(row=r_idx, column=col_idx).value
                v_str = str(val or "")
                # Hitung baris terpanjang jika multiline
                longest_line = max((len(line) for line in v_str.splitlines()), default=0)
                if longest_line > max_len:
                    max_len = longest_line
            ws.column_dimensions[col_letter].width = min(max(max_len + 5, 10), 48)

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        return output
