"""LOAD RAW – ghi dữ liệu thô vào schema nvl_raw và quản lý nhật ký nvl_raw.load_batch.

Giữ nguyên text như trong file Excel (kể cả giá vốn iPOS). Không làm sạch.
"""
from .. import db


def find_batch_by_sha(conn, digest):
    df = db.read_df(conn, "SELECT id AS batch_id, report_code, to_date FROM nvl_raw.load_batch "
                          "WHERE file_sha256 = %s AND status <> 'failed' ORDER BY id DESC LIMIT 1", (digest,))
    return None if df.empty else df.iloc[0]


def write_extract(conn, extract, file_name, digest):
    """Ghi 1 file (IposExtract) vào nvl_raw.<bảng> + 1 dòng nhật ký. Trả về (batch_id, số dòng). Chưa commit.

    load_batch.warehouse_codes = các mã kho có trong file (cột extract.wh_column), gom ngay lúc COPY;
    công thức (wh_column None) → NULL.
    """
    period = extract.period
    wh_idx = extract.columns.index(extract.wh_column) if extract.wh_column else None
    warehouses = set()
    with conn.cursor() as cur:
        cur.execute("INSERT INTO nvl_raw.load_batch (report_code, file_name, file_sha256, from_date, to_date) "
                    "VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (extract.report_code, file_name, digest, period and period[0], period and period[1]))
        batch_id = cur.fetchone()[0]
        n = 0
        cols = ", ".join(extract.columns)
        with cur.copy(f"COPY nvl_raw.{extract.raw_table} (batch_id, sheet_name, row_no, {cols}) FROM STDIN") as cp:
            for sheet, row_no, vals in extract.rows:
                cp.write_row([batch_id, sheet, row_no] + vals)
                if wh_idx is not None and vals[wh_idx]:
                    warehouses.add(vals[wh_idx])
                n += 1
        cur.execute("UPDATE nvl_raw.load_batch SET row_count = %s, warehouse_codes = %s WHERE id = %s",
                    (n, sorted(warehouses) if wh_idx is not None else None, batch_id))
    return batch_id, n


def set_archive_path(conn, batch_id, archive_path):
    db.execute(conn, "UPDATE nvl_raw.load_batch SET archive_path = %s WHERE id = %s", (archive_path, batch_id))


def pending_batches(conn):
    """Batch đã vào nvl_raw nhưng chưa xử lý sang nvl. Công thức (BOM) trước để có danh mục món."""
    return db.read_df(conn, "SELECT id AS batch_id, report_code FROM nvl_raw.load_batch WHERE status = 'loaded' "
                            "ORDER BY (report_code = 'BOM') DESC, id")


def read_batch(conn, batch_id, raw_table):
    batch = db.read_df(conn, "SELECT * FROM nvl_raw.load_batch WHERE id = %s", (batch_id,)).iloc[0]
    rows = db.read_df(conn, f"SELECT * FROM nvl_raw.{raw_table} WHERE batch_id = %s", (batch_id,))
    return batch, rows


def mark_processed(conn, batch_id, message, warehouse_codes=None):
    """warehouse_codes đã ghi lúc nạp thô; chỉ truyền vào khi load_nvl muốn ghi đè (vd mã kho đã chuẩn hoá).
    None = giữ nguyên giá trị đang có."""
    db.execute(conn, "UPDATE nvl_raw.load_batch SET status = 'processed', processed_at = now(), message = %s, "
                     "warehouse_codes = COALESCE(%s, warehouse_codes) WHERE id = %s",
               (message, warehouse_codes, batch_id))


def mark_failed(conn, batch_id, message):
    db.execute(conn, "UPDATE nvl_raw.load_batch SET status = 'failed', message = %s WHERE id = %s",
               (message[:1000], batch_id))


def batch_months(conn, batch_ids):
    """Các tháng (ngày đầu tháng) mà những batch này phủ tới – để biết cần tính lại tháng nào."""
    if not batch_ids:
        return []
    df = db.read_df(conn, """
        SELECT DISTINCT g::date AS m
        FROM nvl_raw.load_batch b,
             generate_series(date_trunc('month', coalesce(b.from_date, b.to_date)),
                             b.to_date, interval '1 month') g
        WHERE b.id = ANY(%s) AND b.to_date IS NOT NULL
        ORDER BY 1""", (list(batch_ids),))
    return list(df.m)