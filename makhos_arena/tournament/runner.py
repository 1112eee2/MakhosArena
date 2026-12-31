"""Concurrent multi-worker Tournament, Gauntlet, Round-Robin & Paired-SPRT scheduler.

Features:
- Formats: ``match`` (H2H), ``gauntlet`` (anchor vs N opponents), ``round_robin``
  (all pairs), and ``sprt`` (paired-opening H2H with live Pentanomial LLR auto-stop).
- Color-swapped balanced paired openings (deterministic generator or imported PGN/FEN).
- Concurrent worker pool (``workers=1..N``) with isolated engine subprocesses per worker
  and automatic crash/timeout recovery (restarts dead engines without losing state).
- Strict ``makhos_arena.core`` referee supporting ``project`` (80-ply+3-fold),
  ``invincible2`` (clockless+3-fold), and ``tca2025`` (32-ply king-only).
- Toggleable symmetric resign & draw adjudication + configurable ``movetime``,
  ``fischer`` (base+inc), and ``depth`` time controls.
- Crash-safe pause / resume / stop via :class:`TournamentStore` (JSONL cursor).
- Automatic ``.pgn``, ``.html``, ``.md``, and ``.csv`` report exports on completion
  (and on-demand via ``export_reports()``).
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import threading
import time
from typing import Any, Callable
import uuid

from ..config import GlobalOverrides
from ..core import (
    BLACK,
    Move,
    apply_move,
    format_position,
    initial_state,
    legal_moves,
    outcome,
    parse_position,
    rules_for_profile,
)
from ..engines.base import (
    EngineDriver,
    EngineError,
    EngineInfo,
    EngineProcessError,
    EngineProtocolError,
    EngineTimeoutError,
    TimeControl,
)
from ..engines.manager import EngineManager
from ..openings import OpeningLine, generate_openings, load_openings_from_text
from ..pdn import build_pdn_game, format_move_annotation, format_pdn_match
from ..stats import (
    GameOutcome,
    compute_crosstable,
    compute_match_stats,
    compute_sprt,
    export_tournament_csv,
    export_tournament_html,
    export_tournament_markdown,
)
from .store import TournamentStore

logger = logging.getLogger(__name__)


def _effective_stm_cp(info: EngineInfo) -> int | None:
    """Normalize cp/mate/tb scores into an effective side-to-move centipawn value."""
    if info.score_mate is not None:
        return 10000 if int(info.score_mate) > 0 else -10000
    if info.score_tb is not None:
        tb = int(info.score_tb)
        return 9000 if tb > 0 else (-9000 if tb < 0 else 0)
    if info.score_cp is not None:
        return int(info.score_cp)
    return None


def _with_game_indices(games: list[dict[str, Any]], *, offset: int = 0) -> list[dict[str, Any]]:
    """Ensure every recent game record exposes ``index`` alongside ``round``."""
    out: list[dict[str, Any]] = []
    for pos, g in enumerate(games, start=offset + 1):
        item = dict(g)
        if "index" not in item:
            item["index"] = item.get("round", pos)
        out.append(item)
    return out


@dataclass
class AdjudicationConfig:
    """Optional symmetric resign/draw adjudication (default OFF for pure play-to-end)."""

    resign_enabled: bool = False
    resign_cp: int = 800
    resign_plies: int = 5
    draw_enabled: bool = False
    draw_min_ply: int = 60
    draw_cp: int = 15
    draw_plies: int = 12
    max_plies: int = 400

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AdjudicationConfig":
        if not data:
            return cls()
        return cls(
            resign_enabled=bool(data.get("resign_enabled", False)),
            resign_cp=max(100, int(data.get("resign_cp", 800))),
            resign_plies=max(2, int(data.get("resign_plies", 5))),
            draw_enabled=bool(data.get("draw_enabled", False)),
            draw_min_ply=max(10, int(data.get("draw_min_ply", 60))),
            draw_cp=max(0, int(data.get("draw_cp", 15))),
            draw_plies=max(2, int(data.get("draw_plies", 12))),
            max_plies=max(40, int(data.get("max_plies", 400))),
        )


@dataclass
class SprtConfig:
    """Generalized Pentanomial SPRT bounds for ``format == 'sprt'``."""

    elo0: float = 0.0
    elo1: float = 10.0
    alpha: float = 0.05
    beta: float = 0.05

    def __post_init__(self) -> None:
        self.elo0 = float(self.elo0)
        self.elo1 = float(self.elo1)
        self.alpha = float(self.alpha)
        self.beta = float(self.beta)
        if not (0.0 < self.alpha < 1.0):
            raise ValueError(f"SPRT alpha must be in (0, 1), got {self.alpha!r}")
        if not (0.0 < self.beta < 1.0):
            raise ValueError(f"SPRT beta must be in (0, 1), got {self.beta!r}")
        if self.elo1 <= self.elo0:
            raise ValueError(f"SPRT elo1 ({self.elo1!r}) must be > elo0 ({self.elo0!r})")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SprtConfig":
        if not data:
            return cls()
        return cls(
            elo0=float(data.get("elo0", 0.0)),
            elo1=float(data.get("elo1", 10.0)),
            alpha=float(data.get("alpha", 0.05)),
            beta=float(data.get("beta", 0.05)),
        )


@dataclass
class TournamentSpec:
    """Full tournament definition (serialized into ``meta.json``)."""

    title: str = "MakhosArena Tournament"
    format: str = "gauntlet"  # "match" | "gauntlet" | "round_robin" | "sprt"
    engine_ids: list[str] = field(default_factory=list)
    anchor_engine_id: str = ""  # For gauntlet/match/sprt; defaults to engine_ids[0]
    pairs_per_matchup: int = 10
    workers: int = 1
    rules_profile: str = "project"  # "project" | "invincible2" | "tca2025"
    time_control: TimeControl = field(default_factory=TimeControl)
    opening_plies: int = 2
    opening_seed: int = 20261215
    include_startpos: bool = True
    openings_text: str = ""  # Optional pasted/loaded PGN/PDN/FEN opening suite
    use_global_overrides: bool = True
    adjudication: AdjudicationConfig = field(default_factory=AdjudicationConfig)
    sprt: SprtConfig = field(default_factory=SprtConfig)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["time_control"] = self.time_control.to_dict()
        d["adjudication"] = self.adjudication.to_dict()
        d["sprt"] = self.sprt.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TournamentSpec":
        fmt = str(data.get("format", "gauntlet")).lower().strip()
        if fmt not in ("match", "gauntlet", "round_robin", "sprt"):
            raise ValueError(f"Unsupported tournament format: {fmt!r}")
        raw_eids = [str(x).strip() for x in (data.get("engine_ids") or []) if str(x).strip()]
        eids = list(dict.fromkeys(raw_eids))
        if len(eids) < 2:
            raise ValueError("Tournament requires at least 2 distinct engine_ids")
        anchor = str(data.get("anchor_engine_id") or "").strip() or eids[0]
        if anchor not in eids:
            eids.insert(0, anchor)
        return cls(
            title=str(data.get("title") or "MakhosArena Tournament").strip(),
            format=fmt,
            engine_ids=eids,
            anchor_engine_id=anchor,
            pairs_per_matchup=max(1, int(data.get("pairs_per_matchup", 10))),
            workers=max(1, min(16, int(data.get("workers", 1)))),
            rules_profile=str(data.get("rules_profile", "project")).lower(),
            time_control=TimeControl.from_dict(data.get("time_control")),
            opening_plies=max(0, int(data.get("opening_plies", 2))),
            opening_seed=int(data.get("opening_seed", 20261215)),
            include_startpos=bool(data.get("include_startpos", True)),
            openings_text=str(data.get("openings_text") or ""),
            use_global_overrides=bool(data.get("use_global_overrides", True)),
            adjudication=AdjudicationConfig.from_dict(data.get("adjudication")),
            sprt=SprtConfig.from_dict(data.get("sprt")),
        )


@dataclass(slots=True)
class _ScheduledGame:
    game_key: str
    round_num: int
    pair_index: int
    game_in_pair: int  # 1 or 2
    black_id: str
    white_id: str
    opening: OpeningLine


def _build_schedule(spec: TournamentSpec) -> list[_ScheduledGame]:
    """Generate deterministic color-swapped paired game schedule."""
    if spec.openings_text.strip():
        loaded = load_openings_from_text(
            spec.openings_text,
            fmt="auto",
            max_plies=spec.opening_plies if spec.opening_plies > 0 else None,
            shuffle=True,
            seed=spec.opening_seed,
        )
        if not loaded:
            raise ValueError("No valid openings parsed from openings_text")
        openings = [loaded[i % len(loaded)] for i in range(spec.pairs_per_matchup)]
    else:
        openings = generate_openings(
            spec.pairs_per_matchup,
            opening_plies=spec.opening_plies,
            seed=spec.opening_seed,
            include_startpos=spec.include_startpos,
        )

    matchups: list[tuple[str, str]] = []
    if spec.format in ("match", "sprt"):
        opp = next((e for e in spec.engine_ids if e != spec.anchor_engine_id), spec.engine_ids[1])
        matchups.append((spec.anchor_engine_id, opp))
    elif spec.format == "gauntlet":
        for eid in spec.engine_ids:
            if eid != spec.anchor_engine_id:
                matchups.append((spec.anchor_engine_id, eid))
    elif spec.format == "round_robin":
        for i in range(len(spec.engine_ids)):
            for j in range(i + 1, len(spec.engine_ids)):
                matchups.append((spec.engine_ids[i], spec.engine_ids[j]))

    schedule: list[_ScheduledGame] = []
    round_num = 1
    for m_idx, (eng_a, eng_b) in enumerate(matchups):
        for p_idx, opening in enumerate(openings):
            # Color-swapped pair: Game 1 A=BLACK vs B=RED, Game 2 B=BLACK vs A=RED
            schedule.append(
                _ScheduledGame(
                    game_key=f"m{m_idx:02d}_p{p_idx:03d}_g1",
                    round_num=round_num,
                    pair_index=m_idx * spec.pairs_per_matchup + p_idx,
                    game_in_pair=1,
                    black_id=eng_a,
                    white_id=eng_b,
                    opening=opening,
                )
            )
            round_num += 1
            schedule.append(
                _ScheduledGame(
                    game_key=f"m{m_idx:02d}_p{p_idx:03d}_g2",
                    round_num=round_num,
                    pair_index=m_idx * spec.pairs_per_matchup + p_idx,
                    game_in_pair=2,
                    black_id=eng_b,
                    white_id=eng_a,
                    opening=opening,
                )
            )
            round_num += 1
    return schedule


def _format_tc_tag(tc: TimeControl) -> str:
    if tc.mode == "fischer":
        return f"{tc.btime_ms / 1000.0:.1f}+{tc.binc_ms / 1000.0:.2f}"
    if tc.mode == "depth":
        return f"depth {tc.depth or 8}"
    if tc.mode == "nodes":
        return f"nodes {tc.nodes or 100000}"
    return f"movetime {tc.movetime_ms}ms"


class _WorkerPool:
    """Thread-local engine driver cache per worker thread with automatic crash restart."""

    def __init__(
        self,
        engine_manager: EngineManager,
        use_global_overrides: bool,
        overrides: GlobalOverrides | None,
    ) -> None:
        self._mgr = engine_manager
        self._use_overrides = use_global_overrides
        self._overrides = overrides
        self._local = threading.local()
        self._all_drivers: list[EngineDriver] = []
        self._lock = threading.Lock()

    def _prune_driver(self, drv: EngineDriver) -> None:
        with self._lock:
            try:
                self._all_drivers.remove(drv)
            except ValueError:
                pass

    def get_driver(self, engine_id: str) -> EngineDriver:
        cache: dict[str, EngineDriver] = getattr(self._local, "drivers", None)
        if cache is None:
            cache = {}
            self._local.drivers = cache
        drv = cache.get(engine_id)
        if drv is not None and drv.is_running():
            return drv
        if drv is not None:
            cache.pop(engine_id, None)
            self._prune_driver(drv)
            try:
                drv.close()
            except Exception as exc:
                logger.warning("Failed to close dead worker driver %s: %s", engine_id, exc)
        drv = self._mgr.spawn_driver(
            engine_id,
            slot=f"tourn-{threading.get_ident() % 10000}",
            use_global_overrides=self._use_overrides,
            overrides=self._overrides,
        )
        try:
            drv.start()
        except BaseException:
            try:
                drv.close()
            except Exception as close_exc:
                logger.warning("Failed to close worker driver %s after start failure: %s", engine_id, close_exc)
            raise
        cache[engine_id] = drv
        with self._lock:
            self._all_drivers.append(drv)
        return drv

    def restart_driver(self, engine_id: str) -> None:
        cache: dict[str, EngineDriver] | None = getattr(self._local, "drivers", None)
        if cache and engine_id in cache:
            drv = cache.pop(engine_id)
            self._prune_driver(drv)
            try:
                drv.close()
            except Exception as exc:
                logger.warning("Failed to close worker driver %s on restart: %s", engine_id, exc)

    def stop_all(self) -> None:
        with self._lock:
            drivers = list(self._all_drivers)
        for drv in drivers:
            try:
                drv.stop_search()
            except Exception as exc:
                logger.warning("Failed to interrupt worker driver %s: %s", drv.engine_id, exc)

    def close_all(self) -> None:
        with self._lock:
            drivers = list(self._all_drivers)
            self._all_drivers.clear()
        for drv in drivers:
            try:
                drv.close()
            except Exception as exc:
                logger.warning("Failed to close worker driver %s: %s", drv.engine_id, exc)


class TournamentRunner:
    """High-level controller managing tournament creation, execution, resume, and export."""

    def __init__(
        self,
        engine_manager: EngineManager,
        store: TournamentStore | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.engine_manager = engine_manager
        self.store = store or TournamentStore()
        self._lock = threading.RLock()
        self._event_listeners: list[Callable[[dict[str, Any]], None]] = []
        if on_event is not None:
            self._event_listeners.append(on_event)

        self._active_tid: str | None = None
        self._active_thread: threading.Thread | None = None
        self._active_pool: _WorkerPool | None = None
        self._active_meta: dict[str, Any] | None = None
        self._active_summary: dict[str, Any] | None = None
        self._active_games: list[dict[str, Any]] = []
        self._pause_event = threading.Event()
        self._pause_event.set()  # set = running, clear = paused
        self._stop_event = threading.Event()
        self._live_games: dict[str, dict[str, Any]] = {}

    def add_event_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._event_listeners:
                self._event_listeners.append(cb)

    def remove_event_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if cb in self._event_listeners:
                self._event_listeners.remove(cb)

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = {"type": event_type, "ts": round(time.time(), 3), **payload}
        with self._lock:
            listeners = list(self._event_listeners)
        for cb in listeners:
            try:
                cb(msg)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Tournament Lifecycle
    # ------------------------------------------------------------------
    def create_tournament(
        self,
        spec: TournamentSpec | dict[str, Any],
        *,
        tid: str | None = None,
    ) -> dict[str, Any]:
        parsed = spec if isinstance(spec, TournamentSpec) else TournamentSpec.from_dict(spec)
        for eid in parsed.engine_ids:
            if self.engine_manager.get_engine(eid) is None:
                raise KeyError(f"Tournament references unknown engine_id: {eid!r}")
        if not tid:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            tid = f"tourn_{stamp}_{uuid.uuid4().hex[:6]}"
        meta = self.store.create(tid, parsed.to_dict())
        schedule = _build_schedule(parsed)
        summary = self._compute_summary(tid, parsed, [], len(schedule))
        self.store.save_summary(tid, summary)
        return {"meta": meta, "summary": summary}

    def list_tournaments(self) -> list[dict[str, Any]]:
        return self.store.list_tournaments()

    def get_tournament(self, tid: str) -> dict[str, Any]:
        with self._lock:
            if (
                self._active_tid == tid
                and self.is_running()
                and self._active_meta is not None
            ):
                total_g = len(self._active_games)
                tail = self._active_games[-100:]
                offset = max(0, total_g - len(tail))
                return {
                    "meta": dict(self._active_meta),
                    "summary": dict(self._active_summary) if self._active_summary is not None else None,
                    "games_count": total_g,
                    "recent_games": _with_game_indices(tail, offset=offset),
                    "live_games": list(self._live_games.values()),
                }
        meta = self.store.load_meta(tid)
        if meta is None:
            raise KeyError(f"Tournament not found: {tid!r}")
        summary = self.store.load_summary(tid)
        games = self.store.load_games(tid)
        with self._lock:
            live = list(self._live_games.values()) if self._active_tid == tid else []
        tail = games[-100:]
        offset = max(0, len(games) - len(tail))
        return {
            "meta": meta,
            "summary": summary,
            "games_count": len(games),
            "recent_games": _with_game_indices(tail, offset=offset),
            "live_games": live,
        }

    def is_running(self) -> bool:
        with self._lock:
            return self._active_thread is not None and self._active_thread.is_alive()

    def start(self, tid: str) -> dict[str, Any]:
        """Start or resume a tournament in a background coordinator thread."""
        with self._lock:
            if self.is_running():
                raise RuntimeError(
                    f"Tournament {self._active_tid!r} is already running; stop or pause it first"
                )
            meta = self.store.load_meta(tid)
            if meta is None:
                raise KeyError(f"Tournament not found: {tid!r}")
            self._stop_event.clear()
            self._pause_event.set()
            self._active_tid = tid
            self._live_games.clear()
            updated_meta = self.store.update_meta(tid, status="running", error="")
            self._active_meta = dict(updated_meta)
            self._active_summary = self.store.load_summary(tid)
            self._active_games = [
                g for g in self.store.load_games(tid)
                if g.get("result") in ("1-0", "0-1", "1/2-1/2")
            ]
            self._active_thread = threading.Thread(
                target=self._run_loop,
                args=(tid,),
                name=f"tournament-{tid}",
                daemon=True,
            )
            self._active_thread.start()
        self._emit("tournament_status", {"tid": tid, "status": "running"})
        return self.get_tournament(tid)

    def pause(self) -> None:
        with self._lock:
            tid = self._active_tid
            if not self.is_running() or not tid:
                return
            self._pause_event.clear()
            meta = self.store.update_meta(tid, status="paused")
            self._active_meta = dict(meta)
        self._emit("tournament_status", {"tid": tid, "status": "paused"})

    def resume(self, tid: str | None = None) -> dict[str, Any]:
        stopping_th: threading.Thread | None = None
        with self._lock:
            if (
                self.is_running()
                and not self._stop_event.is_set()
                and (tid is None or tid == self._active_tid)
            ):
                self._pause_event.set()
                assert self._active_tid is not None
                meta = self.store.update_meta(self._active_tid, status="running")
                self._active_meta = dict(meta)
                active = self._active_tid
                self._emit("tournament_status", {"tid": active, "status": "running"})
                return self.get_tournament(active)
            if self.is_running() and self._stop_event.is_set():
                stopping_th = self._active_thread
        if stopping_th is not None and stopping_th.is_alive():
            stopping_th.join(timeout=5.0)
        if tid is None:
            raise RuntimeError("No tournament specified to resume")
        return self.start(tid)

    def stop(self, tid: str | None = None, *, wait_sec: float = 15.0) -> None:
        with self._lock:
            active_tid = self._active_tid
            if tid is not None and active_tid != tid:
                return
            th = self._active_thread
            pool = self._active_pool
            if active_tid is None and th is None:
                return
            self._stop_event.set()
            self._pause_event.set()
        if pool is not None:
            pool.stop_all()
        if th is not None and th.is_alive():
            th.join(timeout=wait_sec)
        if th is not None and th.is_alive() and pool is not None:
            logger.warning(
                "Tournament %s did not stop within %.1fs; force-closing engine drivers",
                active_tid,
                wait_sec,
            )
            pool.close_all()
            th.join(timeout=3.0)
        if active_tid:
            transitioned = False
            meta = self.store.load_meta(active_tid)
            if meta and meta.get("status") in ("running", "paused"):
                updated = self.store.update_meta(active_tid, status="stopped")
                with self._lock:
                    if self._active_tid == active_tid and self._active_meta is not None:
                        self._active_meta = dict(updated)
                transitioned = True
            if transitioned:
                self._emit("tournament_status", {"tid": active_tid, "status": "stopped"})

    def wait_until_done(self, timeout: float | None = None) -> dict[str, Any] | None:
        th = self._active_thread
        tid = self._active_tid
        if th is not None:
            th.join(timeout=timeout)
        return self.get_tournament(tid) if tid else None

    # ------------------------------------------------------------------
    # Single Game Execution (Authoritative core.py Referee)
    # ------------------------------------------------------------------
    def _play_single_game(
        self,
        tid: str,
        spec: TournamentSpec,
        job: _ScheduledGame,
        pool: _WorkerPool,
        name_map: dict[str, str],
    ) -> dict[str, Any]:
        rules = rules_for_profile(spec.rules_profile)
        black_name = name_map.get(job.black_id, job.black_id)
        white_name = name_map.get(job.white_id, job.white_id)
        opening = job.opening

        state = opening.start
        history: list[Move] = []
        comments: list[str] = []
        rep_counts: Counter[tuple[tuple[int, ...], int]] = Counter({state.position_key: 1})
        for mv in opening.moves:
            state = apply_move(state, mv, validate=False)
            history.append(mv)
            comments.append("book")
            rep_counts[state.position_key] += 1

        tc_base = spec.time_control
        rem_black_ms = int(tc_base.btime_ms)
        rem_white_ms = int(tc_base.wtime_ms)
        base_mtg = int(tc_base.movestogo) if (tc_base.movestogo is not None and tc_base.movestogo > 0) else None
        mtg_black: int | None = base_mtg
        mtg_white: int | None = base_mtg

        side_metrics: dict[str, dict[str, Any]] = {
            "black": {"moves": 0, "total_ms": 0.0, "max_ms": 0.0, "illegal": 0, "timeouts": 0, "crashes": 0},
            "white": {"moves": 0, "total_ms": 0.0, "max_ms": 0.0, "illegal": 0, "timeouts": 0, "crashes": 0},
        }

        resign_streak_black = 0
        resign_streak_white = 0
        draw_streak = 0
        adj = spec.adjudication

        result_str = "*"
        termination = ""
        t_game_start = time.perf_counter()

        try:
            drv_black = pool.get_driver(job.black_id)
            drv_white = pool.get_driver(job.white_id)
            drv_black.new_game(spec.rules_profile)
            if job.white_id != job.black_id:
                drv_white.new_game(spec.rules_profile)
        except Exception as exc:
            pool.restart_driver(job.black_id)
            pool.restart_driver(job.white_id)
            raise RuntimeError(f"Engine start failed for game {job.game_key}: {exc}") from exc

        def _update_live(last_mv: str = "", last_cp: int | None = None) -> None:
            snap = {
                "game_key": job.game_key,
                "index": job.round_num,
                "round": job.round_num,
                "black": black_name,
                "white": white_name,
                "opening": opening.label or "startpos",
                "ply": len(history),
                "last_move": last_mv,
                "last_cp": last_cp,
                "fen": format_position(state),
            }
            with self._lock:
                self._live_games[job.game_key] = snap
            self._emit("tournament_live_move", {"tid": tid, "live_game": dict(snap), **snap})

        _update_live()

        try:
            while True:
                if self._stop_event.is_set():
                    result_str = "*"
                    termination = "aborted"
                    break

                st_out = outcome(state, repetition_count=rep_counts[state.position_key], rules=rules)
                if st_out.terminal:
                    result_str = st_out.result_str
                    termination = st_out.reason
                    break

                if len(history) >= adj.max_plies:
                    result_str = "1/2-1/2"
                    termination = "max_plies"
                    break

                is_black = state.turn == BLACK
                side_key = "black" if is_black else "white"
                eid = job.black_id if is_black else job.white_id
                drv = pool.get_driver(eid)

                move_tc = TimeControl(
                    mode=tc_base.mode,
                    movetime_ms=tc_base.movetime_ms,
                    btime_ms=max(10, rem_black_ms),
                    wtime_ms=max(10, rem_white_ms),
                    binc_ms=tc_base.binc_ms,
                    winc_ms=tc_base.winc_ms,
                    movestogo=(mtg_black if is_black else mtg_white),
                    depth=tc_base.depth,
                    nodes=tc_base.nodes,
                    move_overhead_ms=tc_base.move_overhead_ms,
                    hard_timeout_ms=tc_base.hard_timeout_ms,
                )

                try:
                    sr = drv.go(
                        state,
                        history,
                        move_tc,
                        rules_profile=spec.rules_profile,
                        start_state=opening.start,
                    )
                except EngineProtocolError:
                    side_metrics[side_key]["illegal"] += 1
                    result_str = "0-1" if is_black else "1-0"
                    termination = f"{side_key}_illegal_move"
                    break
                except EngineTimeoutError:
                    side_metrics[side_key]["timeouts"] += 1
                    pool.restart_driver(eid)
                    result_str = "0-1" if is_black else "1-0"
                    termination = f"{side_key}_timeout"
                    break
                except (EngineProcessError, EngineError, Exception) as exc:
                    if self._stop_event.is_set():
                        result_str = "*"
                        termination = "aborted"
                        break
                    logger.warning(
                        "Engine %s crashed on game %s ply %d: %s",
                        eid,
                        job.game_key,
                        len(history) + 1,
                        exc,
                    )
                    side_metrics[side_key]["crashes"] += 1
                    pool.restart_driver(eid)
                    result_str = "0-1" if is_black else "1-0"
                    termination = f"{side_key}_crash"
                    break

                if self._stop_event.is_set():
                    result_str = "*"
                    termination = "aborted"
                    break

                # Verify legality strictly via core.py
                if sr.move not in legal_moves(state):
                    side_metrics[side_key]["illegal"] += 1
                    result_str = "0-1" if is_black else "1-0"
                    termination = f"{side_key}_illegal_move"
                    break

                dt_ms = float(sr.elapsed_ms)
                sm = side_metrics[side_key]
                sm["moves"] += 1
                sm["total_ms"] += dt_ms
                if dt_ms > sm["max_ms"]:
                    sm["max_ms"] = dt_ms

                # Update Fischer clocks if active (subtract spent and check flag BEFORE adding increment)
                if tc_base.mode == "fischer":
                    spent = max(0, int(round(dt_ms)) - int(tc_base.move_overhead_ms))
                    if is_black:
                        rem_black_ms -= spent
                        if rem_black_ms <= 0:
                            side_metrics["black"]["timeouts"] += 1
                            result_str = "0-1"
                            termination = "black_time_forfeit"
                            break
                        rem_black_ms += int(tc_base.binc_ms)
                        if mtg_black is not None:
                            mtg_black = mtg_black - 1 if mtg_black > 1 else base_mtg
                    else:
                        rem_white_ms -= spent
                        if rem_white_ms <= 0:
                            side_metrics["white"]["timeouts"] += 1
                            result_str = "1-0"
                            termination = "white_time_forfeit"
                            break
                        rem_white_ms += int(tc_base.winc_ms)
                        if mtg_white is not None:
                            mtg_white = mtg_white - 1 if mtg_white > 1 else base_mtg

                state = apply_move(state, sr.move, validate=False)
                history.append(sr.move)
                rep_counts[state.position_key] += 1

                stm_cp = _effective_stm_cp(sr.info)
                eval_black_cp = (
                    (stm_cp if is_black else -stm_cp) if stm_cp is not None else None
                )
                comments.append(
                    format_move_annotation(
                        cp=eval_black_cp,
                        depth=sr.info.depth if sr.info.depth > 0 else None,
                        time_ms=int(round(dt_ms)),
                        nodes=sr.info.nodes if sr.info.nodes > 0 else None,
                    )
                )
                _update_live(sr.move.notation, eval_black_cp)

                # Optional symmetric resign / draw adjudication (using Black-perspective cp)
                if eval_black_cp is None:
                    resign_streak_black = 0
                    resign_streak_white = 0
                    draw_streak = 0
                else:
                    if adj.resign_enabled:
                        resign_streak_black = (
                            resign_streak_black + 1 if eval_black_cp <= -adj.resign_cp else 0
                        )
                        resign_streak_white = (
                            resign_streak_white + 1 if eval_black_cp >= adj.resign_cp else 0
                        )
                        if resign_streak_black >= adj.resign_plies:
                            result_str = "0-1"
                            termination = "adjudication_resign"
                            break
                        if resign_streak_white >= adj.resign_plies:
                            result_str = "1-0"
                            termination = "adjudication_resign"
                            break
                    if adj.draw_enabled:
                        if len(history) >= adj.draw_min_ply:
                            draw_streak = draw_streak + 1 if abs(eval_black_cp) <= adj.draw_cp else 0
                            if draw_streak >= adj.draw_plies:
                                result_str = "1/2-1/2"
                                termination = "adjudication_draw"
                                break
                        else:
                            draw_streak = 0
        finally:
            with self._lock:
                self._live_games.pop(job.game_key, None)

        elapsed_sec = round(time.perf_counter() - t_game_start, 2)
        for sk in ("black", "white"):
            m = side_metrics[sk]
            m["avg_ms"] = round(m["total_ms"] / m["moves"], 2) if m["moves"] else 0.0
            m["max_ms"] = round(m["max_ms"], 2)
            del m["total_ms"]

        return {
            "game_key": job.game_key,
            "index": job.round_num,
            "round": job.round_num,
            "pair_index": job.pair_index,
            "game_in_pair": job.game_in_pair,
            "black_id": job.black_id,
            "white_id": job.white_id,
            "black": black_name,
            "white": white_name,
            "opening": opening.label or "startpos",
            "start_fen": format_position(opening.start),
            "start_reversible_plies": int(opening.start.reversible_plies),
            "moves": [m.notation for m in history],
            "comments": comments,
            "plies": len(history),
            "result": result_str,
            "termination": termination,
            "elapsed_sec": elapsed_sec,
            "side_metrics": side_metrics,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
        }

    # ------------------------------------------------------------------
    # Summary, SPRT & Exports
    # ------------------------------------------------------------------
    def _compute_summary(
        self,
        tid: str,
        spec: TournamentSpec,
        games: list[dict[str, Any]],
        total_scheduled: int,
    ) -> dict[str, Any]:
        name_map = {
            eid: (self.engine_manager.get_engine(eid).name if self.engine_manager.get_engine(eid) else eid)
            for eid in spec.engine_ids
        }
        player_names = [name_map[eid] for eid in spec.engine_ids]
        anchor_name = name_map.get(spec.anchor_engine_id, spec.anchor_engine_id)

        outcomes = [
            GameOutcome(
                black=g["black"],
                white=g["white"],
                result=g["result"],
                pair_index=g.get("pair_index"),
                opening=g.get("opening", ""),
                plies=int(g.get("plies", 0)),
                termination=g.get("termination", ""),
            )
            for g in games
            if g.get("result") in ("1-0", "0-1", "1/2-1/2")
        ]
        crosstable = compute_crosstable(outcomes, players=player_names)

        # Pairwise head-to-head stats (anchor vs each opponent, or A vs B for match/SPRT)
        h2h_stats: dict[str, Any] = {}
        overall_pairs: list[tuple[float, float]] = []
        overall_singles: list[float] = []

        for opp_id in spec.engine_ids:
            if opp_id == spec.anchor_engine_id:
                continue
            opp_name = name_map[opp_id]
            by_pair: dict[int, list[float]] = {}
            for g in games:
                res = g.get("result")
                if res not in ("1-0", "0-1", "1/2-1/2"):
                    continue
                if {g["black_id"], g["white_id"]} != {spec.anchor_engine_id, opp_id}:
                    continue
                if g["black_id"] == spec.anchor_engine_id:
                    pts = 1.0 if res == "1-0" else (0.5 if res == "1/2-1/2" else 0.0)
                else:
                    pts = 1.0 if res == "0-1" else (0.5 if res == "1/2-1/2" else 0.0)
                by_pair.setdefault(int(g["pair_index"]), []).append(pts)
            pairs_list: list[tuple[float, float]] = []
            singles_list: list[float] = []
            for p_pts in by_pair.values():
                if len(p_pts) == 2:
                    pairs_list.append((p_pts[0], p_pts[1]))
                else:
                    singles_list.extend(p_pts)
            overall_pairs.extend(pairs_list)
            overall_singles.extend(singles_list)
            h2h_stats[opp_name] = compute_match_stats(
                pairs_list, extra_single_scores=singles_list
            )

        primary_match_stats: dict[str, Any] | None = None
        sprt_result: dict[str, Any] | None = None
        if spec.format in ("match", "sprt", "gauntlet") and (overall_pairs or overall_singles):
            primary_match_stats = compute_match_stats(
                overall_pairs, extra_single_scores=overall_singles
            )
        if spec.format == "sprt":
            penta = primary_match_stats["pentanomial"] if primary_match_stats else [0, 0, 0, 0, 0]
            sprt_result = compute_sprt(
                penta,
                elo0=spec.sprt.elo0,
                elo1=spec.sprt.elo1,
                alpha=spec.sprt.alpha,
                beta=spec.sprt.beta,
            )

        meta = self.store.load_meta(tid) or {}
        return {
            "id": tid,
            "title": spec.title,
            "format": spec.format,
            "status": meta.get("status", "unknown"),
            "anchor": anchor_name,
            "rules_profile": spec.rules_profile,
            "time_control": _format_tc_tag(spec.time_control),
            "workers": spec.workers,
            "completed_games": len(outcomes),
            "total_games": total_scheduled,
            "crosstable": crosstable,
            "match_stats": primary_match_stats,
            "h2h_stats": h2h_stats,
            "sprt": sprt_result,
        }

    def export_reports(self, tid: str) -> dict[str, str]:
        """Generate ``.pgn``, ``.md``, ``.html``, and ``.csv`` files in ``exports/``."""
        meta = self.store.load_meta(tid)
        if meta is None:
            raise KeyError(f"Tournament not found: {tid!r}")
        spec = TournamentSpec.from_dict(meta["spec"])
        games = self.store.load_games(tid)
        schedule = _build_schedule(spec)
        summary = self._compute_summary(tid, spec, games, len(schedule))
        self.store.save_summary(tid, summary)

        # 1. Multi-game PDN/PGN export
        pdn_games = []
        tc_str = _format_tc_tag(spec.time_control)
        default_start_fen = format_position(initial_state())
        for g in games:
            if g.get("result") not in ("1-0", "0-1", "1/2-1/2"):
                continue
            start_state = None
            raw_start_fen = g.get("start_fen")
            start_rev = int(g.get("start_reversible_plies", 0) or 0)
            if (raw_start_fen and raw_start_fen != default_start_fen) or start_rev > 0:
                start_state = parse_position(
                    raw_start_fen or default_start_fen,
                    reversible_plies=start_rev,
                )
            tags = {
                "Event": spec.title,
                "Site": "MakhosArena",
                "Date": str(g.get("finished_utc", ""))[:10].replace("-", ".") or "????.??.??",
                "Round": str(g.get("round", "?")),
                "Black": g["black"],
                "White": g["white"],
                "Result": g["result"],
                "GameType": "Thai Makhos",
                "RulesProfile": spec.rules_profile,
                "TimeControl": tc_str,
                "Termination": g.get("termination", "normal"),
                "Opening": g.get("opening", "startpos"),
            }
            pdn_games.append(
                build_pdn_game(
                    g["moves"],
                    tags=tags,
                    comments=g.get("comments"),
                    start=start_state,
                    result=g["result"],
                    rules_profile=spec.rules_profile,
                )
            )
        pgn_text = format_pdn_match(pdn_games) if pdn_games else ""

        meta_info = {
            "Format": spec.format,
            "Rules": spec.rules_profile,
            "Time Control": tc_str,
            "Workers": spec.workers,
            "Games": f"{summary['completed_games']}/{summary['total_games']}",
        }
        md_text = export_tournament_markdown(
            spec.title,
            summary["crosstable"],
            meta=meta_info,
            match_stats=summary.get("match_stats"),
            sprt=summary.get("sprt"),
        )
        html_text = export_tournament_html(
            spec.title,
            summary["crosstable"],
            meta=meta_info,
            match_stats=summary.get("match_stats"),
            sprt=summary.get("sprt"),
        )
        csv_text = export_tournament_csv(summary["crosstable"])

        paths = {
            "pgn": str(self.store.write_export(tid, f"{tid}.pgn", pgn_text)),
            "md": str(self.store.write_export(tid, f"{tid}.md", md_text)),
            "html": str(self.store.write_export(tid, f"{tid}.html", html_text)),
            "csv": str(self.store.write_export(tid, f"{tid}.csv", csv_text)),
        }
        return paths

    def get_export_content(self, tid: str, kind: str = "pgn") -> tuple[str, str]:
        """Return ``(filename, content)`` for ``kind`` in ``{'pgn','md','html','csv'}``."""
        k = kind.lower().strip()
        if k not in ("pgn", "md", "html", "csv"):
            raise ValueError(f"Unsupported export format: {kind!r}")
        paths = self.export_reports(tid)
        p = Path(paths[k])
        return p.name, p.read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # Coordinator Thread Loop
    # ------------------------------------------------------------------
    def _run_loop(self, tid: str) -> None:
        meta = self.store.load_meta(tid)
        if meta is None:
            return
        spec = TournamentSpec.from_dict(meta["spec"])
        schedule = _build_schedule(spec)
        existing_games = self.store.load_games(tid)
        done_keys = {
            g["game_key"]
            for g in existing_games
            if g.get("result") in ("1-0", "0-1", "1/2-1/2")
        }
        pending = [job for job in schedule if job.game_key not in done_keys]

        name_map = {
            eid: (self.engine_manager.get_engine(eid).name if self.engine_manager.get_engine(eid) else eid)
            for eid in spec.engine_ids
        }
        overrides = (
            self.engine_manager.store.load_settings().global_overrides
            if spec.use_global_overrides
            else None
        )
        pool = _WorkerPool(self.engine_manager, spec.use_global_overrides, overrides)
        with self._lock:
            self._active_pool = pool

        finished_games = [
            g for g in existing_games if g.get("result") in ("1-0", "0-1", "1/2-1/2")
        ]
        with self._lock:
            self._active_games = list(finished_games)
        sprt_stopped = False
        final_status = "completed"
        error_msg = ""
        failed_games = 0

        try:
            with ThreadPoolExecutor(max_workers=spec.workers, thread_name_prefix="arena-wk") as ex:
                in_flight: dict[Future[dict[str, Any]], _ScheduledGame] = {}
                pending_idx = 0

                while (pending_idx < len(pending) or in_flight) and not self._stop_event.is_set():
                    # Submit up to `workers` concurrent jobs if not paused and not SPRT-decided
                    while (
                        not self._stop_event.is_set()
                        and self._pause_event.is_set()
                        and not sprt_stopped
                        and pending_idx < len(pending)
                        and len(in_flight) < spec.workers
                    ):
                        job = pending[pending_idx]
                        pending_idx += 1
                        fut = ex.submit(
                            self._play_single_game, tid, spec, job, pool, name_map
                        )
                        in_flight[fut] = job

                    if not in_flight:
                        if not self._pause_event.is_set():
                            time.sleep(0.15)
                            continue
                        break

                    done_futs, _ = wait(
                        list(in_flight.keys()), timeout=0.25, return_when=FIRST_COMPLETED
                    )
                    for fut in done_futs:
                        job = in_flight.pop(fut)
                        try:
                            rec = fut.result()
                        except Exception as exc:
                            failed_games += 1
                            error_msg = str(exc)
                            logger.warning(
                                "Tournament %s game %s failed: %s",
                                tid,
                                job.game_key,
                                exc,
                            )
                            self._emit(
                                "tournament_error",
                                {"tid": tid, "game_key": job.game_key, "error": error_msg},
                            )
                            continue

                        if rec.get("result") in ("1-0", "0-1", "1/2-1/2"):
                            self.store.append_game(tid, rec)
                            finished_games.append(rec)
                            summary = self._compute_summary(
                                tid, spec, finished_games, len(schedule)
                            )
                            self.store.save_summary(tid, summary)
                            with self._lock:
                                self._active_games = list(finished_games)
                                self._active_summary = dict(summary)
                            self._emit(
                                "tournament_game_finished",
                                {
                                    "tid": tid,
                                    "game": {
                                        "game_key": rec["game_key"],
                                        "index": rec.get("index", rec["round"]),
                                        "round": rec["round"],
                                        "black": rec["black"],
                                        "white": rec["white"],
                                        "result": rec["result"],
                                        "plies": rec["plies"],
                                        "termination": rec["termination"],
                                        "opening": rec["opening"],
                                    },
                                    "summary": summary,
                                },
                            )
                            if (
                                spec.format == "sprt"
                                and summary.get("sprt")
                                and summary["sprt"]["decision"] in ("PASS", "FAIL")
                            ):
                                sprt_stopped = True

            if self._stop_event.is_set():
                final_status = "stopped"
            elif failed_games > 0:
                final_status = "error"
                if not error_msg:
                    error_msg = f"{failed_games} game(s) failed to run"
            else:
                final_status = "completed"
        except Exception as exc:
            logger.exception("Tournament %s coordinator loop crashed", tid)
            final_status = "error"
            error_msg = str(exc)
        finally:
            pool.close_all()
            with self._lock:
                if self._active_pool is pool:
                    self._active_pool = None
                self._live_games.clear()
            updated_meta = self.store.update_meta(tid, status=final_status, error=error_msg)
            summary = self._compute_summary(tid, spec, finished_games, len(schedule))
            self.store.save_summary(tid, summary)
            with self._lock:
                self._active_meta = dict(updated_meta)
                self._active_summary = dict(summary)
                self._active_games = list(finished_games)
            exports: dict[str, str] = {}
            if finished_games:
                try:
                    exports = self.export_reports(tid)
                except Exception as exc:
                    logger.warning("Failed to export reports for tournament %s: %s", tid, exc)
            self._emit(
                "tournament_status",
                {
                    "tid": tid,
                    "status": final_status,
                    "error": error_msg,
                    "summary": summary,
                    "exports": exports,
                },
            )
            with self._lock:
                if self._active_tid == tid:
                    self._active_meta = None
                    self._active_summary = None
                    self._active_games = []

    def close(self) -> None:
        self.stop(wait_sec=10.0)
