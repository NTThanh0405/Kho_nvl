"""CLEAN – chi tiết nhập kho (A05) / xuất kho (A03) → biến động kho. Thuần pandas."""
import logging

import numpy as np
import pandas as pd

from .common import clean_text, norm_name, to_num, to_ts

log = logging.getLogger(__name__)


def clean_movements(code, df, batch_id, doc_types):
    """A05/A03 thô → dòng fact_stock_movement. doc_types: DataFrame (key, doc_type_name, direction, movement_class)."""
    src = "A05" if code == "A05_RECEIPT" else "A03"
    wh_col, cw_col = ("to_wh_code", "from_wh_code") if src == "A05" else ("from_wh_code", "to_wh_code")
    df = df.sort_values(["sheet_name", "row_no"])
    out = pd.DataFrame({
        "batch_id": batch_id, "source_report": src,
        "doc_code": clean_text(df.doc_code), "doc_type_name": clean_text(df.doc_type),
        "doc_datetime": to_ts(df.doc_datetime),
        "ref_doc_code": clean_text(df.ref_code), "method": clean_text(df.method),
        "status": clean_text(df.status), "doc_note": df.doc_note,
        "warehouse_code": clean_text(df[wh_col]), "counter_warehouse_code": clean_text(df[cw_col]),
        "supplier_code": clean_text(df.supplier_code), "customer_code": clean_text(df.customer_code),
        "product_code": clean_text(df.product_code) if src == "A03" else pd.NA,
        "product_qty": to_num(df.product_qty) if src == "A03" else np.nan,
        "material_code": clean_text(df.item_code), "item_note": df.item_note,
        "doc_uom_code": clean_text(df.doc_uom_code), "doc_qty": to_num(df.doc_qty),
        "base_qty": to_num(df.base_qty).abs(),
        # giá vốn iPOS (ivt_*) KHÔNG đưa vào report – còn ở raw, truy bằng batch_id + sheet_name + row_no
        "sheet_name": df.sheet_name, "row_no": df.row_no})
    bad = out.doc_datetime.isna() | out.material_code.isna() | out.warehouse_code.isna() | out.base_qty.isna()
    if bad.any():
        log.warning("bỏ %s dòng thiếu ngày/kho/hàng/số lượng", int(bad.sum()))
    out = out[~bad].copy()
    out["doc_date"] = out.doc_datetime.dt.date
    out["line_seq"] = out.groupby(["doc_code", out.product_code.fillna(""), "material_code"]).cumcount() + 1
    # ghi tên loại chứng từ theo dim_doc_type (chuẩn chính tả) để join được
    dtypes = doc_types[["key", "doc_type_name", "direction", "movement_class"]]
    out["key"] = out.doc_type_name.map(norm_name)
    out = out.drop(columns="doc_type_name").merge(dtypes, on="key", how="left").drop(columns="key")
    unk = out.direction.isna()          # doc_type_name / class / direction là NOT NULL trong fact_stock_movement
    if unk.any():
        log.warning("bỏ %s dòng có loại chứng từ không có trong dim_doc_type", int(unk.sum()))
        out = out[~unk].copy()
    out["signed_base_qty"] = out.direction * out.base_qty
    return src, out.rename(columns={"movement_class": "class", "line_seq": "seq"})   # tên cột trong DB