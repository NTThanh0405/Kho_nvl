"""CLEAN – báo cáo xuất nhập tồn CHI TIẾT (A06) → tồn kỳ. Thuần pandas."""
import logging

import pandas as pd

from .common import clean_text, to_num

log = logging.getLogger(__name__)

# cột theo loại nhập/xuất của nvl_raw.stock_ledger_detail → cột của nvl.fact_stock_period
A06_COLS = {"in_purchase": "purchase_qty", "in_adjust": "adjust_in_qty", "in_transfer": "transfer_in_qty",
            "in_process": "process_in_qty", "in_return": "return_in_qty", "in_preprocess": "prep_in_qty",
            "in_other": "other_in_qty", "in_recall": "recall_in_qty",
            "out_sale": "sale_other_qty", "out_adjust": "adjust_out_qty", "out_transfer": "transfer_out_qty",
            "out_waste": "waste_qty", "out_process": "process_out_qty", "out_pos": "sale_pos_qty",
            "out_return": "return_out_qty", "out_preprocess": "prep_out_qty", "out_other": "other_out_qty"}
QTY_COLS = ["open_qty", "in_qty", "out_qty", "close_qty"] + list(A06_COLS.values())


def clean_stock_period(code, df, batch_id, period):
    """A06 (XNT chi tiết) thô → dòng fact_stock_period (chỉ số lượng; tiền iPOS ở lại nvl_raw).
    Các cột tính (actual_usage, variance, giá trị…) do transform.stock.calc_period_usage điền."""
    if code != "A06_STOCK":
        raise ValueError(f"clean_stock_period chỉ nhận A06_STOCK, nhận {code}")
    if not period or period[0] is None or period[1] is None:
        raise ValueError("File A06 không đọc được kỳ báo cáo (từ ngày – đến ngày)")
    out = pd.DataFrame({
        "from_date": period[0], "to_date": period[1],
        "warehouse_code": clean_text(df.wh_code), "material_code": clean_text(df.item_code),
        "source_report": "A06", "uom_code": clean_text(df.uom_code),
        "open_qty": to_num(df.open_qty),
        "in_qty": to_num(df.in_total),
        "out_qty": to_num(df.out_total),
        "close_qty": to_num(df.close_qty),
        "batch_id": batch_id})
    for rc, col in A06_COLS.items():
        out[col] = to_num(df[rc])
    out[QTY_COLS] = out[QTY_COLS].fillna(0)
    out = out.dropna(subset=["warehouse_code", "material_code"])

    # khoá chính (kỳ, kho, NVL): iPOS lặp 1 hàng trong 1 kho → cộng dồn thay vì bỏ dòng
    k = ["from_date", "to_date", "warehouse_code", "material_code"]
    dup = out.duplicated(k, keep=False)
    if dup.any():
        log.warning("%s dòng A06 trùng kho × hàng → cộng dồn", int(dup.sum()))
        out = (out.groupby(k, as_index=False)
                  .agg({**{c: "sum" for c in QTY_COLS}, "source_report": "first", "uom_code": "first",
                        "batch_id": "first"}))

    bad = (out.open_qty + out.in_qty - out.out_qty - out.close_qty).abs() > 0.01
    if bad.any():
        log.warning("%s dòng A06 không tự cân đối (đầu + nhập − xuất ≠ cuối)", int(bad.sum()))
    return "A06", out