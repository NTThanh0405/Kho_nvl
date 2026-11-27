"""CLEAN – danh mục (kho, đơn vị, NVL, NCC, món, loại chứng từ) từ dữ liệu thô của 1 file. Thuần pandas."""
import logging

import numpy as np
import pandas as pd

from ..config import settings
from .common import clean_text, first_non_null as _first_non_null, norm_name

log = logging.getLogger(__name__)

# Bảng danh mục → (khoá, cột được cập nhật khi đã có). Cột không có trong danh sách giữ nguyên giá trị đang có.
# Tên cột theo bảng trong DB (code, name…); bên trong hàm dùng tên đầy đủ rồi đổi qua DB_COLUMNS lúc trả về.
UPSERT_SPEC = {
    "dim_warehouse": (["code"], ["name", "type"]),
    "dim_uom": (["code"], ["name"]),
    "dim_material": (["code"], ["name", "item_group_code", "item_group_name", "base_uom_code"]),
    "dim_supplier": (["code"], ["name", "tax_code"]),
    "dim_product": (["code"], ["name", "uom_code"]),
    "dim_doc_type": (["name"], []),
}
DB_COLUMNS = {
    "dim_warehouse": {"warehouse_code": "code", "warehouse_name": "name", "warehouse_type": "type"},
    "dim_uom": {"uom_code": "code", "uom_name": "name", "uom_dimension": "dimension"},
    "dim_material": {"material_code": "code", "material_name": "name"},
    "dim_supplier": {"supplier_code": "code", "supplier_name": "name"},
    "dim_product": {"product_code": "code", "product_name": "name", "product_uom_code": "uom_code"},
    "dim_doc_type": {"doc_type_name": "name"},
}


def build_masters(code, df, known_doc_types):
    """Từ dữ liệu thô của 1 file → các DataFrame danh mục. known_doc_types: tập tên loại chứng từ đã chuẩn hoá."""
    out = {}
    t = {c: clean_text(df[c]) for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])}
    g = lambda c: t.get(c, pd.Series(pd.NA, index=df.index, dtype="string"))

    # kho
    pairs = {"A11_PURCHASE": [("to_wh_code", "to_wh_name")],
             "A05_RECEIPT": [("to_wh_code", "to_wh_name"), ("from_wh_code", "from_wh_name")],
             "A03_ISSUE": [("from_wh_code", "from_wh_name"), ("to_wh_code", "to_wh_name")],
             "A06_STOCK": [("wh_code", "wh_name")], "XNT_DETAIL": [("wh_code", "wh_name")],
             "PROCESSING_COST": [("wh_code", "wh_name")]}.get(code, [])
    wh = pd.concat([pd.DataFrame({"warehouse_code": g(c), "warehouse_name": g(n)}) for c, n in pairs]
                   or [pd.DataFrame(columns=["warehouse_code", "warehouse_name"])])
    if code == "BOM":
        codes = g("wh_codes").dropna().str.split(",").explode().str.strip()
        wh = pd.concat([wh, pd.DataFrame({"warehouse_code": codes, "warehouse_name": pd.NA})])
    wh = _first_non_null(wh, "warehouse_code", ["warehouse_name"])
    # loại kho theo tên: 'KHO TỔNG…' = central; chưa biết tên (vd mã kho chỉ có trong công thức) = để trống
    wh["warehouse_type"] = np.where(wh.warehouse_name.isna(), None,
                                    np.where(wh.warehouse_name.fillna("").str.upper().str.startswith("KHO T"),
                                             "central", "store"))
    out["dim_warehouse"] = wh

    # đơn vị tính
    upairs = {"A11_PURCHASE": [("doc_uom_code", "doc_uom_name"), ("base_uom_code", "base_uom_name")],
              "A05_RECEIPT": [("doc_uom_code", "doc_uom_name"), ("base_uom_code", "base_uom_name")],
              "A03_ISSUE": [("doc_uom_code", "doc_uom_name"), ("base_uom_code", "base_uom_name")],
              "A06_STOCK": [("uom_code", "uom_name")], "XNT_DETAIL": [("uom_code", "uom_name")],
              "BOM": [("material_uom_code", None), ("product_uom_code", None)],
              "PROCESSING_COST": [("uom_code", "uom_name")]}[code]
    uom = pd.concat([pd.DataFrame({"uom_code": g(c), "uom_name": g(n) if n else pd.NA}) for c, n in upairs])
    uom = _first_non_null(uom, "uom_code", ["uom_name"])
    si = {"GR": ("mass", 1), "KG": ("mass", 1000), "ML": ("volume", 1), "LIT": ("volume", 1000)}
    uom["uom_dimension"] = uom.uom_code.map(lambda u: si.get(u, ("count", None))[0])
    uom["si_factor"] = uom.uom_code.map(lambda u: si.get(u, (None, None))[1])
    out["dim_uom"] = uom

    # NVL / hàng hoá
    if code in ("A11_PURCHASE", "A05_RECEIPT", "A03_ISSUE", "A06_STOCK", "XNT_DETAIL"):
        mat = pd.DataFrame({"material_code": g("item_code"), "material_name": g("item_name"),
                            "item_group_code": g("item_group_code"), "item_group_name": g("item_group_name"),
                            "base_uom_code": g("uom_code" if code in ("A06_STOCK", "XNT_DETAIL") else "base_uom_code")})
    elif code == "BOM":
        mat = pd.DataFrame({"material_code": g("material_code"), "material_name": g("material_name"),
                            "item_group_code": pd.NA, "item_group_name": pd.NA, "base_uom_code": pd.NA})
    else:
        mat = pd.DataFrame(columns=["material_code"])
    if not mat.empty:
        mat = _first_non_null(mat, "material_code", ["material_name", "item_group_code", "item_group_name", "base_uom_code"])
        out["dim_material"] = mat

    # nhà cung cấp
    if "supplier_code" in df:
        sup = pd.DataFrame({"supplier_code": g("supplier_code"), "supplier_name": g("supplier_name"),
                            "tax_code": g("supplier_tax_code")})
        sup = _first_non_null(sup, "supplier_code", ["supplier_name", "tax_code"])
        sup["is_retail"] = sup.supplier_name.fillna("").str.contains(settings.RETAIL_SUPPLIER_REGEX, case=False, regex=True)
        out["dim_supplier"] = sup

    # món bán
    if code in ("A03_ISSUE", "BOM", "PROCESSING_COST"):
        prod = pd.DataFrame({"product_code": g("product_code"), "product_name": g("product_name"),
                             "product_uom_code": g("product_uom_code") if code == "BOM"
                             else (g("uom_code") if code == "PROCESSING_COST" else pd.NA)})
        prod = _first_non_null(prod, "product_code", ["product_name", "product_uom_code"])
        prod["fabi_item_id"] = prod.product_code
        out["dim_product"] = prod

    # loại chứng từ chưa có (so theo tên đã chuẩn hoá) → thêm, nhóm OTHER_IN / OTHER_OUT
    if "doc_type" in df and code in ("A05_RECEIPT", "A03_ISSUE"):
        known = set(known_doc_types)
        dt_ = pd.DataFrame({"doc_type_name": g("doc_type").dropna().unique()})
        dt_ = dt_[~dt_.doc_type_name.map(norm_name).isin(known)].copy()
        if not dt_.empty:
            log.warning("loại chứng từ mới (xếp OTHER_IN/OTHER_OUT): %s", dt_.doc_type_name.tolist())
            dt_["direction"] = np.where(dt_.doc_type_name.str.startswith("Nhập"), 1, -1)
            dt_["movement_class"] = np.where(dt_.direction == 1, "OTHER_IN", "OTHER_OUT")
            out["dim_doc_type"] = dt_
    return {t: df_.rename(columns=DB_COLUMNS[t]) for t, df_ in out.items()}
