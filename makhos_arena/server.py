"""MakhosArena Local Web & WebSocket Server (`aiohttp`).

Serves the offline desktop UI (`ui/`) and exposes full REST + WebSocket `/ws`
APIs for Play & Analyze, Dual-Engine Live Analysis, Protocol Debug Console,
Universal Engine Manager, PGN/PDN Multi-Game Database + Auto-Annotator,
Concurrent Tournament / Gauntlet / SPRT Studio, Board Editor, and Settings.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import urlparse

from aiohttp import WSMsgType, web

from . import __version__
from .analysis import annotate_game
from .config import APP_ROOT, BUNDLE_ROOT, ArenaSettings, ConfigStore, EngineConfig
from .core import (
    BLACK,
    Move,
    State,
    format_position,
    legal_moves,
    outcome,
    piece_counts,
    resolve_move_by_notation,
    resolve_move_by_path,
)
from .engines import EngineInfo, EngineManager, TimeControl
from .pdn import (
    PdnError,
    filter_pdn_games,
    format_pdn_game,
    index_pdn_games,
    parse_pdn_fen,
    parse_pdn_game_at,
    parse_pdn_games,
    summarize_pdn_match,
)
from .presets import discover_local_pgn_files
from .session import (
    LiveGameSession,
    format_score_text as _format_score_text,
    move_to_dict as _move_to_dict,
    turn_int as _turn_int,
    turn_str as _turn_str,
)
from .tournament import (
    AdjudicationConfig,
    SprtConfig,
    TournamentRunner,
    TournamentSpec,
    TournamentStore,
    normalize_tournament_payload as _normalize_tournament_payload,
)

logger = logging.getLogger(__name__)
UI_DIR = (BUNDLE_ROOT / "ui") if (BUNDLE_ROOT / "ui").is_dir() else (APP_ROOT / "ui")

_STRUCTURAL_ENGINE_FIELDS = (
    "protocol",
    "command",
    "working_dir",
    "adapter_path",
    "adapter_kwargs",
    "env",
)


def _map_theme_to_web(theme: str) -> str:
    """Map desktop Qt6 theme names to the Web UI 'light'/'dark' selector."""
    t = str(theme or "").strip().lower()
    if t in ("obsidian", "dark"):
        return "dark"
    return "light"


def _format_score_text_first_mover(info: EngineInfo, turn: int) -> str:
    """Format score text from Black (first-mover) perspective."""
    sign = 1 if turn == BLACK else -1
    if info.score_mate is not None:
        m = int(info.score_mate) * sign
        return f"M{m}" if m > 0 else f"-M{abs(m)}"
    if info.score_tb is not None:
        tb = int(info.score_tb) * sign
        return f"TB{tb:+d}"
    if info.score_cp is not None:
        cp = int(info.score_cp) * sign
        return f"{cp / 100.0:+.2f}"
    return "0.00"


def _engine_config_for_ui(cfg: EngineConfig) -> dict[str, Any]:
    d = cfg.to_dict()
    cmd_list = list(cfg.command)
    d["command_list"] = cmd_list
    d["command"] = cmd_list[0] if cmd_list else (cfg.adapter_path or "")
    d["args"] = cmd_list[1:] if len(cmd_list) > 1 else []
    d["cwd"] = cfg.working_dir
    return d


def _settings_for_ui(settings: ArenaSettings) -> dict[str, Any]:
    d = settings.to_dict()
    # Provide UI-friendly aliases alongside canonical ArenaSettings keys
    d["ui_theme"] = _map_theme_to_web(settings.theme)
    d["sounds"] = settings.sound_enabled
    d["show_arrows"] = settings.show_pv_arrows
    return d


class ArenaServer:
    """Async aiohttp HTTP + WebSocket server backing the MakhosArena desktop app."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        data_dir: str | Path | None = None,
    ) -> None:
        self.host = host
        self.requested_port = int(port)
        self.port = int(port)
        self.data_dir = Path(data_dir).resolve() if data_dir is not None else None

        self.store = ConfigStore(data_dir=self.data_dir)
        self.tournaments_dir = self.store.data_dir / "tournaments"
        self.saved_games_dir = self.store.data_dir / "saved_games"
        self.tournaments_dir.mkdir(parents=True, exist_ok=True)
        self.saved_games_dir.mkdir(parents=True, exist_ok=True)
        self.engine_manager = EngineManager(store=self.store)
        self.tournament_store = TournamentStore(root_dir=self.tournaments_dir)
        self.tournament_runner = TournamentRunner(
            self.engine_manager,
            store=self.tournament_store,
        )
        self.game = LiveGameSession()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws_clients: set[web.WebSocketResponse] = set()
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._game_gen_lock = threading.RLock()
        self._game_gen: int = 0
        self._analysis_lock = threading.RLock()
        self._analysis_states: dict[int, State] = {}
        self._analysis_gen: dict[int, int] = {1: 0, 2: 0}

        # Subscribe to engine debug logs and tournament events
        self.engine_manager.add_debug_listener(self._on_debug_log)
        self.tournament_runner.add_event_listener(self._on_tournament_event)

        self.app = self._build_app()

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _is_allowed_origin(self, request: web.Request, origin: str) -> bool:
        raw = origin.strip()
        if not raw or raw.lower() == "null":
            return False
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https"):
            return False
        origin_host = (parsed.hostname or "").strip().lower()
        if not origin_host:
            return False
        allowed_hosts = {"127.0.0.1", "localhost", "::1"}
        bound_host = (self.host or "").strip().strip("[]").lower()
        if bound_host and bound_host not in ("0.0.0.0", "::"):
            allowed_hosts.add(bound_host)
        req_host_header = (request.host or "").strip()
        if req_host_header:
            req_parsed = urlparse(f"http://{req_host_header}")
            if req_parsed.hostname:
                allowed_hosts.add(req_parsed.hostname.lower())
        if origin_host not in allowed_hosts:
            return False
        if self.port > 0 and parsed.port is not None and parsed.port != self.port:
            return False
        return True

    @web.middleware
    async def _origin_check_middleware(
        self, request: web.Request, handler: web.Handler
    ) -> web.StreamResponse:
        origin = request.headers.get("Origin", "").strip()
        if origin:
            is_mutating_api = request.path.startswith("/api/") and request.method.upper() not in (
                "GET",
                "HEAD",
                "OPTIONS",
            )
            is_ws = request.path == "/ws"
            if (is_mutating_api or is_ws) and not self._is_allowed_origin(request, origin):
                logger.warning(
                    "Blocked cross-origin %s %s from Origin=%s",
                    request.method,
                    request.path,
                    origin,
                )
                return web.json_response(
                    {"error": f"Forbidden Origin: {origin}"},
                    status=403,
                )
        return await handler(request)

    def _build_app(self) -> web.Application:
        app = web.Application(
            client_max_size=32 * 1024 * 1024,
            middlewares=[self._origin_check_middleware],
        )
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/index.html", self._handle_index)
        app.router.add_get("/styles.css", self._handle_static_file)
        app.router.add_get("/i18n.js", self._handle_static_file)
        app.router.add_get("/board.js", self._handle_static_file)
        app.router.add_get("/charts.js", self._handle_static_file)
        app.router.add_get("/app.js", self._handle_static_file)

        # WebSocket
        app.router.add_get("/ws", self._handle_ws)

        # Health & Settings
        app.router.add_get("/api/health", self._handle_health)
        app.router.add_get("/api/settings", self._handle_get_settings)
        app.router.add_put("/api/settings", self._handle_put_settings)
        app.router.add_get("/api/overrides", self._handle_get_overrides)
        app.router.add_put("/api/overrides", self._handle_put_overrides)

        # Play & Analyze + Board Editor
        app.router.add_get("/api/state", self._handle_game_state)
        app.router.add_get("/api/game/state", self._handle_game_state)
        app.router.add_post("/api/game/new", self._handle_game_new)
        app.router.add_post("/api/game/move", self._handle_game_move)
        app.router.add_post("/api/game/undo", self._handle_game_undo)
        app.router.add_post("/api/game/resign", self._handle_game_resign)
        app.router.add_post("/api/game/adjudicate", self._handle_game_adjudicate)
        app.router.add_post("/api/game/annotate-move", self._handle_game_annotate_move)
        app.router.add_post("/api/game/hint", self._handle_game_hint)
        app.router.add_post("/api/game/engine-move", self._handle_game_engine_move)
        app.router.add_post("/api/game/export-pgn", self._handle_game_export_pgn)
        app.router.add_post("/api/game/save", self._handle_game_save)
        app.router.add_post("/api/editor/validate", self._handle_editor_validate)

        # Dual-Engine Live Analysis
        app.router.add_post("/api/analysis/start", self._handle_analysis_start)
        app.router.add_post("/api/analysis/stop", self._handle_analysis_stop)
        app.router.add_post("/api/analysis/clear-hash", self._handle_analysis_clear_hash)

        # Engine Manager
        app.router.add_get("/api/engines", self._handle_engines_list)
        app.router.add_post("/api/engines", self._handle_engines_create)
        app.router.add_post("/api/engines/discover", self._handle_engines_discover)
        app.router.add_put("/api/engines/{engine_id}", self._handle_engines_update)
        app.router.add_delete("/api/engines/{engine_id}", self._handle_engines_delete)
        app.router.add_post("/api/engines/{engine_id}/verify", self._handle_engines_verify)
        app.router.add_post("/api/engines/{engine_id}/speedtest", self._handle_engines_speedtest)
        app.router.add_get("/api/engines/{engine_id}/console", self._handle_engines_console)
        app.router.add_post("/api/engines/{engine_id}/raw", self._handle_engines_raw)

        # PGN / PDN Database & Auto-Annotator
        app.router.add_post("/api/pgn/parse", self._handle_pgn_parse)
        app.router.add_get("/api/pgn/local-files", self._handle_pgn_local_files)
        app.router.add_post("/api/pgn/load-local", self._handle_pgn_load_local)
        app.router.add_post("/api/pgn/open", self._handle_pgn_open)
        app.router.add_post("/api/pgn/filter", self._handle_pgn_filter)
        app.router.add_post("/api/pgn/annotate", self._handle_pgn_annotate)

        # Tournaments / Gauntlet / SPRT
        app.router.add_get("/api/tournaments", self._handle_tournaments_list)
        app.router.add_post("/api/tournaments", self._handle_tournaments_create)
        app.router.add_get("/api/tournaments/{tid}", self._handle_tournaments_get)
        app.router.add_post("/api/tournaments/{tid}/stop", self._handle_tournaments_stop)
        app.router.add_post("/api/tournaments/{tid}/resume", self._handle_tournaments_resume)
        app.router.add_get("/api/tournaments/{tid}/export", self._handle_tournaments_export)

        app.on_startup.append(self._on_app_startup)
        app.on_shutdown.append(self._on_app_shutdown)
        return app

    async def _on_app_startup(self, _app: web.Application) -> None:
        self._loop = asyncio.get_running_loop()

    async def _on_app_shutdown(self, _app: web.Application) -> None:
        await self._shutdown_resources()

    async def start(self) -> str:
        """Start listening on `host:port` (resolves ephemeral port when port=0)."""
        self._loop = asyncio.get_running_loop()
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.requested_port)
        await self._site.start()
        if self._site._server and self._site._server.sockets:
            self.port = int(self._site._server.sockets[0].getsockname()[1])
        return self.url

    async def stop(self) -> None:
        """Gracefully stop HTTP server, WebSockets, tournaments, and engine drivers."""
        await self._shutdown_resources()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None

    async def _shutdown_resources(self) -> None:
        # Close active WebSockets
        for ws in list(self._ws_clients):
            try:
                await ws.close()
            except Exception as exc:
                logger.debug("Error closing WebSocket client: %s", exc)
        self._ws_clients.clear()

        # Stop background tournament & engines in worker thread so loop never stalls
        def _cleanup_sync() -> None:
            try:
                self.tournament_runner.close()
            except Exception as exc:
                logger.warning("Error closing tournament runner: %s", exc)
            try:
                self.engine_manager.close()
            except Exception as exc:
                logger.warning("Error closing engine manager: %s", exc)

        await asyncio.to_thread(_cleanup_sync)

    def _bump_game_gen(self) -> int:
        with self._game_gen_lock:
            self._game_gen += 1
            return self._game_gen

    def _stop_play_slots_sync(self) -> None:
        for slot in ("play_black", "play_white"):
            drv = self.engine_manager.get_slot(slot)
            if drv is not None:
                try:
                    drv.stop_search()
                except Exception as exc:
                    logger.debug("Failed stopping %s search: %s", slot, exc)

    # ------------------------------------------------------------------
    # WebSocket Broadcast Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _log_task_exception(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.debug("WebSocket broadcast task failed: %s", exc)

    def _broadcast_threadsafe(self, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or not self._ws_clients:
            return

        def _schedule() -> None:
            if not self._ws_clients:
                return
            task = loop.create_task(self._broadcast(payload))
            task.add_done_callback(self._log_task_exception)

        try:
            loop.call_soon_threadsafe(_schedule)
        except RuntimeError as exc:
            logger.debug("Skipped WS broadcast; event loop closed: %s", exc)

    async def _broadcast(self, payload: dict[str, Any]) -> None:
        if not self._ws_clients:
            return
        raw = json.dumps(payload, ensure_ascii=False)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self._ws_clients):
            if ws.closed:
                dead.append(ws)
                continue
            try:
                await ws.send_str(raw)
            except Exception as exc:
                logger.debug("Dropping unresponsive WS client: %s", exc)
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    def _on_debug_log(self, entry: dict[str, Any]) -> None:
        self._broadcast_threadsafe({"type": "debug_log", **entry})

    def _on_tournament_event(self, event: dict[str, Any]) -> None:
        ev_type = str(event.get("type") or "update")
        tid = event.get("tid") or event.get("tournament_id") or event.get("id")
        if ev_type == "tournament_live_move":
            live_payload = {k: v for k, v in event.items() if k != "type"}
            self._broadcast_threadsafe(
                {
                    "type": "tournament_update",
                    "event": "tournament_live_move",
                    "tid": tid,
                    "live_game": live_payload,
                }
            )
            return

        if tid and ev_type in (
            "tournament_game_finished",
            "tournament_status",
            "tournament_error",
        ):
            try:
                detail = self.tournament_runner.get_tournament(tid)
                norm = _normalize_tournament_payload(detail)
                self._broadcast_threadsafe(
                    {
                        "type": "tournament_update",
                        "event": ev_type,
                        "tid": tid,
                        "tournament": norm,
                    }
                )
                return
            except Exception as exc:
                logger.warning("Failed building tournament update for %s: %s", tid, exc)
        self._broadcast_threadsafe({"type": "tournament_update", "event": event})

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30.0)
        await ws.prepare(request)
        self._ws_clients.add(ws)
        await ws.send_json({"type": "hello", "version": __version__})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if data.get("type") == "ping":
                        await ws.send_json({"type": "pong", "ts": time.time()})
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self._ws_clients.discard(ws)
        return ws

    # ------------------------------------------------------------------
    # Static UI
    # ------------------------------------------------------------------
    async def _handle_index(self, _request: web.Request) -> web.StreamResponse:
        path = UI_DIR / "index.html"
        if not path.is_file():
            return web.Response(status=404, text="ui/index.html not found")
        return web.FileResponse(
            path,
            headers={"Cache-Control": "no-store, must-revalidate"},
        )

    async def _handle_static_file(self, request: web.Request) -> web.StreamResponse:
        name = request.path.lstrip("/")
        if "/" in name or "\\" in name or ".." in name:
            return web.Response(status=400, text="invalid path")
        path = UI_DIR / name
        if not path.is_file():
            return web.Response(status=404, text=f"{name} not found")
        return web.FileResponse(
            path,
            headers={"Cache-Control": "no-store, must-revalidate"},
        )

    # ------------------------------------------------------------------
    # Health, Settings & Overrides
    # ------------------------------------------------------------------
    async def _handle_health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "service": "MakhosArena",
                "version": __version__,
                "engines": len(self.engine_manager.list_engines()),
                "slots": self.engine_manager.slot_status(),
                "ws_clients": len(self._ws_clients),
            }
        )

    async def _handle_get_settings(self, _request: web.Request) -> web.Response:
        s = self.store.load_settings()
        return web.json_response({"settings": _settings_for_ui(s)})

    async def _handle_put_settings(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        patch: dict[str, Any] = {}
        if "ui_theme" in body or "theme" in body:
            patch["theme"] = body.get("theme", body.get("ui_theme"))
        if "board_theme" in body:
            patch["board_theme"] = body["board_theme"]
        if "language" in body:
            patch["language"] = body["language"]
        if "sounds" in body or "sound_enabled" in body:
            patch["sound_enabled"] = body.get("sound_enabled", body.get("sounds"))
        if "show_coords" in body:
            patch["show_coords"] = body["show_coords"]
        if "show_arrows" in body or "show_pv_arrows" in body:
            patch["show_pv_arrows"] = body.get("show_pv_arrows", body.get("show_arrows"))
        if "show_eval_bar" in body:
            patch["show_eval_bar"] = body["show_eval_bar"]
        if "default_rules_profile" in body:
            patch["default_rules_profile"] = body["default_rules_profile"]
        if "default_movetime_ms" in body:
            patch["default_movetime_ms"] = body["default_movetime_ms"]
        if "global_overrides" in body and isinstance(body["global_overrides"], dict):
            patch["global_overrides"] = body["global_overrides"]

        updated = self.store.update_settings(patch)
        return web.json_response({"settings": _settings_for_ui(updated)})

    async def _handle_get_overrides(self, _request: web.Request) -> web.Response:
        s = self.store.load_settings()
        return web.json_response({"overrides": s.global_overrides.to_dict()})

    async def _handle_put_overrides(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        s = self.store.load_settings()
        merged = s.global_overrides.to_dict()
        for key in ("enabled", "hash_mb", "threads", "own_book", "tb_dir", "eval_file", "isa_tier", "rules_profile"):
            if key in body:
                merged[key] = bool(body[key]) if key == "enabled" else body[key]
        updated = self.store.update_settings({"global_overrides": merged})
        await asyncio.to_thread(
            self.engine_manager.apply_global_overrides_to_loaded, updated.global_overrides
        )
        return web.json_response({"overrides": updated.global_overrides.to_dict()})

    # ------------------------------------------------------------------
    # Play & Analyze + Board Editor
    # ------------------------------------------------------------------
    async def _handle_game_state(self, _request: web.Request) -> web.Response:
        return web.json_response(self.game.to_payload())

    async def _handle_game_new(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        rules_profile = str(body.get("rules_profile") or "project")
        fen = (body.get("fen") or "").strip()
        raw_rev = body.get("reversible_plies")
        rev_plies = 0
        if raw_rev is not None and raw_rev != "":
            try:
                rev_plies = max(0, int(raw_rev))
            except (TypeError, ValueError):
                return web.json_response({"error": "reversible_plies must be an integer"}, status=400)
        start_st: State | None = None
        if fen:
            try:
                start_st = parse_pdn_fen(fen, reversible_plies=rev_plies)
            except (PdnError, ValueError) as exc:
                return web.json_response({"error": f"Invalid FEN: {exc}"}, status=400)
        self._bump_game_gen()
        await asyncio.to_thread(self._stop_play_slots_sync)
        self.game.reset(
            rules_profile=rules_profile,
            start_state=start_st,
            black_name=str(body.get("black_name") or "Human"),
            white_name=str(body.get("white_name") or "Human"),
        )
        return web.json_response(self.game.to_payload())

    async def _handle_game_move(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        with self.game.lock:
            cur = self.game.current
            mv: Move | None = None
            try:
                if body.get("path"):
                    mv = resolve_move_by_path(cur, [int(x) for x in body["path"]])
                if mv is None and body.get("notation"):
                    mv = resolve_move_by_notation(cur, str(body["notation"]))
            except (ValueError, TypeError) as exc:
                return web.json_response({"error": str(exc)}, status=400)
            if mv is None:
                return web.json_response({"error": "Illegal or unrecognized move"}, status=400)
            try:
                self.game.apply(
                    mv,
                    comment=str(body.get("comment") or ""),
                    nag=str(body.get("nag") or ""),
                )
            except Exception as exc:
                return web.json_response({"error": str(exc)}, status=400)
            self._bump_game_gen()
            payload = self.game.to_payload()
        payload["played_move"] = _move_to_dict(mv)
        return web.json_response(payload)

    async def _handle_game_undo(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        try:
            steps = int(body.get("steps") or 1)
        except (TypeError, ValueError):
            return web.json_response({"error": "steps must be an integer"}, status=400)
        self._bump_game_gen()
        await asyncio.to_thread(self._stop_play_slots_sync)
        self.game.undo(steps)
        return web.json_response(self.game.to_payload())

    async def _handle_game_resign(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        self._bump_game_gen()
        await asyncio.to_thread(self._stop_play_slots_sync)
        with self.game.lock:
            side = str(body.get("side") or _turn_str(self.game.current.turn)).lower()
            self.game.forced_result = "0-1" if side in ("black", "b") else "1-0"
            self.game.forced_reason = "resignation"
        return web.json_response(self.game.to_payload())

    async def _handle_game_adjudicate(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        res = str(body.get("result") or "1/2-1/2")
        if res not in ("1-0", "0-1", "1/2-1/2"):
            return web.json_response({"error": "Invalid adjudication result"}, status=400)
        self._bump_game_gen()
        await asyncio.to_thread(self._stop_play_slots_sync)
        with self.game.lock:
            self.game.forced_result = res
            self.game.forced_reason = str(body.get("reason") or "adjudicated")
        return web.json_response(self.game.to_payload())

    async def _handle_game_annotate_move(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        try:
            ply = int(body.get("ply"))
        except (TypeError, ValueError):
            return web.json_response({"error": "ply must be a 1-based integer"}, status=400)
        with self.game.lock:
            if ply < 1 or ply > len(self.game.moves):
                return web.json_response({"error": f"Invalid ply {ply}"}, status=400)
            if "comment" in body:
                self.game.set_move_comment(ply, str(body.get("comment") or ""))
            if "nag" in body:
                self.game.set_move_nag(ply, str(body.get("nag") or ""))
            payload = self.game.to_payload()
        return web.json_response(payload)

    async def _handle_game_hint(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        engine_id = str(body.get("engine_id") or "").strip()
        if not engine_id:
            return web.json_response({"error": "engine_id is required"}, status=400)
        fen = (body.get("fen") or "").strip()
        if fen:
            try:
                st = parse_pdn_fen(fen)
            except (PdnError, ValueError) as exc:
                return web.json_response({"error": f"Invalid FEN: {exc}"}, status=400)
            history: list[Move] = []
            start_st: State | None = None
            rules_profile = str(body.get("rules_profile") or self.game.rules_profile)
        else:
            with self.game.lock:
                st = self.game.current
                history = list(self.game.moves)
                start_st = self.game.start_state
                rules_profile = str(body.get("rules_profile") or self.game.rules_profile)
        try:
            movetime_ms = max(20, int(body.get("movetime_ms") or 250))
        except (TypeError, ValueError):
            return web.json_response({"error": "movetime_ms must be an integer"}, status=400)

        def _run_hint() -> dict[str, Any]:
            drv = self.engine_manager.load_slot("play_hint", engine_id)
            tc = TimeControl(mode="movetime", movetime_ms=movetime_ms)
            sr = drv.go(st, history, tc, rules_profile=rules_profile, start_state=start_st)
            cp, score_text = _format_score_text(sr.info)
            eval_fm = cp if (cp is not None and st.turn == BLACK) else (-cp if cp is not None else None)
            score_text_fm = _format_score_text_first_mover(sr.info, st.turn)
            return {
                "bestmove": sr.move.notation,
                "notation": sr.move.notation,
                "path": list(sr.move.path),
                "score_cp": cp,
                "eval_first_mover_cp": eval_fm,
                "score_text": score_text,
                "score_text_first_mover": score_text_fm,
                "depth": sr.info.depth,
                "nodes": sr.info.nodes,
                "nps": sr.info.nps,
                "pv": list(sr.info.pv_moves),
            }

        try:
            res = await asyncio.to_thread(_run_hint)
            return web.json_response(res)
        except Exception as exc:
            logger.warning("Hint search failed for %s: %s", engine_id, exc)
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_game_engine_move(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        engine_id = str(body.get("engine_id") or "").strip()
        if not engine_id:
            return web.json_response({"error": "engine_id is required"}, status=400)

        with self.game.lock:
            cur = self.game.current
            rep = self.game.repetition_counts[cur.position_key]
            st_out = outcome(cur, repetition_count=rep, rules=self.game.rules)
            if self.game.forced_result is not None or st_out.terminal:
                return web.json_response({"error": "Game is already finished"}, status=400)
            history = list(self.game.moves)
            start_st = self.game.start_state
            rules_profile = str(body.get("rules_profile") or self.game.rules_profile)
            slot = "play_black" if cur.turn == BLACK else "play_white"
            with self._game_gen_lock:
                req_gen = self._game_gen

        try:
            if "depth" in body and body["depth"]:
                tc = TimeControl(mode="depth", depth=int(body["depth"]))
            elif "btime_ms" in body or "wtime_ms" in body:
                tc = TimeControl(
                    mode="fischer",
                    btime_ms=max(50, int(body.get("btime_ms") or 30000)),
                    wtime_ms=max(50, int(body.get("wtime_ms") or 30000)),
                    binc_ms=max(0, int(body.get("binc_ms") or 0)),
                    winc_ms=max(0, int(body.get("winc_ms") or 0)),
                )
            else:
                tc = TimeControl(mode="movetime", movetime_ms=max(20, int(body.get("movetime_ms") or 300)))
        except (TypeError, ValueError) as exc:
            return web.json_response({"error": f"Invalid time control: {exc}"}, status=400)

        def _search() -> Any:
            drv = self.engine_manager.load_slot(slot, engine_id)
            if len(history) == 0:
                drv.new_game(rules_profile)
            return drv.go(cur, history, tc, rules_profile=rules_profile, start_state=start_st)

        try:
            sr = await asyncio.to_thread(_search)
        except Exception as exc:
            logger.warning("Engine move search failed for %s: %s", engine_id, exc)
            return web.json_response({"error": str(exc)}, status=500)

        cp, score_text = _format_score_text(sr.info)
        eval_fm = cp if (cp is not None and cur.turn == BLACK) else (-cp if cp is not None else None)
        score_text_fm = _format_score_text_first_mover(sr.info, cur.turn)

        with self.game.lock:
            with self._game_gen_lock:
                if self._game_gen != req_gen:
                    return web.json_response(
                        {"stale": True, "error": "Game state changed during engine search", **self.game.to_payload()},
                        status=409,
                    )
            try:
                self.game.apply(
                    sr.move,
                    eval_cp=eval_fm,
                    depth=sr.info.depth,
                    time_ms=int(round(sr.elapsed_ms)),
                )
            except Exception as exc:
                return web.json_response({"error": str(exc)}, status=409)
            self._bump_game_gen()
            payload = self.game.to_payload()

        payload["played_move"] = _move_to_dict(sr.move)
        payload["eval_cp"] = eval_fm
        payload["score_text"] = score_text
        payload["score_text_first_mover"] = score_text_fm
        payload["depth"] = sr.info.depth
        payload["nodes"] = sr.info.nodes
        payload["nps"] = sr.info.nps
        return web.json_response(payload)

    def _build_current_pdn_text(self, body: dict[str, Any]) -> str:
        return self.game.export_pdn(
            black_name=body.get("black_name") or None,
            white_name=body.get("white_name") or None,
            comments=body.get("comments"),
            nags=body.get("nags"),
            include_comments=True,
        )

    async def _handle_game_export_pgn(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        try:
            pgn = self._build_current_pdn_text(body)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"pgn": pgn})

    async def _handle_game_save(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        try:
            pgn = self._build_current_pdn_text(body)
            out_dir = self.saved_games_dir
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            out_path = out_dir / f"game_{stamp}.pgn"
            out_path.write_text(pgn, encoding="utf-8")
            return web.json_response({"saved": True, "path": str(out_path), "pgn": pgn})
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_editor_validate(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        raw_board = body.get("board")
        if not isinstance(raw_board, list) or len(raw_board) != 32:
            return web.json_response({"valid": False, "error": "board must be length 32"}, status=400)
        turn = _turn_int(body.get("turn", "black"))
        try:
            rev = max(0, int(body.get("reversible_plies") or 0))
            board = tuple(int(x) for x in raw_board)
            st = State(board=board, turn=turn, reversible_plies=rev, ply=0)
            fen = format_position(st)
            moves = legal_moves(st)
            counts = piece_counts(st)
            has_black = (counts["black_men"] + counts["black_kings"]) > 0
            has_red = (counts["red_men"] + counts["red_kings"]) > 0
            if not (has_black and has_red):
                valid = False
                err = "Both sides need at least 1 piece"
            elif len(moves) == 0:
                valid = False
                err = "Side to move has no legal moves"
            else:
                valid = True
                err = ""
            return web.json_response(
                {
                    "valid": valid,
                    "error": err,
                    "fen": fen,
                    "reversible_plies": st.reversible_plies,
                    "legal_count": len(moves),
                    "piece_counts": counts,
                }
            )
        except Exception as exc:
            return web.json_response({"valid": False, "error": str(exc)}, status=400)

    # ------------------------------------------------------------------
    # Dual-Engine Live Analysis (Slots 1 & 2)
    # ------------------------------------------------------------------
    async def _handle_analysis_start(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        try:
            slot_num = int(body.get("slot") or 1)
            multipv = max(1, min(6, int(body.get("multipv") or 1)))
        except (TypeError, ValueError):
            return web.json_response({"error": "slot and multipv must be integers"}, status=400)
        if slot_num not in (1, 2):
            return web.json_response({"error": "slot must be 1 or 2"}, status=400)
        engine_id = str(body.get("engine_id") or "").strip()
        if not engine_id:
            return web.json_response({"error": "engine_id is required"}, status=400)
        rules_profile = str(body.get("rules_profile") or self.game.rules_profile)
        fen = (body.get("fen") or "").strip()
        raw_ply = body.get("ply")

        history: list[Move] = []
        start_st: State | None = None
        if not fen:
            with self.game.lock:
                st = self.game.current
                history = list(self.game.moves)
                start_st = self.game.start_state
        else:
            try:
                parsed_st = parse_pdn_fen(fen)
            except (PdnError, ValueError) as exc:
                return web.json_response({"error": f"Invalid FEN: {exc}"}, status=400)
            st = parsed_st
            with self.game.lock:
                matched_idx: int | None = None
                if raw_ply is not None:
                    try:
                        ply_idx = int(raw_ply)
                        if 0 <= ply_idx < len(self.game.states):
                            cand = self.game.states[ply_idx]
                            if cand.board == parsed_st.board and cand.turn == parsed_st.turn:
                                matched_idx = ply_idx
                    except (TypeError, ValueError):
                        matched_idx = None
                if matched_idx is None:
                    for idx in range(len(self.game.states) - 1, -1, -1):
                        cand = self.game.states[idx]
                        if cand.board == parsed_st.board and cand.turn == parsed_st.turn:
                            matched_idx = idx
                            break
                if matched_idx is not None:
                    st = self.game.states[matched_idx]
                    history = list(self.game.moves[:matched_idx])
                    start_st = self.game.start_state

        slot_name = f"engine{slot_num}"

        with self._analysis_lock:
            self._analysis_gen[slot_num] = self._analysis_gen.get(slot_num, 0) + 1
            req_gen = self._analysis_gen[slot_num]
            self._analysis_states[slot_num] = st

        def _on_info(info: EngineInfo) -> None:
            with self._analysis_lock:
                if self._analysis_gen.get(slot_num) != req_gen:
                    return
            cp, score_text = _format_score_text(info)
            eval_fm = (
                cp
                if (cp is not None and st.turn == BLACK)
                else (-cp if cp is not None else None)
            )
            score_text_fm = _format_score_text_first_mover(info, st.turn)
            pv_first_path: list[int] | None = None
            if info.pv_moves:
                try:
                    mv = resolve_move_by_notation(st, info.pv_moves[0])
                    if mv is not None:
                        pv_first_path = list(mv.path)
                except Exception as exc:
                    logger.debug("Failed resolving PV first move %r: %s", info.pv_moves[0], exc)
            self._broadcast_threadsafe(
                {
                    "type": "analysis_info",
                    "slot": slot_num,
                    "engine_id": engine_id,
                    "turn": _turn_str(st.turn),
                    "depth": info.depth,
                    "seldepth": info.seldepth,
                    "multipv": info.multipv or 1,
                    "score_cp": cp,
                    "eval_first_mover_cp": eval_fm,
                    "score_text": score_text,
                    "score_text_first_mover": score_text_fm,
                    "nodes": info.nodes,
                    "nps": info.nps,
                    "time_ms": info.time_ms,
                    "pv": list(info.pv_moves),
                    "pv_first_path": pv_first_path,
                }
            )

        def _start_sync() -> None:
            self.engine_manager.load_slot(slot_name, engine_id)
            with self._analysis_lock:
                if self._analysis_gen.get(slot_num) != req_gen:
                    return
            self.engine_manager.start_analysis(
                slot_name,
                st,
                history,
                multipv=multipv,
                on_info=_on_info,
                rules_profile=rules_profile,
                start_state=start_st,
            )

        try:
            await asyncio.to_thread(_start_sync)
            return web.json_response({"started": True, "slot": slot_num, "engine_id": engine_id})
        except Exception as exc:
            logger.warning("Failed starting analysis on slot %s (%s): %s", slot_num, engine_id, exc)
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_analysis_stop(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        slot = body.get("slot")
        slot_name = f"engine{int(slot)}" if slot in (1, 2, "1", "2") else None
        with self._analysis_lock:
            if slot in (1, 2, "1", "2"):
                s_num = int(slot)
                self._analysis_gen[s_num] = self._analysis_gen.get(s_num, 0) + 1
            else:
                for s_num in (1, 2):
                    self._analysis_gen[s_num] = self._analysis_gen.get(s_num, 0) + 1
        await asyncio.to_thread(self.engine_manager.stop_analysis, slot_name)
        return web.json_response({"stopped": True, "slot": slot})

    async def _handle_analysis_clear_hash(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        slot = body.get("slot")
        slot_name = f"engine{int(slot)}" if slot in (1, 2, "1", "2") else "engine1"

        def _clear() -> bool:
            drv = self.engine_manager.get_slot(slot_name)
            if drv is None:
                return False
            drv.clear_hash()
            return True

        cleared = await asyncio.to_thread(_clear)
        return web.json_response({"cleared": cleared, "slot": slot_name})

    # ------------------------------------------------------------------
    # Universal Engine Manager
    # ------------------------------------------------------------------
    async def _handle_engines_list(self, _request: web.Request) -> web.Response:
        engines = [_engine_config_for_ui(e) for e in self.engine_manager.list_engines()]
        return web.json_response({"engines": engines})

    async def _handle_engines_create(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        raw_cmd = body.get("command")
        args = body.get("args") or []
        if isinstance(raw_cmd, str):
            cmd_list = [raw_cmd] + [str(a) for a in args] if raw_cmd.strip() else []
        elif isinstance(raw_cmd, list):
            cmd_list = [str(x) for x in raw_cmd]
        else:
            cmd_list = []

        payload = dict(body)
        payload["command"] = cmd_list
        if "cwd" in body and "working_dir" not in body:
            payload["working_dir"] = body["cwd"]
        if str(payload.get("protocol", "")).lower() == "adapter" and not payload.get("adapter_path") and cmd_list:
            payload["adapter_path"] = cmd_list[0]

        try:
            cfg = self.engine_manager.register_engine(payload)
            return web.json_response({"engine": _engine_config_for_ui(cfg)}, status=201)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_engines_update(self, request: web.Request) -> web.Response:
        engine_id = request.match_info["engine_id"]
        body = await _read_json(request)
        prev_cfg = self.engine_manager.get_engine(engine_id)
        if prev_cfg is None:
            return web.json_response({"error": f"Unknown engine_id: {engine_id!r}"}, status=404)
        patch = dict(body)
        replace_opts = bool(patch.pop("replace_options", False))
        if "cwd" in patch and "working_dir" not in patch:
            patch["working_dir"] = patch["cwd"]
        if isinstance(patch.get("command"), str):
            args = patch.get("args") or []
            patch["command"] = [patch["command"]] + [str(a) for a in args]
        try:
            try:
                cfg = self.engine_manager.update_engine(
                    engine_id, patch, replace_options=replace_opts
                )
            except TypeError:
                if replace_opts and isinstance(patch.get("options"), dict):
                    merged_dict = prev_cfg.to_dict()
                    for k, v in patch.items():
                        if k == "id":
                            continue
                        if k in ("adapter_kwargs", "env", "metadata") and isinstance(v, dict):
                            sub = dict(merged_dict.get(k) or {})
                            sub.update(v)
                            merged_dict[k] = sub
                        else:
                            merged_dict[k] = v
                    cfg = self.engine_manager.register_engine(merged_dict)
                else:
                    cfg = self.engine_manager.update_engine(engine_id, patch)
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

        prev_d = prev_cfg.to_dict()
        new_d = cfg.to_dict()
        structural_changed = any(prev_d.get(f) != new_d.get(f) for f in _STRUCTURAL_ENGINE_FIELDS)
        if structural_changed:
            await asyncio.to_thread(self.engine_manager.reload_slots_for_engine, engine_id)
        elif "options" in patch and isinstance(patch["options"], dict):
            await asyncio.to_thread(
                self.engine_manager.apply_options_to_loaded_engine, engine_id, cfg.options
            )

        return web.json_response({"engine": _engine_config_for_ui(cfg)})

    async def _handle_engines_delete(self, request: web.Request) -> web.Response:
        engine_id = request.match_info["engine_id"]
        deleted = self.engine_manager.delete_engine(engine_id)
        if not deleted:
            return web.json_response({"error": "Engine not found"}, status=404)
        return web.json_response({"deleted": True, "id": engine_id})

    async def _handle_engines_discover(self, request: web.Request) -> web.Response:
        body = await _read_json(request, allow_empty=True)
        discovered = await asyncio.to_thread(
            self.engine_manager.auto_discover,
            save=bool(body.get("save", True)),
            freed_root=body.get("freed_root"),
            gauntlet_root=body.get("gauntlet_root"),
        )
        return web.json_response(
            {
                "discovered": [_engine_config_for_ui(e) for e in discovered],
                "engines": [_engine_config_for_ui(e) for e in self.engine_manager.list_engines()],
            }
        )

    async def _handle_engines_verify(self, request: web.Request) -> web.Response:
        engine_id = request.match_info["engine_id"]
        body = await _read_json(request, allow_empty=True)
        movetime_ms = max(20, int(body.get("movetime_ms") or 80))
        try:
            res = await asyncio.to_thread(
                self.engine_manager.probe_and_verify,
                engine_id,
                movetime_ms=movetime_ms,
            )
            passed_cnt = sum(1 for c in res.get("checks", []) if c.get("passed"))
            total_cnt = len(res.get("checks", []))
            res["ok"] = bool(res.get("verified"))
            res["summary"] = f"{passed_cnt}/{total_cnt} checks passed ({res.get('elapsed_ms', 0)} ms)"
            return web.json_response(res)
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=500)

    async def _handle_engines_speedtest(self, request: web.Request) -> web.Response:
        engine_id = request.match_info["engine_id"]
        body = await _read_json(request, allow_empty=True)
        movetime_ms = max(100, int(body.get("movetime_ms") or 300))
        try:
            res = await asyncio.to_thread(
                self.engine_manager.run_speedtest,
                engine_id,
                movetime_ms=movetime_ms,
            )
            eng = res.get("engine") or {}
            res.setdefault("nps", eng.get("nps", 0))
            res.setdefault("depth", eng.get("depth", 0))
            res.setdefault("nodes", eng.get("nodes", 0))
            res.setdefault("elapsed_ms", eng.get("elapsed_ms", 0))
            return web.json_response(res)
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=500)

    async def _handle_engines_console(self, request: web.Request) -> web.Response:
        engine_id = request.match_info["engine_id"]
        try:
            limit = max(1, min(2000, int(request.query.get("limit", "200"))))
        except ValueError:
            limit = 200
        logs: list[dict[str, Any]] = []
        for slot, meta in self.engine_manager.slot_status().items():
            if (meta.get("id") or meta.get("engine_id")) == engine_id:
                logs.extend(self.engine_manager.debug_log(slot, limit=limit))
        logs.sort(key=lambda e: (e.get("seq", -1), e.get("ts", 0.0)))
        return web.json_response({"engine_id": engine_id, "logs": logs[-limit:]})

    async def _handle_engines_raw(self, request: web.Request) -> web.Response:
        engine_id = request.match_info["engine_id"]
        body = await _read_json(request)
        cmd = str(body.get("command") or "").strip()
        if not cmd:
            return web.json_response({"error": "command is required"}, status=400)

        def _send() -> list[str]:
            # Reuse an active slot for this engine or load into a non-colliding console slot
            slots = self.engine_manager.slot_status()
            target_slot = None
            for slot, meta in slots.items():
                if (meta.get("id") or meta.get("engine_id")) == engine_id:
                    target_slot = slot
                    break
            if target_slot is None:
                target_slot = "engine1" if "engine1" not in slots else "console"
                self.engine_manager.load_slot(target_slot, engine_id)
            before_logs = self.engine_manager.debug_log(target_slot, limit=500)
            has_seq = bool(before_logs) and ("seq" in before_logs[-1])
            last_seq = int(before_logs[-1]["seq"]) if has_seq else -1
            before_len = len(before_logs)
            self.engine_manager.send_raw(target_slot, cmd)
            time.sleep(0.08)
            after_logs = self.engine_manager.debug_log(target_slot, limit=500)
            if after_logs and "seq" in after_logs[-1]:
                new_entries = [e for e in after_logs if int(e.get("seq", -1)) > last_seq]
            else:
                new_entries = after_logs[before_len:]
            return [e["line"] for e in new_entries if e.get("direction") in ("in", "rx")]

        try:
            lines = await asyncio.to_thread(_send)
            return web.json_response({"ok": True, "lines": lines})
        except Exception as exc:
            logger.warning("Raw command failed for %s: %s", engine_id, exc)
            return web.json_response({"error": str(exc)}, status=400)

    # ------------------------------------------------------------------
    # PGN / PDN Multi-Game Database & Auto-Annotator
    # ------------------------------------------------------------------
    def _build_pgn_response(self, pgn_text: str, *, fast_index: bool = False) -> dict[str, Any]:
        if fast_index:
            indexed = index_pdn_games(pgn_text)
            summary = summarize_pdn_match(indexed)
            games_out = [
                {
                    "index": idx,
                    "event": g.event,
                    "round": g.round,
                    "black": g.black,
                    "white": g.white,
                    "result": g.result,
                    "plies": g.plies,
                    "opening": g.opening,
                    "termination": g.termination,
                    "rules_profile": g.rules_profile,
                }
                for idx, g in enumerate(indexed)
            ]
        else:
            parsed = parse_pdn_games(pgn_text)
            summary = summarize_pdn_match(parsed)
            games_out = [
                {
                    "index": idx,
                    "event": g.event,
                    "round": g.round,
                    "black": g.black,
                    "white": g.white,
                    "result": g.result,
                    "plies": g.plies,
                    "opening": g.opening,
                    "termination": g.termination,
                    "rules_profile": g.rules_profile,
                    "pgn": format_pdn_game(g, include_comments=True),
                }
                for idx, g in enumerate(parsed)
            ]

        # Attach `standings` alias with `player` key for UI scoreboard banner
        standings = [
            {**p, "player": p["name"]} for p in summary.get("players", [])
        ]
        summary["standings"] = standings
        return {
            "count": len(games_out),
            "games": games_out,
            "summary": summary,
        }

    async def _handle_pgn_parse(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        pgn_text = str(body.get("pgn") or body.get("text") or "")
        fast_index = bool(body.get("fast_index", False))
        if not pgn_text.strip():
            return web.json_response({"error": "Empty PGN text"}, status=400)
        try:
            res = await asyncio.to_thread(self._build_pgn_response, pgn_text, fast_index=fast_index)
            return web.json_response(res)
        except PdnError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_pgn_local_files(self, _request: web.Request) -> web.Response:
        extra_dirs = [self.saved_games_dir, self.tournaments_dir]
        raw_files = discover_local_pgn_files(extra_dirs=extra_dirs)
        files = [
            {
                "name": f["name"],
                "label": f"{f['folder']} / {f['name']}",
                "path": f["path"],
                "size_bytes": f["size_bytes"],
                "size_kb": round(f["size_bytes"] / 1024.0, 1),
            }
            for f in raw_files
        ]
        return web.json_response({"files": files})

    def _allowed_pgn_roots(self) -> list[Path]:
        roots: list[Path] = [
            self.saved_games_dir.resolve(),
            self.tournaments_dir.resolve(),
            (APP_ROOT / "data" / "saved_games").resolve(),
            (APP_ROOT / "pgn").resolve(),
        ]
        env_pgn = os.environ.get("MAKHOS_PGN_DIRS", "").strip()
        if env_pgn:
            for item in env_pgn.split(os.pathsep):
                if item.strip():
                    try:
                        roots.append(Path(item.strip()).resolve())
                    except OSError as exc:
                        logger.debug("Skipping invalid MAKHOS_PGN_DIRS entry %r: %s", item, exc)
        extra_dirs = [self.saved_games_dir, self.tournaments_dir]
        for entry in discover_local_pgn_files(extra_dirs=extra_dirs):
            try:
                roots.append(Path(entry["path"]).resolve().parent)
            except OSError as exc:
                logger.debug("Skipping unresolvable PGN entry %r: %s", entry.get("path"), exc)
        deduped: list[Path] = []
        seen: set[str] = set()
        for r in roots:
            key = str(r).lower()
            if key not in seen:
                seen.add(key)
                deduped.append(r)
        return deduped

    async def _handle_pgn_load_local(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        raw_path = str(body.get("path") or "").strip()
        if not raw_path:
            return web.json_response({"error": "path is required"}, status=400)
        try:
            p = Path(raw_path).resolve()
        except (OSError, ValueError) as exc:
            return web.json_response({"error": f"Invalid path: {exc}"}, status=400)

        allowed_roots = self._allowed_pgn_roots()
        if not any(p.is_relative_to(root) for root in allowed_roots):
            logger.warning("Blocked local PGN load outside allowed directories: %s", p)
            return web.json_response(
                {"error": "Access denied: path is outside allowed PGN directories"},
                status=403,
            )

        if not p.is_file() or p.suffix.lower() not in (".pgn", ".pdn", ".txt"):
            return web.json_response({"error": f"PGN file not found: {raw_path}"}, status=404)
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
            res = await asyncio.to_thread(self._build_pgn_response, text, fast_index=False)
            res["pgn"] = text
            res["path"] = str(p)
            return web.json_response(res)
        except PdnError as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_pgn_open(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        pgn_text = str(body.get("pgn") or "")
        try:
            index = int(body.get("index") or 0)
        except (TypeError, ValueError):
            return web.json_response({"error": "index must be an integer"}, status=400)
        try:
            game = await asyncio.to_thread(parse_pdn_game_at, pgn_text, index)
            self._bump_game_gen()
            await asyncio.to_thread(self._stop_play_slots_sync)
            self.game.load_pdn_game(game)
            return web.json_response(self.game.to_payload())
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_pgn_filter(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        pgn_text = str(body.get("pgn") or "")
        try:
            indexed = index_pdn_games(pgn_text)
            matched = filter_pdn_games(
                indexed,
                player=body.get("player"),
                black=body.get("black"),
                white=body.get("white"),
                event=body.get("event"),
                result=body.get("result"),
                rules_profile=body.get("rules_profile"),
                opening=body.get("opening"),
                termination=body.get("termination"),
                query=body.get("query"),
            )
            summary = summarize_pdn_match(matched)
            summary["standings"] = [{**p, "player": p["name"]} for p in summary.get("players", [])]
            return web.json_response(
                {
                    "count": len(matched),
                    "games": [g.to_dict() for g in matched],
                    "summary": summary,
                }
            )
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_pgn_annotate(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        pgn_text = str(body.get("pgn") or "")
        index = int(body.get("index") or 0)
        engine_id = str(body.get("engine_id") or "").strip()
        movetime_ms = max(20, int(body.get("movetime_ms") or 80))
        if not engine_id:
            return web.json_response({"error": "engine_id is required"}, status=400)

        def _run_annotate() -> dict[str, Any]:
            game = parse_pdn_game_at(pgn_text, index)
            drv = self.engine_manager.spawn_driver(engine_id, slot="annotator", use_global_overrides=True)
            try:
                drv.start()
                drv.new_game(game.rules_profile)
                review = annotate_game(
                    game,
                    drv,
                    movetime_ms=movetime_ms,
                    on_progress=lambda ply, total: self._broadcast_threadsafe(
                        {"type": "annotate_progress", "ply": ply, "total": total}
                    ),
                )
            finally:
                drv.close()

            eval_map = {r.ply: r.eval_black_cp for r in review.plies}
            self._bump_game_gen()
            self._stop_play_slots_sync()
            self.game.load_pdn_game(review.annotated_game, evals=eval_map)
            payload = self.game.to_payload()
            bs = review.black_summary
            rs = review.red_summary
            payload["review"] = review.to_dict()
            payload["accuracy_summary"] = (
                f"Black Acc: {bs.get('accuracy_pct', 0):.1f}% (ACPL {bs.get('acpl', 0):.1f}) | "
                f"Red Acc: {rs.get('accuracy_pct', 0):.1f}% (ACPL {rs.get('acpl', 0):.1f}) | "
                f"Turning points: {list(review.turning_points)}"
            )
            return payload

        try:
            res = await asyncio.to_thread(_run_annotate)
            return web.json_response(res)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    # ------------------------------------------------------------------
    # Concurrent Tournament / Gauntlet / SPRT Studio
    # ------------------------------------------------------------------
    async def _handle_tournaments_list(self, _request: web.Request) -> web.Response:
        raw_list = self.tournament_runner.list_tournaments()
        items = []
        for item in raw_list:
            items.append(
                {
                    "id": item.get("id", ""),
                    "name": item.get("title") or item.get("id", ""),
                    "format": item.get("format", "gauntlet"),
                    "status": item.get("status", "created"),
                    "completed_games": item.get("completed_games", 0),
                    "total_games": item.get("total_games", 0),
                    "created_utc": item.get("created_utc", ""),
                }
            )
        return web.json_response({"tournaments": items})

    async def _handle_tournaments_create(self, request: web.Request) -> web.Response:
        body = await _read_json(request)
        opening_mode = str(body.get("opening_mode") or "balanced_2ply")
        if opening_mode == "startpos":
            opening_plies = 0
            include_startpos = True
        elif opening_mode == "balanced_4ply":
            opening_plies = 4
            include_startpos = False
        else:
            opening_plies = int(body.get("opening_plies", 2))
            include_startpos = bool(body.get("include_startpos", True))

        adj_flag = body.get("adjudicate")
        if isinstance(adj_flag, dict):
            adjudication = AdjudicationConfig.from_dict(adj_flag)
        elif adj_flag:
            adjudication = AdjudicationConfig(resign_enabled=True, draw_enabled=True)
        else:
            adjudication = AdjudicationConfig()

        tc_raw = body.get("time_control")
        if isinstance(tc_raw, dict):
            tc = TimeControl.from_dict(tc_raw)
        else:
            tc = TimeControl(mode="movetime", movetime_ms=max(20, int(body.get("movetime_ms") or 100)))

        spec_dict = {
            "title": body.get("title") or body.get("name") or "MakhosArena Tournament",
            "format": body.get("format") or "gauntlet",
            "engine_ids": body.get("engine_ids") or [],
            "anchor_engine_id": body.get("anchor_engine_id") or body.get("hero_engine_id") or "",
            "pairs_per_matchup": int(body.get("pairs_per_matchup") or body.get("pairs") or 2),
            "workers": int(body.get("workers") or 1),
            "rules_profile": body.get("rules_profile") or "project",
            "time_control": tc.to_dict(),
            "opening_plies": opening_plies,
            "opening_seed": int(body.get("opening_seed") or 20261215),
            "include_startpos": include_startpos,
            "openings_text": body.get("openings_text") or "",
            "use_global_overrides": bool(body.get("use_global_overrides", True)),
            "adjudication": adjudication.to_dict(),
            "sprt": SprtConfig.from_dict(body.get("sprt")).to_dict(),
        }
        auto_start = bool(body.get("auto_start", True))

        try:
            spec = TournamentSpec.from_dict(spec_dict)
            created = self.tournament_runner.create_tournament(spec)
            tid = created["meta"]["id"]
            if auto_start:
                self.tournament_runner.start(tid)
            detail = self.tournament_runner.get_tournament(tid)
            return web.json_response(_normalize_tournament_payload(detail), status=201)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_tournaments_get(self, request: web.Request) -> web.Response:
        tid = request.match_info["tid"]
        try:
            detail = self.tournament_runner.get_tournament(tid)
            return web.json_response(_normalize_tournament_payload(detail))
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)

    async def _handle_tournaments_stop(self, request: web.Request) -> web.Response:
        tid = request.match_info["tid"]
        try:
            self.tournament_runner.get_tournament(tid)
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)

        def _stop_if_matching() -> None:
            runner = self.tournament_runner
            lock = getattr(runner, "_lock", None)
            if lock is not None:
                with lock:
                    is_active = getattr(runner, "_active_tid", None) == tid
            else:
                is_active = getattr(runner, "_active_tid", None) == tid
            if not is_active:
                return
            try:
                runner.stop(tid=tid)
            except TypeError:
                runner.stop()

        await asyncio.to_thread(_stop_if_matching)
        try:
            detail = self.tournament_runner.get_tournament(tid)
            return web.json_response(_normalize_tournament_payload(detail))
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)

    async def _handle_tournaments_resume(self, request: web.Request) -> web.Response:
        tid = request.match_info["tid"]
        try:
            self.tournament_runner.resume(tid)
            detail = self.tournament_runner.get_tournament(tid)
            return web.json_response(_normalize_tournament_payload(detail))
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def _handle_tournaments_export(self, request: web.Request) -> web.Response:
        tid = request.match_info["tid"]
        fmt = request.query.get("fmt", "pgn").lower().strip()
        mime_map = {
            "pgn": "text/plain; charset=utf-8",
            "md": "text/markdown; charset=utf-8",
            "html": "text/html; charset=utf-8",
            "csv": "text/csv; charset=utf-8",
        }
        try:
            filename, content = await asyncio.to_thread(
                self.tournament_runner.get_export_content, tid, fmt
            )
            return web.Response(
                text=content,
                content_type=mime_map.get(fmt, "text/plain").split(";")[0],
                charset="utf-8",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)


async def _read_json(request: web.Request, *, allow_empty: bool = False) -> dict[str, Any]:
    raw = await request.text()
    if not raw.strip():
        if allow_empty:
            return {}
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise web.HTTPBadRequest(
            text=json.dumps({"error": "Invalid JSON"}),
            content_type="application/json",
        ) from exc
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(
            text=json.dumps({"error": "JSON body must be an object"}),
            content_type="application/json",
        )
    return data
