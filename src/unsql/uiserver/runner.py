"""Runner and entrypoint for UI Protocol Server (Phase 10, Packet 10.4, D-168).

Enforces:
- Stdout carries protocol frames only (all logging redirected to stderr).
- Stdio buffering and stream lifecycles.
- Clean process shutdown on client disconnect.
"""

from __future__ import annotations

import io
import logging
import sys
from typing import TextIO

from unsql.uiserver.server import UIServer
from unsql.workflow.app_service import AppService


def configure_stdio_logging(stderr: io.TextIOBase | TextIO | None = None) -> None:
    """Redirect all logging handlers away from stdout to stderr."""
    err_stream = stderr or sys.stderr
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)

    # Remove all existing handlers that might write to stdout
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    stderr_handler = logging.StreamHandler(err_stream)
    stderr_handler.setLevel(logging.DEBUG)
    stderr_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root_logger.addHandler(stderr_handler)
    logging.captureWarnings(True)


def run_ui_server(
    app_service: AppService,
    *,
    stdin: io.TextIOBase | TextIO | None = None,
    stdout: io.TextIOBase | TextIO | None = None,
    stderr: io.TextIOBase | TextIO | None = None,
    session_id: str | None = None,
) -> int:
    """Run the UI protocol server over the given stdio streams."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    err_stream = stderr or sys.stderr

    # Strict logging redirection: nothing except JSON protocol frames to stdout
    configure_stdio_logging(err_stream)

    server = UIServer(
        app_service=app_service,
        stdin=in_stream,
        stdout=out_stream,
        stderr=err_stream,
        session_id=session_id,
    )
    return server.run()
