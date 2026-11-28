"""Tiêu hao định mức: dòng bán FABi × công thức hiệu lực → NVL, tiền vốn định mức."""
import logging

import numpy as np
import pandas as pd

from .. import db
from ..config import settings
from ..extract import fabi_dwh

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 4. tiêu hao định mức từ FABi
def _interval_join(left, right, on, ts_col, from_col, to_col):
    j = left.merge(right, on=on, how="inner")
    ok = (j[ts_col] >= j[from_col]) & (j[to_col].isna() | (j[ts_col] < j[to_col]))
    return j[ok]


def calc_theoretical_usage(conn, month):
    m_from, m_to = db.month_bounds(month)
    sales = fabi_dwh.read_sales(conn, m_from, m_to)
    db.execute(conn, "DELETE FROM nvl.fact_theoretical_usage WHERE sale_date BETWEEN %s AND %s", (m_from, m_to))
    if sales.empty:
        _p("  ! không có dòng bán FABi trong kỳ")
        return
    sales["sale_datetime"] = pd.to_datetime(sales.sale_datetime)
    sales["sale_date"] = sales.sale_datetime.dt.date

    # 1 cửa hàng FABi → đúng 1 kho (nếu 2 kho cùng ghép 1 cửa hàng, dòng bán bị nhân đôi → trùng khoá chính).
    # Ưu tiên kho đang hoạt động, ghép theo tên, rồi mã kho.
    wh = db.read_df(conn, """
        SELECT DISTINCT ON (fabi_store_id) fabi_store_id, code AS warehouse_code
        FROM nvl.dim_warehouse WHERE fabi_store_id IS NOT NULL AND type = 'store'
        ORDER BY fabi_store_id, is_active DESC, (store_map_method = 'NAME') DESC, code""")
    pr = db.read_df(conn, "SELECT fabi_item_id, code AS product_code, resale_material_code FROM nvl.dim_product")
    s = sales.merge(wh, on="fabi_store_id", how="left").merge(pr, on="fabi_item_id", how="left")

    val = db.read_df(conn, "SELECT product_code, warehouse_code, from_date AS valid_from, to_date AS valid_to, "
                           "recipe_code FROM nvl.bom_validity")
    val["valid_from"] = pd.to_datetime(val.valid_from)
    val["valid_to"] = pd.to_datetime(val.valid_to)
    s["sale_day"] = pd.to_datetime(s.sale_date)
    line_key = ["fabi_sale_key", "fabi_item_id", "item_seq"]      # khoá dòng bán FABi
    hit = _interval_join(s[line_key + ["product_code", "warehouse_code", "sale_day"]],
                         val, ["product_code", "warehouse_code"], "sale_day", "valid_from", "valid_to")
    s = s.merge(hit[line_key + ["recipe_code"]], on=line_key, how="left")

    lines = db.read_df(conn, """
        SELECT recipe_code, material_code, qty_base, valid_from_ts, valid_to_ts FROM nvl.bom_line""")
    semi = set(db.read_df(conn, "SELECT code FROM nvl.dim_material WHERE is_semi_finished").code)
    keep = ["sale_date", "sale_datetime", "warehouse_code", "fabi_sale_key", "item_seq", "product_code",
            "fabi_item_id", "sold_qty", "is_gift"]

    lvl = _interval_join(s[s.recipe_code.notna()][keep + ["recipe_code"]], lines, ["recipe_code"],
                         "sale_datetime", "valid_from_ts", "valid_to_ts")
    lvl = lvl.assign(bom_level=1, base_qty=lvl.sold_qty * lvl.qty_base)
    result = []
    for depth in range(2, settings.BOM_EXPLODE_DEPTH + 1):     # bung bán thành phẩm
        is_semi = lvl.material_code.isin(semi)
        if not is_semi.any():
            break
        parent = lvl[is_semi].rename(columns={"base_qty": "parent_qty", "recipe_code": "parent_recipe"})
        parent = parent.assign(sale_day=pd.to_datetime(parent.sale_date))
        sub = _interval_join(parent.rename(columns={"material_code": "product_code_semi"}),
                             val.rename(columns={"product_code": "product_code_semi"}),
                             ["product_code_semi", "warehouse_code"], "sale_day", "valid_from", "valid_to")
        exploded_keys = set(zip(sub.fabi_sale_key, sub.fabi_item_id, sub.item_seq, sub.product_code_semi))
        unexploded = lvl[is_semi & ~pd.Series(list(zip(lvl.fabi_sale_key, lvl.fabi_item_id, lvl.item_seq,
                                                        lvl.material_code)), index=lvl.index).isin(exploded_keys)]
        result.append(lvl[~is_semi])
        result.append(unexploded)
        sub = sub[keep + ["recipe_code", "parent_qty"]]
        nxt = _interval_join(sub, lines, ["recipe_code"], "sale_datetime", "valid_from_ts", "valid_to_ts")
        lvl = nxt.assign(bom_level=depth, base_qty=nxt.parent_qty * nxt.qty_base)
    result.append(lvl)
    used = pd.concat(result, ignore_index=True)
    used["usage_status"] = np.where(used.base_qty.isna(), "NO_UOM_CONV", "OK")

    # không có công thức: bán thẳng 1:1 hoặc lỗi
    nob = s[s.recipe_code.isna()][keep + ["resale_material_code"]].copy()
    nob["usage_status"] = np.select(
        [nob.warehouse_code.isna(), nob.product_code.isna(), nob.resale_material_code.notna()],
        ["NO_WAREHOUSE", "NO_PRODUCT", "RESALE_1_1"], "NO_BOM")
    nob["material_code"] = nob.resale_material_code.where(nob.usage_status == "RESALE_1_1")
    nob["base_qty"] = nob.sold_qty.where(nob.usage_status == "RESALE_1_1")

    out = pd.concat([used, nob], ignore_index=True)
    cost = db.read_df(conn, "SELECT material_code, avg_unit_cost AS unit_cost FROM nvl.fact_valuation "
                            "WHERE month = %s", (m_from,))
    out = out.merge(cost, on="material_code", how="left")
    out["cost_amount"] = out.base_qty * out.unit_cost
    out["cost_method"] = np.where(out.unit_cost.notna(), settings.COST_METHOD, None)
    # seq: thứ tự NVL trong 1 dòng bán (khoá chính = fabi_sale_key, fabi_item_id, item_seq, seq)
    out = out.sort_values(line_key + ["bom_level", "material_code"], na_position="first", kind="stable")
    out["seq"] = out.groupby(line_key).cumcount() + 1
    out = out.rename(columns={"usage_status": "status"})
    cols = ["sale_date", "sale_datetime", "warehouse_code", "fabi_sale_key", "item_seq", "product_code",
            "fabi_item_id", "sold_qty", "is_gift", "recipe_code", "seq", "bom_level", "material_code", "base_qty",
            "status", "unit_cost", "cost_amount", "cost_method"]
    db.copy_df(conn, "nvl.fact_theoretical_usage", out[cols])
    _p("  tiêu hao:", out.status.value_counts().to_dict())