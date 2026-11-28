"""Trạng thái hoạt động của danh mục (is_active) – tự động, không nhập tay.

Quy tắc: kho / NVL / món KHÔNG xuất hiện trong file iPOS nào suốt INACTIVE_AFTER_MONTHS tháng (mặc định 2)
→ is_active = false. Xuất hiện lại trong file mới → tự bật lại true.

"Xuất hiện" = có trong dữ liệu clean/masters rút ra từ file (mọi loại file: mua A11, nhập A05, xuất A03,
XNT chi tiết A06, công thức BOM). Ngày xuất hiện = last_seen_date, ghi lúc nạp (load_nvl.write_masters):
ngày cuối kỳ của file, file không có kỳ (công thức) = ngày nạp.

Mốc so sánh = ngày dữ liệu mới nhất đã nạp (không phải hôm nay): pipeline ngừng nạp file một thời gian
thì danh mục không bị tắt hàng loạt.
"""
import logging

from .. import db
from ..config import settings

log = logging.getLogger(__name__)

TABLES = ["nvl.dim_warehouse", "nvl.dim_material", "nvl.dim_product"]


def refresh_active(conn):
    ref = db.read_df(conn, "SELECT max(coalesce(to_date, created_at::date)) AS d FROM nvl_raw.load_batch "
                           "WHERE status = 'processed'").d.iloc[0]
    if ref is None or ref != ref:          # chưa có batch nào xử lý xong (None / NaT)
        log.info("  trạng thái hoạt động: chưa có dữ liệu – bỏ qua")
        return
    months = settings.INACTIVE_AFTER_MONTHS
    active = "last_seen_date > %s::date - make_interval(months => %s)"
    summary = {}
    for t in TABLES:
        # last_seen_date NULL (chưa từng ghi nhận) → giữ nguyên, không đoán
        n = db.execute(conn, f"""
            UPDATE {t} SET is_active = ({active}), updated_at = now()
            WHERE last_seen_date IS NOT NULL AND is_active IS DISTINCT FROM ({active})""",
                       (ref, months, ref, months))
        cnt = db.read_df(conn, f"SELECT count(*) FILTER (WHERE NOT is_active) AS off FROM {t}").off.iloc[0]
        summary[t.split(".")[1]] = f"{n} đổi, {cnt} ngừng"
    log.info(f"  trạng thái hoạt động (mốc {ref}, {months} tháng): {summary}")