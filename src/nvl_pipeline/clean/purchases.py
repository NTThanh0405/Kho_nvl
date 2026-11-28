"""CLEAN – chi tiết mua hàng (A11) → dòng mua hàng. Thuần pandas."""
import logging

import pandas as pd

from .common import clean_text, to_num, to_ts

log = logging.getLogger(__name__)


def clean_purchases(df, batch_id):
    """A11 thô → dòng fact_purchase_line (giá mua, CK, VAT)."""
    df = df.sort_values(["sheet_name", "row_no"])
    out = pd.DataFrame({
        "batch_id": batch_id, "doc_code": clean_text(df.doc_code), "doc_datetime": to_ts(df.doc_datetime),
        "ref_code": clean_text(df.ref_code), "doc_note": df.doc_note,
        "warehouse_code": clean_text(df.to_wh_code), "supplier_code": clean_text(df.supplier_code),
        "material_code": clean_text(df.item_code), "item_note": df.item_note,
        "doc_uom_code": clean_text(df.doc_uom_code), "doc_qty": to_num(df.doc_qty),
        "doc_unit_price": to_num(df.doc_unit_price), "base_qty": to_num(df.base_qty),
        "base_unit_price": to_num(df.base_unit_price),
        "amount_before_discount": to_num(df.amount_before_discount), "discount_amount": to_num(df.discount_amount),
        "amount_after_discount": to_num(df.amount_after_discount), "vat_amount": to_num(df.vat_amount),
        "total_amount": to_num(df.total_amount), "sheet_name": df.sheet_name, "row_no": df.row_no})
    # cột NOT NULL của fact_purchase_line
    ok = (out.doc_code.notna() & out.doc_datetime.notna() & out.material_code.notna()
          & out.warehouse_code.notna() & out.base_qty.notna())
    if (~ok).any():
        log.warning("bỏ %s dòng mua thiếu phiếu/ngày/kho/hàng/số lượng", int((~ok).sum()))
    out = out[ok].copy()
    out["doc_date"] = out.doc_datetime.dt.date
    out["seq"] = out.groupby(["doc_code", "material_code"]).cumcount() + 1
    q = out.base_qty.where(out.base_qty != 0)
    out["unit_cost_excl_vat"] = out.amount_after_discount / q
    out["unit_cost_incl_vat"] = out.total_amount / q
    out["is_zero_price"] = out.amount_after_discount.fillna(0) == 0
    return out