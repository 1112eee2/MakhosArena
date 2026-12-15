"""Native desktop window launcher for MakhosArena.

Prefers ``pywebview`` (WebView2 on Windows) when installed; otherwise launches
Microsoft Edge or Google Chrome in standalone ``--app`` mode with an isolated
temporary profile directory so MakhosArena behaves like a clean desktop window
with zero browser chrome. Supports ``--browser`` (standard browser tab) and
``--headless`` (server-only) modes for Linux/macOS/CI.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser

from .server import ArenaServer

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
            except Exception:
                pass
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
    """Start MakhosArena server and open the requested UI shell cleanly."""
    server = ArenaServer(host=host, port=port, data_dir=data_dir)
    ready = threading.Event()
    error_box: list[BaseException | None] = [None]
    thread, loop_box = _run_server_in_thread(server, ready, error_box)

    ready.wait(timeout=15.0)
    if error_box[0] is not None:
        raise RuntimeError(f"MakhosArena server failed to start: {error_box[0]}") from error_box[0]
    if not server.url:
        _stop_server_thread(thread, loop_box)
        raise RuntimeError("MakhosArena server did not bind a listening port")

    url = server.url
    _log(f"MakhosArena running at {url} (mode={mode})")

    try:
        if mode == "headless":
            stop_flag = threading.Event()

            def _handle_sig(_signum, _frame) -> None:
                stop_flag.set()

            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    signal.signal(sig, _handle_sig)
                except (ValueError, OSError):
                    pass
            try:
                while not stop_flag.is_set() and thread.is_alive():
                    time.sleep(0.25)
            except KeyboardInterrupt:
                pass
            return 0

        if mode == "desktop":
            try:
                import webview  # type: ignore[import-not-found]
            except ImportError:
                webview = None

            if webview is not None:
                webview.create_window(
                    "MakhosArena — Thai Makhos Studio",
                    url,
                    width=width,
                    height=height,
                    min_size=(1024, 680),
                )
                webview.start()
                return 0

            app_browser = find_app_browser()
            if app_browser is not None:
                profile_dir = Path(tempfile.mkdtemp(prefix="makhos-arena-app-"))
                try:
                    cmd = [
                        app_browser,
                        f"--app={url}",
                        f"--window-size={width},{height}",
                        f"--user-data-dir={profile_dir}",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-extensions",
                    ]
                    proc = subprocess.Popen(cmd)
                    try:
                        proc.wait()
                    except KeyboardInterrupt:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                    return 0
                finally:
                    shutil.rmtree(profile_dir, ignore_errors=True)

        # Fallback or explicit --browser mode.
        webbrowser.open(url)
        _log("Press Ctrl+C to stop MakhosArena.")
        try:
            while thread.is_alive():
                time.sleep(0.3)
        except KeyboardInterrupt:
            pass
        return 0
    finally:
        _log("Shutting down MakhosArena engines and server...")
        _stop_server_thread(thread, loop_box)
