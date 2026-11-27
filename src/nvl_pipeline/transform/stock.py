"""Tồn theo ngày và tiêu hao thực tế vs định mức theo kỳ kiểm kê."""
import datetime as dt
import logging

import numpy as np
import pandas as pd

from .. import db
from ..config import settings

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 7. tồn theo ngày
def calc_stock_daily(conn, month):
    m_from, m_to = db.month_bounds(month)
    opening = db.read_df(conn, "SELECT warehouse_code, material_code, sum(open_qty) AS month_open "
                               "FROM nvl.fact_stock_period WHERE from_date = %s GROUP BY 1, 2", (m_from,))
    if opening.empty:     # không có A06 đầu kỳ → lấy tồn cuối ngày trước
        opening = db.read_df(conn, "SELECT warehouse_code, material_code, close_qty AS month_open "
                                   "FROM nvl.fact_stock_daily WHERE date = %s",
                             (m_from - dt.timedelta(days=1),))
    mv = db.read_df(conn, """
        SELECT doc_date AS stock_date, warehouse_code, material_code, class AS movement_class,
               sum(base_qty) AS qty, sum(signed_base_qty) AS net
        FROM nvl.fact_stock_movement WHERE doc_date BETWEEN %s AND %s GROUP BY 1, 2, 3, 4""", (m_from, m_to))
    bucket = {"PURCHASE": "purchase_qty", "TRANSFER_IN": "transfer_in_qty",
              "OTHER_IN": "other_in_qty", "RETURN_IN": "other_in_qty", "RECALL_IN": "other_in_qty",
              "SALE_POS": "sale_pos_qty", "WASTE": "waste_qty", "TRANSFER_OUT": "transfer_out_qty",
              "OTHER_OUT": "other_out_qty", "RETURN": "other_out_qty", "SALE_OTHER": "other_out_qty",
              "COUNT_ADJ_IN": "adjust_in_qty", "COUNT_ADJ_OUT": "adjust_out_qty",
              "PROCESS_IN": "process_in_qty", "PREP_IN": "process_in_qty",
              "PROCESS_OUT": "process_out_qty", "PREP_OUT": "process_out_qty"}
    mv["bucket"] = mv.movement_class.map(bucket).fillna(
        pd.Series(np.where(mv.net >= 0, "other_in_qty", "other_out_qty"), index=mv.index))
    k3 = ["stock_date", "warehouse_code", "material_code"]
    piv = mv.pivot_table(index=k3, columns="bucket", values="qty", aggfunc="sum", fill_value=0)
    net = mv.groupby(k3).net.sum()
    std = db.read_df(conn, """
        SELECT sale_date AS stock_date, warehouse_code, material_code, sum(base_qty) AS std_usage_qty
        FROM nvl.fact_theoretical_usage
        WHERE sale_date BETWEEN %s AND %s AND material_code IS NOT NULL AND warehouse_code IS NOT NULL
        GROUP BY 1, 2, 3""", (m_from, m_to)).set_index(k3)

    keys = pd.concat([opening.loc[opening.month_open != 0, ["warehouse_code", "material_code"]],
                      mv[["warehouse_code", "material_code"]],
                      std.reset_index()[["warehouse_code", "material_code"]]]).drop_duplicates()
    db.execute(conn, "DELETE FROM nvl.fact_stock_daily WHERE date BETWEEN %s AND %s", (m_from, m_to))
    if keys.empty:              # tháng chưa có tồn đầu kỳ / biến động / tiêu hao nào
        _p("  ! không có dữ liệu tồn trong tháng")
        return
    days = pd.DataFrame({"stock_date": pd.date_range(m_from, m_to).date})
    grid = keys.merge(days, how="cross").set_index(k3)
    d = grid.join(piv).join(net).join(std).reset_index()
    for col in set(bucket.values()) | {"net", "std_usage_qty"}:
        d[col] = d[col].fillna(0).astype(float) if col in d else 0.0   # cột rỗng kiểu object → cumsum lỗi
    d = d.merge(opening, on=["warehouse_code", "material_code"], how="left")
    d["month_open"] = d.month_open.fillna(0).astype(float)
    d = d.sort_values(k3)
    d["close_qty"] = d.month_open + d.groupby(["warehouse_code", "material_code"]).net.cumsum()
    d["open_qty"] = d.close_qty - d.net
    cost = db.read_df(conn, "SELECT material_code, avg_unit_cost AS unit_cost FROM nvl.fact_valuation "
                            "WHERE month = %s", (m_from,))
    d = d.merge(cost, on="material_code", how="left")
    d["open_value"] = d.open_qty * d.unit_cost
    d["close_value"] = d.close_qty * d.unit_cost
    d["waste_value"] = d.waste_qty * d.unit_cost
    d["cost_method"] = np.where(d.unit_cost.notna(), settings.COST_METHOD, None)
    db.copy_df(conn, "nvl.fact_stock_daily", d.rename(columns={"stock_date": "date"})[[
        "date", "warehouse_code", "material_code", "open_qty", "purchase_qty", "transfer_in_qty",
        "other_in_qty", "sale_pos_qty", "waste_qty", "transfer_out_qty", "other_out_qty", "adjust_in_qty",
        "adjust_out_qty", "process_in_qty", "process_out_qty", "close_qty", "std_usage_qty", "unit_cost",
        "open_value", "close_value", "waste_value", "cost_method"]])


# ---------------------------------------------------------------- 7b. tiêu hao thực tế theo kỳ kiểm kê
IN_EX_ADJ = ["purchase_qty", "transfer_in_qty", "process_in_qty", "return_in_qty", "prep_in_qty",
             "other_in_qty", "recall_in_qty"]
OUT_EX_USAGE = ["transfer_out_qty", "waste_qty", "process_out_qty", "return_out_qty", "prep_out_qty",
                "other_out_qty"]
CLASS_TO_COL = {"PURCHASE": "purchase_qty", "TRANSFER_IN": "transfer_in_qty", "PROCESS_IN": "process_in_qty",
                "RETURN_IN": "return_in_qty", "PREP_IN": "prep_in_qty", "OTHER_IN": "other_in_qty",
                "RECALL_IN": "recall_in_qty", "COUNT_ADJ_IN": "adjust_in_qty",
                "SALE_OTHER": "sale_other_qty", "COUNT_ADJ_OUT": "adjust_out_qty", "TRANSFER_OUT": "transfer_out_qty",
                "WASTE": "waste_qty", "PROCESS_OUT": "process_out_qty", "SALE_POS": "sale_pos_qty",
                "RETURN": "return_out_qty", "PREP_OUT": "prep_out_qty", "OTHER_OUT": "other_out_qty"}


def calc_period_usage(conn, month):
    """Kỳ = kỳ của file XNT (kết thúc tại thời điểm kiểm kê). Tồn cuối kỳ đã gồm điều chỉnh kiểm kê.
    XNT chi tiết: lấy thẳng các cột theo loại. A06: lấy loại từ A03/A05, điều chỉnh = phần A06 lệch với chi tiết.
    Mỗi kỳ được tính ở tháng chứa to_date và dùng giá vốn của tháng đó (kỳ vắt 25/10–23/11 → giá tháng 11)."""
    m_from, m_to = db.month_bounds(month)
    in_month = "to_date BETWEEN %s AND %s"
    per = db.read_df(conn, f"SELECT * FROM nvl.fact_stock_period WHERE {in_month}", (m_from, m_to))
    table_cols = list(per.columns)
    per = per[per.source_report != "NONE"]          # dòng NONE của lần chạy trước sẽ tính lại
    computed = ["adjust_source", "in_qty_ex_adjust", "out_qty_ex_usage", "count_adjust_qty", "actual_usage_qty",
                "std_usage_qty", "variance_qty", "unit_cost", "open_value", "close_value", "waste_value",
                "actual_usage_value", "std_usage_value", "variance_value", "count_adjust_value", "cost_method"]
    per = per.drop(columns=computed)                # cột tính luôn được tính lại từ đầu
    if per.empty:                                   # tháng không có kỳ iPOS nào → bỏ dòng NONE cũ
        db.execute(conn, f"DELETE FROM nvl.fact_stock_period WHERE {in_month}", (m_from, m_to))
        return
    k2 = ["warehouse_code", "material_code"]
    # Mỗi kho chỉ nhận dòng định mức (NONE) ở kỳ của chính kho đó, để kỳ của 1 kho không chồng nhau
    # (ràng buộc ex_stock_period_overlap). Kho không có kỳ XNT/A06 nào kết thúc trong tháng → gán vào kỳ kết thúc
    # muộn nhất, trừ khi kho đó đã có kỳ khác (của tháng khác) chồng lên kỳ này.
    groups = sorted(per.groupby(["from_date", "to_date"]).groups, key=lambda k: (k[1], k[0]))
    wh_in_file = set(per.warehouse_code)
    busy = set(db.read_df(conn, f"""
        SELECT DISTINCT warehouse_code FROM nvl.fact_stock_period
        WHERE daterange(from_date, to_date, '[]') && daterange(%s, %s, '[]') AND NOT ({in_month})""",
        (groups[-1][0], groups[-1][1], m_from, m_to)).warehouse_code)
    out = []
    for (pf, pt), p in per.groupby(["from_date", "to_date"]):
        p = p.copy()
        is_last = (pf, pt) == groups[-1]
        mv = db.read_df(conn, """
            SELECT warehouse_code, material_code, class AS movement_class, sum(base_qty) AS qty
            FROM nvl.fact_stock_movement WHERE doc_date BETWEEN %s AND %s GROUP BY 1, 2, 3""", (pf, pt))
        mv["col"] = mv.movement_class.map(CLASS_TO_COL)
        mvp = mv.dropna(subset=["col"]).pivot_table(index=k2, columns="col", values="qty", aggfunc="sum", fill_value=0)
        a06 = p.source_report != "XNT_DETAIL"
        if a06.any():   # A06: thay cột theo loại bằng chi tiết; phần lệch còn lại coi là điều chỉnh kiểm kê
            sub = p[a06].set_index(k2)
            cols = list(CLASS_TO_COL.values())
            det = mvp.reindex(sub.index).reindex(columns=cols).fillna(0)
            sub[cols] = det.values
            gap = sub.close_qty - (sub.open_qty + det[[c for c in cols if c in IN_EX_ADJ + ["adjust_in_qty"]]].sum(axis=1)
                                   - det[[c for c in cols if c not in IN_EX_ADJ + ["adjust_in_qty"]]].sum(axis=1))
            sub["adjust_in_qty"] = sub.adjust_in_qty + gap.clip(lower=0)
            sub["adjust_out_qty"] = sub.adjust_out_qty + (-gap).clip(lower=0)
            p = pd.concat([p[~a06], sub.reset_index()], ignore_index=True)
        p["adjust_source"] = np.where(p.source_report == "XNT_DETAIL", "FILE", "DERIVED")
        std = db.read_df(conn, """
            SELECT warehouse_code, material_code, sum(base_qty) AS std_usage_qty
            FROM nvl.fact_theoretical_usage
            WHERE sale_date BETWEEN %s AND %s AND material_code IS NOT NULL AND warehouse_code IS NOT NULL
            GROUP BY 1, 2""", (pf, pt))
        std = std[std.warehouse_code.isin(set(p.warehouse_code))
                  | (is_last & ~std.warehouse_code.isin(wh_in_file | busy))]
        p = p.merge(std, on=k2, how="outer")
        p["from_date"], p["to_date"] = pf, pt
        p["source_report"] = p.source_report.fillna("NONE")
        p["adjust_source"] = p.adjust_source.fillna("NONE")
        for c in IN_EX_ADJ + OUT_EX_USAGE + ["open_qty", "close_qty", "sale_pos_qty", "sale_other_qty",
                                             "adjust_in_qty", "adjust_out_qty", "std_usage_qty"]:
            p[c] = p[c].fillna(0)
        p["in_qty_ex_adjust"] = p[IN_EX_ADJ].sum(axis=1)
        p["out_qty_ex_usage"] = p[OUT_EX_USAGE].sum(axis=1)
        p["count_adjust_qty"] = p.adjust_in_qty - p.adjust_out_qty
        p["actual_usage_qty"] = p.open_qty + p.in_qty_ex_adjust - p.out_qty_ex_usage - p.close_qty
        p["variance_qty"] = p.actual_usage_qty - p.std_usage_qty
        out.append(p)
    p = pd.concat(out, ignore_index=True)
    # giá vốn tháng chứa to_date (= tháng đang tính, vì kỳ được chọn theo to_date)
    cost = db.read_df(conn, "SELECT material_code, avg_unit_cost AS unit_cost FROM nvl.fact_valuation "
                            "WHERE month = %s", (m_from,))
    p = p.merge(cost, on="material_code", how="left")
    for q, v in [("open_qty", "open_value"), ("close_qty", "close_value"), ("waste_qty", "waste_value"),
                 ("actual_usage_qty", "actual_usage_value"), ("std_usage_qty", "std_usage_value"),
                 ("variance_qty", "variance_value"), ("count_adjust_qty", "count_adjust_value")]:
        p[v] = p[q] * p.unit_cost
    p["cost_method"] = np.where(p.unit_cost.notna(), settings.COST_METHOD, None)
    # giữ mọi dòng iPOS; dòng NONE chỉ giữ khi có tiêu hao định mức
    keep = (p.source_report != "NONE") | (p.std_usage_qty != 0)
    p = p[keep]
    db.execute(conn, f"DELETE FROM nvl.fact_stock_period WHERE {in_month}", (m_from, m_to))
    db.copy_df(conn, "nvl.fact_stock_period", p.reindex(columns=table_cols))
    active = (p[["open_qty", "in_qty_ex_adjust", "out_qty_ex_usage", "close_qty", "std_usage_qty"]].abs().sum(axis=1) > 0)
    _p(f"  tiêu hao theo kỳ: {len(p)} dòng ({active.sum()} có phát sinh), nguồn {p.source_report.value_counts().to_dict()}")
