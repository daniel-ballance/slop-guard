"""Thin CLI entrypoint using Python 3.15 explicit lazy imports to keep startup fast."""

import argparse
import sys

lazy import uvicorn


def main(argv: list[str] | None = None) -> int:
    """Parse minimal CLI arguments without eagerly importing uvicorn or FastAPI."""
    parser = argparse.ArgumentParser(prog="refsvc")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if args.version:
        print("refsvc 0.1.0")
        return 0
    uvicorn.run(
        "refsvc.bootstrap.app:create_default_app",
        factory=True,
        host=args.host,
        port=args.port,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
