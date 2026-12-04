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

OPEN_FROM = pd.Timestamp("1900-01-01")
ONE_SEC = pd.Timedelta(seconds=1)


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
    → ghi vào last_seen_date, chỉ tăng không lùi. Dùng cho quy tắc is_active (transform/activity).

    Tên / nhóm / ĐVT của kho, NVL, món: iPOS cho đổi tên mã (vd NVL-TP-3 'Arabica  Ethiopia Blend' →
    'Arabica Cầu Đất ( 16.11.26)') nhưng phiếu lập trước đó vẫn mang tên cũ. Vì vậy chỉ ghi đè khi ngày của tên
    trong file >= last_seen_date đang lưu:
      - A06 / công thức (ảnh chụp danh mục lúc xuất): ngày của tên = seen_date;
      - A03 / A05 / A11 (tên theo từng phiếu): ngày của tên = ngày phiếu mới nhất của mã trong file (cột _name_date
        do clean.masters tính) → file kỳ cũ, hoặc file cùng kỳ mà mã chỉ có phiếu trước ngày đổi tên, không ghi đè.
    Mã chưa có trong bảng luôn được thêm."""
    for table, df in masters.items():
        if df is None or df.empty:
            continue
        keys, update_cols = UPSERT_SPEC[table]
        name_date = df.pop("_name_date") if "_name_date" in df else None
        greatest = []
        if seen_date is not None and table in SEEN_TABLES:
            df = df.assign(last_seen_date=seen_date)
            greatest = ["last_seen_date"]
            df = _keep_newer_names(conn, table, df, keys[0], update_cols, name_date, seen_date)
        db.upsert_df(conn, f"nvl.{table}", df, keys, update_cols, greatest_cols=greatest,
                     touch_col="updated_at" if table in TOUCH_TABLES else None)


def _keep_newer_names(conn, table, df, key, update_cols, name_date, seen_date):
    """Dòng có ngày của tên < last_seen_date đang lưu → để trống update_cols (upsert coalesce giữ giá trị cũ)."""
    seen = pd.Timestamp(seen_date)
    nd = (pd.to_datetime(name_date) if name_date is not None else pd.Series(pd.NaT, index=df.index))
    nd = nd.reindex(df.index).fillna(seen).clip(upper=seen).dt.normalize()
    cur = db.read_df(conn, f"SELECT {key}, last_seen_date FROM nvl.{table} WHERE {key} = ANY(%s)",
                     (df[key].dropna().tolist(),))
    old = pd.to_datetime(df[key].map(cur.set_index(key).last_seen_date))
    stale = old.notna() & (nd < old)
    cols = [c for c in update_cols if c in df]
    if stale.any() and cols:
        df = df.copy()
        df.loc[stale, cols] = None
    return df


# ---------------------------------------------------------------- phát sinh
def _scope(df, period, warehouse_codes):
    """Phạm vi xoá – nạp lại: kỳ của file (không đọc được kỳ → min/max doc_date) × các kho.
    warehouse_codes: nvl_raw.load_batch.warehouse_codes (đủ hơn danh sách kho sau khi clean bỏ dòng lỗi)."""
    if period and period[0] is not None and period[1] is not None:
        p_from, p_to = period
    else:
        p_from, p_to = min(df.doc_date), max(df.doc_date)
        log.warning("file không có kỳ báo cáo → xoá – nạp lại theo ngày chứng từ %s – %s", p_from, p_to)
    whs = set(warehouse_codes or []) | set(df.warehouse_code.dropna())
    return p_from, p_to, sorted(whs)


def replace_movements(conn, source_report, df, period, warehouse_codes=None):
    """Xoá dòng cùng nguồn (A05/A03) trong kỳ × các kho có trong file, và mọi dòng của các phiếu có trong file
    (phiếu đổi ngày / đổi kho trên iPOS không bị trùng khoá ux_mov_line), rồi nạp lại."""
    if df.empty:
        return 0
    p_from, p_to, whs = _scope(df, period, warehouse_codes)
    db.execute(conn, "DELETE FROM nvl.fact_stock_movement WHERE source_report = %s AND ("
                     "(doc_date BETWEEN %s AND %s AND warehouse_code = ANY(%s)) OR doc_code = ANY(%s))",
               (source_report, p_from, p_to, whs, list(df.doc_code.unique())))
    return db.copy_df(conn, "nvl.fact_stock_movement", df)


def replace_purchases(conn, df, period, warehouse_codes=None):
    """Như replace_movements: kỳ × kho, cộng mọi dòng của các phiếu có trong file (khoá chính doc_code, NVL, seq)."""
    if df.empty:
        return 0
    p_from, p_to, whs = _scope(df, period, warehouse_codes)
    db.execute(conn, "DELETE FROM nvl.fact_purchase_line WHERE "
                     "(doc_date BETWEEN %s AND %s AND warehouse_code = ANY(%s)) OR doc_code = ANY(%s)",
               (p_from, p_to, whs, list(df.doc_code.unique())))
    return db.copy_df(conn, "nvl.fact_purchase_line", df)


def replace_stock_period(conn, source_report, df, period, warehouse_codes=None):
    """A06 (XNT chi tiết) mới nạp thay mọi kỳ chồng lấn của cùng kho, bất kể nguồn (A06 cũ hoặc dòng NONE
    do transform tạo). Kỳ của 1 kho không được chồng nhau (ràng buộc ex_stock_period_overlap),
    vd đã có 01–23/11 rồi nạp 01–30/11 thì bỏ 01–23/11. Dòng NONE sẽ được calc_period_usage tạo lại."""
    if source_report != "A06":
        raise ValueError(f"replace_stock_period chỉ nhận nguồn A06, nhận {source_report}")
    whs = sorted(set(warehouse_codes or []) | set(df.warehouse_code.dropna()))
    if not whs:
        return 0
    n_old = db.execute(conn, "DELETE FROM nvl.fact_stock_period WHERE warehouse_code = ANY(%s) "
                             "AND daterange(from_date, to_date, '[]') && daterange(%s, %s, '[]')",
                       (whs, period[0], period[1]))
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
    # CHECK valid_to_ts > valid_from_ts: mốc chuyển phải SAU mốc mở bản hiện hành
    # (iPOS đổi định lượng mà không đổi 'Ngày cập nhật' → updated_at = valid_from của bản cũ)
    early = changed.valid_from_ts.notna() & (changed.switch_ts <= changed.valid_from_ts)
    if early.any():
        log.warning("%s công thức đổi định lượng nhưng 'Ngày cập nhật' không sau bản hiện hành → lấy giờ nạp",
                    int(early.sum()))
        changed.loc[early, "switch_ts"] = np.maximum(now, changed.loc[early, "valid_from_ts"] + ONE_SEC)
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