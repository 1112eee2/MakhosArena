"""Engine Registry, Auto-Registration Verification, Multi-Slot Manager & SpeedTest."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import threading
import time
from typing import Any, Callable, Sequence

from ..config import ConfigStore, EngineConfig, GlobalOverrides
from ..core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    EMPTY,
    RED_MAN,
    Move,
    State,
    coord_to_index,
    initial_state,
    legal_moves,
    perft,
)
from ..presets import discover_local_engines
from .adapter_driver import AdapterDriver
from .base import (
    GLOBAL_OVERRIDE_EVAL_KEYS,
    GLOBAL_OVERRIDE_OPTION_KEYS,
    GLOBAL_OVERRIDE_TB_KEYS,
    EngineDriver,
    EngineInfo,
    SearchResult,
    TimeControl,
)
from .tci import TciDriver
from .uci import UciDriver

logger = logging.getLogger(__name__)

MAX_CONCURRENT_SLOTS = 4
INTERNAL_PLAY_SLOTS = frozenset({"play_black", "play_white", "play_hint"})
_PROBE_EXCLUDED_META_KEYS = frozenset(
    {
        "id",
        "engine_id",
        "name",
        "author",
        "protocol",
        "threads",
        "applied_options",
        "options",
        "running",
        "slot",
    }
)


def create_driver(
    config: EngineConfig,
    *,
    slot: str = "",
    overrides: GlobalOverrides | None = None,
) -> EngineDriver:
    """Instantiate the concrete protocol driver for an :class:`EngineConfig`."""
    proto = config.protocol.lower()
    if proto == "uci":
        return UciDriver(config, slot=slot, overrides=overrides)
    if proto == "tci":
        return TciDriver(config, slot=slot, overrides=overrides)
    if proto == "adapter":
        return AdapterDriver(config, slot=slot, overrides=overrides)
    raise ValueError(f"Unsupported engine protocol: {config.protocol!r}")


def _make_state(pieces: dict[tuple[int, int], int], turn: int) -> State:
    board = [EMPTY] * 32
    for (r, c), piece in pieces.items():
        sq = coord_to_index(r, c)
        assert sq is not None
        board[sq] = piece
    return State(board=tuple(board), turn=turn)


def _verification_positions() -> list[tuple[str, State, Callable[[Move], bool]]]:
    """Build 3 canonical Thai Makhos rule-sanity checks (startpos, capture, king-halt)."""
    # 1. Startpos: any legal opening move
    st_start = initial_state()

    # 2. Mandatory capture (2 legal captures so single-move shortcut doesn't skip engine)
    st_cap = _make_state(
        {(5, 2): BLACK_MAN, (4, 1): RED_MAN, (4, 3): RED_MAN, (0, 7): RED_MAN},
        BLACK,
    )

    # 3. Flying-king Thai king-halt capture (29x15x28 or 31x20)
    st_halt = _make_state(
        {
            (7, 0): BLACK_KING,
            (4, 3): RED_MAN,
            (7, 4): BLACK_KING,
            (5, 6): RED_MAN,
            (0, 7): RED_MAN,
        },
        BLACK,
    )

    return [
        ("startpos", st_start, lambda mv: mv in legal_moves(st_start)),
        ("mandatory_capture", st_cap, lambda mv: mv.is_capture and len(mv.captures) == 1),
        ("thai_king_halt", st_halt, lambda mv: mv.notation in ("29x15x28", "31x20")),
    ]


class EngineManager:
    """Manages persistent engine configs, live multi-slot drivers, verification & SpeedTest."""

    def __init__(self, store: ConfigStore | None = None) -> None:
        self.store = store or ConfigStore()
        self._lock = threading.RLock()
        self._slots: dict[str, EngineDriver] = {}
        self._loading_slots: set[str] = set()
        self._debug_listeners: list[Callable[[dict[str, Any]], None]] = []

    # ------------------------------------------------------------------
    # Registry CRUD & Auto-Discovery
    # ------------------------------------------------------------------
    def list_engines(self) -> list[EngineConfig]:
        return self.store.load_engines()

    def get_engine(self, engine_id: str) -> EngineConfig | None:
        return self.store.get_engine(engine_id)

    def register_engine(self, data: EngineConfig | dict[str, Any]) -> EngineConfig:
        if isinstance(data, EngineConfig):
            cfg = data
        else:
            raw_id = str(data.get("id", "")).strip()
            cfg = EngineConfig.from_dict(data)
            if not raw_id:
                existing_ids = {e.id for e in self.store.load_engines()}
                if cfg.id in existing_ids:
                    base = cfg.id
                    suffix = 2
                    while f"{base}-{suffix}" in existing_ids:
                        suffix += 1
                    cfg.id = f"{base}-{suffix}"
        return self.store.upsert_engine(cfg)

    def update_engine(
        self,
        engine_id: str,
        patch: dict[str, Any],
        *,
        replace_options: bool = False,
    ) -> EngineConfig:
        existing = self.store.get_engine(engine_id)
        if existing is None:
            raise KeyError(f"Unknown engine_id: {engine_id!r}")
        merged = existing.to_dict()
        for k, v in patch.items():
            if k == "id":
                continue
            if k in ("options", "adapter_kwargs", "env", "metadata") and isinstance(v, dict):
                if replace_options and k in ("options", "adapter_kwargs"):
                    merged[k] = dict(v)
                else:
                    sub = dict(merged.get(k) or {})
                    sub.update(v)
                    merged[k] = sub
            else:
                merged[k] = v
        updated = EngineConfig.from_dict(merged)
        return self.store.upsert_engine(updated)

    def delete_engine(self, engine_id: str) -> bool:
        to_close: list[EngineDriver] = []
        with self._lock:
            for slot, drv in list(self._slots.items()):
                if drv.engine_id == engine_id:
                    popped = self._slots.pop(slot, None)
                    if popped is not None:
                        to_close.append(popped)
        for drv in to_close:
            try:
                drv.close()
            except Exception as exc:
                logger.warning("Failed to close driver %s during delete: %s", drv.engine_id, exc)
        return self.store.delete_engine(engine_id)

    def auto_discover(
        self,
        *,
        save: bool = True,
        freed_root: str | None = None,
        gauntlet_root: str | None = None,
    ) -> list[EngineConfig]:
        """Detect local engines; if ``save=True``, register newly discovered ones safely."""
        detected = discover_local_engines(
            freed_root=freed_root, gauntlet_root=gauntlet_root
        )
        if not save:
            return detected
        existing_ids = {e.id for e in self.store.load_engines()}
        added: list[EngineConfig] = []
        for cfg in detected:
            if cfg.id not in existing_ids:
                self.store.upsert_engine(cfg)
                added.append(cfg)
        return added

    # ------------------------------------------------------------------
    # Driver Factory & Auto-Registration Verification
    # ------------------------------------------------------------------
    def spawn_driver(
        self,
        engine_id: str,
        *,
        slot: str = "",
        use_global_overrides: bool = True,
        overrides: GlobalOverrides | None = None,
    ) -> EngineDriver:
        cfg = self.store.get_engine(engine_id)
        if cfg is None:
            raise KeyError(f"Unknown engine_id: {engine_id!r}")
        eff_overrides = overrides
        if eff_overrides is None and use_global_overrides:
            eff_overrides = self.store.load_settings().global_overrides
        drv = create_driver(cfg, slot=slot, overrides=eff_overrides)
        return drv

    def probe_and_verify(
        self,
        engine_id: str,
        *,
        movetime_ms: int = 80,
    ) -> dict[str, Any]:
        """Spawn engine, discover protocol options, and run 3 Thai Makhos rule legality checks."""
        cfg = self.store.get_engine(engine_id)
        if cfg is None:
            raise KeyError(f"Unknown engine_id: {engine_id!r}")

        drv = create_driver(cfg, slot="verify", overrides=None)
        checks: list[dict[str, Any]] = []
        all_ok = True
        error_msg = ""
        t_start = time.perf_counter()

        try:
            drv.start()
            drv.new_game("project")
            tc = TimeControl(mode="movetime", movetime_ms=max(20, int(movetime_ms)))
            for label, st, predicate in _verification_positions():
                t0 = time.perf_counter()
                res = drv.go(st, [], tc, rules_profile="project")
                dt_ms = (time.perf_counter() - t0) * 1000.0
                passed = bool(predicate(res.move))
                if not passed:
                    all_ok = False
                checks.append(
                    {
                        "case": label,
                        "passed": passed,
                        "move": res.move.notation,
                        "elapsed_ms": round(dt_ms, 2),
                        "depth": res.info.depth,
                        "nodes": res.info.nodes,
                        "nps": res.info.nps,
                    }
                )
            discovered_opts = [o.to_dict() for o in drv.options]
            discovered_author = drv.author or cfg.author
            meta = drv.metadata()
        except Exception as exc:
            all_ok = False
            error_msg = str(exc)
            discovered_opts = list(cfg.discovered_options)
            discovered_author = cfg.author
            meta = dict(cfg.metadata)
        finally:
            drv.close()

        total_ms = (time.perf_counter() - t_start) * 1000.0
        now_utc = datetime.now(timezone.utc).isoformat()
        updated_cfg = EngineConfig.from_dict(
            {
                **cfg.to_dict(),
                "author": discovered_author,
                "verified": all_ok,
                "verified_utc": now_utc if all_ok else cfg.verified_utc,
                "discovered_options": discovered_opts,
                "metadata": {
                    **cfg.metadata,
                    **{
                        k: v
                        for k, v in meta.items()
                        if k not in _PROBE_EXCLUDED_META_KEYS
                    },
                },
            }
        )
        self.store.upsert_engine(updated_cfg)

        return {
            "engine_id": engine_id,
            "name": updated_cfg.name,
            "protocol": updated_cfg.protocol,
            "verified": all_ok,
            "error": error_msg,
            "elapsed_ms": round(total_ms, 1),
            "checks": checks,
            "discovered_options": discovered_opts,
            "verified_utc": updated_cfg.verified_utc,
        }

    # ------------------------------------------------------------------
    # Live Multi-Slot Management (up to 4 concurrent engines)
    # ------------------------------------------------------------------
    def add_debug_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._debug_listeners:
                self._debug_listeners.append(cb)
            for drv in self._slots.values():
                drv.add_debug_listener(cb)

    def remove_debug_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if cb in self._debug_listeners:
                self._debug_listeners.remove(cb)
            for drv in self._slots.values():
                drv.remove_debug_listener(cb)

    def load_slot(
        self,
        slot: str,
        engine_id: str,
        *,
        use_global_overrides: bool = True,
    ) -> EngineDriver:
        old_drv: EngineDriver | None = None
        with self._lock:
            existing = self._slots.get(slot)
            if existing is not None:
                if existing.engine_id == engine_id and existing.is_running():
                    return existing

            # Enforce MAX_CONCURRENT_SLOTS on user analysis slots only, so Play/Hint/Demo
            # never collide with or get blocked by analysis slots 1..4.
            if slot not in INTERNAL_PLAY_SLOTS:
                user_slots = sorted(
                    (set(self._slots) | self._loading_slots)
                    - INTERNAL_PLAY_SLOTS
                    - {slot}
                )
                if len(user_slots) >= MAX_CONCURRENT_SLOTS:
                    raise RuntimeError(
                        f"Maximum concurrent engine slots ({MAX_CONCURRENT_SLOTS}) reached; "
                        f"unload a slot first (active: {user_slots})"
                    )

            old_drv = self._slots.pop(slot, None)
            self._loading_slots.add(slot)
            listeners = list(self._debug_listeners)

        if old_drv is not None:
            try:
                old_drv.close()
            except Exception as exc:
                logger.warning("Failed to close previous driver in slot %s: %s", slot, exc)

        drv: EngineDriver | None = None
        displaced: EngineDriver | None = None
        try:
            drv = self.spawn_driver(
                engine_id, slot=slot, use_global_overrides=use_global_overrides
            )
            for cb in listeners:
                drv.add_debug_listener(cb)
            drv.start()

            with self._lock:
                self._loading_slots.discard(slot)
                for cb in self._debug_listeners:
                    drv.add_debug_listener(cb)
                displaced = self._slots.get(slot)
                self._slots[slot] = drv
        except BaseException:
            with self._lock:
                self._loading_slots.discard(slot)
            if drv is not None:
                try:
                    drv.close()
                except Exception as close_exc:
                    logger.warning("Failed to close engine %s after start error: %s", engine_id, close_exc)
            raise

        if displaced is not None and displaced is not drv:
            try:
                displaced.close()
            except Exception as exc:
                logger.warning("Failed to close displaced driver in slot %s: %s", slot, exc)

        # Persist newly discovered UCI/TCI options to registry so Configure Options
        # works immediately even before manually running Verify.
        if drv.options:
            try:
                cfg = self.store.get_engine(engine_id)
                discovered = [o.to_dict() for o in drv.options]
                if cfg is not None and cfg.discovered_options != discovered:
                    self.update_engine(engine_id, {"discovered_options": discovered})
            except Exception as exc:
                logger.warning("Failed to persist discovered options for %s: %s", engine_id, exc)
        return drv

    def apply_options_to_loaded_engine(
        self,
        engine_id: str,
        options: dict[str, Any],
        *,
        overrides: GlobalOverrides | None = None,
    ) -> list[str]:
        """Push updated per-engine UCI/TCI options to all running slots of ``engine_id``."""
        with self._lock:
            targets = [
                (slot, drv)
                for slot, drv in self._slots.items()
                if drv.engine_id == engine_id and drv.is_running()
            ]
        eff_ovr = overrides if overrides is not None else self.store.load_settings().global_overrides
        ovr_keys: set[str] = set()
        if eff_ovr and eff_ovr.enabled:
            if eff_ovr.hash_mb is not None:
                ovr_keys.add("hash")
            if eff_ovr.threads is not None:
                ovr_keys.add("threads")
            if eff_ovr.own_book is not None:
                ovr_keys.add("ownbook")
            if str(getattr(eff_ovr, "tb_dir", "") or "").strip():
                ovr_keys.update(GLOBAL_OVERRIDE_TB_KEYS)
            if str(getattr(eff_ovr, "eval_file", "") or "").strip():
                ovr_keys.update(GLOBAL_OVERRIDE_EVAL_KEYS)
            if eff_ovr.rules_profile:
                ovr_keys.add("rules")

        updated_slots: list[str] = []
        for slot, drv in targets:
            try:
                drv.config.options.update(options)
                for k, v in options.items():
                    if k.strip().lower() in ovr_keys:
                        continue
                    drv.set_option(k, v)
                updated_slots.append(slot)
            except Exception as exc:
                logger.warning("Failed to apply options to slot %s (%s): %s", slot, engine_id, exc)
        return updated_slots

    def reload_slots_for_engine(self, engine_id: str) -> list[str]:
        """Unload all running slots using ``engine_id`` so next use spawns with updated config."""
        with self._lock:
            slots = [slot for slot, drv in self._slots.items() if drv.engine_id == engine_id]
        for slot in slots:
            self.unload_slot(slot)
        return slots

    def apply_global_overrides_to_loaded(self, overrides: GlobalOverrides) -> list[str]:
        """Immediately apply (or revert) global overrides on every running engine slot."""
        with self._lock:
            targets = [(slot, drv) for slot, drv in self._slots.items() if drv.is_running()]
        affected: list[str] = []
        for slot, drv in targets:
            try:
                cfg = self.store.get_engine(drv.engine_id)
                if cfg is not None:
                    drv.config = cfg
                if hasattr(drv, "_overrides"):
                    drv._overrides = overrides
                if overrides.enabled:
                    drv.apply_overrides(overrides)
                else:
                    drv.restore_override_options(cfg, keys=GLOBAL_OVERRIDE_OPTION_KEYS)
                affected.append(slot)
            except Exception as exc:
                logger.warning(
                    "Failed to apply global overrides to slot %s (%s): %s",
                    slot,
                    drv.engine_id,
                    exc,
                )
        return affected

    def get_slot(self, slot: str) -> EngineDriver | None:
        with self._lock:
            return self._slots.get(slot)

    def unload_slot(self, slot: str) -> None:
        with self._lock:
            drv = self._slots.pop(slot, None)
        if drv is not None:
            drv.close()

    def unload_all(self) -> None:
        with self._lock:
            drivers = list(self._slots.values())
            self._slots.clear()
        for drv in drivers:
            try:
                drv.close()
            except Exception as exc:
                logger.warning("Failed to close driver %s during unload_all: %s", drv.engine_id, exc)

    def slot_status(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {slot: drv.metadata() for slot, drv in self._slots.items()}

    def start_analysis(
        self,
        slot: str,
        state: State,
        history: Sequence[Move],
        *,
        multipv: int = 1,
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> None:
        drv = self.get_slot(slot)
        if drv is None:
            raise KeyError(f"No engine loaded in slot {slot!r}")
        drv.analyze_infinite(
            state,
            history,
            multipv=multipv,
            on_info=on_info,
            rules_profile=rules_profile,
            start_state=start_state,
        )

    def stop_analysis(self, slot: str | None = None) -> None:
        with self._lock:
            targets = (
                [self._slots[slot]]
                if slot is not None and slot in self._slots
                else list(self._slots.values())
            )
        for drv in targets:
            drv.stop_search()

    def go_slot(
        self,
        slot: str,
        state: State,
        history: Sequence[Move],
        tc: TimeControl | dict[str, Any],
        *,
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
    ) -> SearchResult:
        drv = self.get_slot(slot)
        if drv is None:
            raise KeyError(f"No engine loaded in slot {slot!r}")
        return drv.go(
            state,
            history,
            TimeControl.coerce(tc),
            on_info=on_info,
            rules_profile=rules_profile,
            start_state=start_state,
        )

    def send_raw(self, slot: str, cmd: str) -> None:
        drv = self.get_slot(slot)
        if drv is None:
            raise KeyError(f"No engine loaded in slot {slot!r}")
        drv.send_raw(cmd)

    def debug_log(self, slot: str, limit: int = 200) -> list[dict[str, Any]]:
        drv = self.get_slot(slot)
        if drv is None:
            return []
        return drv.debug_log(limit=limit)

    # ------------------------------------------------------------------
    # Built-in SpeedTest ("FreedMark")
    # ------------------------------------------------------------------
    def run_speedtest(
        self,
        engine_id: str | None = None,
        *,
        movetime_ms: int = 400,
    ) -> dict[str, Any]:
        """Run standardized Thai Makhos Perft(1..5) + optional engine search NPS benchmark."""
        st = initial_state()
        t0 = time.perf_counter()
        p5 = perft(st, 5)
        perft_ms = (time.perf_counter() - t0) * 1000.0
        result: dict[str, Any] = {
            "benchmark": "FreedMark-v1",
            "core_perft_depth": 5,
            "core_perft_nodes": p5,
            "core_perft_expected": 26592,
            "core_perft_exact": p5 == 26592,
            "core_perft_ms": round(perft_ms, 2),
            "engine": None,
        }
        if engine_id:
            drv = self.spawn_driver(engine_id, slot="speedtest", use_global_overrides=True)
            try:
                drv.start()
                # Warm up thread pool & large hash table pages before timed benchmark
                if int(movetime_ms) >= 400:
                    try:
                        drv.go(st, [], TimeControl(mode="depth", depth=1), rules_profile="project")
                    except Exception:
                        pass
                drv.new_game("project")
                tc = TimeControl(mode="movetime", movetime_ms=max(100, int(movetime_ms)))
                sr = drv.go(st, [], tc, rules_profile="project")
                nps = sr.info.nps
                if nps <= 0 and sr.info.nodes > 0 and sr.elapsed_ms > 0:
                    nps = int(sr.info.nodes * 1000.0 / max(1.0, sr.elapsed_ms))
                result["engine"] = {
                    "engine_id": engine_id,
                    "name": drv.name,
                    "protocol": drv.protocol,
                    "threads": getattr(drv, "_active_threads", 1),
                    "movetime_ms": tc.movetime_ms,
                    "elapsed_ms": round(sr.elapsed_ms, 2),
                    "depth": sr.info.depth,
                    "nodes": sr.info.nodes,
                    "nps": nps,
                    "best_move": sr.move.notation,
                    "score_cp": sr.info.score_cp,
                }
            finally:
                drv.close()
        return result

    def close(self) -> None:
        self.unload_all()
