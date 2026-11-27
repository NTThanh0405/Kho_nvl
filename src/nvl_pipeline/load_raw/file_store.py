"""Quản lý file Excel nguồn trên đĩa: inbox → archive / failed. Không đọc nội dung, không chạm database."""
import datetime as dt
import hashlib
import shutil
import traceback
from pathlib import Path

from ..config import settings


def list_inbox(inbox=None):
    inbox = Path(inbox or settings.INBOX_DIR)
    inbox.mkdir(parents=True, exist_ok=True)
    return sorted(p for p in inbox.glob("*.xlsx") if not p.name.startswith("~$"))   # bỏ file tạm của Excel


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unique(dest):
    if not dest.exists():
        return dest
    return dest.with_name(f"{dest.stem}_{dt.datetime.now():%Y%m%d_%H%M%S}{dest.suffix}")


def archive(path, report_code, period_to=None):
    """Chuyển file đã nạp sang archive/<YYYY-MM của kỳ>/<loại báo cáo>/. Trả về đường dẫn tương đối từ data/."""
    month = (period_to or dt.date.today()).strftime("%Y-%m")
    dest = _unique(settings.ARCHIVE_DIR / month / report_code / Path(path).name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), dest)
    return str(dest.relative_to(settings.DATA_DIR))


def fail(path, exc):
    """Chuyển file lỗi sang failed/ kèm <tên file>.error.txt."""
    settings.FAILED_DIR.mkdir(parents=True, exist_ok=True)
    dest = _unique(settings.FAILED_DIR / Path(path).name)
    shutil.move(str(path), dest)
    dest.with_name(dest.name + ".error.txt").write_text(
        f"{dt.datetime.now():%d/%m/%Y %H:%M:%S}\n{exc}\n\n{traceback.format_exc()}", encoding="utf-8")
    return dest
