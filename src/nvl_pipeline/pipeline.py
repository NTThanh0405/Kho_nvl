"""Điều phối các bước của pipeline.

  1. extract + load_raw : data/inbox/*.xlsx → nvl_raw (giữ nguyên) → chuyển file sang data/archive | data/failed
  2. clean + load_nvl   : nvl_raw (batch chưa xử lý) → làm sạch → nvl (danh mục, phát sinh, công thức)
  3. transform          : tính toán theo tháng trên nvl (ghép cửa hàng, quy đổi, giá vốn, tiêu hao, tồn…)

Pipeline chỉ ghi dữ liệu, không tạo/sửa cấu trúc DB. check_schema() kiểm tra trước khi chạy.
"""
import datetime as dt
import logging
from pathlib import Path

import pandas as pd

from . import db
from .clean import masters, movements, purchases, recipes, stock_period
from .extract.ipos_excel import RAW_TABLE, read_ipos_excel
from .load_nvl import nvl_writer
from .load_raw import file_store, raw_writer
from .transform import (activity, costing, materials, recipes as t_recipes, stock, store_mapping, transfers, uom,
                        usage)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- kiểm tra schema (chỉ đọc)
# Pipeline không tạo bảng: các bảng này phải được tạo sẵn bằng docs/schema_nvl.sql.
# Bảng dwh của FABi không nằm ở đây: store_mapping tự bỏ qua khi chưa có dwh.
REQUIRED_TABLES = sorted(
    {"nvl_raw.load_batch"}
    | {f"nvl_raw.{t}" for t in RAW_TABLE.values()}
    | {f"nvl.{t}" for t in masters.UPSERT_SPEC}
    # load_nvl
    | {"nvl.fact_stock_movement", "nvl.fact_purchase_line", "nvl.fact_stock_period", "nvl.bom_header", "nvl.bom_line"}
    # transform
    | {"nvl.unit_conversion", "nvl.bom_validity", "nvl.fact_valuation", "nvl.fact_theoretical_usage",
       "nvl.fact_transfer", "nvl.fact_stock_daily"}
)


# Cột thêm sau bản schema đầu tiên: thiếu = DB chưa chạy docs/alter_*.sql tương ứng.
REQUIRED_COLUMNS = {
    "nvl_raw.load_batch": ["archive_path", "warehouse_codes"],
    "nvl.dim_warehouse": ["is_active", "updated_at", "last_seen_date"],
    "nvl.dim_material": ["is_active", "updated_at", "last_seen_date"],
    "nvl.dim_product": ["is_active", "updated_at", "last_seen_date"],
    "nvl.dim_supplier": ["updated_at"],
}


class SchemaMissing(RuntimeError):
    pass


def check_schema(conn):
    missing = db.missing_tables(conn, REQUIRED_TABLES)
    if missing:
        raise SchemaMissing("DB thiếu bảng: " + ", ".join(missing)
                            + " – nhờ người quản lý DB chạy docs/schema_nvl.sql (pipeline không tự tạo bảng)")
    cols = db.missing_columns(conn, REQUIRED_COLUMNS)
    if cols:
        raise SchemaMissing("DB thiếu cột: " + ", ".join(cols)
                            + " – nhờ người quản lý DB chạy các file docs/alter_*.sql theo thứ tự")
    log.info("schema ok: đủ %s bảng", len(REQUIRED_TABLES))


# ---------------------------------------------------------------- bước 1
def load_files(conn, paths=None):
    """Nạp file Excel vào nvl_raw. paths=None → lấy data/inbox và chuyển file sang archive/failed.
    Trả về danh sách batch_id mới."""
    from_inbox = paths is None
    files = file_store.list_inbox() if from_inbox else [Path(p) for p in paths]
    if not files:
        log.info("không có file mới trong %s", file_store.settings.INBOX_DIR)
    new = []
    for f in files:
        try:
            digest = file_store.sha256(f)
            dup = raw_writer.find_batch_by_sha(conn, digest)
            if dup is not None:
                log.info("bỏ qua %s: đã nạp (batch %s)", f.name, dup.batch_id)
                if from_inbox:
                    file_store.archive(f, dup.report_code, dup.to_date if pd.notna(dup.to_date) else None)
                continue
            ext = read_ipos_excel(f)
            batch_id, n = raw_writer.write_extract(conn, ext, f.name, digest)
            if from_inbox:
                raw_writer.set_archive_path(conn, batch_id, file_store.archive(f, ext.report_code, ext.period and ext.period[1]))
            conn.commit()
            new.append(batch_id)
            log.info("%s → nvl_raw.%s: batch %s, %s dòng, kỳ %s", f.name, ext.raw_table, batch_id, n, ext.period)
        except Exception as e:
            conn.rollback()
            if from_inbox and f.exists():
                dest = file_store.fail(f, e)
                log.error("LỖI %s: %s → %s", f.name, e, dest)
            else:
                raise
    return new


# ---------------------------------------------------------------- bước 2
def process_batch(conn, batch_id):
    b = db.read_df(conn, "SELECT report_code FROM nvl_raw.load_batch WHERE id = %s", (batch_id,))
    if b.empty:
        raise ValueError(f"không có batch {batch_id} trong nvl_raw.load_batch")
    code = b.report_code.iloc[0]
    batch, df = raw_writer.read_batch(conn, batch_id, RAW_TABLE[code])
    has_period = pd.notna(batch.from_date) and pd.notna(batch.to_date)
    period = (batch.from_date, batch.to_date) if has_period else None
    # ngày dữ liệu của file → last_seen_date của kho / NVL / món: cuối kỳ; file không có kỳ (công thức) = ngày nạp
    seen = batch.to_date if pd.notna(batch.to_date) else pd.Timestamp(batch.created_at).date()
    # các kho có trong file thô (raw_writer ghi lúc nạp) → phạm vi xoá – nạp lại
    whs = batch.warehouse_codes if isinstance(batch.warehouse_codes, (list, tuple)) else None
    try:
        doc_types = nvl_writer.read_doc_types(conn)
        nvl_writer.write_masters(conn, masters.build_masters(code, df, doc_types.key), seen_date=seen)
        if code in ("A05_RECEIPT", "A03_ISSUE"):
            src, out = movements.clean_movements(code, df, batch_id, nvl_writer.read_doc_types(conn))
            n = nvl_writer.replace_movements(conn, src, out, period, whs)
        elif code == "A11_PURCHASE":
            out = purchases.clean_purchases(df, batch_id)
            n = nvl_writer.replace_purchases(conn, out, period, whs)
        elif code == "A06_STOCK":
            src, out = stock_period.clean_stock_period(code, df, batch_id, period)
            n = nvl_writer.replace_stock_period(conn, src, out, period, whs)
        elif code == "BOM":
            hdr, lines, hashes = recipes.clean_recipes(df, batch_id)
            n = nvl_writer.write_recipes(conn, hdr, lines, hashes, batch_id)
        else:
            raise ValueError(f"loại báo cáo không hỗ trợ: {code}")
        # warehouse_codes đã ghi lúc nạp thô → mark_processed giữ nguyên (None = không ghi đè)
        raw_writer.mark_processed(conn, batch_id, f"{n} dòng vào nvl")
        conn.commit()
        log.info("batch %s %s: %s dòng → nvl", batch_id, code, n)
    except Exception as e:
        conn.rollback()
        raw_writer.mark_failed(conn, batch_id, str(e))
        conn.commit()
        raise


def build(conn):
    """Xử lý mọi batch chưa xử lý. Trả về danh sách batch đã xử lý."""
    done = []
    for b in raw_writer.pending_batches(conn).batch_id:
        process_batch(conn, int(b))
        done.append(int(b))
    return done


# ---------------------------------------------------------------- bước 3
MONTH_STEPS = [
    ("trạng thái hoạt động danh mục", lambda c, m: activity.refresh_active(c)),
    ("ghép kho ↔ cửa hàng FABi", lambda c, m: store_mapping.map_stores(c, m)),
    ("quy đổi đơn vị", lambda c, m: uom.refresh_uom_conversion(c)),
    ("công thức", lambda c, m: t_recipes.refresh_bom(c)),
    ("phân loại NVL", lambda c, m: materials.classify_materials(c)),
    ("giá vốn BQ tháng", lambda c, m: costing.calc_material_cost(c, m)),
    ("giá vốn vào biến động kho", lambda c, m: costing.apply_costs(c, m)),
    ("chỉ số giá mua", lambda c, m: costing.calc_purchase_metrics(c)),
    ("tiêu hao định mức FABi", lambda c, m: usage.calc_theoretical_usage(c, m)),
    ("điều chuyển", lambda c, m: transfers.calc_transfer(c, m)),
    ("tồn theo ngày", lambda c, m: stock.calc_stock_daily(c, m)),
    ("tiêu hao theo kỳ kiểm kê", lambda c, m: stock.calc_period_usage(c, m)),
]


def run_month(conn, month):
    log.info("== tính tháng %s", month)
    for name, fn in MONTH_STEPS:
        fn(conn, month)
        conn.commit()
        log.info("ok: %s", name)


def months_to_run(conn, batch_ids):
    """Tháng cần tính lại = các tháng mà file mới phủ tới; chỉ có file công thức → tháng hiện tại."""
    months = raw_writer.batch_months(conn, batch_ids)
    if batch_ids and not months:
        months = [dt.date.today().replace(day=1)]
    return [m.strftime("%Y-%m") for m in months]


# ---------------------------------------------------------------- toàn bộ
def run(conn, months=None, paths=None):
    new = load_files(conn, paths)
    done = build(conn)
    months = months or months_to_run(conn, sorted(set(new) | set(done)))
    if not months:
        log.info("không có dữ liệu mới – không cần tính lại tháng nào")
    for m in months:
        run_month(conn, m)
    return months