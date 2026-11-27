"""Ghi log ra màn hình và file logs/nvl_pipeline.log (xoay vòng theo ngày, giữ 30 ngày)."""
import logging
import logging.handlers

from .config import settings


def setup_logging():
    settings.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)
    root.handlers.clear()
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    fh = logging.handlers.TimedRotatingFileHandler(settings.LOG_DIR / "nvl_pipeline.log", when="midnight",
                                                   backupCount=30, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    return root
