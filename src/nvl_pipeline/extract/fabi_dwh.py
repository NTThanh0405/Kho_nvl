"""EXTRACT - đọc dữ liệu bán hàng FABi từ schema dwh (cùng database).

Đây là chỗ DUY NHẤT phụ thuộc cấu trúc dwh. Tên schema lấy từ FABI_SCHEMA trong .env.
"""
import datetime as dt

from .. import db
from ..config import settings

S = settings.FABI_SCHEMA


def read_sales(conn, d_from, d_to):
    """Dòng bán: khoá (fabi_sale_key, fabi_item_id, item_seq); bỏ bill huỷ. Giờ bán theo giờ Việt Nam."""
    return db.read_df(conn, f"""
        SELECT s.sale_key::text           AS fabi_sale_key,
               i.item_seq                 AS item_seq,
               (coalesce(s.tran_ts, i.ordered_ts) AT TIME ZONE 'Asia/Ho_Chi_Minh') AS sale_datetime,
               st.pos_id::text            AS fabi_store_id,
               i.item_id                  AS fabi_item_id,
               i.quantity::float8         AS sold_qty,
               coalesce(i.is_gift, false) AS is_gift
        FROM {S}.fact_sale_items i
        JOIN {S}.fact_sales s  ON s.sale_key   = i.sale_key
        JOIN {S}.dim_store  st ON st.store_key = s.store_key
        WHERE s.is_deleted = false
          AND coalesce(i.quantity, 0) <> 0
          AND i.item_id <> 'UNKNOWN'
          AND s.tran_date >= %(d_from)s AND s.tran_date < %(d_to_excl)s""",
        {"d_from": d_from, "d_to_excl": d_to + dt.timedelta(days=1)})


def read_stores(conn):
    """Danh sách cửa hàng FABi để ghép với kho iPOS theo tên."""
    return db.read_df(conn, f"SELECT pos_id::text AS fabi_store_id, store_name AS fabi_store_name "
                            f"FROM {S}.dim_store WHERE pos_id > 0")


def read_bill_stores(conn, d_from, d_to):
    """Bill → cửa hàng. Mã chứng từ 'Xuất bán POS' (A03) = fact_sales.sale_id → ghép kho dự phòng / kiểm chứng."""
    return db.read_df(conn, f"""
        SELECT s.sale_id::text AS doc_code, st.pos_id::text AS fabi_store_id
        FROM {S}.fact_sales s JOIN {S}.dim_store st ON st.store_key = s.store_key
        WHERE s.tran_date BETWEEN %(d_from)s AND %(d_to)s""", {"d_from": d_from, "d_to": d_to})
