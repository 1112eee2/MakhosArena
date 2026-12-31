"""Thread-safe Qt6 <-> Python backend bridge (`ArenaController`) for MakhosArena.

Runs a dedicated background ``asyncio`` event loop thread for all engine
subprocesses, dual/multi-slot live analysis, hints, engine-vs-engine Demo mode,
auto-annotation, and concurrent Tournament/Gauntlet/SPRT execution so the Qt6
GUI thread never blocks.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import inspect
import logging
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from ..analysis import annotate_game
from ..config import APP_ROOT, ArenaSettings, ConfigStore, EngineConfig, GlobalOverrides
from ..core import (
    BLACK,
    RED,
    State,
    format_position,
    parse_position,
    resolve_move_by_notation,
)
from ..engines import EngineInfo, EngineManager, TimeControl
from ..pdn import index_pdn_games, parse_pdn_fen, parse_pdn_game_at
from ..presets import discover_bundled_engines
from ..session import LiveGameSession, format_score_text, turn_int
from ..tournament import TournamentRunner, TournamentSpec, TournamentStore
from ..tournament.payload import normalize_tournament_payload as _normalize_tournament_payload

logger = logging.getLogger(__name__)


def _parse_fen_state(fen: str, *, reversible_plies: int = 0) -> State:
    """Parse Freed FEN, standard PDN 3.0 FEN, or ``startpos`` into a :class:`State`."""
    text = str(fen or "").strip()
    try:
        return parse_pdn_fen(text, reversible_plies=reversible_plies)
    except Exception:
        return parse_position(text, reversible_plies=reversible_plies)


def _format_score_first_mover(info: EngineInfo, turn: int) -> tuple[int | None, str]:
    """Return ``(black_perspective_cp, black_perspective_text)`` for cp, Mate, and TB scores."""
    if info.score_mate is not None:
        m = int(info.score_mate)
        if turn == RED:
            m = -m
        cp = 10000 if m > 0 else -10000
        return cp, f"M{m}" if m > 0 else f"-M{abs(m)}"
    if info.score_tb is not None:
        tb = int(info.score_tb)
        if turn == RED:
            tb = -tb
        cp = 9000 if tb > 0 else (-9000 if tb < 0 else 0)
        return cp, f"TB{tb:+d}"
    if info.score_cp is not None:
        cp = int(info.score_cp)
        if turn == RED:
            cp = -cp
        return cp, f"{cp / 100.0:+.2f}"
    return None, "0.00"


def _accepts_kwarg(fn: Any, kw: str) -> bool:
    """Return True if callable ``fn`` accepts keyword argument ``kw``."""
    try:
        sig = inspect.signature(fn)
        return kw in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        return False


def _engine_executable_exists(cfg: EngineConfig, base: Path = APP_ROOT) -> bool:
    """Return True if an engine's configured binary/adapter exists on this machine."""
    if not cfg.enabled:
        return False
    if cfg.protocol == "adapter":
        ap = cfg.resolved_adapter_path(base)
        return bool(ap and Path(ap).is_file())
    cmd = cfg.resolved_command(base)
    if not cmd:
        return False
    exe = cmd[0]
    p = Path(exe)
    if p.is_file():
        return True
    return shutil.which(exe) is not None


@dataclass
class SlotRuntimeState:
    """Tracked UI runtime state for one live analysis/engine slot (1..4)."""

    slot_num: int
    engine_id: str = ""
    analyzing: bool = False
    locked: bool = False
    locked_fen: str = ""
    paused: bool = False
    multipv: int = 3


class ArenaController(QObject):
    """Central thread-safe Qt6 controller binding the GUI to MakhosArena's backend."""

    # Core Qt Signals (all emitted safely via Qt queued connections across threads)
    game_changed = Signal(dict)
    clock_tick = Signal(dict)
    engine_list_changed = Signal(list)
    engine_loaded_changed = Signal(dict)
    engine_info_received = Signal(dict)
    engine_bestmove = Signal(dict)
    engine_debug_line = Signal(dict)
    engine_status_changed = Signal(dict)
    play_mode_changed = Signal(dict)
    pdn_source_changed = Signal(object, bool)
    tournament_event = Signal(dict)
    auto_analysis_progress = Signal(dict)
    settings_changed = Signal(dict)
    status_message = Signal(str)
    error_occurred = Signal(str, str)
    _bg_callback = Signal(object)

    def __init__(
        self,
        data_dir: str | Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = ConfigStore(data_dir=data_dir)
        self.tournaments_dir = self.store.data_dir / "tournaments"
        self.saved_games_dir = self.store.data_dir / "saved_games"
        self.tournaments_dir.mkdir(parents=True, exist_ok=True)
        self.saved_games_dir.mkdir(parents=True, exist_ok=True)

        self.settings: ArenaSettings = self.store.load_settings()
        self.engine_manager = EngineManager(store=self.store)
        self.tournament_store = TournamentStore(root_dir=self.tournaments_dir)
        self.tournament_runner = TournamentRunner(
            self.engine_manager,
            store=self.tournament_store,
        )
        self.session = LiveGameSession()

        # Time control & live clock state
        self.time_control = TimeControl(
            mode="movetime",
            movetime_ms=self.settings.default_movetime_ms,
            move_overhead_ms=self.settings.move_overhead_ms,
        )
        self._level_label: str = ""
        self._black_ms: int = 60_000
        self._red_ms: int = 60_000
        self._black_move_ms: int = 0
        self._red_move_ms: int = 0
        self._clock_paused: bool = bool(self.settings.clock_paused)
        self._clock_running: bool = False
        self._last_clock_monotonic: float | None = None

        # Match / Demo / Replay state
        self.black_controller: str = "human"
        self.red_controller: str = "human"
        self._pre_demo_controllers: tuple[str, str] | None = None
        self.demo_running: bool = False
        self._active_search_gen: int | None = None
        self._running_play_gen: int | None = None
        self._cancel_requested: bool = False
        self._shutdown_done: bool = False
        self._game_gen: int = 0
        self._state_lock = threading.RLock()
        self._play_stop_guard = threading.Lock()
        self._annotate_cancel: threading.Event | None = None
        self._current_pdn_path: Path | None = None
        self._current_pdn_is_multi: bool = False

        # Tracked analysis slots 1..4
        self._slot_states: dict[int, SlotRuntimeState] = {
            i: SlotRuntimeState(slot_num=i, multipv=1)
            for i in range(1, 5)
        }
        self._slot_gen: dict[int, int] = {i: 0 for i in range(1, 5)}
        self._slot_desired_gen: dict[int, int] = {i: 0 for i in range(1, 5)}

        # Debug log ring buffer for Debug Console (F4)
        self._debug_history: list[dict[str, Any]] = []
        self._debug_lock = threading.RLock()

        # Marshal all background callbacks cleanly onto Qt GUI thread
        self._bg_callback.connect(self._invoke_bg_callback, Qt.ConnectionType.QueuedConnection)

        # Dedicated background asyncio event loop thread
        self._loop_ready = threading.Event()
        self._bg_loop: asyncio.AbstractEventLoop | None = None
        self._play_search_lock: asyncio.Lock | None = None
        self._slot_locks: dict[int, asyncio.Lock] = {}
        self._bg_thread = threading.Thread(
            target=self._run_bg_loop,
            name="makhos-arena-qt-bg",
            daemon=True,
        )
        self._bg_thread.start()
        self._loop_ready.wait(timeout=5.0)

        # Subscribe to engine debug logs and tournament events
        self.engine_manager.add_debug_listener(self._on_debug_log)
        self.tournament_runner.add_event_listener(self._on_tournament_event)

        # Qt Timers (run on GUI thread)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(100)
        self._clock_timer.timeout.connect(self._on_clock_timer)
        self._clock_timer.start()

        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(650)
        self._replay_timer.timeout.connect(self._on_replay_timer)
        self._replay_direction: int = 1
        self.auto_replay_running: bool = False

        # Auto-bootstrap bundled engines & attach default opponent so users can play immediately
        self._auto_attach_default_opponent()

    def _pick_default_engine(self) -> EngineConfig | None:
        engines = self.engine_manager.list_engines()
        if not engines:
            bundled = discover_bundled_engines()
            for cfg in bundled:
                self.engine_manager.register_engine(cfg)
            engines = self.engine_manager.list_engines()

        runnable = [e for e in engines if _engine_executable_exists(e)]
        if not runnable:
            return None
        for e in runnable:
            if (e.metadata or {}).get("source") == "bundled" or "freed" in e.id.lower():
                return e
        return runnable[0]

    def _auto_attach_default_opponent(self) -> None:
        eng = self._pick_default_engine()
        if eng is None:
            return
        self.black_controller = "human"
        self.red_controller = eng.id
        self.session.set_game_data(
            black_name=self._controller_display_name(self.black_controller),
            white_name=self._controller_display_name(self.red_controller),
        )

    # ------------------------------------------------------------------
    # Background Asyncio Loop Lifecycle
    # ------------------------------------------------------------------
    def _bump_game_gen(self) -> int:
        with self._state_lock:
            self._game_gen += 1
            return self._game_gen

    def _run_bg_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._bg_loop = loop
        self._play_search_lock = asyncio.Lock()
        self._slot_locks = {i: asyncio.Lock() for i in range(1, 5)}
        self._loop_ready.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                try:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception:
                    logger.debug("Error while cancelling pending background tasks", exc_info=True)
            loop.close()

    def _submit_coro(self, coro: Any) -> asyncio.Future[Any] | None:
        loop = self._bg_loop
        if self._shutdown_done or loop is None or loop.is_closed():
            try:
                coro.close()
            except Exception:
                logger.debug("Failed to close unscheduled coroutine", exc_info=True)
            return None
        return asyncio.run_coroutine_threadsafe(coro, loop)

    @Slot(object)
    def _invoke_bg_callback(self, fn: Any) -> None:
        if self._shutdown_done or not callable(fn):
            return
        try:
            fn()
        except Exception:
            logger.exception("Unhandled error in marshalled background callback")

    def _post_gui_callback(self, fn: Callable[[], None]) -> None:
        if self._shutdown_done:
            return
        try:
            self._bg_callback.emit(fn)
        except RuntimeError:
            logger.debug("Controller destroyed before background callback could be posted")

    def _submit_bg(
        self,
        fn: Callable[[], Any],
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        error_title: str = "Operation Error",
    ) -> None:
        async def _runner() -> None:
            try:
                res = await asyncio.to_thread(fn)
                if on_done is not None and not self._shutdown_done:
                    self._post_gui_callback(lambda r=res: on_done(r))
            except Exception as exc:
                if self._shutdown_done:
                    logger.debug("Ignoring background error during shutdown (%s): %s", error_title, exc)
                    return
                if on_error is not None:
                    self._post_gui_callback(lambda e=exc: on_error(e))
                else:
                    msg = str(exc)
                    self._post_gui_callback(lambda t=error_title, m=msg: self.error_occurred.emit(t, m))

        self._submit_coro(_runner())

    def shutdown(self) -> None:
        """Cleanly stop timers, active searches, tournaments, engines, and background loop."""
        with self._state_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            self.demo_running = False
            self._cancel_requested = True
            self._active_search_gen = None

        self.cancel_auto_annotate()

        try:
            self._clock_timer.stop()
            self._replay_timer.stop()
        except Exception:
            logger.debug("Error stopping Qt timers during shutdown", exc_info=True)

        try:
            self.engine_manager.remove_debug_listener(self._on_debug_log)
            self.tournament_runner.remove_event_listener(self._on_tournament_event)
        except Exception:
            logger.debug("Error removing backend listeners during shutdown", exc_info=True)

        try:
            self.tournament_runner.close()
        except Exception:
            logger.warning("Error closing tournament runner during shutdown", exc_info=True)
        try:
            self.engine_manager.close()
        except Exception:
            logger.warning("Error closing engine manager during shutdown", exc_info=True)

        loop = self._bg_loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if self._bg_thread.is_alive():
            self._bg_thread.join(timeout=5.0)

    # ------------------------------------------------------------------
    # Backend Event Listeners -> Qt Signals
    # ------------------------------------------------------------------
    def _on_debug_log(self, entry: dict[str, Any]) -> None:
        if self._shutdown_done:
            return
        item = dict(entry)
        item.setdefault("ts", time.time())
        with self._debug_lock:
            self._debug_history.append(item)
            if len(self._debug_history) > 4000:
                self._debug_history = self._debug_history[-3000:]
        self.engine_debug_line.emit(item)

    def get_debug_history(self, limit: int = 500) -> list[dict[str, Any]]:
        with self._debug_lock:
            return list(self._debug_history[-max(1, int(limit)):])

    def clear_debug_history(self) -> None:
        with self._debug_lock:
            self._debug_history.clear()

    @property
    def _engine_thinking(self) -> bool:
        with self._state_lock:
            return self._active_search_gen is not None

    @_engine_thinking.setter
    def _engine_thinking(self, val: bool) -> None:
        with self._state_lock:
            if not val:
                self._active_search_gen = None
            elif self._active_search_gen is None:
                self._active_search_gen = self._game_gen

    def _cancel_play_search_async(self) -> None:
        """Invalidate any in-flight play search and safely interrupt only older running searches."""
        with self._state_lock:
            self._cancel_requested = True
            self._game_gen += 1
            cancel_gen = self._game_gen
            self._active_search_gen = None
            has_running = self._running_play_gen is not None and self._running_play_gen < cancel_gen

        if not has_running:
            return

        def _stop_play() -> None:
            with self._play_stop_guard:
                running_gen = self._running_play_gen
                if running_gen is None or running_gen >= cancel_gen:
                    return
                for key in ("play_black", "play_white", "play_hint"):
                    drv = self.engine_manager.get_slot(key)
                    if drv is not None:
                        try:
                            if hasattr(drv, "_send_stop_best_effort"):
                                drv._send_stop_best_effort()
                            else:
                                drv.stop_search()
                        except Exception:
                            logger.debug("Best-effort stop failed on slot %s", key, exc_info=True)

        self._submit_bg(_stop_play, error_title="Stop Engine Failed")

    def _abort_active_play_and_replay(
        self,
        *,
        stop_demo: bool = True,
        restore_controllers: bool = True,
    ) -> None:
        """Stop auto-replay, exit demo if active, and cancel any active play search."""
        self.stop_auto_replay()
        if stop_demo and (
            self.demo_running
            or (self.black_controller != "human" and self.red_controller != "human")
        ):
            self.stop_demo(restore_controllers=restore_controllers)
        else:
            self._cancel_play_search_async()

    def _set_pdn_source(self, path: Path | None, is_multi: bool = False) -> None:
        self._current_pdn_path = Path(path) if path is not None else None
        self._current_pdn_is_multi = bool(is_multi) if path is not None else False
        self.pdn_source_changed.emit(self._current_pdn_path, self._current_pdn_is_multi)

    def _restart_analyzing_slots(self, slot_keys: list[str] | None = None) -> None:
        """Restart live analysis on active slots (e.g. after changing Threads/Hash/Overrides)."""
        allowed = set(slot_keys) if slot_keys is not None else None
        for num, rt in self._slot_states.items():
            key = self._slot_key(num)
            if allowed is not None and key not in allowed:
                continue
            if rt.analyzing and not rt.paused and rt.engine_id:
                self.start_analysis(num, rt.engine_id)

    def _on_tournament_event(self, event: dict[str, Any]) -> None:
        if self._shutdown_done:
            return
        ev_type = str(event.get("type") or "update")
        # Live per-ply events are high-frequency and not displayed in RightWorkspace tabs;
        # avoid re-reading meta/summary/games.jsonl from disk on every ply.
        if ev_type == "tournament_live_move":
            return
        tid = event.get("tid") or event.get("tournament_id") or event.get("id")
        if tid:
            try:
                detail = self.tournament_runner.get_tournament(tid)
                norm = _normalize_tournament_payload(detail)
                self.tournament_event.emit({"event": ev_type, "tournament": norm})
                return
            except Exception:
                logger.warning("Failed to reload tournament %s for event %s", tid, ev_type, exc_info=True)
        self.tournament_event.emit({"event": ev_type, "raw": event})

    # ------------------------------------------------------------------
    # Settings & Overrides
    # ------------------------------------------------------------------
    def get_settings(self) -> ArenaSettings:
        return self.settings

    def update_settings(self, patch: dict[str, Any]) -> ArenaSettings:
        prev_default_mt = int(self.settings.default_movetime_ms)
        prev_overhead = int(self.settings.move_overhead_ms)
        self.settings = self.store.update_settings(patch)
        if "clock_paused" in patch:
            self._clock_paused = bool(self.settings.clock_paused)
        tc_changed = False
        new_default_mt = int(self.settings.default_movetime_ms)
        if (
            "default_movetime_ms" in patch
            and new_default_mt != prev_default_mt
            and self.time_control.mode == "movetime"
        ):
            self.time_control.movetime_ms = max(10, new_default_mt)
            self._level_label = ""
            tc_changed = True
        new_overhead = int(self.settings.move_overhead_ms)
        if "move_overhead_ms" in patch and new_overhead != prev_overhead:
            self.time_control.move_overhead_ms = max(0, new_overhead)
            tc_changed = True
        if tc_changed:
            self.clock_tick.emit(self.get_clock_state())
        self.settings_changed.emit(self.settings.to_dict())
        return self.settings

    def update_overrides(self, patch: dict[str, Any]) -> GlobalOverrides:
        merged = self.settings.global_overrides.to_dict()
        merged.update(patch)
        self.settings = self.store.update_settings({"global_overrides": merged})
        ovr = self.settings.global_overrides
        self.settings_changed.emit(self.settings.to_dict())

        def _apply_live() -> list[str]:
            return self.engine_manager.apply_global_overrides_to_loaded(ovr)

        def _done(affected: list[str]) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            if affected:
                self._restart_analyzing_slots(affected)
                mode_txt = f"Threads={ovr.threads}, Hash={ovr.hash_mb}MB" if ovr.enabled else "per-engine defaults"
                self.status_message.emit(f"Applied engine settings ({mode_txt}) to {len(affected)} active slot(s)")

        self._submit_bg(_apply_live, on_done=_done, error_title="Apply Overrides Failed")
        return ovr

    def add_recent_file(self, path: str) -> None:
        p = str(Path(path).resolve())
        recent = [x for x in self.settings.recent_files if x != p]
        recent.insert(0, p)
        self.update_settings({"recent_files": recent[:16]})

    # ------------------------------------------------------------------
    # Game Lifecycle, Navigation & Maintenance
    # ------------------------------------------------------------------
    def get_game_payload(self) -> dict[str, Any]:
        return self.session.to_payload()

    def _emit_game_changed(self, *, restart_unlocked_analysis: bool = True) -> dict[str, Any]:
        payload = self.session.to_payload()
        self.game_changed.emit(payload)
        if restart_unlocked_analysis:
            self._refresh_running_analysis_slots()
        return payload

    def new_game(
        self,
        *,
        rules_profile: str | None = None,
        fen: str | None = None,
        black_name: str | None = None,
        white_name: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self._set_pdn_source(None, False)
        profile = rules_profile or self.settings.default_rules_profile or "project"
        start_st = _parse_fen_state(fen) if (fen and fen.strip()) else None
        b_name = black_name or self._controller_display_name(self.black_controller)
        w_name = white_name or self._controller_display_name(self.red_controller)
        self.session.reset(
            rules_profile=profile,
            start_state=start_st,
            black_name=b_name,
            white_name=w_name,
            tags=tags,
        )
        self.reset_clocks()
        self.status_message.emit(f"New game ({profile})")
        payload = self._emit_game_changed()
        self._maybe_trigger_engine_turn()
        return payload

    def apply_opening_moves(self, moves: list[Any], *, label: str = "") -> dict[str, Any]:
        """Start a fresh game and apply balanced opening moves atomically before engine trigger."""
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self._set_pdn_source(None, False)
        profile = self.settings.default_rules_profile or "project"
        self.session.reset(
            rules_profile=profile,
            black_name=self._controller_display_name(self.black_controller),
            white_name=self._controller_display_name(self.red_controller),
        )
        for mv in moves:
            notation = mv.notation if hasattr(mv, "notation") else str(mv)
            self.session.make_move_by_notation(notation, truncate_at_view=True)
        self._bump_game_gen()
        self.reset_clocks()
        if label:
            self.status_message.emit(f"Opening: {label}")
        payload = self._emit_game_changed()
        self._maybe_trigger_engine_turn()
        return payload

    def _controller_display_name(self, ctrl: str) -> str:
        if not ctrl or ctrl == "human":
            return "Human"
        cfg = self.engine_manager.get_engine(ctrl)
        return cfg.name if cfg else ctrl

    def make_move_by_notation(self, notation: str, *, truncate_at_view: bool = True) -> dict[str, Any]:
        self.stop_auto_replay()
        if self._engine_thinking:
            self._cancel_play_search_async()
        prev_turn = self.session.viewed_state.turn
        self.session.make_move_by_notation(notation, truncate_at_view=truncate_at_view)
        self._bump_game_gen()
        self._apply_clock_increment(prev_turn)
        payload = self._emit_game_changed()
        self._maybe_trigger_engine_turn()
        return payload

    def make_move_by_path(self, path: list[int], *, truncate_at_view: bool = True) -> dict[str, Any]:
        self.stop_auto_replay()
        if self._engine_thinking:
            self._cancel_play_search_async()
        prev_turn = self.session.viewed_state.turn
        self.session.make_move_by_path(path, truncate_at_view=truncate_at_view)
        self._bump_game_gen()
        self._apply_clock_increment(prev_turn)
        payload = self._emit_game_changed()
        self._maybe_trigger_engine_turn()
        return payload

    def undo(self, steps: int = 1) -> dict[str, Any]:
        if self.demo_running or (self.black_controller != "human" and self.red_controller != "human"):
            self.stop_demo(restore_controllers=True)
        self.stop_auto_replay()
        self._cancel_play_search_async()
        self.session.undo(steps)
        return self._emit_game_changed()

    def take_back_turn(self) -> dict[str, Any]:
        """Undo back to the human player's previous turn (2 plies vs engine, 1 ply otherwise)."""
        if self.demo_running or (self.black_controller != "human" and self.red_controller != "human"):
            self.stop_demo(restore_controllers=True)
        self.stop_auto_replay()
        self._cancel_play_search_async()
        steps = 1
        vs_bot = (self.black_controller == "human") != (self.red_controller == "human")
        if vs_bot and self.session.total_plies >= 2:
            cur_turn = "black" if self.session.current.turn == BLACK else "red"
            cur_ctrl = self.black_controller if cur_turn == "black" else self.red_controller
            if cur_ctrl == "human":
                steps = 2
        self.session.undo(steps)
        return self._emit_game_changed()

    def jump_to_ply(self, ply: int) -> dict[str, Any]:
        self.session.jump_to_ply(ply)
        return self._emit_game_changed()

    def step_ply(self, delta: int) -> dict[str, Any]:
        self.session.step_ply(delta)
        return self._emit_game_changed()

    def cut_beginning(self, ply: int | None = None) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self.session.cut_beginning(ply)
        return self._emit_game_changed()

    def cut_end(self, ply: int | None = None) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self.session.cut_end(ply)
        return self._emit_game_changed()

    def resign(self, side: str | None = None) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self.session.resign(side)
        self._clock_running = False
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def adjudicate(self, result: str, reason: str = "adjudicated") -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self.session.adjudicate(result, reason=reason)
        self._clock_running = False
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def offer_draw(self) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self.session.offer_draw()
        self._clock_running = False
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def set_game_data(
        self,
        *,
        black_name: str | None = None,
        white_name: str | None = None,
        tags: dict[str, str] | None = None,
        rules_profile: str | None = None,
        result: str | None = None,
    ) -> dict[str, Any]:
        self.session.set_game_data(
            black_name=black_name,
            white_name=white_name,
            tags=tags,
            rules_profile=rules_profile,
            result=result,
        )
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def set_move_comment(self, ply: int, comment: str) -> None:
        if self.session.set_move_comment(ply, comment):
            self._emit_game_changed(restart_unlocked_analysis=False)

    def set_move_nag(self, ply: int, nag: str) -> None:
        if self.session.set_move_nag(ply, nag):
            self._emit_game_changed(restart_unlocked_analysis=False)

    def toggle_diagram_mark(self, ply: int) -> None:
        if self.session.toggle_diagram_mark(ply):
            self._emit_game_changed(restart_unlocked_analysis=False)

    def clear_move_engine_output(self, ply: int) -> None:
        if self.session.clear_move_engine_output(ply):
            self._emit_game_changed(restart_unlocked_analysis=False)

    def delete_all_diagram_marks(self) -> None:
        self.session.delete_all_diagram_marks()
        self._emit_game_changed(restart_unlocked_analysis=False)

    def delete_all_comments(self) -> None:
        self.session.delete_all_comments()
        self._emit_game_changed(restart_unlocked_analysis=False)

    def delete_all_short_comments(self) -> None:
        self.session.delete_all_short_comments()
        self._emit_game_changed(restart_unlocked_analysis=False)

    def delete_all_engine_output(self) -> None:
        self.session.delete_all_engine_output()
        self._emit_game_changed(restart_unlocked_analysis=False)

    def set_position_fen(self, fen: str, *, rules_profile: str | None = None) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        st = _parse_fen_state(fen)
        with self.session.lock:
            self.session.reset(
                rules_profile=rules_profile or self.session.rules_profile,
                start_state=st,
                black_name=self.session.black_name,
                white_name=self.session.white_name,
            )
        self._set_pdn_source(None, False)
        self.reset_clocks()
        return self._emit_game_changed()

    def set_position_board(
        self,
        board: list[int],
        turn: str = "black",
        reversible_plies: int = 0,
    ) -> dict[str, Any]:
        if len(board) != 32:
            raise ValueError("Board must have 32 dark squares")
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        st = State(
            board=tuple(int(x) for x in board),
            turn=turn_int(turn),
            reversible_plies=max(0, int(reversible_plies)),
            ply=0,
        )
        with self.session.lock:
            self.session.reset(
                rules_profile=self.session.rules_profile,
                start_state=st,
                black_name=self.session.black_name,
                white_name=self.session.white_name,
            )
        self._set_pdn_source(None, False)
        self.reset_clocks()
        return self._emit_game_changed()

    def copy_game_to_temp(self, name: str | None = None) -> dict[str, Any]:
        entry = self.session.copy_to_temp(name=name)
        self.status_message.emit(f"Copied to Temp: {entry.name}")
        return entry.to_dict()

    def list_temp_games(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self.session.temp_games]

    def load_temp_game(self, index: int) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self._set_pdn_source(None, False)
        self.session.load_temp_game(index)
        return self._emit_game_changed()

    def delete_temp_game(self, index: int) -> bool:
        return self.session.delete_temp_game(index)

    def export_pdn(self) -> str:
        return self.session.export_pdn()

    def export_notation(self) -> str:
        return self.session.export_notation_text()

    def import_pdn(self, pgn_text: str, index: int = 0) -> dict[str, Any]:
        self._abort_active_play_and_replay(stop_demo=True, restore_controllers=True)
        self._set_pdn_source(None, False)
        self.session.import_pdn(pgn_text, index=index)
        return self._emit_game_changed()

    def save_pdn_file(self, path: str | Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.export_pdn(), encoding="utf-8")
        self._set_pdn_source(out, False)
        self.add_recent_file(str(out))
        self.status_message.emit(f"Saved: {out.name}")
        return out

    def open_pdn_file(self, path: str | Path, index: int = 0) -> dict[str, Any]:
        p = Path(path)
        text = p.read_text(encoding="utf-8", errors="replace")
        try:
            is_multi = len(index_pdn_games(text)) > 1
        except Exception:
            is_multi = False
        payload = self.import_pdn(text, index=index)
        self._set_pdn_source(p, is_multi)
        self.add_recent_file(str(p))
        self.status_message.emit(f"Opened: {p.name}")
        return payload

    def start_auto_replay(self, direction: int = 1, interval_ms: int = 650) -> None:
        self._replay_direction = 1 if direction >= 0 else -1
        self._replay_timer.setInterval(max(120, int(interval_ms)))
        self.auto_replay_running = True
        self._replay_timer.start()

    def stop_auto_replay(self) -> None:
        self.auto_replay_running = False
        self._replay_timer.stop()

    def _on_replay_timer(self) -> None:
        if not self.auto_replay_running:
            return
        cur = self.session.view_ply
        nxt = cur + self._replay_direction
        if nxt < 0 or nxt > self.session.total_plies:
            self.stop_auto_replay()
            return
        self.jump_to_ply(nxt)

    # ------------------------------------------------------------------
    # Clocks & Time Controls (Levels)
    # ------------------------------------------------------------------
    def level_summary_text(self) -> str:
        if self._level_label:
            return self._level_label
        tc = self.time_control
        if tc.mode == "infinite":
            return "Infinite"
        if tc.mode == "depth":
            return f"Depth {tc.depth or 10}"
        if tc.mode == "nodes":
            return f"Nodes {tc.nodes or 100000}"
        if tc.mode == "fischer":
            b_sec = tc.btime_ms // 1000
            inc = tc.binc_ms / 1000.0
            mins, secs = divmod(b_sec, 60)
            base_str = f"{mins}m{secs:02d}s" if secs else f"{mins} min"
            return f"Blitz {base_str} + {inc:g}s"
        return f"Move {tc.movetime_ms} ms"

    def set_time_control(self, tc: TimeControl | dict[str, Any], *, label: str = "") -> None:
        self.time_control = TimeControl.coerce(tc)
        self._level_label = label
        if self.time_control.mode == "fischer":
            self._black_ms = max(1000, int(self.time_control.btime_ms))
            self._red_ms = max(1000, int(self.time_control.wtime_ms))
        else:
            self._black_ms = max(1000, int(self.time_control.movetime_ms))
            self._red_ms = max(1000, int(self.time_control.movetime_ms))
        self._black_move_ms = 0
        self._red_move_ms = 0
        self.clock_tick.emit(self.get_clock_state())
        self.status_message.emit(f"Level: {self.level_summary_text()}")

    def apply_preferred_level(self, index: int) -> None:
        levels = self.settings.preferred_levels
        if 0 <= index < len(levels):
            lvl = levels[index]
            self.set_time_control(lvl, label=str(lvl.get("name", "")))

    def set_clock_paused(self, paused: bool) -> None:
        self._clock_paused = bool(paused)
        self._last_clock_monotonic = None if self._clock_paused else time.monotonic()
        self.update_settings({"clock_paused": self._clock_paused})
        self.clock_tick.emit(self.get_clock_state())

    def adjust_clocks(self, black_ms: int | None = None, red_ms: int | None = None) -> None:
        if black_ms is not None:
            self._black_ms = max(0, int(black_ms))
        if red_ms is not None:
            self._red_ms = max(0, int(red_ms))
        self.clock_tick.emit(self.get_clock_state())

    def reset_clocks(self) -> None:
        if self.time_control.mode == "fischer":
            self._black_ms = max(1000, int(self.time_control.btime_ms))
            self._red_ms = max(1000, int(self.time_control.wtime_ms))
        else:
            self._black_ms = max(1000, int(self.time_control.movetime_ms))
            self._red_ms = max(1000, int(self.time_control.movetime_ms))
        self._black_move_ms = 0
        self._red_move_ms = 0
        self._clock_running = False
        self._last_clock_monotonic = None
        self.clock_tick.emit(self.get_clock_state())

    def get_clock_state(self) -> dict[str, Any]:
        payload = self.session.to_payload()
        active = None if payload["terminal"] else payload["turn"]
        return {
            "mode": self.time_control.mode,
            "black_ms": self._black_ms,
            "red_ms": self._red_ms,
            "black_move_ms": self._black_move_ms,
            "red_move_ms": self._red_move_ms,
            "active_side": active,
            "paused": self._clock_paused or not self._clock_running,
            "level_summary": self.level_summary_text(),
        }

    def _apply_clock_increment(self, moved_side: int) -> None:
        if self.time_control.mode == "fischer":
            if moved_side == BLACK:
                self._black_ms += int(self.time_control.binc_ms)
                self._black_move_ms = 0
            else:
                self._red_ms += int(self.time_control.winc_ms)
                self._red_move_ms = 0
        else:
            self._black_move_ms = 0
            self._red_move_ms = 0
        self._clock_running = True
        self._last_clock_monotonic = time.monotonic()
        self.clock_tick.emit(self.get_clock_state())

    def _on_clock_timer(self) -> None:
        if self._shutdown_done:
            return
        now = time.monotonic()
        if not self._clock_running or self._clock_paused:
            self._last_clock_monotonic = now
            return
        payload = self.session.to_payload()
        if payload["terminal"]:
            self._clock_running = False
            self.clock_tick.emit(self.get_clock_state())
            return
        if self._last_clock_monotonic is None:
            self._last_clock_monotonic = now
            return
        dt_ms = int((now - self._last_clock_monotonic) * 1000.0)
        self._last_clock_monotonic = now
        if dt_ms <= 0:
            return
        if payload["turn"] == "black":
            self._black_move_ms += dt_ms
            if self.time_control.mode == "fischer":
                self._black_ms = max(0, self._black_ms - dt_ms)
                if self._black_ms == 0 and self.settings.autoflag:
                    self.adjudicate("0-1", reason="time forfeit")
        else:
            self._red_move_ms += dt_ms
            if self.time_control.mode == "fischer":
                self._red_ms = max(0, self._red_ms - dt_ms)
                if self._red_ms == 0 and self.settings.autoflag:
                    self.adjudicate("1-0", reason="time forfeit")
        self.clock_tick.emit(self.get_clock_state())

    # ------------------------------------------------------------------
    # Engine Registry CRUD, Auto-Discovery, Verify & SpeedTest
    # ------------------------------------------------------------------
    def list_engines(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self.engine_manager.list_engines()]

    def get_engine(self, engine_id: str) -> EngineConfig | None:
        return self.engine_manager.get_engine(engine_id)

    def register_engine(self, data: EngineConfig | dict[str, Any]) -> dict[str, Any]:
        cfg = self.engine_manager.register_engine(data)
        self.engine_list_changed.emit(self.list_engines())
        return cfg.to_dict()

    def update_engine(self, engine_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        cfg = self.engine_manager.update_engine(engine_id, patch)
        self.engine_list_changed.emit(self.list_engines())

        structural_keys = {"command", "working_dir", "protocol", "adapter_path", "adapter_kwargs", "env"}
        if structural_keys.intersection(patch.keys()) or (patch.get("enabled") is False):
            def _reload() -> list[str]:
                return self.engine_manager.reload_slots_for_engine(engine_id)

            def _done_reload(reloaded: list[str]) -> None:
                if reloaded:
                    reloaded_set = set(reloaded)
                    for num, rt in self._slot_states.items():
                        key = self._slot_key(num)
                        if key not in reloaded_set or rt.engine_id != engine_id:
                            continue
                        if not cfg.enabled:
                            rt.engine_id = ""
                            rt.analyzing = False
                            rt.locked = False
                            rt.locked_fen = ""
                            rt.paused = False
                        elif rt.analyzing and not rt.paused:
                            self.start_analysis(num, rt.engine_id)
                        else:
                            # Explicitly reload idle slots so they never stick in [Loading...]
                            self.load_engine_slot(num, rt.engine_id)
                self.engine_loaded_changed.emit(self.get_loaded_slots())

            self._submit_bg(_reload, on_done=_done_reload, error_title="Reload Engine Failed")
        elif "options" in patch and isinstance(patch["options"], dict):
            opts = dict(patch["options"])
            ovr = self.settings.global_overrides

            def _push_opts() -> list[str]:
                return self.engine_manager.apply_options_to_loaded_engine(
                    engine_id, opts, overrides=ovr
                )

            def _done_opts(updated: list[str]) -> None:
                self.engine_loaded_changed.emit(self.get_loaded_slots())
                if updated:
                    self._restart_analyzing_slots(updated)
                    self.status_message.emit(
                        f"Updated live options on {cfg.name} ({len(updated)} active slot(s))"
                    )

            self._submit_bg(_push_opts, on_done=_done_opts, error_title="Apply Engine Options Failed")
        return cfg.to_dict()

    def delete_engine(self, engine_id: str) -> bool:
        deleted = self.engine_manager.delete_engine(engine_id)
        if deleted:
            for rt in self._slot_states.values():
                if rt.engine_id == engine_id:
                    rt.engine_id = ""
                    rt.analyzing = False
                    rt.locked = False
                    rt.locked_fen = ""
                    rt.paused = False
            self.engine_list_changed.emit(self.list_engines())
            self.engine_loaded_changed.emit(self.get_loaded_slots())
        return deleted

    def auto_discover_engines(self, *, save: bool = True) -> None:
        self.status_message.emit("Discovering local Thai Makhos engines...")

        def _work() -> list[EngineConfig]:
            return self.engine_manager.auto_discover(save=save)

        def _done(added: list[EngineConfig]) -> None:
            self.engine_list_changed.emit(self.list_engines())
            self.status_message.emit(f"Discovered {len(added)} new local engine(s)")

        self._submit_bg(_work, on_done=_done, error_title="Auto-Discover Failed")

    def verify_engine_async(
        self,
        engine_id: str,
        movetime_ms: int = 80,
        callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.engine_status_changed.emit(
            {"slot": "verify", "engine_id": engine_id, "state": "verifying", "detail": ""}
        )

        def _work() -> dict[str, Any]:
            return self.engine_manager.probe_and_verify(engine_id, movetime_ms=movetime_ms)

        def _done(res: dict[str, Any]) -> None:
            self.engine_list_changed.emit(self.list_engines())
            self.engine_status_changed.emit(
                {
                    "slot": "verify",
                    "engine_id": engine_id,
                    "state": "verified" if res.get("verified") else "failed",
                    "detail": res.get("error") or f"{res.get('elapsed_ms', 0)} ms",
                    "result": res,
                }
            )
            if callback is not None:
                callback(res)

        self._submit_bg(_work, on_done=_done, error_title="Engine Verify Failed")

    def speedtest_engine_async(
        self,
        engine_id: str | None = None,
        movetime_ms: int = 1000,
        callback: Callable[[dict[str, Any]], None] | None = None,
        *,
        source: str = "menu",
    ) -> None:
        eid = (engine_id or "").strip() or None
        if eid is None and source == "menu":
            # Automatically pick Slot 1, active bot opponent, or default runnable engine
            for cand in (
                self._slot_states[1].engine_id,
                self.red_controller if self.red_controller != "human" else "",
                self.black_controller if self.black_controller != "human" else "",
            ):
                if cand:
                    cfg = self.engine_manager.get_engine(cand)
                    if cfg is not None and _engine_executable_exists(cfg):
                        eid = cand
                        break
            if eid is None:
                eng = self._pick_default_engine()
                if eng is not None:
                    eid = eng.id

        self.status_message.emit("Running FreedMark SpeedTest...")

        def _work() -> dict[str, Any]:
            return self.engine_manager.run_speedtest(eid, movetime_ms=movetime_ms)

        def _done(res: dict[str, Any]) -> None:
            self.engine_status_changed.emit(
                {
                    "slot": "speedtest",
                    "engine_id": eid or "",
                    "state": "speedtest_done",
                    "source": source,
                    "detail": "",
                    "result": res,
                }
            )
            self.status_message.emit("SpeedTest completed")
            if callback is not None:
                callback(res)

        self._submit_bg(_work, on_done=_done, error_title="SpeedTest Failed")

    # ------------------------------------------------------------------
    # Multi-Slot Live Analysis (Slots 1..4)
    # ------------------------------------------------------------------
    def _slot_key(self, slot_num: int) -> str:
        return f"engine{max(1, min(4, int(slot_num)))}"

    def _effective_threads_for(self, cfg: EngineConfig | None, meta: dict[str, Any]) -> int | None:
        if "threads" in meta and meta["threads"] is not None:
            try:
                return max(1, int(meta["threads"]))
            except (TypeError, ValueError):
                pass
        ovr = self.settings.global_overrides
        if ovr.enabled and ovr.threads is not None:
            return max(1, int(ovr.threads))
        if cfg is not None:
            for k, v in (cfg.options or {}).items():
                if k.lower() == "threads":
                    try:
                        return max(1, int(v))
                    except (TypeError, ValueError):
                        pass
        return None

    def get_loaded_slots(self) -> dict[str, dict[str, Any]]:
        status = self.engine_manager.slot_status()
        out: dict[str, dict[str, Any]] = {}
        for num, rt in self._slot_states.items():
            key = self._slot_key(num)
            meta = dict(status.get(key) or {})
            if meta or rt.engine_id:
                eid = meta.get("id") or meta.get("engine_id") or rt.engine_id
                cfg = self.engine_manager.get_engine(eid) if eid else None
                opts = meta.get("options") or (cfg.discovered_options if cfg else [])
                supports_mpv = any(
                    str(o.get("name", "")).lower() == "multipv"
                    for o in opts
                    if isinstance(o, dict)
                )
                out[key] = {
                    "slot": key,
                    "slot_num": num,
                    "engine_id": eid,
                    "name": meta.get("name") or (cfg.name if cfg else ""),
                    "protocol": meta.get("protocol") or (cfg.protocol if cfg else ""),
                    "running": bool(meta.get("running", False)),
                    "analyzing": rt.analyzing,
                    "locked": rt.locked,
                    "locked_fen": rt.locked_fen,
                    "paused": rt.paused,
                    "multipv": rt.multipv,
                    "supports_multipv": supports_mpv,
                    "threads": self._effective_threads_for(cfg, meta),
                    "options": opts,
                }
        return out

    def _submit_slot_op(
        self,
        slot_num: int,
        fn: Callable[[], Any],
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        error_title: str = "Engine Slot Error",
    ) -> None:
        slot_num = max(1, min(4, int(slot_num)))

        async def _runner() -> None:
            lock = self._slot_locks.get(slot_num)
            try:
                if lock is not None:
                    async with lock:
                        res = await asyncio.to_thread(fn)
                else:
                    res = await asyncio.to_thread(fn)
                if on_done is not None and not self._shutdown_done:
                    self._post_gui_callback(lambda r=res: on_done(r))
            except Exception as exc:
                if self._shutdown_done:
                    logger.debug("Ignoring slot %d error during shutdown (%s): %s", slot_num, error_title, exc)
                    return
                if on_error is not None:
                    self._post_gui_callback(lambda e=exc: on_error(e))
                else:
                    msg = str(exc)
                    self._post_gui_callback(lambda t=error_title, m=msg: self.error_occurred.emit(t, m))

        self._submit_coro(_runner())

    def load_engine_slot(self, slot_num: int, engine_id: str) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        key = self._slot_key(slot_num)
        self._slot_states[slot_num].engine_id = engine_id
        self.engine_status_changed.emit(
            {"slot": key, "engine_id": engine_id, "state": "loading", "detail": ""}
        )

        def _work() -> None:
            self.engine_manager.load_slot(key, engine_id)

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.engine_status_changed.emit(
                {"slot": key, "engine_id": engine_id, "state": "loaded", "detail": ""}
            )

        def _err(exc: Exception) -> None:
            if self._slot_states[slot_num].engine_id == engine_id and self.engine_manager.get_slot(key) is None:
                self._slot_states[slot_num].engine_id = ""
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.error_occurred.emit("Load Engine Failed", str(exc))

        self._submit_slot_op(slot_num, _work, on_done=_done, on_error=_err, error_title="Load Engine Failed")

    def unload_engine_slot(self, slot_num: int) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        key = self._slot_key(slot_num)
        rt = self._slot_states[slot_num]
        old_id = rt.engine_id
        rt.engine_id = ""
        rt.analyzing = False
        rt.locked = False
        rt.locked_fen = ""
        rt.paused = False
        with self._state_lock:
            self._slot_desired_gen[slot_num] = self._slot_desired_gen.get(slot_num, 0) + 1
            self._slot_gen[slot_num] = self._slot_gen.get(slot_num, 0) + 1

        def _work() -> None:
            self.engine_manager.unload_slot(key)

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.engine_status_changed.emit(
                {"slot": key, "engine_id": old_id, "state": "unloaded", "detail": ""}
            )

        self._submit_slot_op(slot_num, _work, on_done=_done, error_title="Unload Engine Failed")

    def restart_engine_slot(self, slot_num: int) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        rt = self._slot_states[slot_num]
        eid = rt.engine_id
        if not eid:
            return
        was_analyzing = rt.analyzing
        key = self._slot_key(slot_num)
        with self._state_lock:
            self._slot_desired_gen[slot_num] = self._slot_desired_gen.get(slot_num, 0) + 1

        def _work() -> None:
            self.engine_manager.unload_slot(key)
            self.engine_manager.load_slot(key, eid)

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            if was_analyzing and rt.engine_id == eid:
                self.start_analysis(slot_num, eid)

        self._submit_slot_op(slot_num, _work, on_done=_done, error_title="Restart Engine Failed")

    def start_analysis(
        self,
        slot_num: int,
        engine_id: str | None = None,
        *,
        multipv: int | None = None,
        fen: str | None = None,
    ) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        rt = self._slot_states[slot_num]
        eid = (engine_id or rt.engine_id).strip()
        if not eid:
            # Prefer active bot opponent, then first runnable engine
            for cand in (
                self.red_controller if self.red_controller != "human" else "",
                self.black_controller if self.black_controller != "human" else "",
            ):
                if cand:
                    cfg = self.engine_manager.get_engine(cand)
                    if cfg is not None and _engine_executable_exists(cfg):
                        eid = cand
                        break
        if not eid:
            eng = self._pick_default_engine()
            if eng is not None:
                eid = eng.id
        if not eid:
            rt.analyzing = False
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.error_occurred.emit("No Engine", "Register or discover a runnable engine first (F11).")
            return

        rt.engine_id = eid
        if multipv is not None:
            rt.multipv = max(1, min(24, int(multipv)))
        rt.paused = False
        rt.analyzing = True
        with self._state_lock:
            self._slot_gen[slot_num] = self._slot_gen.get(slot_num, 0) + 1
            slot_req_gen = self._slot_gen[slot_num]
            self._slot_desired_gen[slot_num] = self._slot_desired_gen.get(slot_num, 0) + 1
            desired_token = self._slot_desired_gen[slot_num]

        target_fen = fen or (rt.locked_fen if rt.locked and rt.locked_fen else "")
        if target_fen:
            st = _parse_fen_state(target_fen)
            start_st = st
            history: list[Any] = []
        else:
            with self.session.lock:
                st = self.session.viewed_state
                start_st = self.session.start_state
                history = list(self.session.moves[: self.session.view_ply])
        rules_profile = self.session.rules_profile
        key = self._slot_key(slot_num)
        mpv = rt.multipv

        self.engine_status_changed.emit(
            {"slot": key, "slot_num": slot_num, "engine_id": eid, "state": "analysis_starting", "detail": ""}
        )

        def _on_info(info: EngineInfo) -> None:
            if self._shutdown_done or self._slot_gen.get(slot_num) != slot_req_gen:
                return
            cp, score_text = format_score_text(info)
            eval_fm, score_text_fm = _format_score_first_mover(info, st.turn)
            pv_first_path: list[int] | None = None
            if info.pv_moves:
                try:
                    mv = resolve_move_by_notation(st, info.pv_moves[0])
                    if mv is not None:
                        pv_first_path = list(mv.path)
                except Exception:
                    logger.debug("Could not resolve PV move %r on analysis slot %d", info.pv_moves[0], slot_num)
            self.engine_info_received.emit(
                {
                    "slot": key,
                    "slot_num": slot_num,
                    "engine_id": eid,
                    "turn": "black" if st.turn == BLACK else "red",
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
                    "raw_line": info.raw_line,
                }
            )

        def _work() -> bool:
            with self._state_lock:
                if self._shutdown_done or self._slot_desired_gen.get(slot_num) != desired_token:
                    return False
            self.engine_manager.load_slot(key, eid)
            with self._state_lock:
                if self._shutdown_done or self._slot_desired_gen.get(slot_num) != desired_token:
                    return False
            kwargs: dict[str, Any] = {
                "multipv": mpv,
                "on_info": _on_info,
                "rules_profile": rules_profile,
            }
            if _accepts_kwarg(self.engine_manager.start_analysis, "start_state"):
                kwargs["start_state"] = start_st
            self.engine_manager.start_analysis(key, st, history, **kwargs)
            return True

        def _done(started: bool) -> None:
            if self._shutdown_done:
                return
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            if started:
                self.engine_status_changed.emit(
                    {"slot": key, "slot_num": slot_num, "engine_id": eid, "state": "analyzing", "detail": ""}
                )

        def _err(exc: Exception) -> None:
            if self._shutdown_done:
                return
            with self._state_lock:
                is_current = self._slot_desired_gen.get(slot_num) == desired_token
            if is_current:
                rt.analyzing = False
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            if is_current:
                self.error_occurred.emit("Analysis Error", str(exc))

        self._submit_slot_op(slot_num, _work, on_done=_done, on_error=_err, error_title="Analysis Error")

    def stop_analysis(self, slot_num: int | None = None) -> None:
        if slot_num is None:
            slots_to_stop = [1, 2, 3, 4]
            with self._state_lock:
                stop_tokens: dict[int, int] = {}
                for n in slots_to_stop:
                    self._slot_states[n].analyzing = False
                    self._slot_desired_gen[n] = self._slot_desired_gen.get(n, 0) + 1
                    stop_tokens[n] = self._slot_desired_gen[n]
            target_key = None
        else:
            slot_num = max(1, min(4, int(slot_num)))
            slots_to_stop = [slot_num]
            with self._state_lock:
                self._slot_states[slot_num].analyzing = False
                self._slot_desired_gen[slot_num] = self._slot_desired_gen.get(slot_num, 0) + 1
                stop_tokens = {slot_num: self._slot_desired_gen[slot_num]}
            target_key = self._slot_key(slot_num)

        async def _runner() -> None:
            try:
                for n in slots_to_stop:
                    lock = self._slot_locks.get(n)
                    key = self._slot_key(n)
                    tok = stop_tokens[n]

                    def _stop_one(k: str = key, num: int = n, expected_tok: int = tok) -> None:
                        with self._state_lock:
                            if self._slot_desired_gen.get(num) != expected_tok:
                                return
                        # Stop engine first so final `smp_stats` aggregate nodes flush into _on_info cleanly
                        if self.engine_manager.get_slot(k) is not None:
                            self.engine_manager.stop_analysis(k)
                        with self._state_lock:
                            if self._slot_desired_gen.get(num) == expected_tok:
                                self._slot_gen[num] = self._slot_gen.get(num, 0) + 1

                    if lock is not None:
                        async with lock:
                            await asyncio.to_thread(_stop_one)
                    else:
                        await asyncio.to_thread(_stop_one)

                if not self._shutdown_done:
                    def _done() -> None:
                        self.engine_loaded_changed.emit(self.get_loaded_slots())
                        self.engine_status_changed.emit(
                            {"slot": target_key or "all", "engine_id": "", "state": "stopped", "detail": ""}
                        )

                    self._post_gui_callback(_done)
            except Exception as exc:
                if not self._shutdown_done:
                    msg = str(exc)
                    self._post_gui_callback(lambda m=msg: self.error_occurred.emit("Stop Analysis Failed", m))

        self._submit_coro(_runner())

    def _refresh_running_analysis_slots(self) -> None:
        for num, rt in self._slot_states.items():
            if rt.analyzing and not rt.locked and not rt.paused and rt.engine_id:
                self.start_analysis(num, rt.engine_id)

    def set_slot_multipv(self, slot_num: int, multipv: int) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        rt = self._slot_states[slot_num]
        rt.multipv = max(1, min(24, int(multipv)))
        self.engine_loaded_changed.emit(self.get_loaded_slots())
        if rt.analyzing and not rt.paused and rt.engine_id:
            self.start_analysis(slot_num, rt.engine_id, multipv=rt.multipv)

    def set_slot_locked(self, slot_num: int, locked: bool) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        rt = self._slot_states[slot_num]
        rt.locked = bool(locked)
        rt.locked_fen = format_position(self.session.viewed_state) if rt.locked else ""
        self.engine_loaded_changed.emit(self.get_loaded_slots())
        if not rt.locked and rt.analyzing and not rt.paused:
            self.start_analysis(slot_num, rt.engine_id)

    def get_slot_lock_fen(self, slot_num: int) -> str | None:
        slot_num = max(1, min(4, int(slot_num)))
        fen = self._slot_states[slot_num].locked_fen
        return fen or None

    def set_slot_paused(self, slot_num: int, paused: bool) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        rt = self._slot_states[slot_num]
        rt.paused = bool(paused)
        key = self._slot_key(slot_num)
        if rt.paused:
            with self._state_lock:
                self._slot_desired_gen[slot_num] = self._slot_desired_gen.get(slot_num, 0) + 1
                self._slot_gen[slot_num] = self._slot_gen.get(slot_num, 0) + 1
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self._submit_slot_op(
                slot_num,
                lambda: self.engine_manager.stop_analysis(key),
                on_done=lambda _: self.engine_loaded_changed.emit(self.get_loaded_slots()),
                error_title="Pause Engine Failed",
            )
        elif rt.analyzing and rt.engine_id:
            self.start_analysis(slot_num, rt.engine_id)

    def clear_hash(self, slot_num: int) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        key = self._slot_key(slot_num)
        rt = self._slot_states[slot_num]
        was_analyzing = rt.analyzing and not rt.paused and bool(rt.engine_id)
        eid = rt.engine_id

        def _work() -> bool:
            drv = self.engine_manager.get_slot(key)
            if drv is None:
                return False
            drv.clear_hash()
            return True

        def _done(ok: bool) -> None:
            if ok:
                self.status_message.emit(f"Cleared hash on {key}")
                if was_analyzing and eid:
                    self.start_analysis(slot_num, eid)
            else:
                self.status_message.emit(f"No engine loaded on {key}")

        self._submit_bg(_work, on_done=_done, error_title="Clear Hash Failed")

    def send_raw_command(self, slot_target: int | str, command: str) -> None:
        cmd = str(command or "").strip()
        if not cmd:
            return
        key = self._slot_key(slot_target) if isinstance(slot_target, int) else str(slot_target).strip()

        def _work() -> None:
            self.engine_manager.send_raw(key, cmd)

        self._submit_bg(_work, error_title="Send Raw Command Failed")

    def active_slot_keys(self) -> list[tuple[str, str]]:
        """Return [(slot_key, display_label)] for all currently loaded engine slots."""
        status = self.engine_manager.slot_status()
        out: list[tuple[str, str]] = []
        for key, meta in status.items():
            name = str(meta.get("name") or meta.get("id") or key)
            out.append((key, f"{key} ({name})"))
        return out

    # ------------------------------------------------------------------
    # Play / Hint / Demo / Move Now / Auto-Annotate
    # ------------------------------------------------------------------
    def set_side_controllers(self, black: str | None = None, red: str | None = None) -> None:
        if black is not None:
            self.black_controller = black
        if red is not None:
            self.red_controller = red
        self.session.set_game_data(
            black_name=self._controller_display_name(self.black_controller),
            white_name=self._controller_display_name(self.red_controller),
        )
        self._emit_game_changed(restart_unlocked_analysis=False)
        self.play_mode_changed.emit({**self.play_mode_info(), "reset_game": False})

    def play_mode_info(self) -> dict[str, Any]:
        """Describe current side-controller assignment (hvh | vs_bot_black | vs_bot_red | demo)."""
        b_h = self.black_controller == "human"
        r_h = self.red_controller == "human"
        if b_h and r_h:
            return {"mode": "hvh", "engine_id": "", "engine_name": ""}
        if b_h and not r_h:
            return {
                "mode": "vs_bot_black",
                "engine_id": self.red_controller,
                "engine_name": self._controller_display_name(self.red_controller),
            }
        if not b_h and r_h:
            return {
                "mode": "vs_bot_red",
                "engine_id": self.black_controller,
                "engine_name": self._controller_display_name(self.black_controller),
            }
        return {
            "mode": "demo",
            "engine_id": self.black_controller,
            "engine_name": f"{self._controller_display_name(self.black_controller)} vs {self._controller_display_name(self.red_controller)}",
        }

    def play_vs_engine(
        self,
        engine_id: str | None = None,
        *,
        human_side: str = "black",
        reset_game: bool = True,
    ) -> dict[str, Any]:
        """Start a Human vs Engine game (human plays ``black``/1st or ``red``/2nd)."""
        self.stop_demo(restore_controllers=False)
        self.stop_auto_replay()
        self._cancel_play_search_async()

        eid = (engine_id or "").strip()
        if not eid:
            # Prefer currently active bot, then slot 1, then default runnable engine
            for cand in (
                self.red_controller if self.red_controller != "human" else "",
                self.black_controller if self.black_controller != "human" else "",
                self._slot_states[1].engine_id,
            ):
                if cand:
                    cfg = self.engine_manager.get_engine(cand)
                    if cfg is not None and _engine_executable_exists(cfg):
                        eid = cand
                        break
        if not eid:
            eng = self._pick_default_engine()
            if eng is not None:
                eid = eng.id
        if not eid:
            self.error_occurred.emit(
                "No Engine",
                "No runnable engine found. Install or discover an engine first (F11).",
            )
            return self.get_game_payload()

        side = str(human_side or "black").strip().lower()
        if side == "red":
            self.black_controller = eid
            self.red_controller = "human"
        else:
            self.black_controller = "human"
            self.red_controller = eid
        self._pre_demo_controllers = None

        eng_name = self._controller_display_name(eid)
        if reset_game:
            payload = self.new_game()
        else:
            self.session.set_game_data(
                black_name=self._controller_display_name(self.black_controller),
                white_name=self._controller_display_name(self.red_controller),
            )
            payload = self._emit_game_changed(restart_unlocked_analysis=False)
            self._maybe_trigger_engine_turn()
        self.play_mode_changed.emit(
            {**self.play_mode_info(), "human_side": side, "reset_game": bool(reset_game)}
        )
        self.status_message.emit(f"Play vs {eng_name}")
        return payload

    def play_human_vs_human(self, *, reset_game: bool = False) -> dict[str, Any]:
        """Switch both sides to manual Human vs Human control."""
        self.stop_demo(restore_controllers=False)
        self.stop_auto_replay()
        self._cancel_play_search_async()
        self.black_controller = "human"
        self.red_controller = "human"
        self._pre_demo_controllers = None
        if reset_game:
            payload = self.new_game()
        else:
            self.session.set_game_data(black_name="Human", white_name="Human")
            payload = self._emit_game_changed(restart_unlocked_analysis=False)
        self.play_mode_changed.emit(
            {**self.play_mode_info(), "human_side": "both", "reset_game": bool(reset_game)}
        )
        self.status_message.emit("Human vs Human")
        return payload

    def _play_slot_for(self, turn: int, engine_id: str) -> str:
        """Reuse a single play process when both sides use the same engine (avoids 2x 1GB Hash)."""
        preferred = "play_black" if turn == BLACK else "play_white"
        other = "play_white" if turn == BLACK else "play_black"
        cur_pref = self.engine_manager.get_slot(preferred)
        if cur_pref is not None and cur_pref.engine_id == engine_id and cur_pref.is_running():
            return preferred
        cur_other = self.engine_manager.get_slot(other)
        if (
            cur_other is not None
            and cur_other.engine_id == engine_id
            and cur_other.is_running()
            and self.black_controller == self.red_controller
        ):
            return other
        return preferred

    def _hint_slot_for(self, engine_id: str) -> str:
        """Reuse an idle play slot with the same engine before spawning a dedicated hint process."""
        if not self._engine_thinking:
            for key in ("play_white", "play_black"):
                drv = self.engine_manager.get_slot(key)
                if drv is not None and drv.engine_id == engine_id and drv.is_running():
                    return key
        return "play_hint"

    def _effective_search_tc(self) -> TimeControl:
        tc = self.time_control
        if tc.mode == "fischer":
            return TimeControl(
                mode="fischer",
                btime_ms=max(100, self._black_ms),
                wtime_ms=max(100, self._red_ms),
                binc_ms=tc.binc_ms,
                winc_ms=tc.winc_ms,
                move_overhead_ms=tc.move_overhead_ms,
            )
        if tc.mode == "infinite":
            return TimeControl(mode="movetime", movetime_ms=max(200, self.settings.default_movetime_ms))
        return tc

    def _maybe_trigger_engine_turn(self) -> None:
        payload = self.session.to_payload()
        if payload["terminal"] or self._engine_thinking:
            return
        if self.session.view_ply != self.session.total_plies:
            return
        if (
            self.black_controller != "human"
            and self.red_controller != "human"
            and not self.demo_running
        ):
            return
        turn = payload["turn"]
        ctrl = self.black_controller if turn == "black" else self.red_controller
        if ctrl and ctrl != "human":
            self.request_engine_move(ctrl, apply_move_flag=True)

    def request_hint(self, engine_id: str | None = None, movetime_ms: int | None = None) -> None:
        with self.session.lock:
            payload = self.session.to_payload()
            if payload["terminal"] and self.session.view_ply >= self.session.total_plies:
                self.status_message.emit("Hint unavailable: game is already over.")
                return
            st = self.session.viewed_state
            start_st = self.session.start_state
            history = list(self.session.moves[: self.session.view_ply])
            rules_profile = self.session.rules_profile

        eid = (engine_id or self._slot_states[1].engine_id or "").strip()
        if not eid:
            for cand in (
                self.red_controller if self.red_controller != "human" else "",
                self.black_controller if self.black_controller != "human" else "",
            ):
                if cand:
                    cfg = self.engine_manager.get_engine(cand)
                    if cfg is not None and _engine_executable_exists(cfg):
                        eid = cand
                        break
        if not eid:
            eng = self._pick_default_engine()
            if eng is not None:
                eid = eng.id
        if not eid:
            self.error_occurred.emit("No Engine", "Register or discover a runnable engine first (F11).")
            return
        tc = TimeControl(mode="movetime", movetime_ms=max(50, int(movetime_ms or self.settings.default_movetime_ms)))
        self.status_message.emit("Calculating hint...")

        hint_slot = self._hint_slot_for(eid)

        def _work() -> dict[str, Any]:
            drv = self.engine_manager.load_slot(hint_slot, eid)
            go_kwargs: dict[str, Any] = {"rules_profile": rules_profile}
            if _accepts_kwarg(drv.go, "start_state"):
                go_kwargs["start_state"] = start_st
            sr = drv.go(st, history, tc, **go_kwargs)
            cp, score_text = format_score_text(sr.info)
            eval_fm, score_text_fm = _format_score_first_mover(sr.info, st.turn)
            return {
                "slot": hint_slot,
                "engine_id": eid,
                "notation": sr.move.notation,
                "path": list(sr.move.path),
                "score_cp": cp,
                "eval_first_mover_cp": eval_fm,
                "score_text": score_text,
                "score_text_first_mover": score_text_fm,
                "depth": sr.info.depth,
                "nodes": sr.info.nodes,
                "nps": sr.info.nps,
                "elapsed_ms": sr.elapsed_ms,
                "pv": list(sr.info.pv_moves),
                "auto_applied": False,
            }

        def _done(res: dict[str, Any]) -> None:
            self.engine_bestmove.emit(res)
            self.status_message.emit(
                f"Hint: {res['notation']} ({res['score_text_first_mover']}, d{res['depth']})"
            )

        self._submit_bg(_work, on_done=_done, error_title="Hint Failed")

    def request_engine_move(
        self,
        engine_id: str | None = None,
        *,
        apply_move_flag: bool = True,
        auto_continue: bool = True,
    ) -> None:
        if self._engine_thinking:
            return
        with self.session.lock:
            payload = self.session.to_payload()
            if payload["terminal"]:
                return
            cur = self.session.current
            start_st = self.session.start_state
            history = list(self.session.moves)
            rules_profile = self.session.rules_profile

        eid = (engine_id or "").strip() or (
            self.black_controller if cur.turn == BLACK else self.red_controller
        )
        if not eid or eid == "human":
            eid = self._slot_states[1].engine_id
        if not eid:
            eng = self._pick_default_engine()
            if eng is not None:
                eid = eng.id
        if not eid:
            self.error_occurred.emit("No Engine", "Register or discover a runnable engine first (F11).")
            return

        slot_key = self._play_slot_for(cur.turn, eid)
        tc = self._effective_search_tc()
        expected_fen = format_position(cur)
        eng_display_name = self._controller_display_name(eid)
        with self._state_lock:
            self._game_gen += 1
            req_gen = self._game_gen
            self._active_search_gen = req_gen
            self._cancel_requested = False
        self._clock_running = True
        self._last_clock_monotonic = time.monotonic()

        # Route live play thinking info to Slot 1 if Slot 1 isn't already running independent analysis
        display_slot_num = 1 if not self._slot_states[1].analyzing else (
            2 if not self._slot_states[2].analyzing else 0
        )

        self.engine_status_changed.emit(
            {
                "slot": slot_key,
                "slot_num": display_slot_num,
                "from_play": True,
                "engine_id": eid,
                "engine_name": eng_display_name,
                "state": "thinking",
                "detail": "",
            }
        )

        def _on_info(info: EngineInfo) -> None:
            if self._shutdown_done or self._game_gen != req_gen or display_slot_num <= 0:
                return
            cp, score_text = format_score_text(info)
            eval_fm, score_text_fm = _format_score_first_mover(info, cur.turn)
            pv_first_path: list[int] | None = None
            if info.pv_moves:
                try:
                    mv0 = resolve_move_by_notation(cur, info.pv_moves[0])
                    if mv0 is not None:
                        pv_first_path = list(mv0.path)
                except Exception:
                    logger.debug("Could not resolve play PV move %r", info.pv_moves[0])
            self.engine_info_received.emit(
                {
                    "slot": slot_key,
                    "slot_num": display_slot_num,
                    "from_play": True,
                    "engine_id": eid,
                    "engine_name": eng_display_name,
                    "turn": "black" if cur.turn == BLACK else "red",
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
                    "raw_line": info.raw_line,
                }
            )

        def _work() -> dict[str, Any] | None:
            with self._state_lock:
                if self._shutdown_done or self._cancel_requested or self._game_gen != req_gen:
                    return None
                slots_to_pause = [
                    self._slot_key(num)
                    for num, rt in self._slot_states.items()
                    if rt.analyzing and not rt.locked and not rt.paused
                ]
            # Pause unlocked live analysis slots during bot's move search so they don't
            # oversubscribe CPU threads (unlocked slots auto-restart right after the move).
            for skey in slots_to_pause:
                try:
                    self.engine_manager.stop_analysis(skey)
                except Exception:
                    logger.debug("Failed pausing analysis slot %s before play search", skey, exc_info=True)

            drv = self.engine_manager.load_slot(slot_key, eid)
            with self._play_stop_guard:
                with self._state_lock:
                    if self._shutdown_done or self._cancel_requested or self._game_gen != req_gen:
                        return None
                self._running_play_gen = req_gen

            try:
                if len(history) == 0:
                    drv.new_game(rules_profile)
                go_kwargs: dict[str, Any] = {
                    "on_info": _on_info,
                    "rules_profile": rules_profile,
                }
                if _accepts_kwarg(drv.go, "start_state"):
                    go_kwargs["start_state"] = start_st
                sr = drv.go(cur, history, tc, **go_kwargs)
            finally:
                with self._play_stop_guard:
                    if self._running_play_gen == req_gen:
                        self._running_play_gen = None

            cp, score_text = format_score_text(sr.info)
            eval_fm, score_text_fm = _format_score_first_mover(sr.info, cur.turn)
            return {
                "move": sr.move,
                "slot": slot_key,
                "engine_id": eid,
                "notation": sr.move.notation,
                "path": list(sr.move.path),
                "score_cp": cp,
                "eval_first_mover_cp": eval_fm,
                "score_text": score_text,
                "score_text_first_mover": score_text_fm,
                "depth": sr.info.depth,
                "nodes": sr.info.nodes,
                "nps": sr.info.nps,
                "elapsed_ms": sr.elapsed_ms,
                "pv": list(sr.info.pv_moves),
            }

        def _done(res: dict[str, Any] | None) -> None:
            if self._shutdown_done:
                return
            with self._state_lock:
                if self._active_search_gen == req_gen:
                    self._active_search_gen = None
                stale = (
                    res is None
                    or self._cancel_requested
                    or self._shutdown_done
                    or self._game_gen != req_gen
                )
            self.engine_status_changed.emit(
                {"slot": slot_key, "engine_id": eid, "state": "idle", "detail": ""}
            )
            if stale or res is None:
                return
            mv = res.pop("move")
            res["auto_applied"] = apply_move_flag
            if apply_move_flag:
                try:
                    with self.session.lock:
                        if format_position(self.session.current) != expected_fen:
                            return
                        self.session.apply(
                            mv,
                            eval_cp=res["eval_first_mover_cp"],
                            depth=res["depth"],
                            time_ms=int(round(res["elapsed_ms"])),
                        )
                    self._bump_game_gen()
                    self._apply_clock_increment(cur.turn)
                    self._emit_game_changed()
                except Exception as exc:
                    logger.warning("Failed applying engine move %s: %s", mv.notation, exc)
                    self.error_occurred.emit("Apply Engine Move Failed", str(exc))
                    return
            self.engine_bestmove.emit(res)
            payload_after = self.session.to_payload()
            if payload_after["terminal"]:
                if self.demo_running:
                    self.stop_demo(restore_controllers=True)
                return
            if auto_continue:
                both_engines = self.black_controller != "human" and self.red_controller != "human"
                if both_engines:
                    if self.demo_running:
                        self._maybe_trigger_engine_turn()
                elif apply_move_flag:
                    self._maybe_trigger_engine_turn()

        def _err(exc: Exception) -> None:
            if self._shutdown_done:
                return
            with self._state_lock:
                if self._active_search_gen == req_gen:
                    self._active_search_gen = None
                stale = self._cancel_requested or self._shutdown_done or self._game_gen != req_gen
            if self.demo_running:
                self.stop_demo(restore_controllers=True)
            self.engine_status_changed.emit(
                {"slot": slot_key, "engine_id": eid, "state": "error", "detail": str(exc)}
            )
            if not stale:
                self.error_occurred.emit("Engine Move Failed", str(exc))

        async def _play_runner() -> None:
            lock = self._play_search_lock
            try:
                if lock is not None:
                    async with lock:
                        res = await asyncio.to_thread(_work)
                else:
                    res = await asyncio.to_thread(_work)
                if not self._shutdown_done:
                    self._post_gui_callback(lambda r=res: _done(r))
            except Exception as exc:
                if self._shutdown_done:
                    logger.debug("Ignoring play search error during shutdown: %s", exc)
                    return
                self._post_gui_callback(lambda e=exc: _err(e))

        self._submit_coro(_play_runner())

    def move_now(self) -> None:
        """Ask active playing engine(s) to return bestmove immediately (non-blocking)."""
        def _work() -> None:
            with self._play_stop_guard:
                if self._running_play_gen is None:
                    return
                for key in ("play_black", "play_white", "play_hint"):
                    drv = self.engine_manager.get_slot(key)
                    if drv is not None:
                        try:
                            if hasattr(drv, "_send_stop_best_effort"):
                                drv._send_stop_best_effort()
                            else:
                                drv.stop_search()
                        except Exception:
                            logger.debug("Move Now stop failed on %s", key, exc_info=True)

        self._submit_bg(_work, error_title="Move Now Failed")

    def cancel_calculating(self) -> None:
        if self.demo_running or (self.black_controller != "human" and self.red_controller != "human"):
            self.stop_demo(restore_controllers=True)
        else:
            self._cancel_play_search_async()
        self.stop_analysis(None)
        self.engine_status_changed.emit(
            {"slot": "all", "engine_id": "", "state": "idle", "detail": "cancelled"}
        )
        self.status_message.emit("Calculation cancelled")

    def start_demo(
        self,
        black_engine_id: str | None = None,
        red_engine_id: str | None = None,
    ) -> None:
        engines = [e for e in self.engine_manager.list_engines() if _engine_executable_exists(e)]
        if not engines:
            self.error_occurred.emit("Demo Mode", "Register or discover at least 1 runnable engine first (F11).")
            return

        if not self.demo_running and self._pre_demo_controllers is None:
            if self.black_controller == "human" or self.red_controller == "human":
                self._pre_demo_controllers = (self.black_controller, self.red_controller)
            else:
                self._pre_demo_controllers = ("human", engines[0].id)

        b_id = black_engine_id or (
            self.black_controller
            if (self.black_controller != "human" and any(e.id == self.black_controller for e in engines))
            else engines[0].id
        )
        r_id = red_engine_id or (
            self.red_controller
            if (self.red_controller != "human" and any(e.id == self.red_controller for e in engines))
            else (engines[1].id if len(engines) > 1 else engines[0].id)
        )

        # If current game is already over, start fresh so Demo actually plays
        if self.session.to_payload()["terminal"]:
            self.session.reset(
                rules_profile=self.session.rules_profile,
                black_name=self._controller_display_name(b_id),
                white_name=self._controller_display_name(r_id),
            )
            self.reset_clocks()

        self.black_controller = b_id
        self.red_controller = r_id
        self.demo_running = True
        self.session.set_game_data(
            black_name=self._controller_display_name(self.black_controller),
            white_name=self._controller_display_name(self.red_controller),
        )
        self._emit_game_changed(restart_unlocked_analysis=False)
        self.engine_status_changed.emit(
            {"slot": "demo", "engine_id": b_id, "state": "demo_started", "detail": ""}
        )
        self.status_message.emit(f"Demo started: {self.session.black_name} vs {self.session.white_name}")
        self._maybe_trigger_engine_turn()

    def stop_demo(self, *, restore_controllers: bool = True) -> None:
        was_demo = self.demo_running or (
            self.black_controller != "human" and self.red_controller != "human"
        )
        self.demo_running = False
        if not was_demo:
            return

        self._cancel_play_search_async()
        if restore_controllers:
            if self._pre_demo_controllers is not None:
                prev_b, prev_r = self._pre_demo_controllers
                self._pre_demo_controllers = None
                if prev_b != "human" and prev_r != "human":
                    prev_b = "human"
                self.black_controller = prev_b
                self.red_controller = prev_r
            else:
                # Default fallback: return Black to human, keep Red as bot (or human)
                self.black_controller = "human"
            self.session.set_game_data(
                black_name=self._controller_display_name(self.black_controller),
                white_name=self._controller_display_name(self.red_controller),
            )
            self._emit_game_changed(restart_unlocked_analysis=False)
            self.play_mode_changed.emit({**self.play_mode_info(), "reset_game": False})

        self.engine_status_changed.emit(
            {"slot": "demo", "engine_id": "", "state": "demo_stopped", "detail": ""}
        )
        self.status_message.emit("Demo stopped")

    def cancel_auto_annotate(self) -> None:
        """Signal any in-flight auto-annotation job to abort and discard its result."""
        ev = self._annotate_cancel
        if ev is not None:
            ev.set()

    def auto_annotate_current_game(self, engine_id: str, movetime_ms: int = 80) -> threading.Event:
        self.cancel_auto_annotate()
        cancel_ev = threading.Event()
        self._annotate_cancel = cancel_ev
        with self._state_lock:
            req_gen = self._game_gen
        pdn_text = self.export_pdn()
        self.status_message.emit("Auto-annotating current game...")

        def _is_cancelled() -> bool:
            return cancel_ev.is_set() or self._shutdown_done or self._game_gen != req_gen

        def _work() -> tuple[Any, dict[int, int], dict[str, Any]] | None:
            game = parse_pdn_game_at(pdn_text, 0)
            drv = self.engine_manager.spawn_driver(engine_id, slot="annotator", use_global_overrides=True)
            try:
                drv.start()
                drv.new_game(game.rules_profile)
                review = annotate_game(
                    game,
                    drv,
                    movetime_ms=max(20, int(movetime_ms)),
                    on_progress=lambda ply, total: (
                        None
                        if _is_cancelled()
                        else self.auto_analysis_progress.emit(
                            {"ply": ply, "total": total, "done": False, "review": None}
                        )
                    ),
                    cancel_check=_is_cancelled,
                )
            finally:
                drv.close()

            if _is_cancelled():
                return None
            eval_map = {r.ply: r.eval_black_cp for r in review.plies}
            return review.annotated_game, eval_map, review.to_dict()

        def _done(result: tuple[Any, dict[int, int], dict[str, Any]] | None) -> None:
            if self._annotate_cancel is cancel_ev:
                self._annotate_cancel = None
            if result is None or _is_cancelled():
                if not self._shutdown_done:
                    self.status_message.emit("Auto-annotation cancelled")
                return
            annotated_game, eval_map, review_dict = result
            self.session.load_pdn_game(annotated_game, evals=eval_map)
            self._emit_game_changed(restart_unlocked_analysis=False)
            self.auto_analysis_progress.emit(
                {
                    "ply": review_dict.get("total_plies", 0),
                    "total": review_dict.get("total_plies", 0),
                    "done": True,
                    "review": review_dict,
                }
            )
            self.status_message.emit("Auto-annotation complete")

        def _err(exc: Exception) -> None:
            if self._annotate_cancel is cancel_ev:
                self._annotate_cancel = None
            if _is_cancelled():
                return
            self.auto_analysis_progress.emit(
                {"ply": 0, "total": 1, "done": True, "error": str(exc), "review": None}
            )
            self.error_occurred.emit("Auto-Annotation Failed", str(exc))

        self._submit_bg(_work, on_done=_done, on_error=_err, error_title="Auto-Annotation Failed")
        return cancel_ev

    # ------------------------------------------------------------------
    # Concurrent Tournament / Gauntlet / SPRT Helpers
    # ------------------------------------------------------------------
    def list_tournaments(self) -> list[dict[str, Any]]:
        return self.tournament_runner.list_tournaments()

    def get_tournament(self, tid: str) -> dict[str, Any]:
        return _normalize_tournament_payload(self.tournament_runner.get_tournament(tid))

    def create_and_start_tournament(
        self,
        spec: TournamentSpec | dict[str, Any],
        *,
        auto_start: bool = True,
    ) -> dict[str, Any]:
        t_spec = spec if isinstance(spec, TournamentSpec) else TournamentSpec.from_dict(spec)
        created = self.tournament_runner.create_tournament(t_spec)
        tid = created["meta"]["id"]
        if auto_start:
            self.tournament_runner.start(tid)
        norm = self.get_tournament(tid)
        self.tournament_event.emit({"event": "started", "tournament": norm})
        return norm

    def stop_tournament(self) -> None:
        self._submit_bg(
            self.tournament_runner.stop,
            on_done=lambda _: self.status_message.emit("Tournament stopped"),
            error_title="Stop Tournament Failed",
        )

    def resume_tournament(self, tid: str) -> dict[str, Any]:
        self.tournament_runner.resume(tid)
        norm = self.get_tournament(tid)
        self.tournament_event.emit({"event": "resumed", "tournament": norm})
        return norm

    def export_tournament(self, tid: str, fmt: str = "pgn") -> tuple[str, str]:
        return self.tournament_runner.get_export_content(tid, fmt)
