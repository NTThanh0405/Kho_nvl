"""EXTRACT – đọc file Excel xuất từ iPOS Inventory.

Chỉ đọc file: nhận diện loại báo cáo, kỳ báo cáo, trả về các dòng dữ liệu dạng text đúng thứ tự cột.
Không kết nối database, không làm sạch dữ liệu.
"""
import datetime as dt
import re
from dataclasses import dataclass

import openpyxl

COLS = {
    "A11_PURCHASE": ("purchase_detail", [
        "doc_code", "doc_type", "doc_datetime", "ref_code", "doc_note", "from_wh_code", "from_wh_name",
        "to_wh_code", "to_wh_name", "supplier_code", "supplier_name", "supplier_tax_code", "item_code",
        "item_name", "item_note", "item_group_code", "item_group_name", "doc_uom_code", "doc_uom_name",
        "doc_qty", "doc_unit_price", "base_uom_code", "base_uom_name", "base_qty", "base_unit_price",
        "amount_before_discount", "discount_amount", "amount_after_discount", "vat_amount", "total_amount"]),
    "A05_RECEIPT": ("receipt_detail", [
        "doc_code", "doc_type", "doc_datetime", "ref_code", "method", "status", "doc_note", "from_wh_code",
        "from_wh_name", "to_wh_code", "to_wh_name", "supplier_code", "supplier_name", "customer_code",
        "customer_name", "item_code", "item_name", "item_note", "item_group_code", "item_group_name",
        "doc_uom_code", "doc_uom_name", "doc_qty", "base_uom_code", "base_uom_name", "base_qty",
        "ivt_unit_cost", "ivt_amount"]),
    "A03_ISSUE": ("issue_detail", [
        "doc_code", "doc_type", "doc_datetime", "ref_code", "method", "status", "doc_note", "from_wh_code",
        "from_wh_name", "to_wh_code", "to_wh_name", "supplier_code", "supplier_name", "customer_code",
        "customer_name", "product_code", "product_name", "product_uom_name", "product_qty", "item_code",
        "item_name", "item_note", "item_group_code", "item_group_name", "doc_uom_code", "doc_uom_name",
        "doc_qty", "base_uom_code", "base_uom_name", "base_qty", "ivt_unit_cost", "ivt_amount"]),
    "A06_STOCK": ("stock_summary", [
        "item_code", "item_name", "item_group_code", "item_group_name", "wh_code", "wh_name", "uom_code",
        "uom_name", "open_qty", "open_amount", "in_qty", "in_amount", "out_qty", "out_amount", "close_qty",
        "close_amount"]),
    "XNT_DETAIL": ("stock_ledger_detail", [
        "item_code", "item_name", "item_group_code", "item_group_name", "wh_code", "wh_name", "uom_code",
        "uom_name", "open_qty", "open_amount",
        "in_purchase", "in_adjust", "in_transfer", "in_process", "in_return", "in_preprocess", "in_other",
        "in_recall", "in_total", "in_amount",
        "out_sale", "out_adjust", "out_transfer", "out_waste", "out_process", "out_pos", "out_return",
        "out_preprocess", "out_other", "out_total", "out_amount", "close_qty", "close_amount"]),
    "BOM": ("recipe", [
        "product_code", "product_name", "product_uom_code", "material_code", "material_name",
        "material_uom_code", "qty", "effective_date", "wh_codes", "channel_code", "channel_name",
        "code", "status", "created_at", "created_by", "updated_at", "updated_by"]),
    "PROCESSING_COST": ("processing_cost", [
        "product_code", "product_name", "uom_code", "uom_name", "wh_code", "wh_name", "qty",
        "material_total", "amount", "unit_price", "ratio"]),
}
TITLES = [("CHI TIẾT MUA HÀNG", "A11_PURCHASE"), ("CHI TIẾT NHẬP KHO", "A05_RECEIPT"),
          ("CHI TIẾT XUẤT KHO", "A03_ISSUE"), ("XUẤT NHẬP TỒN CHI TIẾT", "XNT_DETAIL"),
          ("XUẤT NHẬP TỒN", "A06_STOCK")]          # bản chi tiết phải đứng trước bản tổng hợp
DATE_PAIR = re.compile(r"(\d{2})/(\d{2})/(\d{4})(?:\s+\d{2}:\d{2})?\s*-\s*(?:Đến ngày:\s*)?(\d{2})/(\d{2})/(\d{4})")


def _text(v):
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(v, dt.date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float):
        return repr(v) if v != int(v) else str(int(v))
    s = str(v).strip()
    return s or None


def detect(wb):
    head = list(wb.worksheets[0].iter_rows(min_row=1, max_row=6, values_only=True))
    text = " ".join(str(c) for r in head for c in r if c is not None)
    for key, code in TITLES:
        if key in text.upper():
            m = DATE_PAIR.search(text)
            period = None
            if m:
                g = list(map(int, m.groups()))
                period = (dt.date(g[2], g[1], g[0]), dt.date(g[5], g[4], g[3]))
            return code, period, wb.worksheets
    if "Dữ liệu" in wb.sheetnames:
        ws = wb["Dữ liệu"]
        hdr = " ".join(str(c) for r in ws.iter_rows(min_row=1, max_row=2, values_only=True) for c in r if c)
        if "Mã công thức" in hdr:
            return "BOM", None, [ws]
        if "Tổng chi phí NVL" in hdr:
            return "PROCESSING_COST", None, [ws]
    raise ValueError("Không nhận ra loại báo cáo iPOS")


def _rows(ws, ncols):
    started = False
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if not started:
            c0 = row[0] if row else None
            started = isinstance(c0, str) and c0.strip().startswith("Mã")   # dòng tiêu đề con "Mã | Tên | …"
            continue
        vals = [_text(v) for v in (list(row[:ncols]) + [None] * max(0, ncols - len(row)))]
        if vals[0]:                     # bỏ dòng trống / dòng tổng
            yield i, vals


XNT_DETAIL_SUBHEADERS = ["Nhập mua hàng", "Nhập điều chỉnh", "Nhập điều chuyển", "Nhập chế biến", "Nhập trả lại",
                         "Nhập sơ chế", "Nhập khác", "Nhập thu hồi", "Tổng nhập", "Tổng tiền nhập", "Xuất bán hàng",
                         "Xuất điều chỉnh", "Xuất điều chuyển", "Xuất hủy", "Xuất chế biến", "Xuất bán POS",
                         "Xuất trả lại", "Xuất sơ chế", "Xuất khác", "Tổng xuất", "Tổng tiền xuất"]


def _check_xnt_detail_header(ws):
    """Cột loại nhập/xuất ánh xạ theo vị trí → dừng nếu iPOS đổi thứ tự/thêm bớt cột."""
    for row in ws.iter_rows(min_row=1, max_row=8, values_only=True):
        if isinstance(row[0], str) and row[0].strip().startswith("Mã"):
            got = [str(v).strip() if v else "" for v in row[10:31]]
            if got != XNT_DETAIL_SUBHEADERS:
                raise ValueError(f"Cột XNT chi tiết khác mẫu: {got}")
            return


@dataclass
class IposExtract:
    report_code: str          # A11_PURCHASE | A05_RECEIPT | A03_ISSUE | XNT_DETAIL | A06_STOCK | BOM | PROCESSING_COST
    raw_table: str            # bảng đích trong schema nvl_raw
    columns: list             # tên cột theo đúng thứ tự trong file
    period: tuple             # (từ ngày, đến ngày) hoặc None
    rows: object              # iterator (sheet_name, row_no, [giá trị text…])


def read_ipos_excel(path):
    """Mở file và trả về IposExtract. rows là generator để file lớn (A03 ~130 nghìn dòng) không chiếm nhiều RAM."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    code, period, sheets = detect(wb)
    table, cols = COLS[code]
    if code == "XNT_DETAIL":
        _check_xnt_detail_header(sheets[0])

    def gen():
        for ws in sheets:
            for row_no, vals in _rows(ws, len(cols)):
                yield ws.title, row_no, vals
        wb.close()
    return IposExtract(code, table, cols, period, gen())


RAW_TABLE = {code: table for code, (table, _) in COLS.items()}
