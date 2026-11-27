"""Dòng lệnh của pipeline.

  nvl-pipeline check                    chỉ kiểm tra DB đã có đủ bảng chưa (không sửa gì)
  nvl-pipeline run                     chạy đủ: data/inbox → nvl_raw → nvl → tính các tháng có dữ liệu mới
  nvl-pipeline run --month 2026-11      như trên nhưng chỉ định tháng cần tính lại
  nvl-pipeline load [file.xlsx …]       chỉ bước 1 (không chỉ định file = data/inbox)
  nvl-pipeline build                    chỉ bước 2 (mọi batch chưa xử lý)
  nvl-pipeline month 2026-11 [2026-12]  chỉ bước 3 cho các tháng chỉ định
  nvl-pipeline reprocess <batch_id>     xử lý lại 1 batch từ nvl_raw

Pipeline không tạo / sửa schema. Bảng phải được tạo sẵn bằng docs/schema_nvl.sql;
mọi lệnh đều kiểm tra schema trước khi chạy.

Mã thoát: 0 = thành công, 1 = lỗi, 2 = đang có tiến trình khác chạy, 3 = DB thiếu bảng.
"""
import argparse
import logging
import sys

from . import db, pipeline
from .logging_setup import setup_logging

log = logging.getLogger("nvl_pipeline")


def main(argv=None):
    # Windows: khi chuyển hướng đầu ra (Task Scheduler, > file) Python mặc định cp1252 → lỗi với tiếng Việt
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="nvl-pipeline", description="Pipeline kho NVL: Excel iPOS + FABi → PostgreSQL")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("--month", action="append", help="YYYY-MM, lặp lại được")
    ld = sub.add_parser("load")
    ld.add_argument("files", nargs="*")
    sub.add_parser("build")
    mo = sub.add_parser("month")
    mo.add_argument("months", nargs="+")
    rp = sub.add_parser("reprocess")
    rp.add_argument("batch_id", type=int)
    args = p.parse_args(argv)

    setup_logging()
    try:
        with db.connect() as conn:
            if not db.try_lock(conn):
                log.error("đang có tiến trình nvl-pipeline khác chạy – dừng")
                return 2
            pipeline.check_schema(conn)          # chỉ đọc; thiếu bảng → dừng, không tự tạo
            if args.cmd == "check":
                pass
            elif args.cmd == "run":
                months = pipeline.run(conn, months=args.month)
                log.info("xong. tháng đã tính: %s", months or "không có")
            elif args.cmd == "load":
                pipeline.load_files(conn, args.files or None)
            elif args.cmd == "build":
                pipeline.build(conn)
            elif args.cmd == "month":
                for m in args.months:
                    pipeline.run_month(conn, m)
            elif args.cmd == "reprocess":
                pipeline.process_batch(conn, args.batch_id)
        return 0
    except pipeline.SchemaMissing as e:
        log.error("%s", e)
        return 3
    except Exception:
        log.exception("pipeline lỗi")
        return 1


if __name__ == "__main__":
    sys.exit(main())