"""Standard PDN 3.0 / PGN codec, database indexing, filtering & match summary for Thai Makhos.

Standalone zero-dependency module built on ``makhos_arena.core``.
- First mover is BLACK (squares 25..32 -> 1..4), header ``[Black]``, wins with ``1-0``.
- Second mover is RED (squares 1..8 -> 29..32), header ``[White]``, wins with ``0-1``.
- Full multi-capture chains (``15x24x31``) are always emitted on export for zero
  diamond ambiguity; both full chains and unambiguous short captures are accepted
  on import with strict ``core.legal_moves`` validation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any, Mapping, Sequence

from .core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    EMPTY,
    RED,
    RED_KING,
    RED_MAN,
    Move,
    State,
    apply_move,
    format_position,
    initial_state,
    legal_moves,
    parse_position,
)

VALID_RESULTS = ("1-0", "0-1", "1/2-1/2", "*")

STANDARD_TAG_ORDER = (
    "Event",
    "Site",
    "Date",
    "Round",
    "Black",
    "White",
    "Result",
    "GameType",
    "RulesProfile",
    "TimeControl",
    "Termination",
    "Opening",
    "BlackEngine",
    "WhiteEngine",
    "SetUp",
    "FEN",
    "StartClock",
)

_TAG_LINE_RE = re.compile(r'^\s*\[\s*([A-Za-z0-9_]+)\s+"((?:\\.|[^"\\])*)"\s*\]\s*$')
_RESULT_SET = frozenset(VALID_RESULTS)
_MOVE_NUM_RE = re.compile(r"^\d+\.+$")
_MOVE_NUM_PREFIX_RE = re.compile(r"^\d+\.+(?=\d)")
_MOVE_TOKEN_RE = re.compile(r"^\d+(?:-\d+|(?:[xX]\d+)+)$")
_NAG_RE = re.compile(r"^\$\d+$")
_ANNOTATION_CP_RE = re.compile(
    r"(?:^|\s)(?:eval:|cp:)?([+-]?\d+)\s*cp\b|(?:^|\s)cp:([+-]?\d+)\b",
    re.IGNORECASE,
)
_ANNOTATION_DEPTH_RE = re.compile(r"(?:^|\s)d:?(\d+)\b", re.IGNORECASE)
_ANNOTATION_TIME_RE = re.compile(
    r"(?:^|\s)(?:t:)?(\d+(?:\.\d+)?)\s*ms\b", re.IGNORECASE
)
_ANNOTATION_NODES_RE = re.compile(r"(?:^|\s)n:(\d+)\b", re.IGNORECASE)
_ANNOTATION_WDL_RE = re.compile(r"(?:^|\s)wdl:([A-Za-z0-9_-]+)\b", re.IGNORECASE)
_ANNOTATION_PV_RE = re.compile(
    r"(?:^|\s)pv:(\d+(?:-\d+|(?:[xX]\d+)+)(?:\s+\d+(?:-\d+|(?:[xX]\d+)+))*)",
    re.IGNORECASE,
)
_SYMBOLIC_NAGS: tuple[str, ...] = (
    "!!",
    "??",
    "!?",
    "?!",
    "+/-",
    "-/+",
    "+-",
    "-+",
    "+=",
    "=+",
    "!",
    "?",
    "=",
)
_SYMBOLIC_NAG_SET = frozenset(_SYMBOLIC_NAGS)


class PdnError(ValueError):
    """Raised when PDN/PGN syntax, FEN setup, or move legality is invalid."""

    def __init__(
        self,
        message: str,
        *,
        game_index: int | None = None,
        line: int | None = None,
        ply: int | None = None,
    ) -> None:
        parts: list[str] = []
        if game_index is not None:
            parts.append(f"game {game_index}")
        if line is not None:
            parts.append(f"line {line}")
        if ply is not None:
            parts.append(f"ply {ply}")
        prefix = f"[{', '.join(parts)}] " if parts else ""
        super().__init__(f"{prefix}{message}")
        self.game_index = game_index
        self.line = line
        self.ply = ply


@dataclass(frozen=True, slots=True)
class PdnMove:
    """One validated move in a PDN/PGN game with optional comment & NAG."""

    ply: int
    player: int
    move: Move
    notation: str
    comment: str = ""
    annotation: dict[str, Any] = field(default_factory=dict)
    nag: str = ""


@dataclass(frozen=True, slots=True)
class PdnGame:
    """Validated Thai Makhos game parsed from or ready to export to PDN/PGN."""

    tags: dict[str, str]
    start: State
    moves: tuple[PdnMove, ...]
    final: State
    result: str = "*"
    rules_profile: str = "project"
    states: tuple[State, ...] = ()

    @property
    def event(self) -> str:
        return self.tags.get("Event", "MakhosArena Game")

    @property
    def black(self) -> str:
        return self.tags.get("Black", "Black")

    @property
    def white(self) -> str:
        return self.tags.get("White", "White")

    @property
    def black_engine(self) -> str:
        return self.tags.get("BlackEngine", "")

    @property
    def white_engine(self) -> str:
        return self.tags.get("WhiteEngine", "")

    @property
    def time_control(self) -> str:
        return self.tags.get("TimeControl", "-")

    @property
    def termination(self) -> str:
        return self.tags.get("Termination", "")

    @property
    def opening(self) -> str:
        return self.tags.get("Opening", "")

    @property
    def date(self) -> str:
        return self.tags.get("Date", "")

    @property
    def round(self) -> str:
        return self.tags.get("Round", "")

    @property
    def plies(self) -> int:
        return len(self.moves)

    def all_states(self) -> tuple[State, ...]:
        if self.states and len(self.states) == len(self.moves) + 1:
            return self.states
        rebuilt = [self.start]
        cur = self.start
        for item in self.moves:
            cur = apply_move(cur, item.move, validate=False)
            rebuilt.append(cur)
        return tuple(rebuilt)

    def to_viewer_payload(self) -> dict[str, Any]:
        """Serialize into a JSON-ready structure for the MakhosArena GUI viewer."""
        seq = self.all_states()
        return {
            "tags": dict(self.tags),
            "result": self.result,
            "rules_profile": self.rules_profile,
            "start_position": format_position(self.start),
            "start_reversible_plies": self.start.reversible_plies,
            "final_position": format_position(self.final),
            "final_reversible_plies": self.final.reversible_plies,
            "plies": len(self.moves),
            "states": [
                {
                    "board": list(st.board),
                    "turn": "black" if st.turn == BLACK else "red",
                    "position": format_position(st),
                    "reversible_plies": st.reversible_plies,
                }
                for st in seq
            ],
            "moves": [
                {
                    "ply": item.ply,
                    "player": "black" if item.player == BLACK else "red",
                    "notation": item.notation,
                    "start": item.move.start,
                    "end": item.move.end,
                    "path": list(item.move.path),
                    "captures": list(item.move.captures),
                    "promotes": item.move.promotes,
                    "comment": item.comment,
                    "nag": item.nag,
                    "annotation": dict(item.annotation),
                }
                for item in self.moves
            ],
        }


@dataclass(frozen=True, slots=True)
class PdnGameIndex:
    """Fast header-only database entry for large (200+ game) PDN/PGN files."""

    index: int
    tags: dict[str, str]
    result: str
    rules_profile: str
    plies: int
    start_line: int

    @property
    def event(self) -> str:
        return self.tags.get("Event", "MakhosArena Game")

    @property
    def black(self) -> str:
        return self.tags.get("Black", "Black")

    @property
    def white(self) -> str:
        return self.tags.get("White", "White")

    @property
    def black_engine(self) -> str:
        return self.tags.get("BlackEngine", "")

    @property
    def white_engine(self) -> str:
        return self.tags.get("WhiteEngine", "")

    @property
    def time_control(self) -> str:
        return self.tags.get("TimeControl", "-")

    @property
    def termination(self) -> str:
        return self.tags.get("Termination", "")

    @property
    def opening(self) -> str:
        return self.tags.get("Opening", "")

    @property
    def date(self) -> str:
        return self.tags.get("Date", "")

    @property
    def round(self) -> str:
        return self.tags.get("Round", "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "event": self.event,
            "date": self.date,
            "round": self.round,
            "black": self.black,
            "white": self.white,
            "black_engine": self.black_engine,
            "white_engine": self.white_engine,
            "result": self.result,
            "rules_profile": self.rules_profile,
            "time_control": self.time_control,
            "termination": self.termination,
            "opening": self.opening,
            "plies": self.plies,
            "tags": dict(self.tags),
        }


def _escape_tag_value(value: str) -> str:
    cleaned = str(value).replace("\r", " ").replace("\n", " ")
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')


def _unescape_tag_value(raw: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            out.append(raw[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _normalize_rules_profile(raw: str | None) -> str:
    text = (raw or "project").strip().lower()
    if text in ("project", "invincible2", "tca2025", "external-no-repetition"):
        return text
    return "project"


def parse_move_annotation(comment: str) -> dict[str, Any]:
    """Extract structured cp/depth/time/nodes/wdl/pv metadata from a brace comment."""
    text = comment.strip()
    if not text:
        return {}
    info: dict[str, Any] = {}
    m_cp = _ANNOTATION_CP_RE.search(text)
    if m_cp:
        raw_cp = m_cp.group(1) if m_cp.group(1) is not None else m_cp.group(2)
        info["cp"] = int(raw_cp)
    m_depth = _ANNOTATION_DEPTH_RE.search(text)
    if m_depth:
        info["depth"] = int(m_depth.group(1))
    m_time = _ANNOTATION_TIME_RE.search(text)
    if m_time:
        val = float(m_time.group(1))
        info["time_ms"] = int(val) if val.is_integer() else round(val, 2)
    m_nodes = _ANNOTATION_NODES_RE.search(text)
    if m_nodes:
        info["nodes"] = int(m_nodes.group(1))
    m_wdl = _ANNOTATION_WDL_RE.search(text)
    if m_wdl:
        info["wdl"] = m_wdl.group(1)
    m_pv = _ANNOTATION_PV_RE.search(text)
    if m_pv:
        pv_str = " ".join(m_pv.group(1).strip().split())
        if pv_str:
            info["pv"] = pv_str
    return info


def format_move_annotation(
    *,
    cp: int | None = None,
    depth: int | None = None,
    time_ms: int | float | None = None,
    nodes: int | None = None,
    wdl: str | None = None,
    pv: str | Sequence[str] | None = None,
    note: str | None = None,
) -> str:
    """Format compact PDN/PGN move comment text (without enclosing braces)."""
    parts: list[str] = []
    if cp is not None:
        parts.append(f"cp:{int(cp):+d}")
    if depth is not None:
        parts.append(f"d:{int(depth)}")
    if nodes is not None:
        parts.append(f"n:{int(nodes)}")
    if time_ms is not None:
        t_val = float(time_ms)
        if t_val.is_integer():
            parts.append(f"t:{int(t_val)}ms")
        else:
            parts.append(f"t:{t_val:.1f}ms")
    if wdl and str(wdl).upper() != "UNKNOWN":
        parts.append(f"wdl:{wdl}")
    if pv:
        pv_text = pv if isinstance(pv, str) else " ".join(str(x) for x in pv)
        pv_text = pv_text.strip()
        if pv_text:
            parts.append(f"pv:{pv_text}")
    if note and note.strip():
        parts.append(note.strip())
    return " ".join(parts)


def parse_pdn_fen(fen: str, *, reversible_plies: int = 0) -> State:
    """Parse Freed position strings ('B:BM25,26:RM1,2') or standard PDN FENs ('B:W1-8:B25-32')."""
    text = fen.strip().strip('"')
    if not text:
        raise PdnError("FEN tag is empty")

    if any(tok in text.upper() for tok in (":BM", ":BK", ":RM", ":RK")):
        try:
            return parse_position(text, reversible_plies=reversible_plies)
        except ValueError as exc:
            raise PdnError(f"invalid Freed FEN {fen!r}: {exc}") from exc

    parts = text.split(":")
    if len(parts) < 3:
        raise PdnError(f"invalid PDN FEN {fen!r}")

    turn_tok = parts[0].strip().upper()
    if turn_tok == "B":
        turn = BLACK
    elif turn_tok in ("W", "R"):
        turn = RED
    else:
        raise PdnError(f"invalid side to move in FEN {fen!r}: {turn_tok!r}")

    board = [EMPTY] * 32
    clock = reversible_plies

    def _add_side(section: str, man_piece: int, king_piece: int) -> None:
        body = section.strip()
        if not body:
            return
        for item in body.split(","):
            tok = item.strip()
            if not tok:
                continue
            king = False
            if tok[0] in ("K", "k"):
                king = True
                tok = tok[1:]
            piece = king_piece if king else man_piece
            if "-" in tok:
                lo_s, hi_s = tok.split("-", 1)
                try:
                    lo, hi = int(lo_s), int(hi_s)
                except ValueError as exc:
                    raise PdnError(f"invalid square range in FEN: {item!r}") from exc
                if not (1 <= lo <= 32 and 1 <= hi <= 32):
                    raise PdnError(f"square range out of 1..32 in FEN: {item!r}")
                step = 1 if lo <= hi else -1
                for sq_num in range(lo, hi + step, step):
                    if board[sq_num - 1] != EMPTY:
                        raise PdnError(f"duplicate piece on square {sq_num} in FEN")
                    board[sq_num - 1] = piece
            else:
                try:
                    sq_num = int(tok)
                except ValueError as exc:
                    raise PdnError(f"invalid square token in FEN: {item!r}") from exc
                if not 1 <= sq_num <= 32:
                    raise PdnError(f"square out of 1..32 in FEN: {item!r}")
                if board[sq_num - 1] != EMPTY:
                    raise PdnError(f"duplicate piece on square {sq_num} in FEN")
                board[sq_num - 1] = piece

    for sec in parts[1:]:
        sec = sec.strip()
        if not sec:
            continue
        head = sec[0].upper()
        rest = sec[1:]
        if head == "B":
            _add_side(rest, BLACK_MAN, BLACK_KING)
        elif head in ("W", "R"):
            _add_side(rest, RED_MAN, RED_KING)
        elif head in ("H", "C") and rest.isdigit():
            clock = int(rest)
        elif sec.isdigit():
            clock = int(sec)
        else:
            raise PdnError(f"unsupported FEN section {sec!r} in {fen!r}")

    try:
        return State(tuple(board), turn, reversible_plies=clock)
    except ValueError as exc:
        raise PdnError(f"invalid FEN position {fen!r}: {exc}") from exc


def _resolve_pdn_move(
    state: State,
    token: str,
    *,
    game_index: int,
    line: int,
    ply: int,
) -> Move:
    cleaned = token.strip().replace("X", "x")
    legal = legal_moves(state)
    if not legal:
        raise PdnError(
            f"move '{cleaned}' played in a terminal position with no legal moves",
            game_index=game_index,
            line=line,
            ply=ply,
        )
    for mv in legal:
        if mv.notation == cleaned:
            return mv

    if "x" in cleaned:
        parts = cleaned.split("x")
        if all(p.isdigit() for p in parts) and len(parts) >= 2:
            squares = tuple(int(p) - 1 for p in parts)
            for mv in legal:
                if mv.is_capture and mv.path == squares:
                    return mv
            if len(squares) == 2:
                matches = [
                    mv
                    for mv in legal
                    if mv.is_capture and mv.start == squares[0] and mv.end == squares[1]
                ]
                if len(matches) == 1:
                    return matches[0]
                if len(matches) > 1:
                    raise PdnError(
                        f"ambiguous capture '{cleaned}' (matches {[m.notation for m in matches]}; "
                        "specify full capture chain)",
                        game_index=game_index,
                        line=line,
                        ply=ply,
                    )

    raise PdnError(
        f"illegal move '{cleaned}' in {format_position(state)} "
        f"(legal: {', '.join(m.notation for m in legal)})",
        game_index=game_index,
        line=line,
        ply=ply,
    )


def _tokenize_movetext(
    movetext: str,
    *,
    start_line: int,
    game_index: int,
) -> list[tuple[str, str, int]]:
    tokens: list[tuple[str, str, int]] = []
    i = 0
    n = len(movetext)
    line_no = start_line

    while i < n:
        ch = movetext[i]
        if ch in " \t\r":
            i += 1
            continue
        if ch == "\n":
            line_no += 1
            i += 1
            continue
        if ch == ";":
            while i < n and movetext[i] != "\n":
                i += 1
            continue
        if ch == "{":
            comment_line = line_no
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = movetext[i]
                if c == "}":
                    closed = True
                    i += 1
                    break
                if c == "\n":
                    line_no += 1
                buf.append(c)
                i += 1
            if not closed:
                raise PdnError(
                    "unterminated '{' comment in movetext",
                    game_index=game_index,
                    line=comment_line,
                )
            tokens.append(("comment", "".join(buf).strip(), comment_line))
            continue
        if ch == "(":
            var_line = line_no
            depth = 1
            i += 1
            while i < n and depth > 0:
                c = movetext[i]
                if c == "\n":
                    line_no += 1
                elif c == "{":
                    i += 1
                    while i < n and movetext[i] != "}":
                        if movetext[i] == "\n":
                            line_no += 1
                        i += 1
                elif c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                i += 1
            if depth != 0:
                raise PdnError(
                    "unterminated '(' variation in movetext",
                    game_index=game_index,
                    line=var_line,
                )
            continue

        tok_line = line_no
        start_i = i
        while i < n and movetext[i] not in " \t\r\n{}();":
            i += 1
        raw = movetext[start_i:i]
        if not raw:
            continue
        if raw in _RESULT_SET:
            tokens.append(("result", raw, tok_line))
            continue
        if _MOVE_NUM_RE.match(raw):
            tokens.append(("number", raw, tok_line))
            continue
        if _NAG_RE.match(raw) or raw in _SYMBOLIC_NAG_SET:
            tokens.append(("nag", raw, tok_line))
            continue

        stripped = _MOVE_NUM_PREFIX_RE.sub("", raw)
        glyph_suffix = ""
        base = stripped
        for sym in _SYMBOLIC_NAGS:
            if base.endswith(sym) and len(base) > len(sym):
                glyph_suffix = sym
                base = base[: -len(sym)]
                break
        if not glyph_suffix:
            trimmed = stripped.rstrip("!?")
            if len(trimmed) < len(stripped):
                glyph_suffix = stripped[len(trimmed) :]
                base = trimmed
        if not base:
            continue
        if base in _RESULT_SET:
            tokens.append(("result", base, tok_line))
        elif _MOVE_TOKEN_RE.match(base):
            tokens.append(("move", base, tok_line))
            if glyph_suffix:
                tokens.append(("nag", glyph_suffix, tok_line))
        else:
            raise PdnError(
                f"unrecognized movetext token {raw!r}",
                game_index=game_index,
                line=tok_line,
            )

    return tokens


def _split_raw_games(text: str) -> list[tuple[dict[str, str], str, int]]:
    cleaned = text.lstrip("\ufeff")
    lines = cleaned.splitlines()
    games: list[tuple[dict[str, str], str, int]] = []

    cur_tags: dict[str, str] = {}
    cur_move_lines: list[str] = []
    cur_move_start_line: int | None = None
    in_movetext = False
    saw_blank_after_tags = False
    in_brace = False

    def _flush() -> None:
        nonlocal cur_tags, cur_move_lines, cur_move_start_line, in_movetext, saw_blank_after_tags
        if cur_tags or any(line.strip() for line in cur_move_lines):
            games.append(
                (cur_tags, "\n".join(cur_move_lines), cur_move_start_line or 1)
            )
        cur_tags = {}
        cur_move_lines = []
        cur_move_start_line = None
        in_movetext = False
        saw_blank_after_tags = False

    for line_idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not in_brace and stripped.startswith("[") and stripped.endswith("]"):
            m = _TAG_LINE_RE.match(line)
            if m is None:
                raise PdnError(
                    f"malformed header tag: {stripped!r}",
                    game_index=len(games) + 1,
                    line=line_idx,
                )
            if in_movetext or (saw_blank_after_tags and cur_tags):
                _flush()
            cur_tags[m.group(1)] = _unescape_tag_value(m.group(2))
            saw_blank_after_tags = False
            continue

        if not stripped:
            if in_movetext:
                cur_move_lines.append("")
            elif cur_tags:
                saw_blank_after_tags = True
            continue

        if not in_movetext:
            in_movetext = True
            saw_blank_after_tags = False
            cur_move_start_line = line_idx
        cur_move_lines.append(line)

        for ch in line:
            if in_brace:
                if ch == "}":
                    in_brace = False
            else:
                if ch == ";":
                    break
                if ch == "{":
                    in_brace = True

    _flush()
    return games


def _parse_single_raw_game(
    tags: dict[str, str],
    movetext: str,
    move_start_line: int,
    game_idx: int,
) -> PdnGame:
    rules_profile = _normalize_rules_profile(tags.get("RulesProfile"))
    start_clock = 0
    if "StartClock" in tags:
        try:
            start_clock = max(0, int(tags["StartClock"]))
        except ValueError as exc:
            raise PdnError(
                f"invalid StartClock tag {tags['StartClock']!r}",
                game_index=game_idx,
            ) from exc

    if "FEN" in tags and tags["FEN"].strip():
        try:
            start_state = parse_pdn_fen(tags["FEN"], reversible_plies=start_clock)
        except PdnError as exc:
            raise PdnError(str(exc), game_index=game_idx) from exc
    else:
        start_state = initial_state(BLACK)
        if start_clock > 0:
            start_state = State(
                start_state.board, start_state.turn, reversible_plies=start_clock
            )

    tokens = _tokenize_movetext(
        movetext,
        start_line=move_start_line,
        game_index=game_idx,
    )

    cur_state = start_state
    states: list[State] = [start_state]
    moves: list[PdnMove] = []
    movetext_result: str | None = None

    for kind, tok_text, line_no in tokens:
        if kind == "move":
            ply = len(moves) + 1
            mv = _resolve_pdn_move(
                cur_state,
                tok_text,
                game_index=game_idx,
                line=line_no,
                ply=ply,
            )
            moves.append(
                PdnMove(
                    ply=ply,
                    player=cur_state.turn,
                    move=mv,
                    notation=mv.notation,
                )
            )
            cur_state = apply_move(cur_state, mv, validate=False)
            states.append(cur_state)
        elif kind == "comment":
            if moves:
                prev = moves[-1]
                merged_comment = (
                    f"{prev.comment}; {tok_text}" if prev.comment else tok_text
                )
                moves[-1] = PdnMove(
                    ply=prev.ply,
                    player=prev.player,
                    move=prev.move,
                    notation=prev.notation,
                    comment=merged_comment,
                    annotation=parse_move_annotation(merged_comment),
                    nag=prev.nag,
                )
        elif kind == "nag":
            if moves:
                prev = moves[-1]
                moves[-1] = PdnMove(
                    ply=prev.ply,
                    player=prev.player,
                    move=prev.move,
                    notation=prev.notation,
                    comment=prev.comment,
                    annotation=prev.annotation,
                    nag=tok_text,
                )
        elif kind == "result":
            movetext_result = tok_text

    tag_result = tags.get("Result", "").strip()
    if tag_result and tag_result not in _RESULT_SET:
        raise PdnError(
            f"invalid Result tag {tag_result!r} (expected one of {', '.join(VALID_RESULTS)})",
            game_index=game_idx,
        )
    if tag_result and movetext_result and tag_result != movetext_result:
        raise PdnError(
            f"Result tag {tag_result!r} disagrees with movetext result {movetext_result!r}",
            game_index=game_idx,
        )
    result = movetext_result or tag_result or "*"

    norm_tags = dict(tags)
    norm_tags.setdefault("GameType", "Thai Makhos")
    norm_tags.setdefault("RulesProfile", rules_profile)
    norm_tags["Result"] = result

    return PdnGame(
        tags=norm_tags,
        start=start_state,
        moves=tuple(moves),
        final=cur_state,
        result=result,
        rules_profile=rules_profile,
        states=tuple(states),
    )


def parse_pdn_games(text: str) -> list[PdnGame]:
    """Parse and strictly validate one or more Thai Makhos games from PDN/PGN text."""
    if not isinstance(text, str) or not text.strip():
        raise PdnError("PDN/PGN input is empty")
    raw_games = _split_raw_games(text)
    if not raw_games:
        raise PdnError("no games found in PDN/PGN input")
    return [
        _parse_single_raw_game(tags, movetext, start_line, idx)
        for idx, (tags, movetext, start_line) in enumerate(raw_games, start=1)
    ]


def parse_pdn_game(text: str) -> PdnGame:
    """Parse a single PDN/PGN game (raises PdnError if zero or multiple games)."""
    games = parse_pdn_games(text)
    if len(games) != 1:
        raise PdnError(f"expected exactly 1 game, found {len(games)}")
    return games[0]


def index_pdn_games(text: str) -> list[PdnGameIndex]:
    """Fast header + ply-count index over large multi-game PDN/PGN databases."""
    if not isinstance(text, str) or not text.strip():
        return []
    raw_games = _split_raw_games(text)
    entries: list[PdnGameIndex] = []
    for idx, (tags, movetext, start_line) in enumerate(raw_games):
        rules_profile = _normalize_rules_profile(tags.get("RulesProfile"))
        # Count move tokens quickly without replaying legal_moves()
        tokens = _tokenize_movetext(
            movetext, start_line=start_line, game_index=idx + 1
        )
        plies = sum(1 for k, _, _ in tokens if k == "move")
        movetext_result = next(
            (t for k, t, _ in reversed(tokens) if k == "result"), ""
        )
        res = tags.get("Result", "").strip() or movetext_result or "*"
        norm_tags = dict(tags)
        norm_tags.setdefault("GameType", "Thai Makhos")
        norm_tags.setdefault("RulesProfile", rules_profile)
        norm_tags["Result"] = res
        entries.append(
            PdnGameIndex(
                index=idx,
                tags=norm_tags,
                result=res,
                rules_profile=rules_profile,
                plies=plies,
                start_line=start_line,
            )
        )
    return entries


def parse_pdn_game_at(text: str, index: int) -> PdnGame:
    """Parse and validate only the ``index``-th (0-based) game from a large PDN/PGN file."""
    raw_games = _split_raw_games(text)
    if index < 0 or index >= len(raw_games):
        raise IndexError(f"game index {index} out of range (0..{len(raw_games) - 1})")
    tags, movetext, start_line = raw_games[index]
    return _parse_single_raw_game(tags, movetext, start_line, index + 1)


def build_pdn_game(
    moves: Sequence[Move | str],
    *,
    tags: Mapping[str, str] | None = None,
    comments: Sequence[str] | None = None,
    nags: Sequence[str] | None = None,
    start: State | None = None,
    result: str = "*",
    rules_profile: str = "project",
) -> PdnGame:
    """Construct a validated PdnGame programmatically from moves & metadata."""
    cur = initial_state(BLACK) if start is None else start
    states = [cur]
    pdn_moves: list[PdnMove] = []
    for idx, item in enumerate(moves, start=1):
        mv = (
            _resolve_pdn_move(cur, item, game_index=1, line=1, ply=idx)
            if isinstance(item, str)
            else item
        )
        if mv not in legal_moves(cur):
            raise PdnError(
                f"illegal move '{mv.notation}' at ply {idx}", game_index=1, ply=idx
            )
        comment = (
            comments[idx - 1].strip()
            if comments is not None and idx - 1 < len(comments) and comments[idx - 1]
            else ""
        )
        nag = (
            nags[idx - 1].strip()
            if nags is not None and idx - 1 < len(nags) and nags[idx - 1]
            else ""
        )
        pdn_moves.append(
            PdnMove(
                ply=idx,
                player=cur.turn,
                move=mv,
                notation=mv.notation,
                comment=comment,
                annotation=parse_move_annotation(comment) if comment else {},
                nag=nag,
            )
        )
        cur = apply_move(cur, mv, validate=False)
        states.append(cur)

    norm_profile = _normalize_rules_profile(rules_profile)
    norm_result = result if result in _RESULT_SET else "*"
    norm_tags = dict(tags or {})
    norm_tags.setdefault("GameType", "Thai Makhos")
    norm_tags.setdefault("RulesProfile", norm_profile)
    norm_tags["Result"] = norm_result
    return PdnGame(
        tags=norm_tags,
        start=states[0],
        moves=tuple(pdn_moves),
        final=cur,
        result=norm_result,
        rules_profile=norm_profile,
        states=tuple(states),
    )


def format_pdn_game(
    game: PdnGame,
    *,
    line_width: int = 80,
    include_comments: bool = True,
) -> str:
    """Format a validated PdnGame into standard Thai Makhos PDN 3.0 / PGN text."""
    tags = dict(game.tags)
    tags.setdefault("Event", "MakhosArena Game")
    tags.setdefault("Site", "MakhosArena")
    tags.setdefault("Date", datetime.now(timezone.utc).strftime("%Y.%m.%d"))
    tags.setdefault("Round", "1")
    tags.setdefault("Black", "Black")
    tags.setdefault("White", "White")
    tags["Result"] = game.result if game.result in _RESULT_SET else "*"
    tags.setdefault("GameType", "Thai Makhos")
    tags.setdefault("RulesProfile", game.rules_profile)
    tags.setdefault("TimeControl", "-")

    default_start = initial_state(BLACK)
    is_custom_start = (
        game.start.board != default_start.board
        or game.start.turn != default_start.turn
        or game.start.reversible_plies != 0
    )
    if is_custom_start:
        tags["SetUp"] = "1"
        tags["FEN"] = format_position(game.start)
        if game.start.reversible_plies > 0:
            tags["StartClock"] = str(game.start.reversible_plies)
    else:
        tags.pop("SetUp", None)
        tags.pop("FEN", None)
        tags.pop("StartClock", None)

    ordered_keys = [k for k in STANDARD_TAG_ORDER if k in tags and tags[k] != ""]
    extra_keys = sorted(k for k in tags if k not in STANDARD_TAG_ORDER and tags[k] != "")
    header_lines = [
        f'[{k} "{_escape_tag_value(tags[k])}"]' for k in (*ordered_keys, *extra_keys)
    ]

    movetext_tokens: list[str] = []
    move_number = 1
    first_ply = True
    for item in game.moves:
        token = f"{item.notation}{item.nag}" if item.nag and not item.nag.startswith("$") else item.notation
        if item.player == BLACK:
            movetext_tokens.append(f"{move_number}.")
            movetext_tokens.append(token)
            first_ply = False
        else:
            if first_ply:
                movetext_tokens.append(f"{move_number}...")
                first_ply = False
            movetext_tokens.append(token)
            move_number += 1
        if item.nag and item.nag.startswith("$"):
            movetext_tokens.append(item.nag)
        if include_comments and item.comment:
            safe_comment = item.comment.replace("{", "(").replace("}", ")").strip()
            if safe_comment:
                movetext_tokens.append(f"{{{safe_comment}}}")
    movetext_tokens.append(tags["Result"])

    wrapped_lines: list[str] = []
    current_line = ""
    for tok in movetext_tokens:
        if not current_line:
            current_line = tok
        elif len(current_line) + 1 + len(tok) <= line_width:
            current_line += " " + tok
        else:
            wrapped_lines.append(current_line)
            current_line = tok
    if current_line:
        wrapped_lines.append(current_line)

    return "\n".join(header_lines) + "\n\n" + "\n".join(wrapped_lines) + "\n"


def format_pdn_match(
    games: Sequence[PdnGame],
    *,
    line_width: int = 80,
    include_comments: bool = True,
) -> str:
    """Format a sequence of games into a single multi-game .pgn/.pdn document."""
    return "\n".join(
        format_pdn_game(g, line_width=line_width, include_comments=include_comments)
        for g in games
    )


def filter_pdn_games(
    games: Sequence[PdnGame | PdnGameIndex],
    *,
    player: str | None = None,
    black: str | None = None,
    white: str | None = None,
    event: str | None = None,
    result: str | None = None,
    rules_profile: str | None = None,
    opening: str | None = None,
    termination: str | None = None,
    min_plies: int | None = None,
    max_plies: int | None = None,
    query: str | None = None,
) -> list[Any]:
    """Filter PdnGame or PdnGameIndex lists by player, event, result, opening, plies, or text query."""
    p_low = player.strip().lower() if player else ""
    b_low = black.strip().lower() if black else ""
    w_low = white.strip().lower() if white else ""
    ev_low = event.strip().lower() if event else ""
    op_low = opening.strip().lower() if opening else ""
    term_low = termination.strip().lower() if termination else ""
    res_eq = result.strip() if result else ""
    prof_low = rules_profile.strip().lower() if rules_profile else ""
    q_low = query.strip().lower() if query else ""

    matched: list[Any] = []
    for g in games:
        if p_low and p_low not in g.black.lower() and p_low not in g.white.lower():
            continue
        if b_low and b_low not in g.black.lower():
            continue
        if w_low and w_low not in g.white.lower():
            continue
        if ev_low and ev_low not in g.event.lower():
            continue
        if op_low and op_low not in g.opening.lower():
            continue
        if term_low and term_low not in g.termination.lower():
            continue
        if res_eq and g.result != res_eq:
            continue
        if prof_low and g.rules_profile.lower() != prof_low:
            continue
        if min_plies is not None and g.plies < min_plies:
            continue
        if max_plies is not None and g.plies > max_plies:
            continue
        if q_low:
            haystack = " ".join(
                (
                    g.event,
                    g.black,
                    g.white,
                    g.black_engine,
                    g.white_engine,
                    g.opening,
                    g.termination,
                    g.result,
                    g.time_control,
                )
            ).lower()
            if q_low not in haystack:
                continue
        matched.append(g)
    return matched


def summarize_pdn_match(games: Sequence[PdnGame | PdnGameIndex]) -> dict[str, Any]:
    """Compute aggregate match scoreboard & metadata across PdnGame or PdnGameIndex items."""
    result_counts = {"1-0": 0, "0-1": 0, "1/2-1/2": 0, "*": 0}
    players: dict[str, dict[str, Any]] = {}
    events: list[str] = []
    rules_profiles: list[str] = []
    time_controls: list[str] = []
    terminations: dict[str, int] = {}
    total_plies = 0

    def _ensure_player(name: str, engine: str) -> dict[str, Any]:
        entry = players.setdefault(
            name,
            {
                "name": name,
                "engine": engine,
                "games": 0,
                "wins": 0,
                "draws": 0,
                "losses": 0,
                "points": 0.0,
                "score_pct": 0.0,
            },
        )
        if engine and not entry["engine"]:
            entry["engine"] = engine
        return entry

    for game in games:
        res = game.result if game.result in result_counts else "*"
        result_counts[res] += 1
        total_plies += game.plies
        if game.event and game.event not in events:
            events.append(game.event)
        if game.rules_profile and game.rules_profile not in rules_profiles:
            rules_profiles.append(game.rules_profile)
        if game.time_control and game.time_control not in time_controls:
            time_controls.append(game.time_control)
        if game.termination:
            terminations[game.termination] = terminations.get(game.termination, 0) + 1

        black_p = _ensure_player(game.black, game.black_engine)
        white_p = _ensure_player(game.white, game.white_engine)
        if res == "1-0":
            black_p["games"] += 1
            white_p["games"] += 1
            black_p["wins"] += 1
            white_p["losses"] += 1
            black_p["points"] += 1.0
        elif res == "0-1":
            black_p["games"] += 1
            white_p["games"] += 1
            white_p["wins"] += 1
            black_p["losses"] += 1
            white_p["points"] += 1.0
        elif res == "1/2-1/2":
            black_p["games"] += 1
            white_p["games"] += 1
            black_p["draws"] += 1
            white_p["draws"] += 1
            black_p["points"] += 0.5
            white_p["points"] += 0.5

    for p in players.values():
        p["score_pct"] = (
            round(100.0 * p["points"] / p["games"], 2) if p["games"] else 0.0
        )

    ranked_players = sorted(
        players.values(),
        key=lambda p: (-p["points"], -p["wins"], p["name"]),
    )

    head_to_head: dict[str, Any] | None = None
    if len(ranked_players) == 2:
        a, b = ranked_players[0], ranked_players[1]
        head_to_head = {
            "player_a": a["name"],
            "player_b": b["name"],
            "a_engine": a["engine"],
            "b_engine": b["engine"],
            "a_wins": a["wins"],
            "draws": a["draws"],
            "b_wins": b["wins"],
            "a_points": a["points"],
            "b_points": b["points"],
            "a_score_pct": a["score_pct"],
        }

    return {
        "total_games": len(games),
        "events": events,
        "rules_profiles": rules_profiles,
        "time_controls": time_controls,
        "results": result_counts,
        "terminations": terminations,
        "avg_plies": round(total_plies / len(games), 1) if games else 0.0,
        "players": ranked_players,
        "head_to_head": head_to_head,
    }
