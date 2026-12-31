"""Shared thread-safe active game session for MakhosArena (Qt6 Desktop & Web Server).

Manages live game state, move history, navigation cursor (``view_ply``),
comments, short NAGs, print-diagram markers, per-move engine telemetry for the
Permanent Eval Graph, cut/maintenance operations, Temp scratchpad games, and
PDN/PGN import/export built strictly on ``makhos_arena.core`` and ``pdn``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
from typing import Any

from .core import (
    BLACK,
    RED,
    Move,
    State,
    apply_move,
    format_position,
    initial_state,
    legal_moves,
    outcome,
    piece_counts,
    resolve_move_by_notation,
    resolve_move_by_path,
    rules_for_profile,
)
from .engines import EngineInfo
from .pdn import (
    PdnGame,
    build_pdn_game,
    format_move_annotation,
    format_pdn_game,
    parse_pdn_fen,
    parse_pdn_game_at,
)


def turn_str(turn: int) -> str:
    return "black" if turn == BLACK else "red"


def turn_int(turn: str | int) -> int:
    if isinstance(turn, int):
        return BLACK if turn == BLACK else RED
    t = str(turn).strip().lower()
    if t in ("black", "b", "2", "first"):
        return BLACK
    return RED


def move_to_dict(mv: Move) -> dict[str, Any]:
    return {
        "notation": mv.notation,
        "start": mv.start,
        "end": mv.end,
        "path": list(mv.path),
        "captures": list(mv.captures),
        "promotes": mv.promotes,
        "is_capture": mv.is_capture,
    }


def snapshot_dict(st: State, last_move: Move | None = None) -> dict[str, Any]:
    return {
        "board": list(st.board),
        "turn": turn_str(st.turn),
        "fen": format_position(st),
        "reversible_plies": st.reversible_plies,
        "ply": st.ply,
        "legal_moves": [move_to_dict(m) for m in legal_moves(st)],
        "last_move": move_to_dict(last_move) if last_move else None,
    }


def format_score_text(info: EngineInfo) -> tuple[int | None, str]:
    """Return ``(side_to_move_cp, human_text)`` from an ``EngineInfo``."""
    if info.score_mate is not None:
        m = int(info.score_mate)
        cp = 10000 if m > 0 else -10000
        return cp, f"M{m}" if m > 0 else f"-M{abs(m)}"
    if info.score_tb is not None:
        tb = int(info.score_tb)
        cp = 9000 if tb > 0 else (-9000 if tb < 0 else 0)
        return cp, f"TB{tb:+d}"
    if info.score_cp is not None:
        cp = int(info.score_cp)
        return cp, f"{cp / 100.0:+.2f}"
    return None, "0.00"


@dataclass
class TempGameEntry:
    """In-memory scratchpad game entry (Arena 3.5.1 Temp / Ablage tab)."""

    name: str
    created_utc: str
    pdn: str
    black: str = "Human"
    white: str = "Human"
    result: str = "*"
    plies: int = 0
    tags: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "created_utc": self.created_utc,
            "pdn": self.pdn,
            "black": self.black,
            "white": self.white,
            "result": self.result,
            "plies": self.plies,
            "tags": dict(self.tags),
        }


class LiveGameSession:
    """Thread-safe active game state shared by Qt6 Desktop GUI and ArenaServer."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.temp_games: list[TempGameEntry] = []
        self.reset()

    def reset(
        self,
        *,
        rules_profile: str = "project",
        start_state: State | None = None,
        black_name: str = "Human",
        white_name: str = "Human",
        tags: dict[str, str] | None = None,
    ) -> None:
        with self.lock:
            self.rules_profile = rules_profile
            self.rules = rules_for_profile(rules_profile)
            st = start_state if start_state is not None else initial_state(BLACK, self.rules)
            self.start_state = st
            self.states: list[State] = [st]
            self.moves: list[Move] = []
            self.move_meta: list[dict[str, Any]] = []
            self.repetition_counts: Counter[tuple[Any, ...]] = Counter([st.position_key])
            self.forced_result: str | None = None
            self.forced_reason: str = ""
            self.black_name = black_name
            self.white_name = white_name
            self.tags: dict[str, str] = dict(tags or {})
            self.view_ply: int = 0

    @property
    def current(self) -> State:
        return self.states[-1]

    @property
    def viewed_state(self) -> State:
        with self.lock:
            idx = max(0, min(self.view_ply, len(self.states) - 1))
            return self.states[idx]

    @property
    def total_plies(self) -> int:
        return len(self.moves)

    def jump_to_ply(self, ply: int) -> State:
        """Move the viewing cursor to ``ply`` (0..len(moves)) without altering history."""
        with self.lock:
            self.view_ply = max(0, min(int(ply), len(self.states) - 1))
            return self.states[self.view_ply]

    def step_ply(self, delta: int) -> State:
        """Step ``view_ply`` relative to its current position."""
        with self.lock:
            return self.jump_to_ply(self.view_ply + int(delta))

    def set_position_state(
        self,
        state: State,
        *,
        rules_profile: str | None = None,
        black_name: str | None = None,
        white_name: str | None = None,
    ) -> State:
        """Reset session to an explicit ``core.State`` (preserving ``reversible_plies``)."""
        rebased = State(
            state.board,
            state.turn,
            reversible_plies=state.reversible_plies,
            ply=0,
        )
        with self.lock:
            self.reset(
                rules_profile=rules_profile or self.rules_profile,
                start_state=rebased,
                black_name=black_name if black_name is not None else self.black_name,
                white_name=white_name if white_name is not None else self.white_name,
            )
            return rebased

    def set_position_fen(
        self,
        fen: str,
        *,
        rules_profile: str | None = None,
        reversible_plies: int | None = None,
        black_name: str | None = None,
        white_name: str | None = None,
    ) -> State:
        """Reset session to an explicit Freed or standard PDN FEN position."""
        st = parse_pdn_fen(fen)
        if reversible_plies is not None:
            st = State(
                st.board,
                st.turn,
                reversible_plies=max(0, int(reversible_plies)),
                ply=0,
            )
        return self.set_position_state(
            st,
            rules_profile=rules_profile,
            black_name=black_name,
            white_name=white_name,
        )

    def apply(
        self,
        mv: Move,
        *,
        eval_cp: int | None = None,
        depth: int | None = None,
        time_ms: int | None = None,
        comment: str = "",
        nag: str = "",
        diagram: bool = False,
        truncate_at_view: bool = False,
        check_terminal: bool = True,
    ) -> State:
        with self.lock:
            if truncate_at_view and self.view_ply < len(self.moves):
                self.cut_end(self.view_ply)
            if self.forced_result is not None:
                raise ValueError("Game is already finished")
            cur = self.current
            if check_terminal:
                st_out = outcome(
                    cur,
                    repetition_count=self.repetition_counts[cur.position_key],
                    rules=self.rules,
                )
                if st_out.terminal:
                    raise ValueError(f"Game is already finished ({st_out.reason})")
            nxt = apply_move(cur, mv, validate=True)
            self.moves.append(mv)
            self.move_meta.append(
                {
                    "ply": len(self.moves),
                    "player": turn_str(cur.turn),
                    "notation": mv.notation,
                    "path": list(mv.path),
                    "captures": list(mv.captures),
                    "promotes": mv.promotes,
                    "is_capture": mv.is_capture,
                    "eval_cp": eval_cp,
                    "depth": depth,
                    "time_ms": time_ms,
                    "comment": comment,
                    "nag": nag,
                    "diagram": bool(diagram),
                }
            )
            self.states.append(nxt)
            self.repetition_counts[nxt.position_key] += 1
            self.view_ply = len(self.moves)
            return nxt

    def make_move_by_notation(
        self,
        notation: str,
        *,
        eval_cp: int | None = None,
        depth: int | None = None,
        time_ms: int | None = None,
        comment: str = "",
        nag: str = "",
        truncate_at_view: bool = False,
    ) -> Move:
        with self.lock:
            if truncate_at_view and self.view_ply < len(self.moves):
                self.cut_end(self.view_ply)
            mv = resolve_move_by_notation(self.current, notation)
            if mv is None:
                raise ValueError(f"Illegal or unrecognized move: {notation!r}")
            self.apply(
                mv,
                eval_cp=eval_cp,
                depth=depth,
                time_ms=time_ms,
                comment=comment,
                nag=nag,
            )
            return mv

    def make_move_by_path(
        self,
        path: list[int] | tuple[int, ...],
        *,
        eval_cp: int | None = None,
        depth: int | None = None,
        time_ms: int | None = None,
        comment: str = "",
        nag: str = "",
        truncate_at_view: bool = False,
    ) -> Move:
        with self.lock:
            if truncate_at_view and self.view_ply < len(self.moves):
                self.cut_end(self.view_ply)
            mv = resolve_move_by_path(self.current, [int(x) for x in path])
            if mv is None:
                raise ValueError(f"Illegal move path: {path!r}")
            self.apply(
                mv,
                eval_cp=eval_cp,
                depth=depth,
                time_ms=time_ms,
                comment=comment,
                nag=nag,
            )
            return mv

    def undo(self, steps: int = 1) -> None:
        with self.lock:
            self.forced_result = None
            self.forced_reason = ""
            for _ in range(max(1, int(steps))):
                if len(self.states) <= 1:
                    break
                popped = self.states.pop()
                self.repetition_counts[popped.position_key] -= 1
                if self.repetition_counts[popped.position_key] <= 0:
                    del self.repetition_counts[popped.position_key]
                self.moves.pop()
                self.move_meta.pop()
            self.view_ply = min(self.view_ply, len(self.moves))

    def cut_end(self, ply: int | None = None) -> None:
        """Delete all moves strictly after ``ply`` (defaults to ``view_ply``)."""
        with self.lock:
            target = self.view_ply if ply is None else max(0, min(int(ply), len(self.moves)))
            to_pop = len(self.moves) - target
            if to_pop > 0:
                self.undo(to_pop)
            self.view_ply = target

    def cut_beginning(self, ply: int | None = None) -> None:
        """Promote the position at ``ply`` to the new start position and keep remaining moves."""
        with self.lock:
            target = self.view_ply if ply is None else max(0, min(int(ply), len(self.moves)))
            if target <= 0:
                return
            raw_start = self.states[target]
            new_start = State(
                raw_start.board,
                raw_start.turn,
                reversible_plies=raw_start.reversible_plies,
                ply=0,
            )
            remaining_moves = list(self.moves[target:])
            remaining_meta = list(self.move_meta[target:])
            forced_res = self.forced_result
            forced_rsn = self.forced_reason
            self.reset(
                rules_profile=self.rules_profile,
                start_state=new_start,
                black_name=self.black_name,
                white_name=self.white_name,
                tags=self.tags,
            )
            for mv, meta in zip(remaining_moves, remaining_meta):
                self.apply(
                    mv,
                    eval_cp=meta.get("eval_cp"),
                    depth=meta.get("depth"),
                    time_ms=meta.get("time_ms"),
                    comment=meta.get("comment") or "",
                    nag=meta.get("nag") or "",
                    diagram=bool(meta.get("diagram", False)),
                    check_terminal=False,
                )
            self.forced_result = forced_res
            self.forced_reason = forced_rsn
            self.view_ply = 0

    # ------------------------------------------------------------------
    # Annotations, Comments, NAGs, Diagram Marks & Maintenance
    # ------------------------------------------------------------------
    def _meta_for_ply(self, ply: int) -> dict[str, Any] | None:
        idx = int(ply) - 1
        if 0 <= idx < len(self.move_meta):
            return self.move_meta[idx]
        return None

    def set_move_comment(self, ply: int, comment: str) -> bool:
        with self.lock:
            meta = self._meta_for_ply(ply)
            if meta is None:
                return False
            meta["comment"] = str(comment or "").strip()
            return True

    def set_move_nag(self, ply: int, nag: str) -> bool:
        with self.lock:
            meta = self._meta_for_ply(ply)
            if meta is None:
                return False
            meta["nag"] = str(nag or "").strip()
            return True

    def toggle_diagram_mark(self, ply: int, enabled: bool | None = None) -> bool:
        with self.lock:
            meta = self._meta_for_ply(ply)
            if meta is None:
                return False
            meta["diagram"] = (not bool(meta.get("diagram", False))) if enabled is None else bool(enabled)
            return True

    def clear_move_engine_output(self, ply: int) -> bool:
        with self.lock:
            meta = self._meta_for_ply(ply)
            if meta is None:
                return False
            meta["eval_cp"] = None
            meta["depth"] = None
            meta["time_ms"] = None
            return True

    def delete_all_diagram_marks(self) -> None:
        with self.lock:
            for m in self.move_meta:
                m["diagram"] = False

    def delete_all_comments(self) -> None:
        with self.lock:
            for m in self.move_meta:
                m["comment"] = ""

    def delete_all_short_comments(self) -> None:
        with self.lock:
            for m in self.move_meta:
                m["nag"] = ""

    def delete_all_engine_output(self) -> None:
        with self.lock:
            for m in self.move_meta:
                m["eval_cp"] = None
                m["depth"] = None
                m["time_ms"] = None

    # ------------------------------------------------------------------
    # Game Result Actions
    # ------------------------------------------------------------------
    def resign(self, side: str | int | None = None) -> str:
        with self.lock:
            if side is None:
                loser = self.current.turn
            else:
                loser = turn_int(side)
            self.forced_result = "0-1" if loser == BLACK else "1-0"
            self.forced_reason = "resignation"
            return self.forced_result

    def adjudicate(self, result: str, reason: str = "adjudicated") -> str:
        res = str(result or "1/2-1/2").strip()
        if res not in ("1-0", "0-1", "1/2-1/2"):
            raise ValueError(f"Invalid adjudication result: {res!r}")
        with self.lock:
            self.forced_result = res
            self.forced_reason = str(reason or "adjudicated")
            return res

    def offer_draw(self, reason: str = "draw agreed") -> str:
        return self.adjudicate("1/2-1/2", reason=reason)

    # ------------------------------------------------------------------
    # PDN / PGN Import, Export, Notation & Temp Scratchpad
    # ------------------------------------------------------------------
    def load_pdn_game(
        self,
        pdn_game: PdnGame | Any,
        *,
        evals: dict[int, int] | None = None,
    ) -> None:
        with self.lock:
            self.reset(
                rules_profile=pdn_game.rules_profile or "project",
                start_state=pdn_game.start,
                black_name=pdn_game.black,
                white_name=pdn_game.white,
                tags=pdn_game.tags,
            )
            for idx, pm in enumerate(pdn_game.moves, start=1):
                ann = pm.annotation or {}
                ev = evals.get(idx) if evals and idx in evals else ann.get("cp")
                t_ms = ann.get("time_ms")
                d_val = ann.get("depth")
                self.apply(
                    pm.move,
                    eval_cp=int(round(ev)) if ev is not None else None,
                    depth=int(d_val) if d_val is not None else None,
                    time_ms=int(round(t_ms)) if t_ms is not None else None,
                    comment=pm.comment or "",
                    nag=pm.nag or "",
                    check_terminal=False,
                )
            if pdn_game.result in ("1-0", "0-1", "1/2-1/2"):
                st_out = outcome(
                    self.current,
                    repetition_count=self.repetition_counts[self.current.position_key],
                    rules=self.rules,
                )
                if not st_out.terminal:
                    self.forced_result = pdn_game.result
                    self.forced_reason = pdn_game.termination or "recorded"

    def import_pdn(self, pgn_text: str, *, index: int = 0) -> PdnGame:
        game = parse_pdn_game_at(pgn_text, index)
        self.load_pdn_game(game)
        return game

    def export_pdn(
        self,
        *,
        black_name: str | None = None,
        white_name: str | None = None,
        comments: list[str] | None = None,
        nags: list[str] | None = None,
        include_comments: bool = True,
    ) -> str:
        with self.lock:
            b_name = str(black_name or self.black_name or "Black")
            w_name = str(white_name or self.white_name or "White")
            if comments is not None:
                comm = list(comments)
            else:
                comm = []
                for m in self.move_meta:
                    raw_c = str(m.get("comment") or "").strip()
                    if raw_c:
                        comm.append(raw_c)
                    elif (
                        m.get("eval_cp") is not None
                        or m.get("depth") is not None
                        or m.get("time_ms") is not None
                    ):
                        comm.append(
                            format_move_annotation(
                                cp=m.get("eval_cp"),
                                depth=m.get("depth"),
                                time_ms=m.get("time_ms"),
                            )
                        )
                    else:
                        comm.append("")
            ng = nags if nags is not None else [m.get("nag") or "" for m in self.move_meta]
            payload = self.to_payload()
            tags = dict(self.tags)
            tags.setdefault("Event", "MakhosArena Match")
            tags.setdefault("Site", "MakhosArena")
            tags.setdefault("Date", datetime.now(timezone.utc).strftime("%Y.%m.%d"))
            tags["Black"] = b_name
            tags["White"] = w_name
            tags["Result"] = payload["result"]
            if payload["reason"] and payload["reason"] != "ongoing":
                tags["Termination"] = payload["reason"]
            else:
                tags.pop("Termination", None)
            game = build_pdn_game(
                list(self.moves),
                tags=tags,
                comments=comm,
                nags=ng,
                start=self.start_state,
                result=payload["result"],
                rules_profile=self.rules_profile,
            )
            return format_pdn_game(game, include_comments=include_comments)

    def export_notation_text(self) -> str:
        """Plain numbered move list (Arena 'Export to Clipboard -> Notation')."""
        with self.lock:
            tokens: list[str] = []
            move_number = 1
            first_ply = True
            for m in self.move_meta:
                tok = m["notation"] + (m.get("nag") or "")
                if m["player"] == "black":
                    tokens.append(f"{move_number}.")
                    tokens.append(tok)
                    first_ply = False
                else:
                    if first_ply:
                        tokens.append(f"{move_number}...")
                        first_ply = False
                    tokens.append(tok)
                    move_number += 1
            payload = self.to_payload()
            tokens.append(payload["result"])
            return " ".join(tokens)

    def copy_to_temp(self, name: str | None = None) -> TempGameEntry:
        """Snapshot the current game into the Temp scratchpad tab."""
        with self.lock:
            payload = self.to_payload()
            pdn = self.export_pdn()
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            label = name or f"{self.black_name} vs {self.white_name} ({len(self.moves)} plies)"
            entry = TempGameEntry(
                name=label,
                created_utc=stamp,
                pdn=pdn,
                black=self.black_name,
                white=self.white_name,
                result=payload["result"],
                plies=len(self.moves),
                tags=dict(self.tags),
            )
            self.temp_games.append(entry)
            return entry

    def load_temp_game(self, index: int) -> PdnGame:
        with self.lock:
            entry = self.temp_games[index]
        return self.import_pdn(entry.pdn, index=0)

    def delete_temp_game(self, index: int) -> bool:
        with self.lock:
            if 0 <= index < len(self.temp_games):
                self.temp_games.pop(index)
                return True
            return False

    # ------------------------------------------------------------------
    # Telemetry & Inspection Helpers
    # ------------------------------------------------------------------
    def eval_series(self) -> list[dict[str, Any]]:
        """Per-ply evaluation, depth, and move-time series for Permanent Eval Graph."""
        with self.lock:
            return [
                {
                    "ply": m["ply"],
                    "player": m["player"],
                    "notation": m["notation"],
                    "eval_cp": m.get("eval_cp"),
                    "depth": m.get("depth"),
                    "time_ms": m.get("time_ms"),
                    "nag": m.get("nag") or "",
                }
                for m in self.move_meta
            ]

    def material_summary(self, ply: int | None = None) -> dict[str, int]:
        """Return piece counts, captured counts vs initial 8v8, and material balance."""
        with self.lock:
            idx = self.view_ply if ply is None else max(0, min(int(ply), len(self.states) - 1))
            st = self.states[idx]
            counts = piece_counts(st)
            bm = counts["black_men"]
            bk = counts["black_kings"]
            rm = counts["red_men"]
            rk = counts["red_kings"]
            black_total = bm + bk
            red_total = rm + rk
            # Standard Thai Makhos king weight ~ 2.5 men (display integer score in men units: 1M=1, 1K=3)
            score_black = bm + bk * 3
            score_red = rm + rk * 3
            return {
                "black_men": bm,
                "black_kings": bk,
                "red_men": rm,
                "red_kings": rk,
                "captured_black": max(0, 8 - black_total),
                "captured_red": max(0, 8 - red_total),
                "material_diff": score_black - score_red,
            }

    def set_game_data(
        self,
        *,
        black_name: str | None = None,
        white_name: str | None = None,
        tags: dict[str, str] | None = None,
        rules_profile: str | None = None,
        result: str | None = None,
    ) -> None:
        with self.lock:
            if black_name is not None:
                self.black_name = str(black_name).strip() or "Black"
            if white_name is not None:
                self.white_name = str(white_name).strip() or "Red"
            if tags is not None:
                self.tags.update({str(k): str(v) for k, v in tags.items()})
            eff_rules = rules_profile or (tags.get("RulesProfile") if tags else None)
            if eff_rules and str(eff_rules).strip().lower() in ("project", "invincible2", "tca2025"):
                rp = str(eff_rules).strip().lower()
                self.rules_profile = rp
                self.rules = rules_for_profile(rp)
                self.tags["RulesProfile"] = rp
            eff_result = result if result is not None else (tags.get("Result") if tags else None)
            if eff_result is not None:
                res = str(eff_result).strip()
                if res in ("1-0", "0-1", "1/2-1/2"):
                    self.forced_result = res
                    if not self.forced_reason:
                        self.forced_reason = "recorded"
                elif res == "*":
                    self.forced_result = None
                    self.forced_reason = ""

    def to_payload(self) -> dict[str, Any]:
        with self.lock:
            cur = self.current
            rep = self.repetition_counts[cur.position_key]
            status = outcome(cur, repetition_count=rep, rules=self.rules)
            terminal = status.terminal or (self.forced_result is not None)
            if self.forced_result is not None:
                result = self.forced_result
                reason = self.forced_reason
                winner = (
                    "black" if result == "1-0" else ("red" if result == "0-1" else None)
                )
            else:
                result = status.result_str
                reason = status.reason
                winner = (
                    None
                    if status.winner is None
                    else ("black" if status.winner == BLACK else "red")
                )

            snapshots = []
            for idx, st in enumerate(self.states):
                lm = self.moves[idx - 1] if idx > 0 else None
                snapshots.append(snapshot_dict(st, lm))

            return {
                "rules_profile": self.rules_profile,
                "start_fen": format_position(self.start_state),
                "fen": format_position(cur),
                "board": list(cur.board),
                "turn": turn_str(cur.turn),
                "reversible_plies": cur.reversible_plies,
                "ply": len(self.moves),
                "view_ply": self.view_ply,
                "legal_moves": [] if terminal else [move_to_dict(m) for m in legal_moves(cur)],
                "terminal": terminal,
                "winner": winner,
                "reason": reason,
                "result": result,
                "moves": list(self.move_meta),
                "states": snapshots,
                "black_name": self.black_name,
                "white_name": self.white_name,
                "tags": dict(self.tags),
                "piece_counts": piece_counts(cur),
            }
