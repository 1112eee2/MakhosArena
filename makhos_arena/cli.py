"""Command-line entrypoint for MakhosArena."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Sequence

from .desktop import is_loopback_host, launch_desktop

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="makhos-arena",
        description="MakhosArena — Upgraded Desktop Thai Makhos GUI, Engine Manager & SPRT Studio",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="TCP port (0 = ephemeral free port)")
    parser.add_argument("--data-dir", type=Path, default=None, help="Directory for engines/settings/tournaments")
    parser.add_argument("--width", type=int, default=1440, help="Desktop window width")
    parser.add_argument("--height", type=int, default=900, help="Desktop window height")

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--browser", action="store_true", help="Open in default web browser")
    mode_group.add_argument(
        "--headless",
        "--no-window",
        dest="headless",
        action="store_true",
        help="Run HTTP/WS server without opening a window",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    mode = "headless" if args.headless else ("browser" if args.browser else "desktop")
    if mode != "desktop" and not is_loopback_host(args.host):
        logger.warning(
            "Non-loopback --host=%r specified for %s mode; server APIs are unauthenticated.",
            args.host,
            mode,
        )
    return launch_desktop(
        host=args.host,
        port=args.port,
        data_dir=args.data_dir,
        mode=mode,
        width=args.width,
        height=args.height,
    )


if __name__ == "__main__":
    raise SystemExit(main())
