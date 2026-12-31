"""Crash-safe atomic tournament persistence (JSON manifest + append-only JSONL games)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

from ..config import DEFAULT_DATA_DIR, atomic_write_json, atomic_write_text, read_json

logger = logging.getLogger(__name__)


class TournamentStore:
    """Manages persistent tournament state under ``data/tournaments/<tid>/``.

    Layout per tournament:
    - ``meta.json``       — immutable spec + status + timestamps (atomic replace)
    - ``games.jsonl``     — append-only fsynced line per finished game (resume cursor!)
    - ``summary.json``    — latest crosstable, pentanomial, SPRT, standings (atomic)
    - ``exports/``        — generated ``.pgn``, ``.html``, ``.md``, ``.csv`` reports
    """

    def __init__(self, root_dir: str | Path | None = None) -> None:
        base = Path(root_dir).resolve() if root_dir else (DEFAULT_DATA_DIR / "tournaments").resolve()
        self.root_dir = base
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def tournament_dir(self, tid: str) -> Path:
        safe = "".join(c for c in tid if c.isalnum() or c in ("-", "_"))
        if not safe:
            raise ValueError(f"Invalid tournament id: {tid!r}")
        return self.root_dir / safe

    def create(self, tid: str, spec: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            tdir = self.tournament_dir(tid)
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "exports").mkdir(exist_ok=True)
            now = datetime.now(timezone.utc).isoformat()
            meta = {
                "id": tid,
                "status": "created",  # created | running | paused | completed | stopped | error
                "created_utc": now,
                "updated_utc": now,
                "spec": spec,
                "error": "",
            }
            atomic_write_json(tdir / "meta.json", meta)
            games_path = tdir / "games.jsonl"
            if not games_path.exists():
                games_path.write_text("", encoding="utf-8")
            return meta

    def load_meta(self, tid: str) -> dict[str, Any] | None:
        with self._lock:
            return read_json(self.tournament_dir(tid) / "meta.json", default=None)

    def update_meta(self, tid: str, **updates: Any) -> dict[str, Any]:
        with self._lock:
            meta = self.load_meta(tid)
            if meta is None:
                raise KeyError(f"Tournament not found: {tid!r}")
            meta.update(updates)
            meta["updated_utc"] = datetime.now(timezone.utc).isoformat()
            atomic_write_json(self.tournament_dir(tid) / "meta.json", meta)
            return meta

    def append_game(self, tid: str, game_record: dict[str, Any]) -> None:
        with self._lock:
            games_path = self.tournament_dir(tid) / "games.jsonl"
            line = json.dumps(game_record, ensure_ascii=False, separators=(",", ":")) + "\n"
            with open(games_path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())

    def load_games(self, tid: str) -> list[dict[str, Any]]:
        with self._lock:
            games_path = self.tournament_dir(tid) / "games.jsonl"
            if not games_path.is_file():
                return []
            games: list[dict[str, Any]] = []
            for raw in games_path.read_text(encoding="utf-8").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    games.append(json.loads(raw))
                except json.JSONDecodeError as exc:
                    # Ignore a partial trailing line after a hard power loss
                    logger.warning("Skipping corrupt JSONL line in %s: %s", games_path, exc)
                    continue
            return games

    def save_summary(self, tid: str, summary: dict[str, Any]) -> None:
        with self._lock:
            atomic_write_json(self.tournament_dir(tid) / "summary.json", summary)

    def load_summary(self, tid: str) -> dict[str, Any] | None:
        with self._lock:
            return read_json(self.tournament_dir(tid) / "summary.json", default=None)

    def write_export(self, tid: str, filename: str, content: str) -> Path:
        with self._lock:
            out = self.tournament_dir(tid) / "exports" / filename
            atomic_write_text(out, content, encoding="utf-8")
            return out

    def list_tournaments(self) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            if not self.root_dir.is_dir():
                return items
            for child in sorted(self.root_dir.iterdir(), reverse=True):
                if not child.is_dir():
                    continue
                meta = read_json(child / "meta.json", default=None)
                if not isinstance(meta, dict):
                    continue
                summary = read_json(child / "summary.json", default=None)
                items.append(
                    {
                        "id": meta.get("id", child.name),
                        "title": meta.get("spec", {}).get("title", child.name),
                        "format": meta.get("spec", {}).get("format", "match"),
                        "status": meta.get("status", "unknown"),
                        "created_utc": meta.get("created_utc", ""),
                        "updated_utc": meta.get("updated_utc", ""),
                        "completed_games": (
                            summary.get("completed_games", 0) if isinstance(summary, dict) else 0
                        ),
                        "total_games": (
                            summary.get("total_games", 0) if isinstance(summary, dict) else 0
                        ),
                    }
                )
            return items
