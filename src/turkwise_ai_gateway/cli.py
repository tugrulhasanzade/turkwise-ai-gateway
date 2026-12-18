"""Run or validate a gateway without contacting upstream providers."""

import argparse
import os
import sys

import uvicorn

from .config import ConfigurationError, Settings
from .gateway import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="TurkWise AI Gateway")
    parser.add_argument("command", choices=["serve", "check"], nargs="?", default="serve")
    parser.add_argument("--config", default=os.environ.get("TW_GATEWAY_CONFIG", "gateway.toml"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8200, type=int)
    args = parser.parse_args()
    try:
        settings = Settings.load(args.config)
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        raise SystemExit(2) from None
    if args.command == "check":
        print(f"Configuration OK: {len(settings.providers)} provider(s), {len(settings.models)} model(s).")
        return
    if args.host not in {"127.0.0.1", "::1", "localhost"}:
        print("Warning: non-loopback listener; restrict network access and terminate TLS.", file=sys.stderr)
    uvicorn.run(create_app(settings), host=args.host, port=args.port, access_log=False)


if __name__ == "__main__":
    main()
