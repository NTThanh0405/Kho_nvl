"""LOAD NVL - ghi dữ liệu ĐÃ LÀM SẠCH (từ package clean) vào schema nvl.

Chỉ ghi: upsert danh mục, xoá - nạp lại phát sinh theo kỳ x kho, mở phiên bản công thức.
Không làm sạch, không tính toán nghiệp vụ (phần tính nằm ở package transform).
"""
import logging

import numpy as np
import pandas as pd

from .. import db
from ..clean.common import norm_name
from ..clean.masters import UPSERT_SPEC

log = logging.getLogger(__name__)

PERIOD_PRIORITY = {"XNT_DETAIL": 2, "A06": 1, "NONE": 0}     # cùng kỳ × kho: XNT chi tiết thắng A06
OPEN_FROM = pd.Timestamp("1900-01-01")


# ---------------------------------------------------------------- đọc tham chiếu cho bước clean
def read_doc_types(conn):
    """Loại chứng từ đã khai báo, kèm key đã chuẩn hoá (để clean ghép 'Xuất huỷ' = 'Xuất hủy')."""
    dt_ = db.read_df(conn, "SELECT name AS doc_type_name, direction, movement_class FROM nvl.dim_doc_type")
    dt_["key"] = dt_.doc_type_name.map(norm_name)
    return dt_.drop_duplicates("key")


# ---------------------------------------------------------------- danh mục
TOUCH_TABLES = {"dim_warehouse", "dim_material", "dim_supplier", "dim_product"}   # có cột updated_at
SEEN_TABLES = {"dim_warehouse", "dim_material", "dim_product"}                    # có cột last_seen_date


def write_masters(conn, masters, seen_date=None):
    """Upsert danh mục. seen_date: ngày dữ liệu của file (to_date của kỳ; file không có kỳ = ngày nạp)
    → ghi vào last_seen_date, chỉ tăng không lùi. Dùng cho quy tắc is_active (transform/activity)."""
    for table, df in masters.items():
        if df is None or df.empty:
            continue
        keys, update_cols = UPSERT_SPEC[table]
        greatest = []
        if seen_date is not None and table in SEEN_TABLES:
            df = df.assign(last_seen_date=seen_date)
            greatest = ["last_seen_date"]
        db.upsert_df(conn, f"nvl.{table}", df, keys, update_cols, greatest_cols=greatest,
                     touch_col="updated_at" if table in TOUCH_TABLES else None)


# ---------------------------------------------------------------- phát sinh
def replace_movements(conn, source_report, df, period):
    """Xoá dòng cùng nguồn (A05/A03) trong kỳ × các kho có trong file, rồi nạp lại."""
    db.execute(conn, "DELETE FROM nvl.fact_stock_movement WHERE source_report = %s AND doc_date BETWEEN %s AND %s "
                     "AND warehouse_code = ANY(%s)",
               (source_report, period[0], period[1], list(df.warehouse_code.unique())))
    return db.copy_df(conn, "nvl.fact_stock_movement", df)


def replace_purchases(conn, df, period):
    db.execute(conn, "DELETE FROM nvl.fact_purchase_line WHERE doc_date BETWEEN %s AND %s AND warehouse_code = ANY(%s)",
               (period[0], period[1], list(df.warehouse_code.unique())))
    return db.copy_df(conn, "nvl.fact_purchase_line", df)


def replace_stock_period(conn, source_report, df, period):
    """XNT chi tiết luôn thắng A06 cùng kỳ (hoặc kỳ chồng lấn) × kho, bất kể nạp file nào trước.
    Kỳ của 1 kho không được chồng nhau (ràng buộc ex_stock_period_overlap): xoá mọi kỳ chồng lấn của kho
    trước khi nạp, vd đã có 01–23/11 rồi nạp 01–30/11 thì bỏ 01–23/11."""
    whs = list(df.warehouse_code.unique())
    overlap = "daterange(from_date, to_date, '[]') && daterange(%s, %s, '[]') AND warehouse_code = ANY(%s)"
    existing = db.read_df(conn, f"SELECT DISTINCT warehouse_code, source_report FROM nvl.fact_stock_period "
                                f"WHERE {overlap}", (period[0], period[1], whs))
    stronger = set(existing[existing.source_report.map(PERIOD_PRIORITY) > PERIOD_PRIORITY[source_report]].warehouse_code)
    if stronger:
        log.info("bỏ qua %s kho đã có XNT chi tiết cùng kỳ", len(stronger))
        df = df[~df.warehouse_code.isin(stronger)]
    n_old = db.execute(conn, f"DELETE FROM nvl.fact_stock_period WHERE {overlap}",
                       (period[0], period[1], [w for w in whs if w not in stronger]))
    if n_old:
        log.info("xoá %s dòng tồn kỳ cũ cùng kỳ / chồng lấn kỳ %s – %s", n_old, period[0], period[1])
    return db.copy_df(conn, "nvl.fact_stock_period", df)


# ---------------------------------------------------------------- công thức (phiên bản)
def write_recipes(conn, hdr, lines, hashes, batch_id):
    """Header: ghi đè theo file mới nhất. Định lượng: hash khác bản hiện hành → đóng bản cũ, mở bản mới
    (hiệu lực từ 'Ngày cập nhật' iPOS). Trả về số công thức mở phiên bản mới."""
    db.upsert_df(conn, "nvl.bom_header", hdr, ["recipe_code"], keep_existing_if_null=False)
    r = lines
    cur = db.read_df(conn, "SELECT DISTINCT recipe_code, version_no, valid_from_ts, content_hash AS cur_hash "
                           "FROM nvl.bom_line WHERE valid_to_ts IS NULL")
    m = hashes.merge(cur, on="recipe_code", how="left")
    changed = m[m.cur_hash != m.content_hash].copy()          # gồm cả công thức mới (cur_hash NaN)
    if changed.empty:
        return 0
    now = pd.Timestamp.now().floor("s")
    changed["valid_from_ts"] = pd.to_datetime(changed.valid_from_ts)
    changed["switch_ts"] = pd.to_datetime(changed.updated_at).fillna(now)
    later = changed.valid_from_ts.notna() & (changed.valid_from_ts > changed.switch_ts)
    changed.loc[later, "switch_ts"] = changed.loc[later, "valid_from_ts"]
    closing = changed[changed.version_no.notna()]
    for row in closing.itertuples():
        db.execute(conn, "UPDATE nvl.bom_line SET valid_to_ts = %s WHERE recipe_code = %s AND version_no = %s",
                   (row.switch_ts.to_pydatetime(), row.recipe_code, int(row.version_no)))
    changed["new_version"] = changed.version_no.fillna(0).astype(int) + 1
    changed["valid_from_ts"] = np.where(changed.version_no.isna(), OPEN_FROM, changed.switch_ts)
    ver = changed.rename(columns={"new_version": "version_no_new", "content_hash": "new_hash"})
    lines = r.merge(ver[["recipe_code", "version_no_new", "valid_from_ts", "new_hash"]], on="recipe_code")
    db.copy_df(conn, "nvl.bom_line", pd.DataFrame({
        "recipe_code": lines.recipe_code, "version_no": lines.version_no_new,
        "valid_from_ts": pd.to_datetime(lines.valid_from_ts), "content_hash": lines.new_hash,
        "batch_id": batch_id, "seq": lines.seq,
        "material_code": lines.material_code, "uom_code": lines.uom_code, "qty": lines.qty}))
    return len(ver)