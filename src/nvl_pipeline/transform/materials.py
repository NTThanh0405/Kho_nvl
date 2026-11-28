"""Phân loại NVL tự động (nvl.dim_material.class, is_stock_item)."""
import logging

import numpy as np

from .. import db
from ..config import settings

log = logging.getLogger(__name__)


def _p(*a):
    log.info(" ".join(str(x) for x in a))


def classify_materials(conn):
    """Phân loại NVL tự động: EXPENSE (khoản chi phí) > SEMI (bán thành phẩm) > RESALE (bán thẳng)
    > PACKAGING (theo tên: cốc, nắp, ống hút, túi…) > INGREDIENT (có trong công thức) > SUPPLY (vật tư khác)."""
    m = db.read_df(conn, """
        SELECT m.code AS material_code, m.name AS material_name, m.is_semi_finished,
               EXISTS (SELECT 1 FROM nvl.dim_product p WHERE p.resale_material_code = m.code) AS is_resale,
               EXISTS (SELECT 1 FROM nvl.bom_line l WHERE l.material_code = m.code) AS in_bom
        FROM nvl.dim_material m""")
    name = m.material_name.fillna("")
    is_exp = name.str.contains(settings.EXPENSE_ITEM_REGEX, case=False, regex=True)
    is_pack = name.str.contains(settings.PACKAGING_REGEX, case=False, regex=True)
    m["material_class"] = np.select([is_exp, m.is_semi_finished, m.is_resale, is_pack, m.in_bom],
                                    ["EXPENSE", "SEMI", "RESALE", "PACKAGING", "INGREDIENT"], "SUPPLY")
    m["is_stock_item"] = ~is_exp
    db.update_df(conn, "nvl.dim_material", m[["material_code", "material_class", "is_stock_item"]]
                 .rename(columns={"material_code": "code", "material_class": "class"}), ["code"], touch_col="updated_at")
    _p("  phân loại NVL:", m.material_class.value_counts().to_dict())