"""The access log must not keep the secret from mailed links."""

from __future__ import annotations

import logging

from app.config import Settings
from app.logging import configure_logging


def test_access_log_hides_tokens(caplog) -> None:
    configure_logging(Settings())
    logger = logging.getLogger("uvicorn.access")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"):
            logger.info(
                '%s - "%s %s HTTP/%s" %d',
                "203.0.113.7:1",
                "GET",
                "/platform/signup/complete?token=s3cr3t.abc&lang=cs",
                "1.1",
                200,
            )
    finally:
        logger.removeHandler(caplog.handler)
    line = caplog.records[0].getMessage()
    assert "s3cr3t" not in line
    assert '"GET /platform/signup/complete?token=***&lang=cs HTTP/1.1" 200' in line
