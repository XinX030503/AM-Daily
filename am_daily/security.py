"""Logging setup and shared credential redaction."""

from __future__ import annotations

import logging
import re
import sys
from typing import Any

logger = logging.getLogger("daily_dj")


_SECRET_VALUES: set[str] = set()


_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")


_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")


def register_secret(value: str | None) -> None:
    """登记敏感值；之后所有日志 / 错误信息都会把它替换成 ***。"""
    if value and len(value) >= 4:
        _SECRET_VALUES.add(value)


def redact(text: Any) -> str:
    result = str(text)
    for secret in sorted(_SECRET_VALUES, key=len, reverse=True):
        result = result.replace(secret, "***")
    result = _BEARER_RE.sub("Bearer ***", result)
    result = _JWT_RE.sub("***", result)
    return result


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001  # pragma: no cover - 格式化失败时保持原样
            return True
        record.msg = redact(message)
        record.args = ()
        return True


def _ensure_utf8_stdio() -> None:
    """Windows 本地终端默认可能是 GBK，日文歌名里的「・」等字符会导致日志/打印抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def configure_logging(level: int = logging.INFO) -> None:
    _ensure_utf8_stdio()
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    handler.addFilter(RedactingFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
