import json
import logging
import sys

logger = logging.getLogger("zendesk_mcp")


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.handlers[:] = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    # SDKs podem registrar URLs completas ou argumentos em níveis de depuração.
    for name in ("httpx", "httpcore", "mcp", "fastmcp", "dotenv"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)


def event(name: str, **fields: str | int | float) -> None:
    logger.info(json.dumps({"event": name, **fields}, ensure_ascii=True))
