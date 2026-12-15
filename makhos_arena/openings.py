"""Deterministic Thai Makhos opening suite generator & .pgn/.pdn/.fen importer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import random
from typing import Any

from .core import (
    Move,
    State,
    apply_move,
    format_position,
    initial_state,
    legal_moves,
    resolve_move_by_notation,
)
from .pdn import PdnError, parse_pdn_fen, parse_pdn_games


@dataclass(frozen=True, slots=True)
class OpeningLine:
    """One validated starting position (either a move sequence from startpos or custom FEN)."""

    index: int
    start: State
    moves: tuple[Move, ...]
    state: State
    label: str = ""

    @property
    def notations(self) -> tuple[str, ...]:
        return tuple(m.notation for m in self.moves)

    @property
    def fen(self) -> str:
        return format_position(self.state)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "label": self.label or (" ".join(self.notations) or "startpos"),
            "moves": list(self.notations),
            "start_fen": format_position(self.start),
            "fen": self.fen,
        }


def generate_openings(
    pairs: int,
    *,
    opening_plies: int = 2,
    seed: int = 20261215,
    include_startpos: bool = False,
) -> list[OpeningLine]:
    """Generate ``pairs`` deterministic balanced legal Thai Makhos openings.

    - ``opening_plies=0``: repeats raw startpos.
    - ``opening_plies=2``: all 7x7 = 49 quiet 8v8 openings (deterministic shuffle).
    - Automatically expands into quiet material-equal 4-ply / 6-ply lines when
      ``pairs`` exceeds the 2-ply pool.
    """
    if pairs < 1:
        raise ValueError("pairs must be >= 1")
    rng = random.Random(seed)
    root = initial_state()
    results: list[OpeningLine] = []
    seen_fens: set[str] = set()

    if include_startpos or opening_plies <= 0:
        results.append(OpeningLine(0, root, (), root, "startpos"))
        seen_fens.add(format_position(root))
        if opening_plies <= 0:
            while len(results) < pairs:
                results.append(OpeningLine(len(results), root, (), root, "startpos"))
            return results[:pairs]

    def _collect_level(target_plies: int) -> list[tuple[tuple[Move, ...], State]]:
        frontier: list[tuple[State, tuple[Move, ...]]] = [(root, ())]
        for ply_idx in range(target_plies):
            next_frontier: list[tuple[State, tuple[Move, ...]]] = []
            for st, seq in frontier:
                moves = legal_moves(st)
                if not moves:
                    continue
                for mv in moves:
                    if mv.is_capture or mv.promotes:
                        continue
                    nxt = apply_move(st, mv, validate=False)
                    if not legal_moves(nxt):
                        continue
                    next_frontier.append((nxt, seq + (mv,)))
            if len(next_frontier) > 2500 and ply_idx + 1 < target_plies:
                rng.shuffle(next_frontier)
                next_frontier = next_frontier[:2500]
            frontier = next_frontier
        rng.shuffle(frontier)
        collected: list[tuple[tuple[Move, ...], State]] = []
        for st, seq in frontier:
            fen = format_position(st)
            if fen not in seen_fens:
                seen_fens.add(fen)
                collected.append((seq, st))
        return collected

    pool = _collect_level(opening_plies)
    for seq, st in pool:
        results.append(
            OpeningLine(len(results), root, seq, st, " ".join(m.notation for m in seq))
        )

    extra_plies = opening_plies + 2
    while len(results) < pairs and extra_plies <= 6:
        for seq, st in _collect_level(extra_plies):
            results.append(
                OpeningLine(
                    len(results), root, seq, st, " ".join(m.notation for m in seq)
                )
            )
            if len(results) >= pairs:
                break
        extra_plies += 2

    if not results:
        results.append(OpeningLine(0, root, (), root, "startpos"))

    base_count = len(results)
    while len(results) < pairs:
        src = results[len(results) % base_count]
        results.append(
            OpeningLine(len(results), src.start, src.moves, src.state, src.label)
        )
    return results[:pairs]


def load_openings_from_text(
    text: str,
    *,
    fmt: str = "auto",
    max_plies: int | None = None,
    shuffle: bool = False,
    seed: int = 20261215,
) -> list[OpeningLine]:
    """Import an opening suite from PDN/PGN text, FEN/EPD lines, or move-list lines."""
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned:
        raise ValueError("opening suite text is empty")

    detected = fmt.lower().strip()
    if detected == "auto":
        if "[" in cleaned and '"' in cleaned and "]" in cleaned:
            detected = "pgn"
        elif any(
            line.strip().upper().startswith(("B:", "R:", "W:"))
            for line in cleaned.splitlines()
            if line.strip() and not line.strip().startswith(("#", ";"))
        ):
            detected = "fen"
        else:
            detected = "moves"

    openings: list[OpeningLine] = []
    if detected in ("pgn", "pdn"):
        games = parse_pdn_games(cleaned)
        for g in games:
            slice_moves = (
                g.moves[:max_plies] if max_plies is not None else g.moves
            )
            seq = tuple(pm.move for pm in slice_moves)
            cur = g.start
            for mv in seq:
                cur = apply_move(cur, mv, validate=False)
            if not legal_moves(cur):
                continue
            label = g.opening or (" ".join(m.notation for m in seq) or format_position(cur))
            openings.append(OpeningLine(len(openings), g.start, seq, cur, label))
    elif detected in ("fen", "epd"):
        for line_no, raw in enumerate(cleaned.splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            # Allow optional trailing comment/id after ';' or whitespace.
            fen_part = line.split(";", 1)[0].strip().split()[0]
            try:
                st = parse_pdn_fen(fen_part)
            except PdnError as exc:
                raise ValueError(f"line {line_no}: {exc}") from exc
            if not legal_moves(st):
                continue
            openings.append(OpeningLine(len(openings), st, (), st, fen_part))
    elif detected == "moves":
        root = initial_state()
        for line_no, raw in enumerate(cleaned.splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            tokens = [t for t in line.split() if not t.endswith(".")]
            if max_plies is not None:
                tokens = tokens[:max_plies]
            cur = root
            seq_list: list[Move] = []
            for tok in tokens:
                try:
                    mv = resolve_move_by_notation(cur, tok)
                except ValueError as exc:
                    raise ValueError(f"line {line_no}: {exc}") from exc
                cur = apply_move(cur, mv, validate=False)
                seq_list.append(mv)
            if not legal_moves(cur):
                continue
            seq = tuple(seq_list)
            openings.append(
                OpeningLine(
                    len(openings),
                    root,
                    seq,
                    cur,
                    " ".join(m.notation for m in seq) or "startpos",
                )
            )
    else:
        raise ValueError(f"unsupported opening format: {fmt!r}")

    if not openings:
        raise ValueError("no valid non-terminal openings found in input")
    if shuffle:
        rng = random.Random(seed)
        rng.shuffle(openings)
        openings = [
            OpeningLine(i, o.start, o.moves, o.state, o.label)
            for i, o in enumerate(openings)
        ]
    return openings


def load_openings_from_file(
    path: str | Path,
    *,
    max_plies: int | None = None,
    shuffle: bool = False,
    seed: int = 20261215,
) -> list[OpeningLine]:
    p = Path(path)
    ext = p.suffix.lower().lstrip(".")
    fmt = ext if ext in ("pgn", "pdn", "fen", "epd") else "auto"
    return load_openings_from_text(
        p.read_text(encoding="utf-8", errors="replace"),
        fmt=fmt,
        max_plies=max_plies,
        shuffle=shuffle,
        seed=seed,
    )
