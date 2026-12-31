"""Batch PDN/PGN Auto-Annotator & Blunder / Game-Review Classifier.

Accepts any EngineDriver implementing ``go(state, history, tc, on_info=...)``
(sync or async) returning a SearchResult / EngineInfo-like object or dict.
Computes per-ply centipawn loss, NAG classifications (!! / ! / ?! / ? / ??),
per-side ACPL & Accuracy %, turning points, and an annotated PdnGame.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import inspect
import logging
import math
from typing import Any, Callable, Mapping, Sequence

from .core import BLACK, RED, Move, State, legal_moves
from .pdn import (
    PdnGame,
    PdnMove,
    format_move_annotation,
    format_pdn_game,
    parse_move_annotation,
)

logger = logging.getLogger(__name__)

MATE_CP_CAP = 10000
ACPL_CLAMP = 1000


@dataclass(frozen=True, slots=True)
class PlyReview:
    """Engine analysis & classification for one played ply."""

    ply: int
    player: int
    notation: str
    best_move: str
    eval_before_cp: int
    eval_after_cp: int
    eval_black_cp: int
    cp_loss: int
    classification: str  # "best" | "good" | "inaccuracy" | "mistake" | "blunder"
    nag: str             # "!" | "" | "?!" | "?" | "??"
    depth: int = 0
    nodes: int = 0
    time_ms: int = 0
    pv: tuple[str, ...] = ()
    is_turning_point: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ply": self.ply,
            "player": "black" if self.player == BLACK else "red",
            "notation": self.notation,
            "best_move": self.best_move,
            "eval_before_cp": self.eval_before_cp,
            "eval_after_cp": self.eval_after_cp,
            "eval_black_cp": self.eval_black_cp,
            "cp_loss": self.cp_loss,
            "classification": self.classification,
            "nag": self.nag,
            "depth": self.depth,
            "nodes": self.nodes,
            "time_ms": self.time_ms,
            "pv": list(self.pv),
            "is_turning_point": self.is_turning_point,
        }


@dataclass(frozen=True, slots=True)
class GameReview:
    """Complete annotated review of a PdnGame."""

    game: PdnGame
    annotated_game: PdnGame
    plies: tuple[PlyReview, ...]
    black_summary: dict[str, Any]
    red_summary: dict[str, Any]
    turning_points: tuple[int, ...]
    eval_series: tuple[dict[str, Any], ...]

    def to_pdn(self) -> str:
        return format_pdn_game(self.annotated_game, include_comments=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "black": self.game.black,
            "white": self.game.white,
            "result": self.game.result,
            "total_plies": len(self.game.moves),
            "analyzed_plies": len(self.plies),
            "black_summary": dict(self.black_summary),
            "red_summary": dict(self.red_summary),
            "turning_points": list(self.turning_points),
            "eval_series": [dict(x) for x in self.eval_series],
            "plies": [p.to_dict() for p in self.plies],
            "annotated_pdn": self.to_pdn(),
        }


def win_probability_pct(cp: int) -> float:
    """Smooth logistic centipawn -> expected win% in [0, 100]."""
    clamped = max(-2500, min(2500, int(cp)))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * clamped)) - 1.0)


def move_accuracy_pct(eval_before_cp: int, eval_after_cp: int) -> float:
    wp_before = win_probability_pct(eval_before_cp)
    wp_after = win_probability_pct(eval_after_cp)
    drop = max(0.0, wp_before - wp_after)
    acc = 103.1668 * math.exp(-0.04354 * drop) - 3.1669
    return max(0.0, min(100.0, acc))


def classify_move_loss(
    cp_loss: int,
    *,
    matched_best: bool = False,
    sharp_tactic: bool = False,
) -> tuple[str, str]:
    """Return ``(classification, nag_glyph)`` from centipawn loss."""
    if cp_loss <= 10 and matched_best:
        return ("best", "!" if sharp_tactic else "")
    if cp_loss <= 25:
        return ("good", "")
    if cp_loss <= 80:
        return ("inaccuracy", "?!")
    if cp_loss <= 200:
        return ("mistake", "?")
    return ("blunder", "??")


def _extract_result_metrics(res: Any) -> dict[str, Any]:
    """Normalize SearchResult / EngineInfo / dict returned by any EngineDriver."""
    if isinstance(res, Mapping):
        info = res.get("info") if isinstance(res.get("info"), Mapping) else res
        best_mv = res.get("best_move") or info.get("best_move")
        score_cp = info.get("score_cp")
        score_mate = info.get("score_mate")
        score_tb = info.get("score_tb")
        depth = int(info.get("depth") or 0)
        nodes = int(info.get("nodes") or 0)
        time_ms = int(info.get("time_ms") or res.get("elapsed_ms") or 0)
        pv_raw = info.get("pv_moves") or info.get("pv") or ()
    else:
        info = getattr(res, "info", None) or res
        best_mv = getattr(res, "best_move", None)
        score_cp = getattr(info, "score_cp", None)
        if score_cp is None:
            score_cp = getattr(res, "score_cp", None)
        score_mate = getattr(info, "score_mate", None)
        if score_mate is None:
            score_mate = getattr(res, "score_mate", None)
        score_tb = getattr(info, "score_tb", None)
        if score_tb is None:
            score_tb = getattr(res, "score_tb", None)
        depth = int(getattr(info, "depth", 0) or 0)
        nodes = int(getattr(info, "nodes", 0) or 0)
        time_ms = int(
            getattr(info, "time_ms", 0) or getattr(res, "elapsed_ms", 0) or 0
        )
        pv_raw = getattr(info, "pv_moves", None) or getattr(info, "pv", None) or ()

    if isinstance(best_mv, Move):
        best_str = best_mv.notation
    elif best_mv is None:
        best_str = ""
    else:
        best_str = str(best_mv)

    if score_mate is not None:
        cp = MATE_CP_CAP if int(score_mate) > 0 else -MATE_CP_CAP
    elif score_tb is not None:
        tb_val = int(score_tb)
        cp = (MATE_CP_CAP // 2) if tb_val > 0 else (-(MATE_CP_CAP // 2) if tb_val < 0 else 0)
    elif score_cp is not None:
        cp = max(-MATE_CP_CAP, min(MATE_CP_CAP, int(score_cp)))
    else:
        cp = 0

    pv_tuple = tuple(
        m.notation if isinstance(m, Move) else str(m)
        for m in (pv_raw.split() if isinstance(pv_raw, str) else pv_raw)
    )
    if not best_str and pv_tuple:
        best_str = pv_tuple[0]

    return {
        "best_move": best_str,
        "cp": cp,
        "depth": depth,
        "nodes": nodes,
        "time_ms": time_ms,
        "pv": pv_tuple,
    }


def _make_tc_arg(movetime_ms: int, depth: int | None) -> dict[str, Any]:
    tc: dict[str, Any] = {"movetime_ms": max(1, int(movetime_ms))}
    if depth is not None and int(depth) > 0:
        tc["depth"] = int(depth)
        tc["mode"] = "depth"
    else:
        tc["mode"] = "movetime"
    return tc


def _build_go_kwargs(
    go_fn: Callable[..., Any],
    *,
    rules_profile: str,
    start_state: State | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    try:
        params = inspect.signature(go_fn).parameters
    except (TypeError, ValueError):
        return kwargs
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if has_var_kw or "rules_profile" in params:
        kwargs["rules_profile"] = rules_profile
    if start_state is not None and (has_var_kw or "start_state" in params):
        kwargs["start_state"] = start_state
    return kwargs


def _call_engine_sync(
    engine: Any,
    state: State,
    history: Sequence[Move],
    tc: dict[str, Any],
    *,
    rules_profile: str = "project",
    start_state: State | None = None,
) -> dict[str, Any]:
    go_fn = getattr(engine, "go", None)
    if callable(go_fn):
        go_kw = _build_go_kwargs(go_fn, rules_profile=rules_profile, start_state=start_state)
        res = go_fn(state, history, tc, **go_kw)
        if inspect.isawaitable(res):
            raise RuntimeError(
                "EngineDriver.go() is async; use annotate_game_async() instead"
            )
        return _extract_result_metrics(res)
    raise TypeError("engine must expose a callable go(state, history, tc) method")


async def _call_engine_async(
    engine: Any,
    state: State,
    history: Sequence[Move],
    tc: dict[str, Any],
    *,
    rules_profile: str = "project",
    start_state: State | None = None,
) -> dict[str, Any]:
    go_fn = getattr(engine, "go", None)
    if not callable(go_fn):
        raise TypeError("engine must expose a callable go(state, history, tc) method")
    go_kw = _build_go_kwargs(go_fn, rules_profile=rules_profile, start_state=start_state)
    if inspect.iscoroutinefunction(go_fn):
        res = await go_fn(state, history, tc, **go_kw)
    else:
        res = await asyncio.to_thread(go_fn, state, history, tc, **go_kw)
        if inspect.isawaitable(res):
            res = await res
    return _extract_result_metrics(res)


def _summarize_side(plies: Sequence[PlyReview], player: int) -> dict[str, Any]:
    side_plies = [p for p in plies if p.player == player]
    counts = {
        "best": 0,
        "good": 0,
        "inaccuracy": 0,
        "mistake": 0,
        "blunder": 0,
    }
    if not side_plies:
        return {
            "moves": 0,
            "acpl": 0.0,
            "accuracy_pct": 100.0,
            "counts": counts,
        }
    total_loss = 0
    total_acc = 0.0
    for p in side_plies:
        counts[p.classification] = counts.get(p.classification, 0) + 1
        total_loss += min(ACPL_CLAMP, p.cp_loss)
        total_acc += move_accuracy_pct(p.eval_before_cp, p.eval_after_cp)
    n = len(side_plies)
    return {
        "moves": n,
        "acpl": round(total_loss / n, 1),
        "accuracy_pct": round(total_acc / n, 1),
        "counts": counts,
    }


def _finalize_review(
    game: PdnGame,
    states: Sequence[State],
    position_evals: Mapping[int, dict[str, Any]],
    sides: str,
    start_ply: int,
    end_ply: int,
) -> GameReview:
    raw_reviews: list[PlyReview] = []
    annotated_moves: list[PdnMove] = []
    eval_series: list[dict[str, Any]] = []

    if 0 in position_evals:
        ev0 = position_evals[0]
        cp_b0 = ev0["cp"] if states[0].turn == BLACK else -ev0["cp"]
        eval_series.append({"ply": 0, "eval_black_cp": cp_b0, "depth": ev0["depth"]})

    for idx, pm in enumerate(game.moves, start=1):
        st_before = states[idx - 1]
        st_after = states[idx]
        side_match = (
            sides == "both"
            or (sides == "black" and pm.player == BLACK)
            or (sides == "red" and pm.player == RED)
        )
        in_range = start_ply <= idx <= end_ply
        ev_before = position_evals.get(idx - 1)
        ev_after_opp = position_evals.get(idx)

        if in_range and side_match and ev_before is not None and ev_after_opp is not None:
            before_cp = ev_before["cp"]
            # Evaluate resulting position from mover's perspective.
            if not legal_moves(st_after):
                after_cp = MATE_CP_CAP
            else:
                after_cp = -ev_after_opp["cp"]
            eval_black_cp = after_cp if pm.player == BLACK else -after_cp
            cp_loss = max(0, before_cp - after_cp)
            matched_best = ev_before["best_move"] == pm.notation
            legal_cnt = len(legal_moves(st_before))
            sharp = matched_best and legal_cnt > 1 and pm.move.is_capture and abs(before_cp) >= 120
            classification, nag = classify_move_loss(
                cp_loss, matched_best=matched_best, sharp_tactic=sharp
            )
            review = PlyReview(
                ply=idx,
                player=pm.player,
                notation=pm.notation,
                best_move=ev_before["best_move"],
                eval_before_cp=before_cp,
                eval_after_cp=after_cp,
                eval_black_cp=eval_black_cp,
                cp_loss=cp_loss,
                classification=classification,
                nag=nag,
                depth=ev_after_opp["depth"] or ev_before["depth"],
                nodes=ev_after_opp["nodes"] or ev_before["nodes"],
                time_ms=ev_after_opp["time_ms"] or ev_before["time_ms"],
                pv=ev_before["pv"],
            )
            raw_reviews.append(review)
            eval_series.append(
                {
                    "ply": idx,
                    "eval_black_cp": eval_black_cp,
                    "depth": review.depth,
                    "cp_loss": cp_loss,
                    "classification": classification,
                }
            )
            note = (
                f"best:{ev_before['best_move']} (-{cp_loss}cp)"
                if (not matched_best and cp_loss > 25 and ev_before["best_move"])
                else None
            )
            comment = format_move_annotation(
                cp=eval_black_cp,
                depth=review.depth or None,
                nodes=review.nodes or None,
                time_ms=review.time_ms or None,
                pv=review.pv[:4] if (not matched_best and cp_loss > 80) else None,
                note=note,
            )
            annotated_moves.append(
                PdnMove(
                    ply=pm.ply,
                    player=pm.player,
                    move=pm.move,
                    notation=pm.notation,
                    comment=comment,
                    annotation=parse_move_annotation(comment),
                    nag=nag,
                )
            )
        else:
            annotated_moves.append(pm)

    # Identify top turning points (largest cp_loss >= 100cp, up to 5 plies).
    tp_candidates = sorted(
        (r for r in raw_reviews if r.cp_loss >= 100),
        key=lambda r: (-r.cp_loss, r.ply),
    )[:5]
    tp_set = {r.ply for r in tp_candidates}
    final_reviews = tuple(
        PlyReview(
            ply=r.ply,
            player=r.player,
            notation=r.notation,
            best_move=r.best_move,
            eval_before_cp=r.eval_before_cp,
            eval_after_cp=r.eval_after_cp,
            eval_black_cp=r.eval_black_cp,
            cp_loss=r.cp_loss,
            classification=r.classification,
            nag=r.nag,
            depth=r.depth,
            nodes=r.nodes,
            time_ms=r.time_ms,
            pv=r.pv,
            is_turning_point=(r.ply in tp_set),
        )
        for r in raw_reviews
    )

    new_tags = dict(game.tags)
    new_tags["Annotator"] = new_tags.get("Annotator", "MakhosArena Auto-Annotator")
    annotated_game = PdnGame(
        tags=new_tags,
        start=game.start,
        moves=tuple(annotated_moves),
        final=game.final,
        result=game.result,
        rules_profile=game.rules_profile,
        states=tuple(states),
    )
    return GameReview(
        game=game,
        annotated_game=annotated_game,
        plies=final_reviews,
        black_summary=_summarize_side(final_reviews, BLACK),
        red_summary=_summarize_side(final_reviews, RED),
        turning_points=tuple(sorted(tp_set)),
        eval_series=tuple(eval_series),
    )


def _prepare_annotation_plan(
    game: PdnGame,
    *,
    sides: str,
    start_ply: int,
    end_ply: int | None,
) -> tuple[tuple[State, ...], str, int, int, list[int]]:
    norm_sides = str(sides or "both").strip().lower()
    if norm_sides not in ("both", "black", "red"):
        raise ValueError(f"sides must be 'both', 'black', or 'red' (got {sides!r})")
    states = game.all_states()
    total_plies = len(game.moves)
    hi_ply = total_plies if end_ply is None else min(total_plies, int(end_ply))
    lo_ply = max(1, int(start_ply))

    needed_indices: list[int] = []
    seen: set[int] = set()
    for ply_idx in range(lo_ply, hi_ply + 1):
        pm = game.moves[ply_idx - 1]
        side_match = (
            norm_sides == "both"
            or (norm_sides == "black" and pm.player == BLACK)
            or (norm_sides == "red" and pm.player == RED)
        )
        if not side_match:
            continue
        for pos_idx in (ply_idx - 1, ply_idx):
            if pos_idx not in seen and legal_moves(states[pos_idx]):
                seen.add(pos_idx)
                needed_indices.append(pos_idx)
    needed_indices.sort()
    return states, norm_sides, lo_ply, hi_ply, needed_indices


def annotate_game(
    game: PdnGame,
    engine: Any,
    *,
    movetime_ms: int = 200,
    depth: int | None = None,
    sides: str = "both",
    start_ply: int = 1,
    end_ply: int | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> GameReview:
    """Synchronously analyze & annotate a PdnGame with an EngineDriver."""
    if not callable(getattr(engine, "go", None)):
        raise TypeError("engine must expose a callable go(state, history, tc) method")
    states, norm_sides, lo_ply, hi_ply, needed_indices = _prepare_annotation_plan(
        game, sides=sides, start_ply=start_ply, end_ply=end_ply
    )
    total_plies = len(game.moves)
    tc = _make_tc_arg(movetime_ms, depth)
    rules_profile = game.rules_profile or "project"

    position_evals: dict[int, dict[str, Any]] = {}
    move_seq = [pm.move for pm in game.moves]
    total_steps = len(needed_indices)

    for step, pos_idx in enumerate(needed_indices, start=1):
        if cancel_check is not None and cancel_check():
            break
        st = states[pos_idx]
        hist = tuple(move_seq[:pos_idx])
        try:
            position_evals[pos_idx] = _call_engine_sync(
                engine,
                st,
                hist,
                tc,
                rules_profile=rules_profile,
                start_state=game.start,
            )
        except Exception as exc:
            logger.warning("Auto-annotator ply %d evaluation failed: %s", pos_idx, exc)
        if on_progress is not None:
            on_progress(step, total_steps)

    # Terminal final position gets an explicit sentinel if it was reached.
    if total_plies not in position_evals and not legal_moves(states[total_plies]):
        position_evals[total_plies] = {
            "best_move": "",
            "cp": -MATE_CP_CAP,
            "depth": 0,
            "nodes": 0,
            "time_ms": 0,
            "pv": (),
        }

    return _finalize_review(game, states, position_evals, norm_sides, lo_ply, hi_ply)


async def annotate_game_async(
    game: PdnGame,
    engine: Any,
    *,
    movetime_ms: int = 200,
    depth: int | None = None,
    sides: str = "both",
    start_ply: int = 1,
    end_ply: int | None = None,
    on_progress: Callable[[int, int], Any] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> GameReview:
    """Async version of ``annotate_game`` for aiohttp / WebSocket GUI handlers."""
    if not callable(getattr(engine, "go", None)):
        raise TypeError("engine must expose a callable go(state, history, tc) method")
    states, norm_sides, lo_ply, hi_ply, needed_indices = _prepare_annotation_plan(
        game, sides=sides, start_ply=start_ply, end_ply=end_ply
    )
    total_plies = len(game.moves)
    tc = _make_tc_arg(movetime_ms, depth)
    rules_profile = game.rules_profile or "project"

    position_evals: dict[int, dict[str, Any]] = {}
    move_seq = [pm.move for pm in game.moves]
    total_steps = len(needed_indices)

    for step, pos_idx in enumerate(needed_indices, start=1):
        if cancel_check is not None and cancel_check():
            break
        st = states[pos_idx]
        hist = tuple(move_seq[:pos_idx])
        try:
            position_evals[pos_idx] = await _call_engine_async(
                engine,
                st,
                hist,
                tc,
                rules_profile=rules_profile,
                start_state=game.start,
            )
        except Exception as exc:
            logger.warning("Async auto-annotator ply %d evaluation failed: %s", pos_idx, exc)
        if on_progress is not None:
            cb_res = on_progress(step, total_steps)
            if inspect.isawaitable(cb_res):
                await cb_res

    if total_plies not in position_evals and not legal_moves(states[total_plies]):
        position_evals[total_plies] = {
            "best_move": "",
            "cp": -MATE_CP_CAP,
            "depth": 0,
            "nodes": 0,
            "time_ms": 0,
            "pv": (),
        }

    return _finalize_review(game, states, position_evals, norm_sides, lo_ply, hi_ply)


def annotate_pdn_batch(
    games: Sequence[PdnGame],
    engine: Any,
    *,
    movetime_ms: int = 200,
    depth: int | None = None,
    sides: str = "both",
    on_game_done: Callable[[int, int, GameReview], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> list[GameReview]:
    """Batch-annotate a sequence of games (e.g., an imported PDN database)."""
    reviews: list[GameReview] = []
    total = len(games)
    for idx, game in enumerate(games, start=1):
        if cancel_check is not None and cancel_check():
            break
        rev = annotate_game(
            game,
            engine,
            movetime_ms=movetime_ms,
            depth=depth,
            sides=sides,
            cancel_check=cancel_check,
        )
        reviews.append(rev)
        if on_game_done is not None:
            on_game_done(idx, total, rev)
    return reviews
