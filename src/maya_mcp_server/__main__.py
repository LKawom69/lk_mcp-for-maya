"""Entry point for maya-mcp-server."""

from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import sys
from pathlib import Path

from maya_mcp_server import settings
from maya_mcp_server.server import (
    initialize_session_manager,
    mcp,
    shutdown_session_manager,
)


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="MCP server for Autodesk Maya",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "--scan-interval",
        type=float,
        default=10.0,
        help="Seconds between session scans",
    )

    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Increase logging verbosity (-v for INFO, -vv for DEBUG)",
    )

    parser.add_argument(
        "--log-file",
        default=None,
        help="Also write the log to this file (default: MAYA_MCP_LOG_FILE, else none)",
    )

    parser.add_argument(
        "--client-type",
        choices=["native", "qt"],
        default="qt",
        help="Client type: 'native' uses Maya's commandPort, 'qt' uses custom Qt server",
    )

    return parser.parse_args()


LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUPS = 3


def setup_logging(verbosity: int, log_file: str | None = None) -> str | None:
    """Configure logging: stderr by verbosity, plus an optional file.

    stderr keeps its level (WARNING, -v INFO, -vv DEBUG). The file gets
    MAYA_MCP_LOG_LEVEL (default INFO), so discovery and probe results are
    on record even though Claude Desktop keeps no stderr log. Returns the
    file path in use, or None.
    """
    if verbosity >= 2:
        level = logging.DEBUG
    elif verbosity >= 1:
        level = logging.INFO
    else:
        level = logging.WARNING

    formatter = logging.Formatter(LOG_FORMAT)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(level)
    stderr_handler.setFormatter(formatter)
    handlers: list[logging.Handler] = [stderr_handler]
    root_level = level

    path = log_file or settings.log_file()
    if path:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
            )
        except OSError as exc:
            # a bad path must not keep the server from starting
            print(f"maya-mcp: cannot open log file {path}: {exc}", file=sys.stderr)
            path = None
        else:
            file_level = settings.log_level()
            file_handler.setLevel(file_level)
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)
            root_level = min(root_level, file_level)

    logging.basicConfig(level=root_level, handlers=handlers, force=True)
    if path:
        logging.getLogger(__name__).info("Logging to %s", path)
    return path


async def run_server(args: argparse.Namespace) -> None:
    """Run the MCP server."""
    # Initialize session manager
    await initialize_session_manager(
        scan_interval=args.scan_interval,
        client_type=args.client_type,
    )

    try:
        # Run the MCP server
        await mcp.run_async()
    finally:
        # Cleanup
        await shutdown_session_manager()


def main() -> None:
    """Main entry point."""
    args = parse_args()
    setup_logging(args.verbose, args.log_file)

    try:
        asyncio.run(run_server(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
