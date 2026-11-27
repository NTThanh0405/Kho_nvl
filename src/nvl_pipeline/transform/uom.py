"""Quy đổi đơn vị tính theo từng NVL (chuẩn g/kg ml/lít, tỷ lệ trên chứng từ, quy cách trong tên hàng)."""
import logging
import re

import pandas as pd

from .. import db

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 1. quy đổi đơn vị
SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g|gr|gram|l|lit|lít|ml)\b", re.I)
SIZE_UNIT = {"kg": ("mass", 1000), "g": ("mass", 1), "gr": ("mass", 1), "gram": ("mass", 1),
             "l": ("volume", 1000), "lit": ("volume", 1000), "lít": ("volume", 1000), "ml": ("volume", 1)}


def _size_from_name(name):
    """'MỨT MƠ YINGTAO ( HỘP 1,2 KG)' → ('mass', 1200)  (quy về g hoặc ml)"""
    m = SIZE_RE.search(str(name or ""))
    if not m:
        return None
    dim, f = SIZE_UNIT[m.group(2).lower()]
    return dim, float(m.group(1).replace(",", ".")) * f


def refresh_uom_conversion(conn):
    """1 đơn vị chính = qty_per_base đơn vị phụ. Ưu tiên: identity > standard (g/kg, ml/lít)
    > observed (tỷ lệ trên chứng từ) > name (quy cách ghi trong tên hàng, vd 'HỘP 1,2 KG')."""
    mat = db.read_df(conn, "SELECT code AS material_code, name AS material_name, base_uom_code FROM nvl.dim_material "
                           "WHERE base_uom_code IS NOT NULL")
    uom = db.read_df(conn, "SELECT code AS uom_code, dimension AS uom_dimension, si_factor FROM nvl.dim_uom")

    obs = db.read_df(conn, """
        SELECT f.material_code, f.doc_uom_code AS uom_code, f.doc_qty / f.base_qty AS ratio
        FROM nvl.fact_stock_movement f JOIN nvl.dim_material m ON m.code = f.material_code
        WHERE f.base_qty > 0 AND f.doc_qty > 0 AND f.doc_uom_code <> m.base_uom_code
        UNION ALL
        SELECT p.material_code, p.doc_uom_code, p.doc_qty / p.base_qty
        FROM nvl.fact_purchase_line p JOIN nvl.dim_material m ON m.code = p.material_code
        WHERE p.base_qty > 0 AND p.doc_qty > 0 AND p.doc_uom_code <> m.base_uom_code""")
    need = db.read_df(conn, """
        SELECT DISTINCT material_code, uom_code FROM nvl.bom_line
        UNION SELECT DISTINCT material_code, doc_uom_code FROM nvl.fact_stock_movement WHERE doc_uom_code IS NOT NULL
        UNION SELECT DISTINCT material_code, doc_uom_code FROM nvl.fact_purchase_line WHERE doc_uom_code IS NOT NULL""")

    ident = mat.rename(columns={"base_uom_code": "uom_code"})[["material_code", "uom_code"]].assign(
        qty_per_base=1.0, source="identity")
    nm = need.merge(mat, on="material_code").merge(uom.add_prefix("u_"), left_on="uom_code", right_on="u_uom_code") \
             .merge(uom.add_prefix("b_"), left_on="base_uom_code", right_on="b_uom_code")
    nm = nm[nm.uom_code != nm.base_uom_code]
    std = nm[(nm.u_uom_dimension == nm.b_uom_dimension) & nm.u_si_factor.notna() & nm.b_si_factor.notna()]
    std = std.assign(qty_per_base=std.b_si_factor / std.u_si_factor, source="standard")[
        ["material_code", "uom_code", "qty_per_base", "source"]]

    if obs.empty:
        ob = pd.DataFrame(columns=["material_code", "uom_code", "qty_per_base", "source", "sample_count", "min_ratio", "max_ratio"])
    else:
        ob = obs.groupby(["material_code", "uom_code"]).ratio.agg(
            qty_per_base="median", sample_count="count", min_ratio="min", max_ratio="max").reset_index()
        ob["qty_per_base"] = ob.qty_per_base.round(6)
        ob["source"] = "observed"

    # quy cách trong tên: đơn vị chính là bao bì (hộp/chai/gói…), đơn vị cần là g/ml
    rows = []
    for r in nm[(nm.b_uom_dimension == "count") & nm.u_si_factor.notna()].itertuples():
        sz = _size_from_name(r.material_name)
        if sz and sz[0] == r.u_uom_dimension:
            rows.append((r.material_code, r.uom_code, sz[1] / r.u_si_factor, "name"))
    nmc = pd.DataFrame(rows, columns=["material_code", "uom_code", "qty_per_base", "source"])

    allc = pd.concat([ident, std, ob, nmc], ignore_index=True)
    allc["prio"] = allc.source.map({"identity": 0, "standard": 1, "observed": 2, "name": 3})
    allc = allc.sort_values("prio").drop_duplicates(["material_code", "uom_code"]).drop(columns="prio")
    cols = ["material_code", "uom_code", "qty_per_base", "source", "sample_count", "min_ratio", "max_ratio"]
    db.execute(conn, "DELETE FROM nvl.unit_conversion")
    db.copy_df(conn, "nvl.unit_conversion", allc.reindex(columns=cols))
    _p(f"  quy đổi: {len(allc)} cặp, nguồn {allc.source.value_counts().to_dict()}")
