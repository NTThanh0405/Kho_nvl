"""CLEAN – báo cáo xuất nhập tồn (XNT chi tiết ưu tiên, A06 dự phòng) → tồn kỳ. Thuần pandas."""
import logging

import pandas as pd

from .common import clean_text, to_num

log = logging.getLogger(__name__)

XNT_COLS = {"in_purchase": "purchase_qty", "in_adjust": "adjust_in_qty", "in_transfer": "transfer_in_qty",
            "in_process": "process_in_qty", "in_return": "return_in_qty", "in_preprocess": "prep_in_qty",
            "in_other": "other_in_qty", "in_recall": "recall_in_qty",
            "out_sale": "sale_other_qty", "out_adjust": "adjust_out_qty", "out_transfer": "transfer_out_qty",
            "out_waste": "waste_qty", "out_process": "process_out_qty", "out_pos": "sale_pos_qty",
            "out_return": "return_out_qty", "out_preprocess": "prep_out_qty", "out_other": "other_out_qty"}


def clean_stock_period(code, df, batch_id, period):
    """XNT chi tiết / A06 thô → dòng fact_stock_period (chỉ số lượng; tiền iPOS ở lại nvl_raw)."""
    src = "XNT_DETAIL" if code == "XNT_DETAIL" else "A06"
    is_d = src == "XNT_DETAIL"
    out = pd.DataFrame({
        "from_date": period[0], "to_date": period[1],
        "warehouse_code": clean_text(df.wh_code), "material_code": clean_text(df.item_code),
        "source_report": src, "uom_code": clean_text(df.uom_code),
        # chỉ lấy số lượng; tiền iPOS (open/in/out/close_amount) ở lại raw
        "open_qty": to_num(df.open_qty),
        "in_qty": to_num(df.in_total if is_d else df.in_qty),
        "out_qty": to_num(df.out_total if is_d else df.out_qty),
        "close_qty": to_num(df.close_qty),
        "batch_id": batch_id})
    if is_d:
        for rc, col in XNT_COLS.items():
            out[col] = to_num(df[rc]).fillna(0)
        bad = (out.open_qty + out.in_qty - out.out_qty - out.close_qty).abs() > 0.01
        if bad.any():
            log.warning("%s dòng XNT chi tiết không tự cân đối (đầu + nhập − xuất ≠ cuối)", int(bad.sum()))
    out = out.dropna(subset=["warehouse_code", "material_code"]).drop_duplicates(["warehouse_code", "material_code"])
    return src, out
