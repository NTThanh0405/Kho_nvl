"""Ghép kho iPOS (cửa hàng) ↔ cửa hàng FABi: theo tên, dự phòng theo bill. Không nhập tay."""
import logging
import re
import unicodedata

import numpy as np
import pandas as pd

from .. import db
from ..config import settings
from ..extract import fabi_dwh

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 0. ghép kho iPOS ↔ cửa hàng FABi
def _name_key(x):
    """'NYNA Coffee - Nguyễn Trãi' → 'nguyentrai' (bỏ dấu, bỏ từ chung, bỏ ký tự đặc biệt)"""
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return ""
    x = unicodedata.normalize("NFD", str(x).lower().replace("đ", "d"))
    x = "".join(ch for ch in x if unicodedata.category(ch) != "Mn")
    x = re.sub(r"[^a-z0-9 ]", " ", x)
    for w in settings.STORE_NAME_STOPWORDS:
        x = re.sub(rf"\b{w}\b", " ", x)
    return re.sub(r"\s+", "", x)


def map_stores(conn, month):
    """Kho cửa hàng ↔ dwh.dim_store: (1) khớp tên; (2) không khớp tên thì lấy theo bill
    (A03 'Xuất bán POS' doc_code = fact_sales.sale_id). Kho tổng không ghép. Không nhập tay."""
    m_from, m_to = db.month_bounds(month)
    wh = db.read_df(conn, "SELECT code AS warehouse_code, name AS warehouse_name FROM nvl.dim_warehouse WHERE type = 'store'")
    try:
        st = fabi_dwh.read_stores(conn)
    except Exception as e:                       # chưa có dwh
        conn.rollback()
        _p("  ! không đọc được danh sách cửa hàng FABi:", str(e).splitlines()[0])
        return
    wh["key"] = wh.warehouse_name.map(_name_key)
    st["key"] = st.fabi_store_name.map(_name_key)

    def by_name(k):
        hit = st[st.key == k]
        if len(hit) != 1 and k:
            hit = st[st.key.map(lambda s_: bool(s_) and (s_ in k or k in s_))]
        return hit.iloc[0] if len(hit) == 1 else None

    # theo bill: kho nào trừ kho cho bill của cửa hàng nào nhiều nhất
    try:
        bills = fabi_dwh.read_bill_stores(conn, m_from, m_to)
    except Exception:
        conn.rollback()
        bills = pd.DataFrame(columns=["doc_code", "fabi_store_id"])
    pos = db.read_df(conn, "SELECT DISTINCT doc_code, warehouse_code FROM nvl.fact_stock_movement "
                           "WHERE class = 'SALE_POS' AND doc_date BETWEEN %s AND %s", (m_from, m_to))
    vote = pos.merge(bills, on="doc_code").groupby(["warehouse_code", "fabi_store_id"]).size().rename("n").reset_index()
    vote = vote.sort_values("n", ascending=False).drop_duplicates("warehouse_code").set_index("warehouse_code")

    rows = []
    for w in wh.itertuples():
        n = by_name(w.key)
        b = vote.loc[w.warehouse_code] if w.warehouse_code in vote.index else None
        if n is not None:
            rows.append((w.warehouse_code, n.fabi_store_id, n.fabi_store_name, "NAME",
                         None if b is None else b.fabi_store_id))
        elif b is not None:
            name = st.loc[st.fabi_store_id == b.fabi_store_id, "fabi_store_name"]
            rows.append((w.warehouse_code, b.fabi_store_id, name.iloc[0] if len(name) else None, "BILL", b.fabi_store_id))
        else:
            rows.append((w.warehouse_code, None, None, None, None))
    m = pd.DataFrame(rows, columns=["warehouse_code", "fabi_store_id", "fabi_store_name", "store_map_method", "bill_store"])
    db.update_df(conn, "nvl.dim_warehouse",
                 m[["warehouse_code", "fabi_store_id", "fabi_store_name", "store_map_method"]]
                 .rename(columns={"warehouse_code": "code"}), ["code"], touch_col="updated_at")
    conflict = m[m.bill_store.notna() & (m.bill_store != m.fabi_store_id)]
    _p(f"  ghép cửa hàng: {m.store_map_method.value_counts().to_dict()}, chưa ghép {m.fabi_store_id.isna().sum()}, "
          f"lệch với bill {len(conflict)}")
    return m