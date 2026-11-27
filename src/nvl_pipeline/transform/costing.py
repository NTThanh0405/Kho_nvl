"""Giá vốn hệ thống: BQ gia quyền tháng toàn chuỗi; ghi giá vốn vào biến động kho; chỉ số giá mua."""
import datetime as dt
import logging

import numpy as np
import pandas as pd

from .. import db
from ..config import settings

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 3. giá vốn BQ gia quyền tháng (toàn chuỗi)
def calc_material_cost(conn, month):
    """Giá BQ gia quyền tháng, toàn chuỗi. Không nhập tay, không dùng giá vốn iPOS.
    Giá cho tồn đầu kỳ (và NVL không mua trong tháng): giá BQ tháng trước → giá mua trong tháng
    → lần mua gần nhất TRƯỚC kỳ → lần mua đầu tiên SAU kỳ → cộng giá NVL theo công thức → NO_PRICE."""
    m_from, m_to = db.month_bounds(month)
    prev_from, _ = db.month_bounds(m_from - dt.timedelta(days=1))
    amt = "total_amount" if settings.COST_INCLUDE_VAT else "amount_after_discount"
    ucost = "unit_cost_incl_vat" if settings.COST_INCLUDE_VAT else "unit_cost_excl_vat"

    mats = db.read_df(conn, "SELECT code AS material_code FROM nvl.dim_material WHERE is_stock_item")
    allpur = db.read_df(conn, f"""
        SELECT material_code, doc_date, doc_datetime, base_qty, {amt} AS amount, {ucost} AS unit_cost
        FROM nvl.fact_purchase_line WHERE base_qty > 0 AND coalesce(amount_after_discount, 0) > 0""")
    allpur["doc_date"] = pd.to_datetime(allpur.doc_date).dt.date
    pur = allpur[(allpur.doc_date >= m_from) & (allpur.doc_date <= m_to)]
    pa = pur.groupby("material_code").agg(purchase_qty=("base_qty", "sum"), purchase_value=("amount", "sum")).reset_index()
    last = pur.sort_values("doc_datetime").groupby("material_code").unit_cost.last().rename("last_purchase_unit_cost")
    before = (allpur[allpur.doc_date < m_from].sort_values("doc_datetime").groupby("material_code").unit_cost.last()
              .rename("price_before"))
    after = (allpur[allpur.doc_date > m_to].sort_values("doc_datetime").groupby("material_code").unit_cost.first()
             .rename("price_after"))
    prev = db.read_df(conn, "SELECT material_code, close_qty AS prev_close, avg_unit_cost AS prev_avg "
                            "FROM nvl.fact_valuation WHERE month = %s", (prev_from,))
    snap = db.read_df(conn, "SELECT material_code, sum(greatest(open_qty, 0)) AS snap_open "
                            "FROM nvl.fact_stock_period WHERE from_date = %s GROUP BY 1", (m_from,))
    mov = db.read_df(conn, """
        SELECT f.material_code, sum(f.signed_base_qty) AS net
        FROM nvl.fact_stock_movement f JOIN nvl.dim_doc_type d ON d.name = f.doc_type_name
        WHERE f.doc_date BETWEEN %s AND %s AND NOT d.is_internal GROUP BY 1""", (m_from, m_to))

    c = mats
    for d in (pa, last.reset_index(), before.reset_index(), after.reset_index(), prev, snap, mov):
        c = c.merge(d, on="material_code", how="left")
    c = c[c[["purchase_qty", "prev_close", "snap_open", "net"]].notna().any(axis=1)].copy()
    for col in ("purchase_qty", "purchase_value", "net"):
        c[col] = c[col].fillna(0)
    c["open_qty"] = np.where(c.prev_close.notna(), c.prev_close.clip(lower=0), c.snap_open.fillna(0))
    pur_avg = c.purchase_value / c.purchase_qty.where(c.purchase_qty > 0)

    # giá theo công thức cho NVL tự làm (mã hàng có công thức): cộng định lượng × giá thành phần
    known = c.prev_avg.combine_first(pur_avg).combine_first(c.price_before).combine_first(c.price_after)
    price_map = dict(zip(c.material_code, known))
    roll = db.read_df(conn, """
        SELECT v.product_code AS material_code, l.material_code AS comp, l.qty_base
        FROM (SELECT DISTINCT ON (product_code) product_code, recipe_code FROM nvl.bom_validity
              WHERE to_date IS NULL ORDER BY product_code, from_date DESC) v
        JOIN nvl.bom_line l ON l.recipe_code = v.recipe_code AND l.valid_to_ts IS NULL""")
    if not roll.empty:
        roll["p"] = roll.comp.map(price_map)
        ok = roll.groupby("material_code").apply(lambda g: g.p.notna().all() and g.qty_base.notna().all())
        rolled = (roll.assign(v=roll.qty_base * roll.p).groupby("material_code").v.sum()[ok[ok].index]
                  .rename("price_bom"))
        c = c.merge(rolled.reset_index(), on="material_code", how="left")
    else:
        c["price_bom"] = np.nan

    chain = [("PREV_MONTH", c.prev_avg), ("MONTH_PURCHASE", pur_avg), ("LAST_PURCHASE", c.price_before),
             ("NEXT_PURCHASE", c.price_after), ("BOM_ROLLUP", c.price_bom)]
    open_price = pd.Series(np.nan, index=c.index)
    c["open_price_source"] = None
    for name, ser in chain:
        take = open_price.isna() & ser.notna()
        open_price[take] = ser[take]
        c.loc[take, "open_price_source"] = name
    c["open_value"] = c.open_qty * open_price.fillna(0)
    denom = c.open_qty + c.purchase_qty
    num = c.open_value + c.purchase_value
    wavg = (num / denom.where(denom > 0)).where(num > 0)
    c["avg_unit_cost"] = wavg.combine_first(open_price)
    c["close_qty"] = c.open_qty + c.net
    c["close_value"] = c.close_qty * c.avg_unit_cost
    c["cost_source"] = np.select(
        [c.purchase_qty > 0, c.prev_avg.notna(), c.price_before.notna(), c.price_after.notna(), c.price_bom.notna()],
        ["WAVG", "CARRY_FORWARD", "LAST_PURCHASE", "NEXT_PURCHASE", "BOM_ROLLUP"], "NO_PRICE")
    c["month"] = m_from
    c["cost_method"] = settings.COST_METHOD
    out = c[["month", "material_code", "open_qty", "open_value", "purchase_qty", "purchase_value",
             "avg_unit_cost", "last_purchase_unit_cost", "close_qty", "close_value", "open_price_source", "cost_source",
             "cost_method"]]
    db.execute(conn, "DELETE FROM nvl.fact_valuation WHERE month = %s", (m_from,))
    db.copy_df(conn, "nvl.fact_valuation", out)
    _p("  giá vốn:", out.cost_source.value_counts().to_dict())


def apply_costs(conn, month):
    """Ghi giá vốn / tiền vốn hệ thống vào từng dòng biến động kho của tháng.
    Điểm DUY NHẤT để đổi phương án giá vốn (settings.COST_METHOD)."""
    m_from, m_to = db.month_bounds(month)
    if settings.COST_METHOD != "SYSTEM_WAVG":
        raise NotImplementedError("Hiện chỉ hỗ trợ COST_METHOD = 'SYSTEM_WAVG'")
    n = db.execute(conn, """
        UPDATE nvl.fact_stock_movement f
           SET unit_cost = c.avg_unit_cost,
               cost_amount = f.base_qty * c.avg_unit_cost,
               signed_cost_amount = f.signed_base_qty * c.avg_unit_cost,
               cost_method = c.cost_method
          FROM nvl.fact_valuation c
         WHERE c.material_code = f.material_code AND c.month = %s
           AND f.doc_date BETWEEN %s AND %s""", (m_from, m_from, m_to))
    db.execute(conn, """
        UPDATE nvl.fact_stock_movement f SET unit_cost = NULL, cost_amount = NULL, signed_cost_amount = NULL,
               cost_method = NULL
         WHERE f.doc_date BETWEEN %s AND %s
           AND NOT EXISTS (SELECT 1 FROM nvl.fact_valuation c WHERE c.material_code = f.material_code
                           AND c.month = %s AND c.avg_unit_cost IS NOT NULL)""", (m_from, m_to, m_from))
    _p(f"  giá vốn vào biến động kho: {n} dòng")


# ---------------------------------------------------------------- 8. chỉ số giá mua
def calc_purchase_metrics(conn):
    p = db.read_df(conn, "SELECT doc_code, material_code, seq, doc_datetime, doc_date, unit_cost_excl_vat, "
                         "amount_after_discount, base_qty FROM nvl.fact_purchase_line")
    if p.empty:
        return
    p = p.sort_values(["material_code", "doc_datetime", "doc_code", "seq"])
    priced = p.unit_cost_excl_vat.where(p.amount_after_discount > 0)
    p["prev_unit_cost"] = priced.groupby(p.material_code).transform(lambda s: s.shift(1).ffill())
    p["month"] = pd.to_datetime(p.doc_date).dt.to_period("M")
    ok = p[p.amount_after_discount > 0]
    avg = (ok.groupby(["material_code", "month"]).amount_after_discount.sum()
           / ok.groupby(["material_code", "month"]).base_qty.sum()).rename("month_avg_unit_cost")
    p = p.merge(avg.reset_index(), on=["material_code", "month"], how="left")
    p["pct_vs_prev"] = p.unit_cost_excl_vat / p.prev_unit_cost.where(p.prev_unit_cost > 0) - 1
    p["pct_vs_month_avg"] = p.unit_cost_excl_vat / p.month_avg_unit_cost.where(p.month_avg_unit_cost > 0) - 1
    # NCC chính của NVL = NCC có tổng tiền mua lớn nhất (trùng thì NCC có nhiều lần mua hơn)
    sup = db.read_df(conn, "SELECT material_code, supplier_code, sum(coalesce(amount_after_discount,0)) AS v, "
                           "count(*) AS n FROM nvl.fact_purchase_line WHERE supplier_code IS NOT NULL GROUP BY 1, 2")
    main = (sup.sort_values(["material_code", "v", "n"], ascending=[True, False, False])
            .drop_duplicates("material_code").set_index("material_code").supplier_code)
    sc = db.read_df(conn, "SELECT doc_code, material_code, seq, supplier_code FROM nvl.fact_purchase_line")
    p = p.merge(sc, on=["doc_code", "material_code", "seq"], how="left")
    p["main_supplier_code"] = p.material_code.map(main)
    p["is_main_supplier"] = p.supplier_code == p.main_supplier_code
    db.update_df(conn, "nvl.fact_purchase_line",
                 p[["doc_code", "material_code", "seq", "prev_unit_cost", "month_avg_unit_cost",
                    "pct_vs_prev", "pct_vs_month_avg", "main_supplier_code", "is_main_supplier"]],
                 ["doc_code", "material_code", "seq"])
