"""CLEAN – Danh sách công thức chế biến (BOM) → header + định lượng + hash nội dung. Thuần pandas.

Ghi DB nằm ở load_nvl.nvl_writer.write_recipes (đóng/mở phiên bản theo content_hash).
Tính hiệu lực món × kho × ngày nằm ở transform.recipes.refresh_bom.
"""
import hashlib
import logging

import pandas as pd

from .common import clean_text, to_num, to_ts

log = logging.getLogger(__name__)


def _wh_list(s):
    """'K1, K2' → ['K1', 'K2'] (bỏ trùng, giữ thứ tự); trống → None (= mọi kho)."""
    if s is None or s is pd.NA or (isinstance(s, float) and pd.isna(s)):
        return None
    codes = [c.strip() for c in str(s).split(",") if c.strip()]
    return list(dict.fromkeys(codes)) or None


def _qty_key(q):
    """Định lượng → chuỗi ổn định cho hash (12.0 = 12, bỏ sai số float)."""
    return format(float(q), ".10g")


def clean_recipes(df, batch_id):
    """nvl_raw.recipe → (hdr, lines, hashes)

    hdr    : cột nvl.bom_header (1 dòng / mã công thức)
    lines  : recipe_code, seq, material_code, uom_code, qty
    hashes : recipe_code, content_hash, updated_at  (updated_at = mốc mở phiên bản mới khi định lượng đổi)
    """
    df = df.sort_values(["sheet_name", "row_no"])
    r = pd.DataFrame({
        "recipe_code": clean_text(df.code), "product_code": clean_text(df.product_code),
        "product_uom_code": clean_text(df.product_uom_code),
        "material_code": clean_text(df.material_code), "uom_code": clean_text(df.material_uom_code),
        "qty": to_num(df.qty), "effective_from": to_ts(df.effective_date).dt.date,
        "wh_codes": clean_text(df.wh_codes), "channel_code": clean_text(df.channel_code),
        "status": clean_text(df.status),
        "created_at": to_ts(df.created_at), "created_by": clean_text(df.created_by),
        "updated_at": to_ts(df.updated_at), "updated_by": clean_text(df.updated_by)})

    # cột NOT NULL của bom_header / bom_line
    bad = r.recipe_code.isna() | r.product_code.isna() | r.material_code.isna() | r.uom_code.isna() | r.qty.isna()
    if bad.any():
        log.warning("bỏ %s dòng công thức thiếu mã công thức/món/NVL/ĐVT/định lượng", int(bad.sum()))
    r = r[~bad].copy()

    # header: lấy giá trị đầu tiên khác NULL của từng mã công thức
    hcols = ["product_code", "product_uom_code", "effective_from", "wh_codes", "channel_code", "status",
             "created_at", "created_by", "updated_at", "updated_by"]
    hdr = r.groupby("recipe_code", as_index=False, sort=False)[hcols].first()
    multi = r.groupby("recipe_code").product_code.nunique()
    if (multi > 1).any():
        log.warning("%s mã công thức gắn với nhiều món – lấy món đầu tiên: %s",
                    int((multi > 1).sum()), multi[multi > 1].index.tolist()[:10])
    no_date = hdr.effective_from.isna()
    if no_date.any():           # effective_from NOT NULL → bỏ cả công thức
        log.warning("bỏ %s công thức không có Ngày áp dụng: %s", int(no_date.sum()),
                    hdr.recipe_code[no_date].tolist()[:10])
        hdr = hdr[~no_date].copy()
        r = r[r.recipe_code.isin(hdr.recipe_code)].copy()
    hdr["warehouse_codes"] = hdr.wh_codes.map(_wh_list)
    hdr["applies_all_warehouses"] = hdr.warehouse_codes.isna()
    hdr["last_batch_id"] = batch_id
    hdr = hdr[["recipe_code", "product_code", "product_uom_code", "effective_from", "status", "channel_code",
               "applies_all_warehouses", "warehouse_codes", "created_at", "created_by", "updated_at",
               "updated_by", "last_batch_id"]]
    hdr["warehouse_codes"] = hdr.warehouse_codes.astype(object).where(hdr.warehouse_codes.notna(), None)

    # định lượng
    lines = r[["recipe_code", "material_code", "uom_code", "qty"]].copy()
    lines["seq"] = lines.groupby("recipe_code").cumcount() + 1
    lines = lines[["recipe_code", "seq", "material_code", "uom_code", "qty"]]

    # hash theo nội dung đã sắp xếp: đổi thứ tự dòng trên iPOS không mở phiên bản mới
    key = lines.material_code + "|" + lines.uom_code + "|" + lines.qty.map(_qty_key)
    hashes = (key.groupby(lines.recipe_code).apply(lambda s: hashlib.md5(";".join(sorted(s)).encode("utf-8"))
                                                    .hexdigest())
              .rename("content_hash").reset_index())
    hashes = hashes.merge(hdr[["recipe_code", "updated_at"]], on="recipe_code", how="left")

    log.info("công thức: %s mã, %s dòng định lượng", len(hdr), len(lines))
    return hdr, lines, hashes
