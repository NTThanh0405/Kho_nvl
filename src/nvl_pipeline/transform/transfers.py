"""Khớp 2 đầu phiếu điều chuyển XNB ↔ NNB."""
import logging

import numpy as np
import pandas as pd

from .. import db

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 6. điều chuyển
def calc_transfer(conn, month):
    m_from, m_to = db.month_bounds(month)
    o = db.read_df(conn, """
        SELECT doc_code AS out_doc_code, ref_doc_code, warehouse_code AS from_wh_code,
               counter_warehouse_code AS to_wh_code, material_code,
               min(doc_datetime) AS out_datetime, sum(base_qty) AS out_qty, max(status) AS out_status
        FROM nvl.fact_stock_movement
        WHERE class = 'TRANSFER_OUT' AND doc_date BETWEEN %s AND %s
        GROUP BY 1, 2, 3, 4, 5""", (m_from, m_to))
    i = db.read_df(conn, """
        SELECT doc_code AS in_doc_code, material_code, min(doc_datetime) AS in_datetime, sum(base_qty) AS in_qty
        FROM nvl.fact_stock_movement WHERE class = 'TRANSFER_IN' GROUP BY 1, 2""")
    # "Tham chiếu" có thể chứa nhiều mã: "PO00000592, NNB00002160"
    o["in_doc_code"] = o.ref_doc_code.fillna("").str.split(",").map(
        lambda xs: next((x.strip() for x in xs if x.strip().startswith("NNB")), None))
    t = o.merge(i, on=["in_doc_code", "material_code"], how="left")
    t["in_doc_code"] = t.in_doc_code.where(t.in_qty.notna())
    t["in_qty"] = t.in_qty.fillna(0)
    t["diff_qty"] = t.in_qty - t.out_qty
    t["lag_hours"] = (pd.to_datetime(t.in_datetime) - pd.to_datetime(t.out_datetime)).dt.total_seconds() / 3600
    t["out_date"] = pd.to_datetime(t.out_datetime).dt.date
    t["match_status"] = np.select([t.in_doc_code.isna(), t.diff_qty.abs() > 1e-6], ["PENDING", "QTY_MISMATCH"], "MATCHED")
    cost = db.read_df(conn, "SELECT material_code, avg_unit_cost AS unit_cost FROM nvl.fact_valuation "
                            "WHERE month = %s", (m_from,))
    t = t.merge(cost, on="material_code", how="left")
    t["out_value"] = t.out_qty * t.unit_cost
    t["diff_value"] = t.diff_qty * t.unit_cost
    db.execute(conn, "DELETE FROM nvl.fact_transfer WHERE out_date BETWEEN %s AND %s", (m_from, m_to))
    t = t.rename(columns={"from_wh_code": "from_warehouse_code", "to_wh_code": "to_warehouse_code"})
    db.copy_df(conn, "nvl.fact_transfer", t[[
        "out_doc_code", "in_doc_code", "from_warehouse_code", "to_warehouse_code", "material_code", "out_datetime", "in_datetime",
        "out_date", "lag_hours", "out_qty", "in_qty", "diff_qty", "out_status", "match_status",
        "unit_cost", "out_value", "diff_value"]])
