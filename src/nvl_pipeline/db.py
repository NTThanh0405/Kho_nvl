"""Kết nối PostgreSQL và tiện ích đọc/ghi DataFrame (psycopg 3). Không chứa logic nghiệp vụ.

Chỉ đọc/ghi DỮ LIỆU (SELECT, INSERT, UPDATE, DELETE, COPY). Không tạo/sửa/xoá bảng – schema do DBA tạo trước
bằng docs/schema_nvl.sql.
"""
import datetime as dt
import decimal

import numpy as np
import pandas as pd
import psycopg
from psycopg.types.numeric import FloatLoader

from .config import settings

LOCK_KEY = 74650001          # khoá advisory: chỉ 1 tiến trình pipeline chạy tại 1 thời điểm


def connect():
    conn = psycopg.connect(**settings.conninfo())
    conn.adapters.register_loader("numeric", FloatLoader)   # numeric → float cho pandas
    return conn


def try_lock(conn):
    """Lấy khoá chạy độc quyền (giữ đến khi đóng kết nối). False nếu đang có tiến trình khác chạy."""
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))
        ok = cur.fetchone()[0]
    conn.commit()
    return ok


def read_df(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [c.name for c in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=cols)
    return df.infer_objects()   # số thực có NULL → float64 (NaN), tránh kiểu object


def execute(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def _py(v):
    if v is None:
        return None
    if isinstance(v, float):          # gồm cả np.float64
        if np.isnan(v):
            return None
        return int(v) if v.is_integer() and abs(v) < 2**62 else float(v)
    if v is pd.NaT:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return _py(float(v))
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, decimal.Decimal):
        return float(v)
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def copy_df(conn, table, df):
    """Ghi DataFrame vào bảng bằng COPY (nhanh). Tên cột df = tên cột bảng."""
    if df.empty:
        return 0
    cols = list(df.columns)
    with conn.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as cp:
            for row in df.itertuples(index=False, name=None):
                cp.write_row([_py(v) for v in row])
    return len(df)


def _rows(df):
    return [[_py(v) for v in row] for row in df.itertuples(index=False, name=None)]


def _executemany(conn, sql, rows):
    """Chạy 1 câu lệnh cho nhiều dòng (psycopg 3 gửi theo lô/pipeline nên vẫn nhanh). Trả về tổng số dòng bị ảnh hưởng."""
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
        return cur.rowcount


def upsert_df(conn, table, df, keys, update_cols=None, keep_existing_if_null=True, greatest_cols=(), touch_col=None):
    """INSERT … ON CONFLICT (keys) DO UPDATE. Cột không có trong df không bị đụng tới (giữ dữ liệu khai báo tay).
    Ghi thẳng vào bảng đích, không tạo bảng tạm → user DB chỉ cần quyền INSERT/UPDATE.

    greatest_cols: cột chỉ được tăng, không lùi (vd last_seen_date: nạp lại file cũ không kéo ngày về trước).
    touch_col:     cột thời điểm (vd updated_at) = now() khi 1 cột trong update_cols THỰC SỰ đổi giá trị;
                   không đổi gì (hoặc chỉ đổi greatest_cols) thì giữ nguyên. Dòng mới lấy DEFAULT của bảng."""
    if df.empty:
        return 0
    cols = list(df.columns)
    greatest_cols = [c for c in greatest_cols if c in cols and c not in keys]
    update_cols = [c for c in (update_cols if update_cols is not None else cols)
                   if c in cols and c not in keys and c not in greatest_cols]
    new = {c: (f"coalesce(EXCLUDED.{c}, t.{c})" if keep_existing_if_null else f"EXCLUDED.{c}") for c in update_cols}
    sets = [f"{c} = {e}" for c, e in new.items()] + [f"{c} = greatest(t.{c}, EXCLUDED.{c})" for c in greatest_cols]
    if touch_col and new:
        changed = " OR ".join(f"t.{c} IS DISTINCT FROM {e}" for c, e in new.items())
        sets.append(f"{touch_col} = CASE WHEN {changed} THEN now() ELSE t.{touch_col} END")
    conflict = f"DO UPDATE SET {', '.join(sets)}" if sets else "DO NOTHING"
    sql = (f"INSERT INTO {table} AS t ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           f"ON CONFLICT ({', '.join(keys)}) {conflict}")
    return _executemany(conn, sql, _rows(df))


def update_df(conn, table, df, keys, touch_col=None):
    """UPDATE các cột (ngoài keys) của dòng đã có, ghép theo keys. Không tạo bảng tạm.
    touch_col (vd updated_at): = now() chỉ khi ít nhất 1 cột thực sự đổi giá trị."""
    if df.empty:
        return 0
    set_cols = [c for c in df.columns if c not in keys]
    if not set_cols:
        return 0
    sets = ", ".join(f"{c} = %s" for c in set_cols)
    if touch_col:
        changed = " OR ".join(f"{c} IS DISTINCT FROM %s" for c in set_cols)
        sets += f", {touch_col} = CASE WHEN {changed} THEN now() ELSE {touch_col} END"
    cond = " AND ".join(f"{k} = %s" for k in keys)
    sql = f"UPDATE {table} SET {sets} WHERE {cond}"
    n = len(set_cols)
    rows = [r[:n] + (r[:n] if touch_col else []) + r[n:] for r in _rows(df[set_cols + list(keys)])]
    return _executemany(conn, sql, rows)


def missing_tables(conn, tables):
    """Chỉ đọc: trả về các bảng 'schema.bảng' trong danh sách mà DB chưa có (hoặc user không có quyền thấy)."""
    schemas = sorted({t.split(".")[0] for t in tables})
    df = read_df(conn, "SELECT table_schema || '.' || table_name AS t FROM information_schema.tables "
                       "WHERE table_schema = ANY(%s)", (schemas,))
    return sorted(set(tables) - set(df.t))


def missing_columns(conn, columns):
    """Chỉ đọc: columns = {'schema.bảng': [cột, …]} → danh sách 'schema.bảng.cột' DB chưa có."""
    schemas = sorted({t.split(".")[0] for t in columns})
    df = read_df(conn, "SELECT table_schema || '.' || table_name || '.' || column_name AS c "
                       "FROM information_schema.columns WHERE table_schema = ANY(%s)", (schemas,))
    have = set(df.c)
    return sorted(f"{t}.{c}" for t, cs in columns.items() for c in cs if f"{t}.{c}" not in have)


def month_bounds(month):
    """'2026-11' hoặc date → (ngày đầu, ngày cuối)"""
    if isinstance(month, str):
        y, m = map(int, month.split("-")[:2])
        month = dt.date(y, m, 1)
    first = month.replace(day=1)
    nxt = dt.date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return first, nxt - dt.timedelta(days=1)