import re
import unicodedata

import numpy as np
import pandas as pd


def clean_text(s):
    """Bỏ khoảng trắng thừa; '', '---', 'nan', 'None' → NULL."""
    s = s.astype("string").str.strip()
    s = s.str.replace(r"\s+", " ", regex=True)
    return s.mask(s.isin(["", "---", "nan", "None"]))


def to_num(s):
    return pd.to_numeric(clean_text(s), errors="coerce")


def to_ts(s):
    """dd/mm/yyyy [hh:mi[:ss]] → Timestamp"""
    s = clean_text(s)
    out = pd.to_datetime(s, format="%d/%m/%Y %H:%M:%S", errors="coerce")
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
        miss = out.isna() & s.notna()
        if miss.any():
            out[miss] = pd.to_datetime(s[miss], format=fmt, errors="coerce")
    return out


def norm_name(x):
    """Chuẩn hoá tên loại chứng từ: NFC, chữ thường, 'huỷ' = 'hủy' (iPOS dùng cả hai cách bỏ dấu)."""
    if x is None or (isinstance(x, float) and np.isnan(x)) or x is pd.NA:
        return None
    x = unicodedata.normalize("NFC", str(x)).strip().lower()
    for a, b in (("uỷ", "ủy"), ("uý", "úy"), ("uỳ", "ùy"), ("uỹ", "ũy"), ("uỵ", "ụy"), ("oà", "òa"), ("oá", "óa")):
        x = x.replace(a, b)
    return re.sub(r"\s+", " ", x)


def first_non_null(df, key, cols):
    return df.dropna(subset=[key]).groupby(key, as_index=False)[cols].first()
