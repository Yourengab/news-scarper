"""Structured key=value logging to stdout for journalctl."""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone
from typing import Any


def _format_value(value: Any) -> str:
    text = str(value)
    if any(ch in text for ch in (" ", "=", '"', "\n", "\t")):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return text


class KeyValueFormatter(logging.Formatter):
    """Formats log records as `ts=... level=... logger=... msg=... key=value`."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="seconds")
        parts = [
            f"ts={ts}",
            f"level={record.levelname.lower()}",
            f"logger={record.name}",
            f"msg={_format_value(record.getMessage())}",
        ]
        extra = getattr(record, "kv", None)
        if isinstance(extra, dict):
            for k, v in extra.items():
                parts.append(f"{k}={_format_value(v)}")
        if record.exc_info:
            parts.append(f"exc={_format_value(self.formatException(record.exc_info))}")
        return " ".join(parts)


def setup_logging(level: int = logging.INFO) -> None:
    """Configure root logger to emit key=value lines to stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(KeyValueFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def log_kv(logger: logging.Logger, level: int, msg: str, **kwargs: Any) -> None:
    """Emit a structured log entry with extra key=value pairs."""
    logger.log(level, msg, extra={"kv": kwargs})
