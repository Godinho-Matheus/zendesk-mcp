import argparse
import asyncio
from pathlib import Path

from .api import ZendeskAPI
from .config import ConfigurationError, Settings
from .logging import configure_logging, event
from .server import create_server
from .transport import Transport


async def run(settings: Settings) -> None:
    transport = Transport(settings)
    try:
        server = create_server(ZendeskAPI(transport))
        event("server_start", transport="stdio")
        await server.run_async(transport="stdio", show_banner=False)
    finally:
        await transport.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor MCP Zendesk via stdio.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--env-file", type=Path, default=Path(".env"), help="Caminho do arquivo .env.")
    source.add_argument("--no-env-file", action="store_true", help="Usa apenas o ambiente do processo.")
    args = parser.parse_args()
    configure_logging()
    try:
        settings = Settings.load(None if args.no_env_file else args.env_file)
    except ConfigurationError as exc:
        event("configuration_error", reason=str(exc))
        raise SystemExit(2) from None
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
