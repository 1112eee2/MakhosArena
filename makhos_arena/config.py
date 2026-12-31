"""Crash-safe atomic JSON configuration storage for MakhosArena.

Replaces Arena 3.5.1's fragile flat INI files (ArenaGUI.cfg / ArenaENG.cfg)
with schema-typed, thread-safe, fsynced atomic JSON files under ``data/``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any

logger = logging.getLogger(__name__)

if getattr(sys, "frozen", False):
    APP_ROOT = Path(sys.executable).resolve().parent
    BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", APP_ROOT)).resolve()
else:
    APP_ROOT = Path(__file__).resolve().parents[1]
    BUNDLE_ROOT = APP_ROOT

DEFAULT_DATA_DIR = APP_ROOT / "data"
RELOC_TOKEN = "%ArenaPath%"


def to_relocatable_path(raw: str | Path, base: Path = APP_ROOT) -> str:
    """Convert a path inside ``base`` to a relocatable ``%ArenaPath%`` token."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if RELOC_TOKEN in text:
        return text
    try:
        p = Path(text).resolve()
        rel = p.relative_to(base.resolve())
        return f"{RELOC_TOKEN}/{rel.as_posix()}"
    except Exception:
        return text


def resolve_relocatable_path(raw: str | Path, base: Path = APP_ROOT) -> str:
    """Expand ``%ArenaPath%`` tokens back to absolute OS paths."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if RELOC_TOKEN in text:
        suffix = text.replace(RELOC_TOKEN, "").lstrip("/\\")
        return str((base.resolve() / suffix).resolve())
    return text


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Write text atomically via same-directory temp file + fsync + os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(path))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Failed to remove temp file %s: %s", tmp_path, exc)
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    """Serialize JSON with deterministic formatting and atomic disk replacement."""
    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(path, rendered, encoding="utf-8")


def read_json(path: Path, default: Any = None) -> Any:
    """Read JSON from disk, returning ``default`` if file does not exist."""
    path = Path(path)
    if not path.is_file():
        return default
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return default
    return json.loads(raw)


@dataclass
class EngineConfig:
    """Persistent engine registration record."""

    id: str
    name: str
    protocol: str  # "uci" | "tci" | "adapter"
    command: list[str] = field(default_factory=list)
    working_dir: str = ""
    adapter_path: str = ""
    adapter_kwargs: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    author: str = ""
    notes: str = ""
    enabled: bool = True
    verified: bool = False
    verified_utc: str = ""
    discovered_options: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EngineConfig":
        proto = str(data.get("protocol", "uci")).strip().lower()
        if proto not in ("uci", "tci", "adapter"):
            raise ValueError(f"Unsupported engine protocol: {proto!r}")
        eid = str(data.get("id", "")).strip()
        name = str(data.get("name", eid or "Unnamed Engine")).strip()
        if not eid:
            eid = _slugify(name)
        raw_cmd = data.get("command") or []
        if isinstance(raw_cmd, str):
            raw_cmd = [raw_cmd]
        return cls(
            id=eid,
            name=name,
            protocol=proto,
            command=[str(x) for x in raw_cmd],
            working_dir=str(data.get("working_dir", "") or ""),
            adapter_path=str(data.get("adapter_path", "") or ""),
            adapter_kwargs=dict(data.get("adapter_kwargs") or {}),
            options=dict(data.get("options") or {}),
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            author=str(data.get("author", "") or ""),
            notes=str(data.get("notes", "") or ""),
            enabled=bool(data.get("enabled", True)),
            verified=bool(data.get("verified", False)),
            verified_utc=str(data.get("verified_utc", "") or ""),
            discovered_options=list(data.get("discovered_options") or []),
            metadata=dict(data.get("metadata") or {}),
        )

    def resolved_command(self, base: Path = APP_ROOT) -> list[str]:
        return [resolve_relocatable_path(tok, base) for tok in self.command]

    def resolved_working_dir(self, base: Path = APP_ROOT) -> str:
        return resolve_relocatable_path(self.working_dir, base)

    def resolved_adapter_path(self, base: Path = APP_ROOT) -> str:
        return resolve_relocatable_path(self.adapter_path, base)


@dataclass
class GlobalOverrides:
    """Global uniform tournament/analysis overrides (Arena 3.5.1 Common UCI upgraded)."""

    enabled: bool = False
    hash_mb: int | None = 64
    threads: int | None = 1
    own_book: bool | None = False
    tb_dir: str = ""
    eval_file: str = ""
    isa_tier: str = ""
    rules_profile: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "GlobalOverrides":
        if not data:
            return cls()
        hash_raw = data.get("hash_mb", 64)
        threads_raw = data.get("threads", 1)
        own_book_raw = data.get("own_book", False)
        return cls(
            enabled=bool(data.get("enabled", False)),
            hash_mb=None if hash_raw is None else max(1, int(hash_raw)),
            threads=None if threads_raw is None else max(1, int(threads_raw)),
            own_book=None if own_book_raw is None else bool(own_book_raw),
            tb_dir=str(data.get("tb_dir", "") or ""),
            eval_file=str(data.get("eval_file", "") or ""),
            isa_tier=str(data.get("isa_tier", "") or ""),
            rules_profile=str(data.get("rules_profile", "") or ""),
        )


VALID_THEMES = ("arena_warm", "arena_blue", "obsidian", "dark", "light")


def default_preferred_levels() -> list[dict[str, Any]]:
    """Default 8 preferred time-control levels for Arena's Levels menu."""
    return [
        {"name": "1. Fixed 300ms / move", "mode": "movetime", "movetime_ms": 300},
        {"name": "2. Fixed 1.0s / move", "mode": "movetime", "movetime_ms": 1000},
        {"name": "3. Fixed 3.0s / move", "mode": "movetime", "movetime_ms": 3000},
        {"name": "4. Blitz 1 min + 1s", "mode": "fischer", "btime_ms": 60_000, "wtime_ms": 60_000, "binc_ms": 1000, "winc_ms": 1000},
        {"name": "5. Blitz 3 min + 2s", "mode": "fischer", "btime_ms": 180_000, "wtime_ms": 180_000, "binc_ms": 2000, "winc_ms": 2000},
        {"name": "6. Rapid 5 min + 3s", "mode": "fischer", "btime_ms": 300_000, "wtime_ms": 300_000, "binc_ms": 3000, "winc_ms": 3000},
        {"name": "7. Fixed Depth 10", "mode": "depth", "depth": 10},
        {"name": "8. Infinite Analysis", "mode": "infinite"},
    ]


@dataclass
class ArenaSettings:
    """User-facing UI, Arena layout, audio, rules, and global engine settings."""

    # Core appearance & language (Arena 3.5.1 themes + legacy dark/light aliases)
    theme: str = "arena_warm"
    board_theme: str = "wood"
    language: str = "th"
    sound_enabled: bool = True
    show_coords: bool = True
    show_pv_arrows: bool = True
    show_eval_bar: bool = True
    default_rules_profile: str = "project"
    default_movetime_ms: int = 300
    move_overhead_ms: int = 30
    global_overrides: GlobalOverrides = field(default_factory=GlobalOverrides)

    # Arena 3.5.1 workspace layout & docking geometry
    board_side: str = "left"            # "left" | "right"
    clocks_position: str = "top"        # "top" | "bottom"
    analysis_position: str = "bottom"   # "bottom" | "top"
    analysis_columns: int = 1           # 1 | 2
    toolbar_position: str = "top"       # "top" | "left"

    # Arena 3.5.1 panel visibility toggles
    show_toolbar: bool = True
    show_clocks: bool = True
    show_movelist: bool = True
    show_player_bars: bool = False
    show_board_nav: bool = False
    show_movelist_nav: bool = True
    show_analysis: bool = True
    show_eval_graph: bool = True
    show_material: bool = True
    show_opening_fen: bool = True
    show_kbd_input: bool = True

    # Move list, board overlays & behavior toggles
    fixed_movelist_format: bool = True
    show_evals_in_movelist: bool = True
    show_comments_in_movelist: bool = True
    show_attacked_pieces: bool = False
    autoflag: bool = True
    clock_paused: bool = False
    ponder_enabled: bool = False
    opening_fen_mode: str = "both"          # "opening" | "fen" | "auto" | "both"
    default_add_move_action: str = "overwrite"  # "ask" | "variation" | "overwrite"

    # Preferred levels, persisted window/splitter geometry & MRU files
    preferred_levels: list[dict[str, Any]] = field(default_factory=default_preferred_levels)
    window_geometry_b64: str = ""
    splitter_states: dict[str, str] = field(default_factory=dict)
    recent_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["global_overrides"] = self.global_overrides.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ArenaSettings":
        if not data:
            return cls()
        theme = str(data.get("theme", "arena_warm")).lower()
        if theme not in VALID_THEMES:
            theme = "arena_warm"
        board_theme = str(data.get("board_theme", "wood")).lower()
        if board_theme not in ("wood", "slate", "emerald"):
            board_theme = "wood"
        language = str(data.get("language", "th")).lower()
        if language not in ("th", "en"):
            language = "th"
        rules_profile = str(data.get("default_rules_profile", "project")).lower()
        if rules_profile not in ("project", "invincible2", "tca2025"):
            rules_profile = "project"

        board_side = str(data.get("board_side", "left")).lower()
        if board_side not in ("left", "right"):
            board_side = "left"
        clocks_position = str(data.get("clocks_position", "top")).lower()
        if clocks_position not in ("top", "bottom"):
            clocks_position = "top"
        analysis_position = str(data.get("analysis_position", "bottom")).lower()
        if analysis_position not in ("bottom", "top"):
            analysis_position = "bottom"
        try:
            analysis_columns = 2 if int(data.get("analysis_columns", 1)) == 2 else 1
        except (TypeError, ValueError):
            analysis_columns = 1
        toolbar_position = str(data.get("toolbar_position", "top")).lower()
        if toolbar_position not in ("top", "left"):
            toolbar_position = "top"
        opening_fen_mode = str(data.get("opening_fen_mode", "both")).lower()
        if opening_fen_mode not in ("opening", "fen", "auto", "both"):
            opening_fen_mode = "both"
        default_add_move_action = str(data.get("default_add_move_action", "overwrite")).lower()
        if default_add_move_action not in ("ask", "variation", "overwrite"):
            default_add_move_action = "overwrite"

        raw_levels = data.get("preferred_levels")
        if isinstance(raw_levels, list) and len(raw_levels) > 0:
            levels = [dict(x) for x in raw_levels[:8] if isinstance(x, dict)]
            defaults = default_preferred_levels()
            while len(levels) < 8:
                levels.append(defaults[len(levels)])
        else:
            levels = default_preferred_levels()

        raw_splitters = data.get("splitter_states")
        splitters = (
            {str(k): str(v) for k, v in raw_splitters.items()}
            if isinstance(raw_splitters, dict)
            else {}
        )
        raw_recent = data.get("recent_files")
        recent = [str(p) for p in raw_recent[:16] if str(p).strip()] if isinstance(raw_recent, list) else []

        return cls(
            theme=theme,
            board_theme=board_theme,
            language=language,
            sound_enabled=bool(data.get("sound_enabled", True)),
            show_coords=bool(data.get("show_coords", True)),
            show_pv_arrows=bool(data.get("show_pv_arrows", True)),
            show_eval_bar=bool(data.get("show_eval_bar", True)),
            default_rules_profile=rules_profile,
            default_movetime_ms=max(10, int(data.get("default_movetime_ms", 300))),
            move_overhead_ms=max(0, int(data.get("move_overhead_ms", 30))),
            global_overrides=GlobalOverrides.from_dict(data.get("global_overrides")),
            board_side=board_side,
            clocks_position=clocks_position,
            analysis_position=analysis_position,
            analysis_columns=analysis_columns,
            toolbar_position=toolbar_position,
            show_toolbar=bool(data.get("show_toolbar", True)),
            show_clocks=bool(data.get("show_clocks", True)),
            show_movelist=bool(data.get("show_movelist", True)),
            show_player_bars=bool(data.get("show_player_bars", False)),
            show_board_nav=bool(data.get("show_board_nav", False)),
            show_movelist_nav=bool(data.get("show_movelist_nav", True)),
            show_analysis=bool(data.get("show_analysis", True)),
            show_eval_graph=bool(data.get("show_eval_graph", True)),
            show_material=bool(data.get("show_material", True)),
            show_opening_fen=bool(data.get("show_opening_fen", True)),
            show_kbd_input=bool(data.get("show_kbd_input", True)),
            fixed_movelist_format=bool(data.get("fixed_movelist_format", True)),
            show_evals_in_movelist=bool(data.get("show_evals_in_movelist", True)),
            show_comments_in_movelist=bool(data.get("show_comments_in_movelist", True)),
            show_attacked_pieces=bool(data.get("show_attacked_pieces", False)),
            autoflag=bool(data.get("autoflag", True)),
            clock_paused=bool(data.get("clock_paused", False)),
            ponder_enabled=bool(data.get("ponder_enabled", False)),
            opening_fen_mode=opening_fen_mode,
            default_add_move_action=default_add_move_action,
            preferred_levels=levels,
            window_geometry_b64=str(data.get("window_geometry_b64", "") or ""),
            splitter_states=splitters,
            recent_files=recent,
        )


def _slugify(name: str) -> str:
    chars: list[str] = []
    prev_dash = False
    for ch in name.lower():
        if ch.isalnum():
            chars.append(ch)
            prev_dash = False
        elif not prev_dash:
            chars.append("-")
            prev_dash = True
    slug = "".join(chars).strip("-")
    return slug or "engine"


class ConfigStore:
    """Thread-safe atomic JSON store for ``engines.json`` and ``settings.json``."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.engines_path = self.data_dir / "engines.json"
        self.settings_path = self.data_dir / "settings.json"
        self._lock = threading.RLock()

    def load_engines(self) -> list[EngineConfig]:
        with self._lock:
            raw = read_json(self.engines_path, default={"version": 1, "engines": []})
            items = raw.get("engines", []) if isinstance(raw, dict) else raw
            result: list[EngineConfig] = []
            for item in items:
                try:
                    result.append(EngineConfig.from_dict(item))
                except Exception as exc:
                    logger.warning("Skipping invalid engine entry in %s: %s", self.engines_path, exc)
                    continue
            return result

    def save_engines(self, engines: list[EngineConfig]) -> None:
        with self._lock:
            payload = {
                "version": 1,
                "engines": [e.to_dict() for e in engines],
            }
            atomic_write_json(self.engines_path, payload)

    def get_engine(self, engine_id: str) -> EngineConfig | None:
        with self._lock:
            for eng in self.load_engines():
                if eng.id == engine_id:
                    return eng
            return None

    def upsert_engine(self, cfg: EngineConfig) -> EngineConfig:
        with self._lock:
            engines = self.load_engines()
            replaced = False
            for idx, existing in enumerate(engines):
                if existing.id == cfg.id:
                    engines[idx] = cfg
                    replaced = True
                    break
            if not replaced:
                engines.append(cfg)
            self.save_engines(engines)
            return cfg

    def delete_engine(self, engine_id: str) -> bool:
        with self._lock:
            engines = self.load_engines()
            kept = [e for e in engines if e.id != engine_id]
            if len(kept) == len(engines):
                return False
            self.save_engines(kept)
            return True

    def load_settings(self) -> ArenaSettings:
        with self._lock:
            raw = read_json(self.settings_path, default=None)
            return ArenaSettings.from_dict(raw)

    def save_settings(self, settings: ArenaSettings) -> ArenaSettings:
        with self._lock:
            atomic_write_json(self.settings_path, settings.to_dict())
            return settings

    def update_settings(self, patch: dict[str, Any]) -> ArenaSettings:
        with self._lock:
            current = self.load_settings().to_dict()
            for key, val in patch.items():
                if key == "global_overrides" and isinstance(val, dict):
                    merged = dict(current.get("global_overrides") or {})
                    merged.update(val)
                    current["global_overrides"] = merged
                else:
                    current[key] = val
            updated = ArenaSettings.from_dict(current)
            return self.save_settings(updated)
