"""Structured logging setup using structlog."""

from __future__ import annotations

import logging
import re
import sys

import structlog

from app.config import Settings

_TOKEN_IN_URL = re.compile(r"([?&]token=)[^&\s]+")


class _HideTokens(logging.Filter):
    """Mailed links carry a secret in ``?token=``; keep it out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN_IN_URL.sub(r"\1***", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


_hide_tokens = _HideTokens()


def configure_logging(settings: Settings) -> None:
    """Configure structlog and the stdlib logging module.

    Dev mode uses colorful console renderer, production emits JSON lines
    on stdout so they can be scraped by any log aggregator.
    """
    level = getattr(logging, settings.log_level)

    # Send stdlib logging to stdout at the configured level.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
        force=True,
    )
    # APScheduler logs "Running job …" / "executed successfully" at INFO for
    # every tick — two lines a minute from the e-mail outbox alone. Job
    # failures still surface: they log at ERROR and reach the operator via
    # the scheduler's error listener (OPS_ALERT_EMAIL).
    logging.getLogger("apscheduler").setLevel(max(level, logging.WARNING))

    # Added once, however often the app is created (addFilter checks identity).
    logging.getLogger("uvicorn.access").addFilter(_hide_tokens)

    shared_processors: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if settings.log_json:
        renderer: structlog.typing.Processor = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a structlog bound logger."""
    return structlog.get_logger(name)
