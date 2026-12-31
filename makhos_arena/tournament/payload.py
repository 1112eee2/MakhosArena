"""Shared tournament payload normalization (no web-server / aiohttp dependency)."""

from __future__ import annotations

from typing import Any


def normalize_tournament_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Merge TournamentRunner meta/summary/recent_games into a flat+structured payload."""
    meta = raw.get("meta") or {}
    summary = raw.get("summary") or {}
    spec = meta.get("spec") or {}
    tid = meta.get("id") or summary.get("id") or ""
    raw_games = raw.get("recent_games") or raw.get("games") or []
    games: list[dict[str, Any]] = []
    for idx, g in enumerate(raw_games, start=1):
        if isinstance(g, dict):
            item = dict(g)
            if "index" not in item:
                item["index"] = item.get("round", idx)
            if "round" not in item:
                item["round"] = item["index"]
            games.append(item)
        else:
            games.append(g)
    sprt = summary.get("sprt") or None
    if sprt is not None:
        sprt = dict(sprt)
        # Provide UI status mapping (PASS->H1, FAIL->H0, CONTINUE->running)
        if "status" not in sprt and "decision" in sprt:
            dec = sprt["decision"]
            sprt["status"] = "H1" if dec == "PASS" else ("H0" if dec == "FAIL" else dec)
    match_stats = summary.get("match_stats")
    if match_stats is not None:
        match_stats = dict(match_stats)
        if "penta" not in match_stats and "pentanomial" in match_stats:
            match_stats["penta"] = list(match_stats["pentanomial"])
        if "elo_error" not in match_stats and "elo_ci95" in match_stats:
            match_stats["elo_error"] = match_stats["elo_ci95"]

    crosstable = summary.get("crosstable")
    standings = list((crosstable or {}).get("standings") or [])

    return {
        "id": tid,
        "name": meta.get("title") or summary.get("title") or spec.get("title") or tid,
        "title": meta.get("title") or summary.get("title") or spec.get("title") or tid,
        "format": meta.get("format") or summary.get("format") or spec.get("format") or "gauntlet",
        "status": meta.get("status") or summary.get("status") or "created",
        "completed_games": summary.get("completed_games", raw.get("games_count", len(games))),
        "total_games": summary.get("total_games", meta.get("total_games", 0)),
        "crosstable": crosstable,
        "standings": standings,
        "match_stats": match_stats,
        "h2h_stats": summary.get("h2h_stats"),
        "sprt": sprt,
        "games": games,
        "live_games": raw.get("live_games") or [],
        "meta": meta,
        "summary": summary,
    }
