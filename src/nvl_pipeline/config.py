"""Cấu hình pipeline: đọc từ file .env (hoặc biến môi trường của server).

Biến môi trường luôn được ưu tiên hơn giá trị trong .env, nên trên server có thể đặt thẳng
trong systemd / Task Scheduler mà không cần file .env.
"""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parents[2]          # <repo>/src/nvl_pipeline/config.py → <repo>
load_dotenv(os.environ.get("NVL_ENV_FILE", PROJECT_DIR / ".env"), override=False)


def _env(name, default=None, required=False):
    v = os.environ.get(name, default)
    if required and (v is None or str(v).strip() == ""):
        raise RuntimeError(f"Thiếu biến môi trường {name} (xem .env.example)")
    return v


def _bool(name, default="false"):
    return str(_env(name, default)).strip().lower() in ("1", "true", "yes", "y", "on")


def _path(name, default):
    p = Path(_env(name, default))
    return p if p.is_absolute() else (PROJECT_DIR / p)


def _ident(name, default):
    v = _env(name, default)
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", v):
        raise RuntimeError(f"{name} phải là tên schema hợp lệ (chữ thường, số, _): {v!r}")
    return v


class Settings:
    # ---- PostgreSQL (cùng server/database với dwh của FABi) ----
    DB_HOST = _env("DB_HOST", "localhost")
    DB_PORT = int(_env("DB_PORT", "5432"))
    DB_NAME = _env("DB_NAME", "postgres")
    DB_USER = _env("DB_USER", "postgres")
    DB_PASSWORD = _env("DB_PASSWORD", "")
    DB_SSLMODE = _env("DB_SSLMODE", "prefer")
    DB_APP_NAME = _env("DB_APP_NAME", "nvl_pipeline")

    # schema cố định: nvl_raw, nvl (tạo sẵn bằng docs/schema_nvl.sql – pipeline không tạo bảng). Chỉ schema FABi đổi được.
    RAW_SCHEMA = "nvl_raw"
    NVL_SCHEMA = "nvl"
    FABI_SCHEMA = _ident("FABI_SCHEMA", "dwh")

    # ---- Thư mục ----
    DATA_DIR = _path("NVL_DATA_DIR", "data")
    INBOX_DIR = DATA_DIR / "inbox"            # bỏ file Excel mới xuất từ iPOS vào đây
    ARCHIVE_DIR = DATA_DIR / "archive"        # file đã nạp: archive/<YYYY-MM>/<loại báo cáo>/
    FAILED_DIR = DATA_DIR / "failed"          # file lỗi + <tên file>.error.txt
    LOG_DIR = _path("NVL_LOG_DIR", "logs")
    LOG_LEVEL = _env("LOG_LEVEL", "INFO").upper()

    # ---- Nghiệp vụ giá vốn ----
    # SYSTEM_WAVG: giá vốn do hệ thống tính (BQ gia quyền tháng từ giá mua). Giá vốn iPOS chỉ nằm ở nvl_raw.
    COST_METHOD = _env("COST_METHOD", "SYSTEM_WAVG")
    COST_INCLUDE_VAT = _bool("COST_INCLUDE_VAT", "false")
    BOM_EXPLODE_DEPTH = int(_env("BOM_EXPLODE_DEPTH", "3"))

    # ---- Danh mục ----
    # kho / NVL / món không xuất hiện trong file nào suốt N tháng → is_active = false (transform/activity)
    INACTIVE_AFTER_MONTHS = int(_env("INACTIVE_AFTER_MONTHS", "2"))

    # ---- Quy tắc tự động (không phải bí mật, nhưng để đây cho dễ chỉnh) ----
    STORE_NAME_STOPWORDS = ["nyna", "coffee", "cafe", "ca phe", "kho", "cua hang", "chi nhanh", "cn"]
    RETAIL_SUPPLIER_REGEX = r"(?:lẻ|chợ|siêu thị|winmart|bách hoá)"
    EXPENSE_ITEM_REGEX = r"^\s*(?:chi phí|phí )"
    PACKAGING_REGEX = (r"(?:\bcốc\b|\bly\b|nắp|ống hút|túi|hộp giấy|hộp đựng|hộp nhựa|giấy|\btem\b|thìa|muỗng|dĩa|"
                       r"\bđĩa\b|khay|màng|băng dính|sticker|\btag\b|chai thủy tinh|chai nhựa|\bhũ\b|\blọ\b|nhãn dán)")

    @classmethod
    def conninfo(cls):
        return dict(host=cls.DB_HOST, port=cls.DB_PORT, dbname=cls.DB_NAME, user=cls.DB_USER,
                    password=cls.DB_PASSWORD, sslmode=cls.DB_SSLMODE, application_name=cls.DB_APP_NAME)


settings = Settings