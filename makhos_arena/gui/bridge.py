"""Thread-safe Qt6 <-> Python backend bridge (`ArenaController`) for MakhosArena.

Runs a dedicated background ``asyncio`` event loop thread for all engine
subprocesses, dual/multi-slot live analysis, hints, engine-vs-engine Demo mode,
auto-annotation, and concurrent Tournament/Gauntlet/SPRT execution so the Qt6
GUI thread never blocks.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import shutil
import threading
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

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
from ..pdn import build_pdn_game, parse_pdn_game_at
from ..presets import discover_bundled_engines
from ..session import LiveGameSession, format_score_text, turn_int, turn_str
from ..tournament import TournamentRunner, TournamentSpec, TournamentStore
from ..tournament.payload import normalize_tournament_payload as _normalize_tournament_payload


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
    tournament_event = Signal(dict)
    auto_analysis_progress = Signal(dict)
    settings_changed = Signal(dict)
    status_message = Signal(str)
    error_occurred = Signal(str, str)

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
        self.demo_running: bool = False
        self._engine_thinking: bool = False
        self._cancel_requested: bool = False
        self._shutdown_done: bool = False
        self._game_gen: int = 0
        self._state_lock = threading.RLock()

        # Tracked analysis slots 1..4
        self._slot_states: dict[int, SlotRuntimeState] = {
            i: SlotRuntimeState(slot_num=i, multipv=3 if i == 1 else 1)
            for i in range(1, 5)
        }

        # Debug log ring buffer for Debug Console (F4)
        self._debug_history: list[dict[str, Any]] = []
        self._debug_lock = threading.RLock()

        # Dedicated background asyncio event loop thread
        self._loop_ready = threading.Event()
        self._bg_loop: asyncio.AbstractEventLoop | None = None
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
                    pass
            loop.close()

    def _submit_coro(self, coro: Any) -> asyncio.Future[Any] | None:
        loop = self._bg_loop
        if self._shutdown_done or loop is None or loop.is_closed():
            try:
                coro.close()
            except Exception:
                pass
            return None
        return asyncio.run_coroutine_threadsafe(coro, loop)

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
                    on_done(res)
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
                elif not self._shutdown_done:
                    self.error_occurred.emit(error_title, str(exc))

        self._submit_coro(_runner())

    def shutdown(self) -> None:
        """Cleanly stop timers, active searches, tournaments, engines, and background loop."""
        with self._state_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
            self.demo_running = False
            self._cancel_requested = True

        try:
            self._clock_timer.stop()
            self._replay_timer.stop()
        except Exception:
            pass

        try:
            self.engine_manager.remove_debug_listener(self._on_debug_log)
            self.tournament_runner.remove_event_listener(self._on_tournament_event)
        except Exception:
            pass

        try:
            self.tournament_runner.close()
        except Exception:
            pass
        try:
            self.engine_manager.close()
        except Exception:
            pass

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

    def _on_tournament_event(self, event: dict[str, Any]) -> None:
        if self._shutdown_done:
            return
        tid = event.get("tournament_id") or event.get("id")
        if tid:
            try:
                detail = self.tournament_runner.get_tournament(tid)
                norm = _normalize_tournament_payload(detail)
                self.tournament_event.emit(
                    {"event": event.get("type", "update"), "tournament": norm}
                )
                return
            except Exception:
                pass
        self.tournament_event.emit({"event": event.get("type", "update"), "raw": event})

    # ------------------------------------------------------------------
    # Settings & Overrides
    # ------------------------------------------------------------------
    def get_settings(self) -> ArenaSettings:
        return self.settings

    def update_settings(self, patch: dict[str, Any]) -> ArenaSettings:
        self.settings = self.store.update_settings(patch)
        if "clock_paused" in patch:
            self._clock_paused = bool(self.settings.clock_paused)
        self.settings_changed.emit(self.settings.to_dict())
        return self.settings

    def update_overrides(self, patch: dict[str, Any]) -> GlobalOverrides:
        merged = self.settings.global_overrides.to_dict()
        merged.update(patch)
        self.settings = self.store.update_settings({"global_overrides": merged})
        self.settings_changed.emit(self.settings.to_dict())
        return self.settings.global_overrides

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
        self._bump_game_gen()
        self.stop_demo()
        self.stop_auto_replay()
        self.cancel_calculating()
        profile = rules_profile or self.settings.default_rules_profile or "project"
        start_st = parse_position(fen) if (fen and fen.strip()) else None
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

    def _controller_display_name(self, ctrl: str) -> str:
        if not ctrl or ctrl == "human":
            return "Human"
        cfg = self.engine_manager.get_engine(ctrl)
        return cfg.name if cfg else ctrl

    def make_move_by_notation(self, notation: str, *, truncate_at_view: bool = True) -> dict[str, Any]:
        self.stop_auto_replay()
        prev_turn = self.session.viewed_state.turn
        self.session.make_move_by_notation(notation, truncate_at_view=truncate_at_view)
        self._bump_game_gen()
        self._apply_clock_increment(prev_turn)
        payload = self._emit_game_changed()
        self._maybe_trigger_engine_turn()
        return payload

    def make_move_by_path(self, path: list[int], *, truncate_at_view: bool = True) -> dict[str, Any]:
        self.stop_auto_replay()
        prev_turn = self.session.viewed_state.turn
        self.session.make_move_by_path(path, truncate_at_view=truncate_at_view)
        self._bump_game_gen()
        self._apply_clock_increment(prev_turn)
        payload = self._emit_game_changed()
        self._maybe_trigger_engine_turn()
        return payload

    def undo(self, steps: int = 1) -> dict[str, Any]:
        self._bump_game_gen()
        self.stop_demo()
        self.stop_auto_replay()
        self.session.undo(steps)
        return self._emit_game_changed()

    def take_back_turn(self) -> dict[str, Any]:
        """Undo back to the human player's previous turn (2 plies vs engine, 1 ply otherwise)."""
        self._bump_game_gen()
        self.stop_demo()
        self.stop_auto_replay()
        self.cancel_calculating()
        steps = 1
        vs_bot = (self.black_controller == "human") != (self.red_controller == "human")
        if vs_bot and self.session.total_plies >= 2:
            cur_turn = "black" if self.session.viewed_state.turn == BLACK else "red"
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
        self._bump_game_gen()
        self.session.cut_beginning(ply)
        return self._emit_game_changed()

    def cut_end(self, ply: int | None = None) -> dict[str, Any]:
        self._bump_game_gen()
        self.session.cut_end(ply)
        return self._emit_game_changed()

    def resign(self, side: str | None = None) -> dict[str, Any]:
        self._bump_game_gen()
        self.stop_demo()
        self.session.resign(side)
        self._clock_running = False
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def adjudicate(self, result: str, reason: str = "adjudicated") -> dict[str, Any]:
        self._bump_game_gen()
        self.stop_demo()
        self.session.adjudicate(result, reason=reason)
        self._clock_running = False
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def offer_draw(self) -> dict[str, Any]:
        self._bump_game_gen()
        self.stop_demo()
        self.session.offer_draw()
        self._clock_running = False
        return self._emit_game_changed(restart_unlocked_analysis=False)

    def set_game_data(
        self,
        *,
        black_name: str | None = None,
        white_name: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self.session.set_game_data(black_name=black_name, white_name=white_name, tags=tags)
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
        self._bump_game_gen()
        self.stop_demo()
        self.session.set_position_fen(fen, rules_profile=rules_profile)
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
        st = State(
            board=tuple(int(x) for x in board),
            turn=turn_int(turn),
            reversible_plies=max(0, int(reversible_plies)),
            ply=0,
        )
        return self.set_position_fen(format_position(st))

    def copy_game_to_temp(self, name: str | None = None) -> dict[str, Any]:
        entry = self.session.copy_to_temp(name=name)
        self.status_message.emit(f"Copied to Temp: {entry.name}")
        return entry.to_dict()

    def list_temp_games(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self.session.temp_games]

    def load_temp_game(self, index: int) -> dict[str, Any]:
        self._bump_game_gen()
        self.session.load_temp_game(index)
        return self._emit_game_changed()

    def delete_temp_game(self, index: int) -> bool:
        return self.session.delete_temp_game(index)

    def export_pdn(self) -> str:
        return self.session.export_pdn()

    def export_notation(self) -> str:
        return self.session.export_notation_text()

    def import_pdn(self, pgn_text: str, index: int = 0) -> dict[str, Any]:
        self._bump_game_gen()
        self.stop_demo()
        self.session.import_pdn(pgn_text, index=index)
        return self._emit_game_changed()

    def save_pdn_file(self, path: str | Path) -> Path:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.export_pdn(), encoding="utf-8")
        self.add_recent_file(str(out))
        self.status_message.emit(f"Saved: {out.name}")
        return out

    def open_pdn_file(self, path: str | Path, index: int = 0) -> dict[str, Any]:
        p = Path(path)
        text = p.read_text(encoding="utf-8", errors="replace")
        payload = self.import_pdn(text, index=index)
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
        return cfg.to_dict()

    def delete_engine(self, engine_id: str) -> bool:
        deleted = self.engine_manager.delete_engine(engine_id)
        if deleted:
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
        movetime_ms: int = 400,
        callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.status_message.emit("Running FreedMark SpeedTest...")

        def _work() -> dict[str, Any]:
            return self.engine_manager.run_speedtest(engine_id, movetime_ms=movetime_ms)

        def _done(res: dict[str, Any]) -> None:
            self.engine_status_changed.emit(
                {
                    "slot": "speedtest",
                    "engine_id": engine_id or "",
                    "state": "speedtest_done",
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

    def get_loaded_slots(self) -> dict[str, dict[str, Any]]:
        status = self.engine_manager.slot_status()
        out: dict[str, dict[str, Any]] = {}
        for num, rt in self._slot_states.items():
            key = self._slot_key(num)
            meta = dict(status.get(key) or {})
            if meta or rt.engine_id:
                cfg = self.engine_manager.get_engine(rt.engine_id) if rt.engine_id else None
                out[key] = {
                    "slot": key,
                    "slot_num": num,
                    "engine_id": meta.get("engine_id") or rt.engine_id,
                    "name": meta.get("name") or (cfg.name if cfg else ""),
                    "protocol": meta.get("protocol") or (cfg.protocol if cfg else ""),
                    "running": bool(meta.get("running", False)),
                    "analyzing": rt.analyzing,
                    "locked": rt.locked,
                    "locked_fen": rt.locked_fen,
                    "paused": rt.paused,
                    "multipv": rt.multipv,
                    "options": meta.get("options") or (cfg.discovered_options if cfg else []),
                }
        return out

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

        self._submit_bg(_work, on_done=_done, error_title="Load Engine Failed")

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

        def _work() -> None:
            self.engine_manager.unload_slot(key)

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.engine_status_changed.emit(
                {"slot": key, "engine_id": old_id, "state": "unloaded", "detail": ""}
            )

        self._submit_bg(_work, on_done=_done, error_title="Unload Engine Failed")

    def restart_engine_slot(self, slot_num: int) -> None:
        slot_num = max(1, min(4, int(slot_num)))
        rt = self._slot_states[slot_num]
        eid = rt.engine_id
        if not eid:
            return
        was_analyzing = rt.analyzing
        key = self._slot_key(slot_num)

        def _work() -> None:
            self.engine_manager.unload_slot(key)
            self.engine_manager.load_slot(key, eid)

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            if was_analyzing:
                self.start_analysis(slot_num, eid)

        self._submit_bg(_work, on_done=_done, error_title="Restart Engine Failed")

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
            engines = self.engine_manager.list_engines()
            if not engines:
                self.error_occurred.emit("No Engine", "Register or discover an engine first (F11).")
                return
            eid = engines[0].id
        rt.engine_id = eid
        if multipv is not None:
            rt.multipv = max(1, min(24, int(multipv)))
        rt.paused = False
        rt.analyzing = True

        target_fen = fen or (rt.locked_fen if rt.locked and rt.locked_fen else "")
        st = parse_position(target_fen) if target_fen else self.session.viewed_state
        rules_profile = self.session.rules_profile
        key = self._slot_key(slot_num)
        mpv = rt.multipv

        def _on_info(info: EngineInfo) -> None:
            if self._shutdown_done:
                return
            cp, score_text = format_score_text(info)
            eval_fm = (
                cp
                if (cp is not None and st.turn == BLACK)
                else (-cp if cp is not None else None)
            )
            pv_first_path: list[int] | None = None
            if info.pv_moves:
                try:
                    mv = resolve_move_by_notation(st, info.pv_moves[0])
                    if mv is not None:
                        pv_first_path = list(mv.path)
                except Exception:
                    pass
            self.engine_info_received.emit(
                {
                    "slot": key,
                    "slot_num": slot_num,
                    "engine_id": eid,
                    "depth": info.depth,
                    "seldepth": info.seldepth,
                    "multipv": info.multipv or 1,
                    "score_cp": cp,
                    "eval_first_mover_cp": eval_fm,
                    "score_text": score_text,
                    "nodes": info.nodes,
                    "nps": info.nps,
                    "time_ms": info.time_ms,
                    "pv": list(info.pv_moves),
                    "pv_first_path": pv_first_path,
                    "raw_line": info.raw_line,
                }
            )

        def _work() -> None:
            self.engine_manager.load_slot(key, eid)
            self.engine_manager.start_analysis(
                key,
                st,
                [],
                multipv=mpv,
                on_info=_on_info,
                rules_profile=rules_profile,
            )

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.engine_status_changed.emit(
                {"slot": key, "engine_id": eid, "state": "analyzing", "detail": ""}
            )

        def _err(exc: Exception) -> None:
            rt.analyzing = False
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.error_occurred.emit("Analysis Error", str(exc))

        self._submit_bg(_work, on_done=_done, on_error=_err)

    def stop_analysis(self, slot_num: int | None = None) -> None:
        if slot_num is None:
            for rt in self._slot_states.values():
                rt.analyzing = False
            target_key = None
        else:
            slot_num = max(1, min(4, int(slot_num)))
            self._slot_states[slot_num].analyzing = False
            target_key = self._slot_key(slot_num)

        def _work() -> None:
            self.engine_manager.stop_analysis(target_key)

        def _done(_: Any) -> None:
            self.engine_loaded_changed.emit(self.get_loaded_slots())
            self.engine_status_changed.emit(
                {"slot": target_key or "all", "engine_id": "", "state": "stopped", "detail": ""}
            )

        self._submit_bg(_work, on_done=_done, error_title="Stop Analysis Failed")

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
        if rt.paused:
            self.engine_manager.stop_analysis(self._slot_key(slot_num))
            self.engine_loaded_changed.emit(self.get_loaded_slots())
        elif rt.analyzing and rt.engine_id:
            self.start_analysis(slot_num, rt.engine_id)

    def clear_hash(self, slot_num: int) -> None:
        key = self._slot_key(slot_num)

        def _work() -> None:
            drv = self.engine_manager.get_slot(key)
            if drv is None:
                return
            try:
                drv.set_option("Clear Hash", None)
            except Exception:
                drv.new_game(self.session.rules_profile)

        self._submit_bg(
            _work,
            on_done=lambda _: self.status_message.emit(f"Cleared hash on {key}"),
            error_title="Clear Hash Failed",
        )

    def send_raw_command(self, slot_num: int, command: str) -> None:
        cmd = str(command or "").strip()
        if not cmd:
            return
        key = self._slot_key(slot_num)

        def _work() -> None:
            self.engine_manager.send_raw(key, cmd)

        self._submit_bg(_work, error_title="Send Raw Command Failed")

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
        self.stop_demo()
        self.stop_auto_replay()
        self.cancel_calculating()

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
        self.status_message.emit(f"Play vs {eng_name}")
        return payload

    def play_human_vs_human(self, *, reset_game: bool = False) -> dict[str, Any]:
        """Switch both sides to manual Human vs Human control."""
        self.stop_demo()
        self.stop_auto_replay()
        self.cancel_calculating()
        self.black_controller = "human"
        self.red_controller = "human"
        if reset_game:
            payload = self.new_game()
        else:
            self.session.set_game_data(black_name="Human", white_name="Human")
            payload = self._emit_game_changed(restart_unlocked_analysis=False)
        self.status_message.emit("Human vs Human")
        return payload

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
        turn = payload["turn"]
        ctrl = self.black_controller if turn == "black" else self.red_controller
        if ctrl and ctrl != "human":
            self.request_engine_move(ctrl, apply_move_flag=True)

    def request_hint(self, engine_id: str | None = None, movetime_ms: int | None = None) -> None:
        eid = engine_id or self._slot_states[1].engine_id
        if not eid:
            engines = self.engine_manager.list_engines()
            if not engines:
                self.error_occurred.emit("No Engine", "Register or discover an engine first (F11).")
                return
            eid = engines[0].id
        st = self.session.viewed_state
        rules_profile = self.session.rules_profile
        tc = TimeControl(mode="movetime", movetime_ms=max(50, int(movetime_ms or self.settings.default_movetime_ms)))

        def _work() -> dict[str, Any]:
            drv = self.engine_manager.load_slot("play_hint", eid)
            sr = drv.go(st, [], tc, rules_profile=rules_profile)
            cp, score_text = format_score_text(sr.info)
            eval_fm = cp if (cp is not None and st.turn == BLACK) else (-cp if cp is not None else None)
            return {
                "slot": "play_hint",
                "engine_id": eid,
                "notation": sr.move.notation,
                "path": list(sr.move.path),
                "score_cp": cp,
                "eval_first_mover_cp": eval_fm,
                "score_text": score_text,
                "depth": sr.info.depth,
                "nodes": sr.info.nodes,
                "nps": sr.info.nps,
                "elapsed_ms": sr.elapsed_ms,
                "pv": list(sr.info.pv_moves),
                "auto_applied": False,
            }

        def _done(res: dict[str, Any]) -> None:
            self.engine_bestmove.emit(res)
            self.status_message.emit(f"Hint: {res['notation']} ({res['score_text']}, d{res['depth']})")

        self._submit_bg(_work, on_done=_done, error_title="Hint Failed")

    def request_engine_move(
        self,
        engine_id: str | None = None,
        *,
        apply_move_flag: bool = True,
    ) -> None:
        if self._engine_thinking:
            return
        with self.session.lock:
            payload = self.session.to_payload()
            if payload["terminal"]:
                return
            cur = self.session.current
            history = list(self.session.moves)
            rules_profile = self.session.rules_profile

        eid = engine_id or (
            self.black_controller if cur.turn == BLACK else self.red_controller
        )
        if not eid or eid == "human":
            eid = self._slot_states[1].engine_id
        if not eid:
            engines = self.engine_manager.list_engines()
            if not engines:
                self.error_occurred.emit("No Engine", "Register or discover an engine first (F11).")
                return
            eid = engines[0].id

        slot_key = "play_black" if cur.turn == BLACK else "play_white"
        tc = self._effective_search_tc()
        expected_fen = format_position(cur)
        with self._state_lock:
            req_gen = self._game_gen
            self._engine_thinking = True
            self._cancel_requested = False
        self._clock_running = True
        self._last_clock_monotonic = time.monotonic()
        self.engine_status_changed.emit(
            {"slot": slot_key, "engine_id": eid, "state": "thinking", "detail": ""}
        )

        def _on_info(info: EngineInfo) -> None:
            if self._shutdown_done or self._game_gen != req_gen:
                return
            cp, score_text = format_score_text(info)
            eval_fm = cp if (cp is not None and cur.turn == BLACK) else (-cp if cp is not None else None)
            self.engine_info_received.emit(
                {
                    "slot": slot_key,
                    "slot_num": 1 if cur.turn == BLACK else 2,
                    "engine_id": eid,
                    "depth": info.depth,
                    "seldepth": info.seldepth,
                    "multipv": info.multipv or 1,
                    "score_cp": cp,
                    "eval_first_mover_cp": eval_fm,
                    "score_text": score_text,
                    "nodes": info.nodes,
                    "nps": info.nps,
                    "time_ms": info.time_ms,
                    "pv": list(info.pv_moves),
                    "pv_first_path": None,
                    "raw_line": info.raw_line,
                }
            )

        def _work() -> dict[str, Any]:
            drv = self.engine_manager.load_slot(slot_key, eid)
            if len(history) == 0:
                drv.new_game(rules_profile)
            sr = drv.go(cur, history, tc, on_info=_on_info, rules_profile=rules_profile)
            cp, score_text = format_score_text(sr.info)
            eval_fm = cp if (cp is not None and cur.turn == BLACK) else (-cp if cp is not None else None)
            return {
                "move": sr.move,
                "slot": slot_key,
                "engine_id": eid,
                "notation": sr.move.notation,
                "path": list(sr.move.path),
                "score_cp": cp,
                "eval_first_mover_cp": eval_fm,
                "score_text": score_text,
                "depth": sr.info.depth,
                "nodes": sr.info.nodes,
                "nps": sr.info.nps,
                "elapsed_ms": sr.elapsed_ms,
                "pv": list(sr.info.pv_moves),
            }

        def _done(res: dict[str, Any]) -> None:
            with self._state_lock:
                self._engine_thinking = False
                stale = self._cancel_requested or self._shutdown_done or self._game_gen != req_gen
            self.engine_status_changed.emit(
                {"slot": slot_key, "engine_id": eid, "state": "idle", "detail": ""}
            )
            if stale:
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
                    self.error_occurred.emit("Apply Engine Move Failed", str(exc))
                    return
            self.engine_bestmove.emit(res)
            if self.demo_running or (apply_move_flag and not self.session.to_payload()["terminal"]):
                self._maybe_trigger_engine_turn()

        def _err(exc: Exception) -> None:
            with self._state_lock:
                self._engine_thinking = False
                self.demo_running = False
                stale = self._cancel_requested or self._shutdown_done or self._game_gen != req_gen
            self.engine_status_changed.emit(
                {"slot": slot_key, "engine_id": eid, "state": "error", "detail": str(exc)}
            )
            if not stale:
                self.error_occurred.emit("Engine Move Failed", str(exc))

        self._submit_bg(_work, on_done=_done, on_error=_err)

    def move_now(self) -> None:
        """Ask active searching engine(s) to return bestmove immediately."""
        for key in ("play_black", "play_white", "engine1", "engine2"):
            drv = self.engine_manager.get_slot(key)
            if drv is not None:
                try:
                    drv.stop_search()
                except Exception:
                    pass

    def cancel_calculating(self) -> None:
        with self._state_lock:
            self._cancel_requested = True
            self._game_gen += 1
        self.demo_running = False
        self.move_now()
        self.stop_analysis(None)

    def start_demo(
        self,
        black_engine_id: str | None = None,
        red_engine_id: str | None = None,
    ) -> None:
        engines = self.engine_manager.list_engines()
        if not engines:
            self.error_occurred.emit("Demo Mode", "Register or discover at least 1 engine first (F11).")
            return
        b_id = black_engine_id or (self.black_controller if self.black_controller != "human" else engines[0].id)
        r_id = red_engine_id or (
            self.red_controller
            if self.red_controller != "human"
            else (engines[1].id if len(engines) > 1 else engines[0].id)
        )
        self.set_side_controllers(black=b_id, red=r_id)
        self.demo_running = True
        self.status_message.emit(f"Demo started: {self.session.black_name} vs {self.session.white_name}")
        self._maybe_trigger_engine_turn()

    def stop_demo(self) -> None:
        if self.demo_running:
            self.demo_running = False
            self.status_message.emit("Demo stopped")

    def auto_annotate_current_game(self, engine_id: str, movetime_ms: int = 80) -> None:
        pdn_text = self.export_pdn()
        self.status_message.emit("Auto-annotating current game...")

        def _work() -> dict[str, Any]:
            game = parse_pdn_game_at(pdn_text, 0)
            drv = self.engine_manager.spawn_driver(engine_id, slot="annotator", use_global_overrides=True)
            try:
                drv.start()
                drv.new_game(game.rules_profile)
                review = annotate_game(
                    game,
                    drv,
                    movetime_ms=max(20, int(movetime_ms)),
                    on_progress=lambda ply, total: self.auto_analysis_progress.emit(
                        {"ply": ply, "total": total, "done": False, "review": None}
                    ),
                )
            finally:
                drv.close()

            eval_map = {r.ply: r.eval_black_cp for r in review.plies}
            self.session.load_pdn_game(review.annotated_game, evals=eval_map)
            return review.to_dict()

        def _done(review_dict: dict[str, Any]) -> None:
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

        self._submit_bg(_work, on_done=_done, error_title="Auto-Annotation Failed")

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
        return self.get_tournament(tid)

    def stop_tournament(self) -> None:
        self._submit_bg(
            self.tournament_runner.stop,
            on_done=lambda _: self.status_message.emit("Tournament stopped"),
            error_title="Stop Tournament Failed",
        )

    def resume_tournament(self, tid: str) -> dict[str, Any]:
        self.tournament_runner.resume(tid)
        return self.get_tournament(tid)

    def export_tournament(self, tid: str, fmt: str = "pgn") -> tuple[str, str]:
        return self.tournament_runner.get_export_content(tid, fmt)
