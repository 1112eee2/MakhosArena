"""Unified engine protocol abstractions, data models, and info parsers for MakhosArena.

Supports three first-class engine backends:
1. ``uci``     — Makhos-UCI (Freed V2 and any UCI Thai Makhos engine)
2. ``tci``     — Native TCI v1 (MakHosFish)
3. ``adapter`` — Python GauntletAdapter plugin bridge (Limakhos, NextMove, AlphaZero, etc.)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import asdict, dataclass, field
import queue
import re
import threading
import time
from typing import Any, Callable, Sequence

from ..config import EngineConfig, GlobalOverrides
from ..core import (
    BLACK,
    Move,
    State,
    apply_move,
    initial_state,
    legal_moves,
)

GLOBAL_OVERRIDE_TB_KEYS: tuple[str, ...] = (
    "clocklesstbdir",
    "syzygypath",
    "tbdir",
    "egbbpath",
    "tablebasepath",
)
GLOBAL_OVERRIDE_EVAL_KEYS: tuple[str, ...] = (
    "nnuefile",
    "evalfile",
)
GLOBAL_OVERRIDE_OPTION_KEYS: tuple[str, ...] = (
    "threads",
    "hash",
    "ownbook",
    "rules",
    *GLOBAL_OVERRIDE_EVAL_KEYS,
    *GLOBAL_OVERRIDE_TB_KEYS,
)


class EngineError(Exception):
    """Base error raised by engine drivers."""


class EngineTimeoutError(EngineError):
    """Raised when an engine exceeds its hard search or handshake timeout."""


class EngineProcessError(EngineError):
    """Raised when an engine subprocess crashes or closes pipes unexpectedly."""


class EngineProtocolError(EngineError):
    """Raised when an engine returns an illegal or unparseable move/response."""

    def __init__(self, message: str, raw_move: str | None = None) -> None:
        super().__init__(message)
        self.raw_move = raw_move


@dataclass(slots=True)
class TimeControl:
    """Flexible search budget supporting movetime, Fischer base+inc, depth, nodes, or infinite."""

    mode: str = "movetime"  # "movetime" | "fischer" | "depth" | "nodes" | "infinite"
    movetime_ms: int = 300
    btime_ms: int = 60_000  # BLACK (first mover)
    wtime_ms: int = 60_000  # RED (second mover)
    binc_ms: int = 1_000
    winc_ms: int = 1_000
    movestogo: int | None = None
    depth: int | None = None
    nodes: int | None = None
    move_overhead_ms: int = 25
    hard_timeout_ms: int | None = None

    def effective_movetime_ms(self, turn: int) -> int:
        """Compute an approximate single-move budget in ms for adapters without native clock support."""
        if self.mode == "movetime":
            return max(1, int(self.movetime_ms))
        if self.mode == "fischer":
            rem = self.btime_ms if turn == BLACK else self.wtime_ms
            inc = self.binc_ms if turn == BLACK else self.winc_ms
            mtg = max(1, int(self.movestogo)) if self.movestogo else 25
            usable = max(10, int(rem) - int(self.move_overhead_ms))
            alloc = int(usable / mtg + int(inc) * 0.8)
            cap = max(10, int(usable * 0.45))
            return max(10, min(alloc, cap))
        if self.mode == "depth":
            return max(50, int(self.movetime_ms or 5_000))
        if self.mode == "nodes":
            return max(50, int(self.movetime_ms or 5_000))
        return max(100, int(self.movetime_ms or 10_000))

    def compute_hard_timeout_sec(self, turn: int, grace_sec: float = 15.0) -> float:
        if self.hard_timeout_ms is not None and self.hard_timeout_ms > 0:
            return max(2.0, self.hard_timeout_ms / 1000.0)
        if self.mode == "movetime":
            return max(10.0, self.movetime_ms / 1000.0 + grace_sec)
        if self.mode == "fischer":
            rem = self.btime_ms if turn == BLACK else self.wtime_ms
            return max(15.0, rem / 1000.0 + grace_sec)
        return max(30.0, grace_sec + 30.0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def coerce(cls, tc: "TimeControl | dict[str, Any] | None") -> "TimeControl":
        if isinstance(tc, cls):
            return tc
        return cls.from_dict(tc)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TimeControl":
        if not data:
            return cls()
        return cls(
            mode=str(data.get("mode", "movetime")).lower(),
            movetime_ms=int(data.get("movetime_ms", 300)),
            btime_ms=int(data.get("btime_ms", 60_000)),
            wtime_ms=int(data.get("wtime_ms", 60_000)),
            binc_ms=int(data.get("binc_ms", 1_000)),
            winc_ms=int(data.get("winc_ms", 1_000)),
            movestogo=None if data.get("movestogo") is None else int(data["movestogo"]),
            depth=None if data.get("depth") is None else int(data["depth"]),
            nodes=None if data.get("nodes") is None else int(data["nodes"]),
            move_overhead_ms=int(data.get("move_overhead_ms", 25)),
            hard_timeout_ms=(
                None if data.get("hard_timeout_ms") is None else int(data["hard_timeout_ms"])
            ),
        )


@dataclass(slots=True)
class EngineOption:
    """Discovered UCI/TCI engine option descriptor."""

    name: str
    opt_type: str  # "spin" | "check" | "combo" | "string" | "button"
    default: Any = None
    min_val: int | None = None
    max_val: int | None = None
    var_values: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EngineInfo:
    """Live search/analysis telemetry emitted by an engine."""

    depth: int = 0
    seldepth: int = 0
    multipv: int = 1
    score_cp: int | None = None
    score_mate: int | None = None
    score_tb: int | None = None
    wdl: str | None = None
    nodes: int = 0
    nps: int = 0
    time_ms: int = 0
    pv_moves: list[str] = field(default_factory=list)
    raw_line: str = ""
    engine_id: str = ""
    slot: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SearchResult:
    """Completed move search result."""

    move: Move
    info: EngineInfo
    elapsed_ms: float
    raw_move: str
    info_lines: list[EngineInfo] = field(default_factory=list)

    @property
    def best_move(self) -> Move:
        return self.move

    def to_dict(self) -> dict[str, Any]:
        return {
            "move": self.move.notation,
            "path": list(self.move.path),
            "captures": list(self.move.captures),
            "promotes": self.move.promotes,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "raw_move": self.raw_move,
            "info": self.info.to_dict(),
        }


@dataclass(slots=True)
class DebugEntry:
    """Timestamped protocol traffic line for the live Engine Debug Console."""

    ts: float
    direction: str  # "in" | "out" | "err" | "sys"
    line: str
    seq: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": round(self.ts, 3),
            "direction": self.direction,
            "line": self.line,
        }


def parse_uci_option_line(line: str) -> EngineOption | None:
    """Parse ``option name <N> type <T> [default <D>] [min <M>] [max <X>] [var <V>]*``."""
    if not line.startswith("option "):
        return None
    tokens = line.split()
    try:
        name_idx = tokens.index("name") + 1
        type_idx = tokens.index("type")
    except ValueError:
        return None
    name = " ".join(tokens[name_idx:type_idx]).strip()
    if not name or type_idx + 1 >= len(tokens):
        return None
    opt_type = tokens[type_idx + 1].lower()

    default: Any = None
    min_val: int | None = None
    max_val: int | None = None
    var_values: list[str] = []

    keywords = {"default", "min", "max", "var"}
    i = type_idx + 2
    while i < len(tokens):
        kw = tokens[i]
        if kw not in keywords:
            i += 1
            continue
        j = i + 1
        while j < len(tokens) and tokens[j] not in keywords:
            j += 1
        val_str = " ".join(tokens[i + 1 : j]).strip()
        if kw == "default":
            if opt_type == "spin":
                try:
                    default = int(val_str)
                except ValueError:
                    default = 0
            elif opt_type == "check":
                default = val_str.lower() == "true"
            elif val_str == "<empty>":
                default = ""
            else:
                default = val_str
        elif kw == "min":
            try:
                min_val = int(val_str)
            except ValueError:
                pass
        elif kw == "max":
            try:
                max_val = int(val_str)
            except ValueError:
                pass
        elif kw == "var":
            if val_str:
                var_values.append(val_str)
        i = j

    return EngineOption(
        name=name,
        opt_type=opt_type,
        default=default,
        min_val=min_val,
        max_val=max_val,
        var_values=var_values,
    )


def parse_info_line(
    line: str,
    *,
    engine_id: str = "",
    slot: str = "",
) -> EngineInfo | None:
    """Parse a UCI/TCI ``info ...`` line into a structured :class:`EngineInfo`."""
    stripped = line.strip()
    if not stripped.startswith("info "):
        return None
    tokens = stripped.split()
    if len(tokens) >= 2 and tokens[1] == "string":
        # Check for Freed WDL / SMP aggregate stats provenance strings
        rest = " ".join(tokens[2:])
        if rest.startswith("wdl "):
            return EngineInfo(
                wdl=rest[4:].strip(),
                raw_line=stripped,
                engine_id=engine_id,
                slot=slot,
            )
        if rest.startswith("smp_stats "):
            smp_info = EngineInfo(
                raw_line=stripped,
                engine_id=engine_id,
                slot=slot,
            )
            j = 3
            n_tok = len(tokens)
            while j + 1 < n_tok:
                k = tokens[j].lower()
                v = tokens[j + 1]
                try:
                    if k == "agg_nodes":
                        smp_info.nodes = int(v)
                    elif k == "depth":
                        smp_info.depth = int(v)
                    elif k == "time":
                        smp_info.time_ms = int(v)
                except ValueError:
                    pass
                j += 2
            if smp_info.nodes > 0 and smp_info.time_ms > 0:
                smp_info.nps = int(smp_info.nodes * 1000 // max(1, smp_info.time_ms))
            return smp_info if smp_info.nodes > 0 else None
        return None

    info = EngineInfo(raw_line=stripped, engine_id=engine_id, slot=slot)
    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "depth" and i + 1 < n:
            try:
                info.depth = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif tok == "seldepth" and i + 1 < n:
            try:
                info.seldepth = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif tok == "multipv" and i + 1 < n:
            try:
                info.multipv = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif tok == "score" and i + 2 < n:
            kind = tokens[i + 1].lower()
            val_tok = tokens[i + 2]
            if kind == "cp":
                try:
                    info.score_cp = int(val_tok)
                except ValueError:
                    pass
                i += 3
            elif kind == "mate":
                try:
                    info.score_mate = int(val_tok)
                except ValueError:
                    pass
                i += 3
            elif kind == "tb":
                low = val_tok.lower()
                if low in ("win", "+1", "1"):
                    info.score_tb = 1
                elif low in ("loss", "-1"):
                    info.score_tb = -1
                elif low in ("draw", "0"):
                    info.score_tb = 0
                else:
                    try:
                        info.score_tb = int(val_tok)
                    except ValueError:
                        info.score_tb = None
                i += 3
            else:
                i += 2
        elif tok == "nodes" and i + 1 < n:
            try:
                info.nodes = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif tok == "nps" and i + 1 < n:
            try:
                info.nps = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif tok == "time" and i + 1 < n:
            try:
                info.time_ms = int(tokens[i + 1])
            except ValueError:
                pass
            i += 2
        elif tok == "wdl" and i + 3 < n:
            info.wdl = " ".join(tokens[i + 1 : i + 4])
            i += 4
        elif tok == "pv":
            info.pv_moves = tokens[i + 1 :]
            break
        else:
            i += 1

    has_payload = (
        info.depth > 0
        or info.score_cp is not None
        or info.score_mate is not None
        or info.score_tb is not None
        or info.nodes > 0
        or bool(info.pv_moves)
        or bool(info.wdl)
    )
    if not has_payload:
        return None
    if info.nps == 0 and info.nodes > 0 and info.time_ms > 0:
        info.nps = int(info.nodes * 1000 // max(1, info.time_ms))
    return info


def select_best_search_info(infos: Sequence[EngineInfo]) -> EngineInfo | None:
    """Pick the best principal-variation (multipv==1) telemetry line from a search."""
    if not infos:
        return None
    for item in reversed(infos):
        if item.multipv == 1 and (
            item.depth > 0
            or item.score_cp is not None
            or item.score_mate is not None
            or item.score_tb is not None
        ):
            return item
    for item in reversed(infos):
        if item.multipv == 1:
            return item
    return infos[-1]


def sanitize_protocol_command(cmd: str) -> str:
    """Strip CR/LF characters so single-line protocol commands cannot inject extra lines."""
    cleaned = str(cmd).replace("\r", " ").replace("\n", " ")
    return cleaned.strip(" \t") if cleaned.strip() else ""


def resolve_engine_move(state: State, raw_move: str) -> Move:
    """Resolve an engine's 1..32 notation string to an exact legal ``core.Move``."""
    cleaned = raw_move.strip().lower()
    legal = legal_moves(state)
    for mv in legal:
        if mv.notation.lower() == cleaned:
            return mv
    # Fallback: parse 1-based square list (allows unambiguous short captures like 25x11)
    parts = [int(tok) for tok in re.split(r"[-xX]", cleaned) if tok.isdigit()]
    if len(parts) >= 2:
        zero_path = tuple(p - 1 for p in parts)
        for mv in legal:
            if mv.path == zero_path:
                return mv
        if len(zero_path) == 2:
            matches = [
                mv for mv in legal if mv.start == zero_path[0] and mv.end == zero_path[1]
            ]
            if len(matches) == 1:
                return matches[0]
    raise EngineProtocolError(
        f"Illegal engine move {raw_move!r} (legal: {[m.notation for m in legal]})",
        raw_move=raw_move,
    )


def history_reaches_state(
    state: State,
    history: Sequence[Move],
    start_state: State | None = None,
) -> bool:
    """Return True iff replaying ``history`` from ``start_state`` (or ``initial_state()``) equals ``state``."""
    cur = start_state if start_state is not None else initial_state()
    try:
        for mv in history:
            cur = apply_move(cur, mv, validate=False)
    except Exception:
        return False
    return cur.board == state.board and cur.turn == state.turn


class StdoutLineReader:
    """Single persistent reader thread + bounded-timeout queue for a subprocess stdout pipe.

    Replaces spawning a new OS thread per line, eliminates zombie reader threads after
    timeouts, and preserves strict FIFO line ordering across timeout boundaries.
    """

    def __init__(self, stream: Any, *, name: str = "engine-stdout") -> None:
        self._stream = stream
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._closed = threading.Event()
        self._thread = threading.Thread(
            target=self._pump,
            name=name,
            daemon=True,
        )
        self._thread.start()

    def _pump(self) -> None:
        try:
            while not self._closed.is_set():
                line = self._stream.readline()
                if line == "" or line is None:
                    self._queue.put(("eof", None))
                    return
                self._queue.put(("line", line))
        except BaseException as exc:  # pragma: no cover - defensive
            if not self._closed.is_set():
                self._queue.put(("err", exc))
            else:
                self._queue.put(("eof", None))

    def readline(self, timeout_sec: float) -> str | None:
        try:
            kind, payload = self._queue.get(timeout=max(0.0, float(timeout_sec)))
        except queue.Empty as exc:
            raise EngineTimeoutError(
                f"Engine stdout timed out after {timeout_sec:.2f}s"
            ) from exc
        if kind == "line":
            return str(payload)
        if kind == "err":
            raise EngineProcessError(f"Engine stdout I/O error: {payload}") from payload
        return ""

    def close(self) -> None:
        self._closed.set()


class EngineDriver(ABC):
    """Unified interface implemented by UCI, TCI, and Adapter engine drivers."""

    def __init__(self, config: EngineConfig, *, slot: str = "") -> None:
        self.config = config
        self.engine_id = config.id
        self.name = config.name
        self.author = config.author
        self.protocol = config.protocol
        self.slot = slot
        self.options: list[EngineOption] = []
        self._debug_buf: deque[DebugEntry] = deque(maxlen=1000)
        self._debug_seq: int = 0
        self._debug_lock = threading.Lock()
        self._debug_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._io_lock = threading.RLock()
        self._analysis_stop = threading.Event()
        self._analysis_thread: threading.Thread | None = None

    def _record_debug(self, direction: str, line: str) -> None:
        with self._debug_lock:
            self._debug_seq += 1
            entry = DebugEntry(
                ts=time.time(),
                direction=direction,
                line=line,
                seq=self._debug_seq,
            )
            self._debug_buf.append(entry)
            listeners = list(self._debug_listeners)
        payload = entry.to_dict()
        payload["engine_id"] = self.engine_id
        payload["slot"] = self.slot
        for cb in listeners:
            try:
                cb(payload)
            except Exception:
                pass

    def add_debug_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._debug_lock:
            if cb not in self._debug_listeners:
                self._debug_listeners.append(cb)

    def remove_debug_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._debug_lock:
            if cb in self._debug_listeners:
                self._debug_listeners.remove(cb)

    def debug_log(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._debug_lock:
            items = list(self._debug_buf)[-max(1, int(limit)) :]
        out = []
        for entry in items:
            d = entry.to_dict()
            d["engine_id"] = self.engine_id
            d["slot"] = self.slot
            out.append(d)
        return out

    def clear_debug_log(self) -> None:
        with self._debug_lock:
            self._debug_buf.clear()

    @abstractmethod
    def start(self) -> None:
        """Launch and complete handshake with the engine."""

    @abstractmethod
    def is_running(self) -> bool:
        """Return True if the engine process/backend is alive and ready."""

    @abstractmethod
    def new_game(self, rules_profile: str = "project") -> None:
        """Reset transposition tables and game state for a fresh game."""

    @abstractmethod
    def set_option(self, name: str, value: Any) -> None:
        """Set a protocol option on the running engine."""

    def restore_override_options(
        self,
        cfg: EngineConfig | None = None,
        *,
        keys: Sequence[str] = GLOBAL_OVERRIDE_OPTION_KEYS,
    ) -> None:
        """Restore override-managed engine options back to per-engine config or engine default."""
        source_cfg = cfg if cfg is not None else self.config
        known_defs = {opt.name.lower(): opt for opt in self.options}
        cfg_opts = {str(k).strip().lower(): v for k, v in (source_cfg.options or {}).items()}
        for opt_key in keys:
            low = str(opt_key).strip().lower()
            opt_def = known_defs.get(low)
            if opt_def is None:
                continue
            val = cfg_opts.get(low)
            if val is None:
                if opt_def.default is not None:
                    val = opt_def.default
                elif opt_def.opt_type == "string":
                    val = ""
            if val is not None:
                self.set_option(opt_def.name, val)

    def apply_overrides(
        self,
        overrides: GlobalOverrides | None,
        *,
        rules_profile: str = "project",
    ) -> None:
        """Apply global tournament/analysis overrides if supported by the engine."""
        if not overrides or not overrides.enabled:
            return
        known = {opt.name.lower(): opt.name for opt in self.options}
        if overrides.hash_mb is not None and "hash" in known:
            self.set_option(known["hash"], int(overrides.hash_mb))
        if overrides.threads is not None and "threads" in known:
            self.set_option(known["threads"], int(overrides.threads))
        if overrides.own_book is not None and "ownbook" in known:
            self.set_option(known["ownbook"], bool(overrides.own_book))
        tb_dir = str(getattr(overrides, "tb_dir", "") or "").strip()
        if tb_dir:
            for tb_key in GLOBAL_OVERRIDE_TB_KEYS:
                if tb_key in known:
                    self.set_option(known[tb_key], tb_dir)
                    break
        else:
            self.restore_override_options(self.config, keys=GLOBAL_OVERRIDE_TB_KEYS)
        eval_file = str(getattr(overrides, "eval_file", "") or "").strip()
        if eval_file:
            for ef_key in GLOBAL_OVERRIDE_EVAL_KEYS:
                if ef_key in known:
                    self.set_option(known[ef_key], eval_file)
                    break
        else:
            self.restore_override_options(self.config, keys=GLOBAL_OVERRIDE_EVAL_KEYS)
        eff_rules = overrides.rules_profile or rules_profile
        if eff_rules and "rules" in known and eff_rules in ("project", "invincible2"):
            self.set_option(known["rules"], eff_rules)

    @abstractmethod
    def go(
        self,
        state: State,
        history: Sequence[Move],
        tc: TimeControl,
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> SearchResult:
        """Search ``state`` under ``tc`` and return a legal :class:`SearchResult`."""

    @abstractmethod
    def analyze_infinite(
        self,
        state: State,
        history: Sequence[Move],
        multipv: int = 1,
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> None:
        """Start background continuous analysis; call ``stop_search()`` to halt."""

    @abstractmethod
    def stop_search(self) -> None:
        """Halt any active search or infinite analysis."""

    def clear_hash(self) -> None:
        """Clear engine transposition tables (default: delegates to new_game)."""
        self.stop_search()
        self.new_game()

    @abstractmethod
    def send_raw(self, cmd: str) -> None:
        """Send a raw command string to the engine (for the Engine Debug Console)."""

    def metadata(self) -> dict[str, Any]:
        return {
            **self.config.metadata,
            "id": self.engine_id,
            "engine_id": self.engine_id,
            "name": self.name,
            "author": self.author,
            "protocol": self.protocol,
            "slot": self.slot,
            "running": self.is_running(),
            "options": [o.to_dict() for o in self.options],
        }

    @abstractmethod
    def close(self) -> None:
        """Terminate subprocesses / release resources cleanly (must be idempotent)."""

    def __enter__(self) -> "EngineDriver":
        if not self.is_running():
            self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
