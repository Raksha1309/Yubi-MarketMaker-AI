"""Centralized logging configuration with request correlation IDs for Yubi MarketMaker AI."""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

_correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id", default="-"
)


def set_correlation_id(correlation_id: str) -> contextvars.Token[str]:
    """Bind a request correlation ID to the active execution context."""
    return _correlation_id_var.set(correlation_id)


def reset_correlation_id(token: contextvars.Token[str]) -> None:
    """Restore the previous correlation ID context token."""
    _correlation_id_var.reset(token)


def get_correlation_id() -> str:
    """Return the active request correlation ID (or '-' outside request scope)."""
    return _correlation_id_var.get()


class _CorrelationIdFilter(logging.Filter):
    """Attach ``correlation_id`` attribute to every emitted LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = _correlation_id_var.get()
        return True


class _JsonLogFormatter(logging.Formatter):
    """Minimal structured JSON log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": getattr(record, "correlation_id", "-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def setup_logging(
    level: str = "INFO",
    json_format: bool = False,
    log_file: Path | None = None,
) -> logging.Logger:
    """Configure root logging for the marketmaker package."""
    package_logger = logging.getLogger("marketmaker")
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    package_logger.setLevel(numeric_level)
    package_logger.handlers.clear()
    package_logger.propagate = False

    formatter: logging.Formatter
    if json_format:
        formatter = _JsonLogFormatter()
    else:
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(correlation_id)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    correlation_filter = _CorrelationIdFilter()
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(correlation_filter)
    package_logger.addHandler(stream_handler)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.addFilter(correlation_filter)
        package_logger.addHandler(file_handler)

    return package_logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the ``marketmaker`` namespace."""
    if name.startswith("marketmaker"):
        return logging.getLogger(name)
    return logging.getLogger(f"marketmaker.{name}")
