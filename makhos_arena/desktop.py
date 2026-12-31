"""Native desktop window launcher for MakhosArena.

Default ``desktop`` mode launches the true native Qt6 (PySide6) Arena 3.5.1-style
workstation directly in-process (zero browser engine, zero Edge/Chrome spawn,
zero browser right-click menus). Supports ``--browser`` (local aiohttp web UI
in the system browser) and ``--headless`` (server-only) modes for Linux/macOS/CI.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from pathlib import Path
import shutil
import signal
import sys
import threading
import time
from typing import TYPE_CHECKING
import webbrowser

if TYPE_CHECKING:
    from .server import ArenaServer

logger = logging.getLogger(__name__)


def is_loopback_host(host: str) -> bool:
    """Return True if *host* resolves to a local loopback address."""
    h = (host or "").strip().strip("[]").lower()
    if h in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False

_WIN_APP_BROWSERS = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)

_POSIX_APP_BROWSERS = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "microsoft-edge",
)


def find_app_browser() -> str | None:
    """Locate an Edge/Chrome/Chromium executable supporting ``--app=<url>``."""
    if sys.platform == "win32":
        for path in _WIN_APP_BROWSERS:
            if path.is_file():
                return str(path)
        for name in ("msedge", "chrome"):
            found = shutil.which(name)
            if found:
                return found
    else:
        for name in _POSIX_APP_BROWSERS:
            found = shutil.which(name)
            if found:
                return found
    return None


def _run_server_in_thread(
    server: ArenaServer,
    ready_event: threading.Event,
    error_box: list[BaseException | None],
) -> tuple[threading.Thread, list[asyncio.AbstractEventLoop | None]]:
    loop_box: list[asyncio.AbstractEventLoop | None] = [None]

    def _target() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop_box[0] = loop
        try:
            loop.run_until_complete(server.start())
            ready_event.set()
            loop.run_forever()
        except BaseException as exc:  # pragma: no cover - defensive
            error_box[0] = exc
            ready_event.set()
        finally:
            try:
                loop.run_until_complete(server.stop())
            except Exception as exc:
                logger.debug("Error stopping server during thread teardown: %s", exc)
            loop.close()

    thread = threading.Thread(target=_target, name="makhos-arena-server", daemon=True)
    thread.start()
    return thread, loop_box


def _stop_server_thread(
    thread: threading.Thread,
    loop_box: list[asyncio.AbstractEventLoop | None],
) -> None:
    loop = loop_box[0]
    if loop is not None and loop.is_running():
        loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=8.0)


def _log(msg: str) -> None:
    stream = getattr(sys, "stdout", None)
    if stream is not None:
        try:
            print(msg, file=stream, flush=True)
        except Exception:
            pass


def launch_desktop(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    data_dir: str | Path | None = None,
    mode: str = "desktop",
    width: int = 1440,
    height: int = 900,
) -> int:
    """Launch MakhosArena in native Qt6 desktop mode, browser mode, or headless mode."""
    if mode == "desktop":
        try:
            from .gui.main_window import run_qt_app
        except ImportError as exc:
            raise RuntimeError(
                "Native desktop GUI requires PySide6-Essentials (`pip install PySide6-Essentials`). "
                "Use `--browser` or `--headless` to run the web server mode instead."
            ) from exc
        return int(run_qt_app(data_dir=data_dir, width=width, height=height))

    # --browser or --headless modes run the aiohttp server (lazy import keeps aiohttp out of desktop mode)
    if not is_loopback_host(host):
        warn_msg = (
            f"WARNING: Binding MakhosArena web server to non-loopback host '{host}' "
            "exposes local engine execution and game APIs without authentication."
        )
        logger.warning(warn_msg)
        _log(warn_msg)

    from .server import ArenaServer

    server = ArenaServer(host=host, port=port, data_dir=data_dir)
    ready = threading.Event()
    error_box: list[BaseException | None] = [None]
    thread, loop_box = _run_server_in_thread(server, ready, error_box)

    ready.wait(timeout=15.0)
    if error_box[0] is not None:
        raise RuntimeError(f"MakhosArena server failed to start: {error_box[0]}") from error_box[0]
    if not ready.is_set() or server.port <= 0:
        _stop_server_thread(thread, loop_box)
        raise RuntimeError("MakhosArena server did not bind a listening port")

    url = server.url
    _log(f"MakhosArena running at {url} (mode={mode})")

    stop_flag = threading.Event()

    def _handle_sig(_signum, _frame) -> None:
        stop_flag.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_sig)
        except (ValueError, OSError):
            pass

    try:
        if mode != "headless":
            # Explicit --browser mode.
            webbrowser.open(url)
            _log("Press Ctrl+C to stop MakhosArena.")

        try:
            while not stop_flag.is_set() and thread.is_alive():
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        _log("Shutting down MakhosArena engines and server...")
        _stop_server_thread(thread, loop_box)
