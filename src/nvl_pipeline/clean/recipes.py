"""Công thức: định lượng theo đơn vị chính, hàng bán thẳng, bán thành phẩm, hiệu lực món × kho × ngày."""
import logging

import pandas as pd

from .. import db

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


# ---------------------------------------------------------------- 2. công thức
def refresh_bom(conn):
    # định lượng theo đơn vị chính
    db.execute(conn, """
        UPDATE nvl.bom_line l SET qty_per_base = c.qty_per_base, qty_base = l.qty / c.qty_per_base
        FROM nvl.unit_conversion c
        WHERE c.material_code = l.material_code AND c.uom_code = l.uom_code""")
    db.execute(conn, """
        UPDATE nvl.bom_line l SET qty_per_base = NULL, qty_base = NULL
        WHERE NOT EXISTS (SELECT 1 FROM nvl.unit_conversion c
                          WHERE c.material_code = l.material_code AND c.uom_code = l.uom_code)""")
    # hàng bán thẳng (món trùng mã hàng hoá) & bán thành phẩm (món có công thức đồng thời là NVL)
    db.execute(conn, """
        UPDATE nvl.dim_product p SET resale_material_code = p.code, updated_at = now()
        WHERE resale_material_code IS NULL
          AND EXISTS (SELECT 1 FROM nvl.dim_material m WHERE m.code = p.code)""")
    # chỉ ghi (và đổi updated_at) những NVL thực sự đổi cờ bán thành phẩm
    db.execute(conn, """
        UPDATE nvl.dim_material m SET is_semi_finished = s.v, updated_at = now()
        FROM (SELECT code,
                     EXISTS (SELECT 1 FROM nvl.bom_header h WHERE h.product_code = x.code)
                     AND EXISTS (SELECT 1 FROM nvl.bom_line l WHERE l.material_code = x.code) AS v
              FROM nvl.dim_material x) s
        WHERE s.code = m.code AND m.is_semi_finished IS DISTINCT FROM s.v""")

    # hiệu lực: món × kho × ngày → công thức có Ngày áp dụng lớn nhất ≤ ngày bán
    # trùng ngày: riêng kho > đang hoạt động > cập nhật sau. Công thức tắt vẫn dùng cho quá khứ.
    h = db.read_df(conn, "SELECT recipe_code, product_code, effective_from, status, "
                         "applies_all_warehouses AS applies_all_wh, updated_at FROM nvl.bom_header")
    sc = db.read_df(conn, "SELECT recipe_code, unnest(warehouse_codes) AS warehouse_code FROM nvl.bom_header "
                          "WHERE NOT applies_all_warehouses")
    wh = db.read_df(conn, "SELECT code AS warehouse_code FROM nvl.dim_warehouse")
    db.execute(conn, "DELETE FROM nvl.bom_validity")      # DELETE thay TRUNCATE: chỉ cần quyền ghi dữ liệu
    if h.empty:                 # chưa nạp file công thức nào
        _p("  ! chưa có công thức (bom_header trống)")
        return
    h["applies_all_wh"] = h.applies_all_wh.astype(bool)   # rỗng/object → h[mask] sẽ hiểu nhầm là chọn cột
    allwh = h[h.applies_all_wh].merge(wh, how="cross")
    spec = h[~h.applies_all_wh].merge(sc, on="recipe_code")
    cand = pd.concat([allwh.assign(is_specific=False), spec.assign(is_specific=True)], ignore_index=True)
    cand["is_active"] = cand.status == "Đang hoạt động"
    cand = cand.sort_values(["product_code", "warehouse_code", "effective_from", "is_specific", "is_active", "updated_at"],
                            ascending=[True, True, True, False, False, False], na_position="last")
    pick = cand.drop_duplicates(["product_code", "warehouse_code", "effective_from"]).copy()
    pick = pick.sort_values(["product_code", "warehouse_code", "effective_from"])
    pick["valid_to"] = pick.groupby(["product_code", "warehouse_code"]).effective_from.shift(-1)
    val = pick.rename(columns={"effective_from": "from_date", "valid_to": "to_date"})[
        ["product_code", "warehouse_code", "from_date", "to_date", "recipe_code"]]
    db.copy_df(conn, "nvl.bom_validity", val)