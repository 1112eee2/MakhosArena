"""Plugin bridge wrapping any Python ``GauntletAdapter`` as a first-class EngineDriver.

Loads any module exposing ``create_adapter(**kwargs) -> GauntletAdapter`` (such as
``limakhos_adapter.py``, ``next_move_adapter.py``, ``alphazero_adapter.py``, or
custom community Python/Rust/Node/PyTorch adapters) and seamlessly translates
``makhos_arena.core.State`` / ``Move`` objects across module boundaries.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Sequence

from ..config import EngineConfig, GlobalOverrides
from ..core import Move, State, legal_moves
from .base import (
    EngineDriver,
    EngineInfo,
    EngineProcessError,
    EngineProtocolError,
    EngineTimeoutError,
    SearchResult,
    TimeControl,
    resolve_engine_move,
)

_MODULE_IMPORT_LOCK = threading.Lock()
_LOADED_MODULES: dict[tuple[str, int], Any] = {}


def _convert_state_for_adapter(
    module: Any,
    state: State,
    history: Sequence[Move],
) -> tuple[Any, list[Any]]:
    """Convert ``makhos_arena.core`` State/Moves into the adapter module's State/Move types."""
    adapter_state_cls = getattr(module, "GameState", None)
    adapter_move_cls = getattr(module, "Move", None)
    if adapter_state_cls is None or adapter_state_cls is State:
        return state, list(history)

    # Construct matching State using identical dataclass fields (board, turn, reversible_plies, ply)
    a_state = adapter_state_cls(
        board=tuple(state.board),
        turn=int(state.turn),
        reversible_plies=int(state.reversible_plies),
        ply=int(state.ply),
    )
    a_history: list[Any] = []
    if adapter_move_cls is not None and adapter_move_cls is not Move:
        for mv in history:
            a_history.append(
                adapter_move_cls(
                    path=tuple(mv.path),
                    captures=tuple(mv.captures),
                    promotes=bool(mv.promotes),
                )
            )
    else:
        a_history = list(history)
    return a_state, a_history


class AdapterDriver(EngineDriver):
    """EngineDriver plugin bridge for Python ``GauntletAdapter`` scripts."""

    def __init__(
        self,
        config: EngineConfig,
        *,
        slot: str = "",
        overrides: GlobalOverrides | None = None,
    ) -> None:
        super().__init__(config, slot=slot)
        self._overrides = overrides
        self._runtime_kwargs: dict[str, Any] = dict(config.adapter_kwargs)
        self._module: Any = None
        self._adapter: Any = None
        self._adapter_meta: dict[str, Any] = {}

    def _build_kwargs(self) -> dict[str, Any]:
        kwargs = dict(self._runtime_kwargs)
        # Apply compatible global overrides (e.g. threads) without breaking adapters that don't take them
        if self._overrides and self._overrides.enabled:
            if self._overrides.threads is not None and "threads" in kwargs:
                kwargs["threads"] = int(self._overrides.threads)
        return kwargs

    def start(self) -> None:
        with self._io_lock:
            if self.is_running():
                return
            path_str = self.config.resolved_adapter_path()
            if not path_str:
                raise EngineProcessError(
                    f"Adapter engine {self.engine_id!r} missing adapter_path"
                )
            path = Path(path_str).resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Adapter script not found: {path}")

            mtime_ns = path.stat().st_mtime_ns
            cache_key = (str(path), mtime_ns)
            with _MODULE_IMPORT_LOCK:
                module = _LOADED_MODULES.get(cache_key)
                if module is None:
                    parent = str(path.parent)
                    grandparent = str(path.parent.parent)
                    for p in (grandparent, parent):
                        if p not in sys.path:
                            sys.path.insert(0, p)

                    mod_name = (
                        f"makhos_arena_plugin_{self.engine_id.replace('-', '_')}_"
                        f"{abs(hash((str(path), mtime_ns))) % 1000000}"
                    )
                    spec = importlib.util.spec_from_file_location(mod_name, str(path))
                    if spec is None or spec.loader is None:
                        raise ImportError(f"Failed to load adapter module spec from {path}")
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[mod_name] = module
                    spec.loader.exec_module(module)
                    _LOADED_MODULES[cache_key] = module

            factory = getattr(module, "create_adapter", None)
            if not callable(factory):
                raise EngineProcessError(
                    f"Adapter {path} does not export callable create_adapter(**kwargs)"
                )

            kwargs = self._build_kwargs()
            self._record_debug("sys", f"load adapter: {path.name} kwargs={kwargs}")
            adapter = factory(**kwargs)
            self._module = module
            self._adapter = adapter
            try:
                self._adapter_meta = dict(adapter.metadata() or {})
            except Exception:
                self._adapter_meta = {}
            adapter_name = getattr(adapter, "name", "")
            if adapter_name and not self.config.name:
                self.name = str(adapter_name)
            self._record_debug(
                "sys",
                f"adapter ready: {adapter_name} ({self._adapter_meta.get('strength_config', '')})",
            )

    def is_running(self) -> bool:
        return self._adapter is not None

    def set_option(self, name: str, value: Any) -> None:
        self._runtime_kwargs[name] = value
        self._record_debug("sys", f"adapter option recorded: {name}={value}")
        ad = self._adapter
        if ad is not None:
            setter = getattr(ad, "set_option", None)
            if callable(setter):
                try:
                    setter(name, value)
                except Exception as exc:
                    self._record_debug("sys", f"adapter set_option({name!r}) failed: {exc}")

    def apply_overrides(
        self,
        overrides: GlobalOverrides | None,
        *,
        rules_profile: str = "project",
    ) -> None:
        del rules_profile
        self._overrides = overrides
        if overrides and overrides.enabled and overrides.threads is not None:
            if "threads" in self._runtime_kwargs:
                self.set_option("threads", int(overrides.threads))

    def new_game(self, rules_profile: str = "project") -> None:
        del rules_profile
        self.stop_search()
        with self._io_lock:
            if not self.is_running():
                self.start()
            assert self._adapter is not None
            self._record_debug("out", "start_game([])")
            self._adapter.start_game([])

    def _extract_info(self, move: Move, elapsed_ms: float) -> EngineInfo:
        """Pull telemetry (depth/nodes/score/sims) from adapter attributes if exposed."""
        info = EngineInfo(
            time_ms=int(elapsed_ms),
            pv_moves=[move.notation],
            engine_id=self.engine_id,
            slot=self.slot,
        )
        ad = self._adapter
        if ad is None:
            return info

        # 1. NextMoveAdapter exposes last_response JSON dict
        resp = getattr(ad, "last_response", None)
        if isinstance(resp, dict) and resp:
            if resp.get("depth") is not None:
                info.depth = int(resp["depth"])
            if resp.get("nodes") is not None:
                info.nodes = int(resp["nodes"])
            if resp.get("score") is not None:
                st = resp.get("scoreType")
                if st == "win":
                    info.score_mate = int(resp.get("mateIn") or 1)
                elif st == "loss":
                    info.score_mate = -int(resp.get("mateIn") or 1)
                else:
                    info.score_cp = int(resp["score"])
            if resp.get("source") == "tablebase":
                st_tb = str(resp.get("scoreType") or "").lower()
                if st_tb == "win":
                    info.score_tb = 1
                elif st_tb == "loss":
                    info.score_tb = -1
                elif st_tb == "draw":
                    info.score_tb = 0

        # 2. AlphaZeroAdapter exposes last_stats dict (sims, chosen_q, chosen_visits)
        stats = getattr(ad, "last_stats", None)
        if isinstance(stats, dict) and stats:
            sims = int(stats.get("sims") or 0)
            info.nodes = sims
            info.depth = max(1, int(round(sims ** 0.35))) if sims > 0 else 1
            q = stats.get("chosen_q")
            if isinstance(q, (int, float)):
                # Convert MCTS value [-1, 1] to pseudo-centipawns for eval bar/chart compatibility
                clamped = max(-0.995, min(0.995, float(q)))
                info.score_cp = int(round(clamped * 600.0))
            info.raw_line = (
                f"mcts sims={sims} vis={stats.get('chosen_visits')}/{stats.get('root_visits')} "
                f"q={stats.get('chosen_q')}"
            )

        # 3. LimakhosAdapter / UCI-like adapters expose last_info string
        last_info = getattr(ad, "last_info", None)
        if isinstance(last_info, str) and last_info:
            info.raw_line = last_info

        if info.nodes > 0 and elapsed_ms > 0:
            info.nps = int(info.nodes * 1000.0 / max(1.0, elapsed_ms))
        return info

    def _go_unlocked(
        self,
        state: State,
        history: Sequence[Move],
        tc: TimeControl | dict[str, Any],
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> SearchResult:
        del rules_profile, start_state
        tc = TimeControl.coerce(tc)
        legal = legal_moves(state)
        if not legal:
            raise EngineProtocolError("go() called on terminal state with no legal moves")

        with self._io_lock:
            if not self.is_running():
                self.start()
            adapter = self._adapter
            assert adapter is not None
            mt_ms = max(1, int(tc.effective_movetime_ms(state.turn)))
            timeout_sec = tc.compute_hard_timeout_sec(state.turn)
            a_state, a_hist = _convert_state_for_adapter(self._module, state, history)
            self._record_debug("out", f"choose_move(movetime_ms={mt_ms}, ply={state.ply})")
            t0 = time.perf_counter()

            result_box: list[Any] = []
            err_box: list[BaseException] = []
            done_evt = threading.Event()

            def _invoke() -> None:
                try:
                    result_box.append(adapter.choose_move(a_state, mt_ms, a_hist))
                except BaseException as exc:
                    err_box.append(exc)
                finally:
                    done_evt.set()

            worker = threading.Thread(
                target=_invoke,
                name=f"adapter-go-{self.engine_id}",
                daemon=True,
            )
            worker.start()
            if not done_evt.wait(timeout=timeout_sec):
                raise EngineTimeoutError(
                    f"Adapter engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s)"
                )
            if err_box:
                raise err_box[0]
            raw_mv = result_box[0]
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

        raw_notation = getattr(raw_mv, "notation", str(raw_mv))
        move = resolve_engine_move(state, raw_notation)
        info = self._extract_info(move, elapsed_ms)
        self._record_debug(
            "in",
            f"bestmove {move.notation} ({elapsed_ms:.1f}ms) {info.raw_line}".strip(),
        )
        if on_info is not None:
            on_info(info)
        return SearchResult(
            move=move,
            info=info,
            elapsed_ms=elapsed_ms,
            raw_move=raw_notation,
            info_lines=[info],
        )

    def go(
        self,
        state: State,
        history: Sequence[Move],
        tc: TimeControl | dict[str, Any],
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> SearchResult:
        self.stop_search()
        return self._go_unlocked(
            state,
            history,
            tc,
            on_info=on_info,
            rules_profile=rules_profile,
            start_state=start_state,
        )

    def analyze_infinite(
        self,
        state: State,
        history: Sequence[Move],
        multipv: int = 1,
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> None:
        del multipv
        self.stop_search()
        if not legal_moves(state):
            return
        if not self.is_running():
            self.start()

        self._analysis_stop.clear()

        def _worker() -> None:
            # Progressive timed calls (adapters only expose movetime_ms)
            for ms in (120, 350, 900, 2000):
                if self._analysis_stop.is_set() or not self.is_running():
                    break
                try:
                    self._go_unlocked(
                        state,
                        history,
                        TimeControl(mode="movetime", movetime_ms=ms),
                        on_info=on_info,
                        rules_profile=rules_profile,
                        start_state=start_state,
                    )
                except Exception as exc:
                    self._record_debug("sys", f"adapter analyze ended: {exc}")
                    break

        self._analysis_thread = threading.Thread(
            target=_worker,
            name=f"adapter-analyze-{self.engine_id}",
            daemon=True,
        )
        self._analysis_thread.start()

    def stop_search(self) -> None:
        self._analysis_stop.set()
        th = self._analysis_thread
        if th is not None and th is not threading.current_thread() and th.is_alive():
            th.join(timeout=5.0)
        if th is not threading.current_thread():
            self._analysis_thread = None

    def send_raw(self, cmd: str) -> None:
        self._record_debug(
            "sys",
            f"Adapter protocol does not accept raw stdin commands (ignored: {cmd!r})",
        )

    def metadata(self) -> dict[str, Any]:
        return {
            **self._adapter_meta,
            **super().metadata(),
        }

    def close(self) -> None:
        self.stop_search()
        ad = self._adapter
        self._adapter = None
        if ad is not None:
            try:
                ad.close()
            except Exception:
                pass
