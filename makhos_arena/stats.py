"""Tournament, Gauntlet & SPRT statistics + Markdown / HTML / CSV exporters.

Implements:
- Head-to-head W/D/L, Pentanomial [LL, DL, DD/WL, WD, WW] + DD/WL split
- Logistic Elo ± 95% CI (pentanomial variance) + Wilson 95% LB on 100% sweeps
- Generalized Pentanomial SPRT (normalized logistic LLR, exact Wald bounds)
- Multi-engine Sonneborn-Berger crosstable & iterative Bradley-Terry Elo ratings
- Standalone HTML, Markdown, and CSV tournament report exporters
"""

from __future__ import annotations

from collections import Counter
import csv
from dataclasses import dataclass
import html
import io
import math
from typing import Any, Mapping, Sequence

_Z95 = 1.959963984540054


@dataclass(frozen=True, slots=True)
class GameOutcome:
    """Normalized finished-game record for statistics and crosstables."""

    black: str
    white: str
    result: str  # "1-0" (black wins), "0-1" (white wins), "1/2-1/2", "*"
    pair_index: int | None = None
    opening: str = ""
    plies: int = 0
    termination: str = ""


def logistic_score(elo: float) -> float:
    return 1.0 / (1.0 + math.pow(10.0, -elo / 400.0))


def logistic_elo(score: float) -> float:
    clamped = max(1e-9, min(1.0 - 1e-9, score))
    return -400.0 * math.log10(1.0 / clamped - 1.0)


def compute_match_stats(
    pair_scores: Sequence[tuple[float, float]],
    *,
    extra_single_scores: Sequence[float] = (),
) -> dict[str, Any]:
    """Compute W/D/L, Pentanomial [LL, DL, DD/WL, WD, WW], and Elo ± 95% CI.

    ``pair_scores`` contains ``(game1_pts, game2_pts)`` from Engine A's perspective
    where each game score is in ``{0.0, 0.5, 1.0}``.
    """
    all_scores: list[float] = []
    penta = [0, 0, 0, 0, 0]  # [LL, DL, DD_or_WL, WD, WW]
    dd_pairs = 0
    wl_pairs = 0

    for s1, s2 in pair_scores:
        all_scores.extend((float(s1), float(s2)))
        idx = int(round((float(s1) + float(s2)) * 2.0))
        idx = max(0, min(4, idx))
        penta[idx] += 1
        if idx == 2:
            if s1 == 0.5 and s2 == 0.5:
                dd_pairs += 1
            else:
                wl_pairs += 1
    for s in extra_single_scores:
        all_scores.append(float(s))

    wins = sum(1 for s in all_scores if s > 0.75)
    draws = sum(1 for s in all_scores if 0.25 <= s <= 0.75)
    losses = sum(1 for s in all_scores if s < 0.25)
    total_games = len(all_scores)
    total_points = wins + 0.5 * draws
    score_frac = (total_points / total_games) if total_games > 0 else 0.5
    n_pairs = len(pair_scores)

    elo: float | None = None
    elo_ci95: float | None = None
    elo_lb95: float | None = None
    elo_ub95: float | None = None

    if total_games == 0:
        elo_display = "N/A"
    elif score_frac >= 1.0:
        z2 = _Z95 ** 2
        wilson_lo = total_games / (total_games + z2)
        elo_lb95 = round(logistic_elo(wilson_lo), 1)
        elo_display = f">+800 (100.0%; Wilson 95% LB >= {elo_lb95:+.1f})"
    elif score_frac <= 0.0:
        z2 = _Z95 ** 2
        wilson_hi = z2 / (total_games + z2)
        elo_ub95 = round(logistic_elo(wilson_hi), 1)
        elo_display = f"<-800 (0.0%; Wilson 95% UB <= {elo_ub95:+.1f})"
    else:
        vals = (0.0, 0.25, 0.5, 0.75, 1.0)
        probs = [c / n_pairs for c in penta] if n_pairs > 0 else []
        mu = sum(p * v for p, v in zip(probs, vals)) if n_pairs > 0 else score_frac
        if n_pairs >= 2 and 0.0 < mu < 1.0:
            var_pair = sum(p * ((v - mu) ** 2) for p, v in zip(probs, vals))
            se = math.sqrt(max(var_pair, 1e-12) / n_pairs)
            lo = max(1e-6, min(1.0 - 1e-6, mu - _Z95 * se))
            hi = max(1e-6, min(1.0 - 1e-6, mu + _Z95 * se))
            elo = round(logistic_elo(mu), 2)
            elo_lb95 = round(logistic_elo(lo), 2)
            elo_ub95 = round(logistic_elo(hi), 2)
            elo_ci95 = round((elo_ub95 - elo_lb95) / 2.0, 2)
            elo_display = f"{elo:+.2f} ± {elo_ci95:.2f}"
        else:
            z2 = _Z95 ** 2
            denom = total_games + z2
            center = (total_points + 0.5 * z2) / denom
            half = (_Z95 / denom) * math.sqrt(
                total_points * (total_games - total_points) / total_games + 0.25 * z2
            )
            lo = max(1e-6, min(1.0 - 1e-6, center - half))
            hi = max(1e-6, min(1.0 - 1e-6, center + half))
            elo = round(logistic_elo(score_frac), 2)
            elo_lb95 = round(logistic_elo(lo), 2)
            elo_ub95 = round(logistic_elo(hi), 2)
            elo_ci95 = round((elo_ub95 - elo_lb95) / 2.0, 2)
            elo_display = (
                f"{elo:+.2f} ± {elo_ci95:.2f}"
                if n_pairs >= 2
                else f"{elo:+.2f} (n_pairs={n_pairs})"
            )

    return {
        "pairs": n_pairs,
        "games": total_games,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "points": total_points,
        "score_pct": round(score_frac * 100.0, 2),
        "pentanomial": penta,
        "pentanomial_detail": {"DD": dd_pairs, "WL_or_LW": wl_pairs},
        "elo": elo,
        "elo_ci95": elo_ci95,
        "elo_lb95": elo_lb95,
        "elo_ub95": elo_ub95,
        "elo_display": elo_display,
    }


def compute_sprt(
    penta_counts: Sequence[int],
    *,
    elo0: float = 0.0,
    elo1: float = 5.0,
    alpha: float = 0.05,
    beta: float = 0.05,
) -> dict[str, Any]:
    """Compute Generalized Pentanomial SPRT (Fishtest / OpenBench normalized LLR).

    ``penta_counts`` is ``[LL, DL, DD/WL, WD, WW]``.
    """
    if len(penta_counts) != 5:
        raise ValueError("penta_counts must have length 5: [LL, DL, DD/WL, WD, WW]")
    alpha = float(alpha)
    beta = float(beta)
    elo0 = float(elo0)
    elo1 = float(elo1)
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be strictly between 0 and 1 (got {alpha!r})")
    if not (0.0 < beta < 1.0):
        raise ValueError(f"beta must be strictly between 0 and 1 (got {beta!r})")
    if elo1 <= elo0:
        raise ValueError(f"elo1 ({elo1!r}) must be strictly greater than elo0 ({elo0!r})")
    lower_bound = math.log(beta / (1.0 - alpha))
    upper_bound = math.log((1.0 - beta) / alpha)
    n = sum(int(c) for c in penta_counts)

    if n < 2:
        return {
            "elo0": elo0,
            "elo1": elo1,
            "alpha": alpha,
            "beta": beta,
            "pairs": n,
            "llr": 0.0,
            "lower_bound": round(lower_bound, 4),
            "upper_bound": round(upper_bound, 4),
            "decision": "CONTINUE",
        }

    # Regularized empirical pentanomial distribution (avoids 0-variance degenerate LLR).
    reg = [max(float(c), 0.5) for c in penta_counts]
    tot = sum(reg)
    probs = [r / tot for r in reg]
    vals = (0.0, 0.25, 0.5, 0.75, 1.0)
    mu = sum(p * v for p, v in zip(probs, vals))
    var = sum(p * ((v - mu) ** 2) for p, v in zip(probs, vals))
    var = max(var, 1e-6)

    # Exact logistic expectations under H0 and H1 (for normalized pair score in [0, 1]).
    mu0 = logistic_score(elo0)
    mu1 = logistic_score(elo1)

    # Gaussian / Fisher-information approximation to exact pentanomial LLR:
    # LLR = N * ((mu_emp - mu0)^2 - (mu_emp - mu1)^2) / (2 * var_pair)
    # Using exact unregularized empirical mean mu_raw with regularized variance.
    mu_raw = sum(int(c) * v for c, v in zip(penta_counts, vals)) / n
    llr = n * (((mu_raw - mu0) ** 2) - ((mu_raw - mu1) ** 2)) / (2.0 * var)

    if llr >= upper_bound:
        decision = "PASS"
    elif llr <= lower_bound:
        decision = "FAIL"
    else:
        decision = "CONTINUE"

    return {
        "elo0": elo0,
        "elo1": elo1,
        "alpha": alpha,
        "beta": beta,
        "pairs": n,
        "llr": round(llr, 4),
        "lower_bound": round(lower_bound, 4),
        "upper_bound": round(upper_bound, 4),
        "decision": decision,
    }


def _bradley_terry_elos(
    player_names: Sequence[str],
    pair_wins: Mapping[tuple[str, str], float],
    pair_games: Mapping[tuple[str, str], int],
    *,
    anchor_elo: float = 2000.0,
    iterations: int = 80,
) -> dict[str, float]:
    """Compute Ordo/Bradley-Terry relative ratings with Laplace smoothing for 100% sweeps."""
    n = len(player_names)
    if n == 0:
        return {}
    if n == 1:
        return {player_names[0]: anchor_elo}

    # Tiny prior (0.25 win + 0.25 loss per active pair) keeps ratings finite on 100% sweeps.
    prior = 0.25
    strengths = {p: 1.0 for p in player_names}
    for _ in range(iterations):
        next_s: dict[str, float] = {}
        for p in player_names:
            w_total = 0.0
            denom = 0.0
            for q in player_names:
                if p == q:
                    continue
                g = pair_games.get((p, q), 0)
                if g <= 0:
                    continue
                w = pair_wins.get((p, q), 0.0)
                w_total += w + prior
                denom += (g + 2.0 * prior) / (strengths[p] + strengths[q])
            next_s[p] = (w_total / denom) if denom > 0.0 else strengths[p]
        # Geometric mean normalization
        geo = math.exp(sum(math.log(max(v, 1e-12)) for v in next_s.values()) / n)
        strengths = {p: v / geo for p, v in next_s.items()}

    # Convert Bradley-Terry natural log strength to Elo scale (400 / ln(10))
    scale = 400.0 / math.log(10.0)
    raw = {p: anchor_elo + scale * math.log(max(v, 1e-12)) for p, v in strengths.items()}
    mean_r = sum(raw.values()) / n
    return {p: round(r - mean_r + anchor_elo, 1) for p, r in raw.items()}


def compute_crosstable(
    games: Sequence[GameOutcome | Mapping[str, Any]],
    *,
    players: Sequence[str] | None = None,
    anchor_elo: float = 2000.0,
) -> dict[str, Any]:
    """Build multi-engine Sonneborn-Berger crosstable & Bradley-Terry Elo table."""
    norm_games: list[GameOutcome] = []
    for g in games:
        if isinstance(g, GameOutcome):
            norm_games.append(g)
        else:
            norm_games.append(
                GameOutcome(
                    black=str(g["black"]),
                    white=str(g["white"]),
                    result=str(g["result"]),
                    pair_index=g.get("pair_index"),
                    opening=str(g.get("opening", "")),
                    plies=int(g.get("plies", 0)),
                    termination=str(g.get("termination", "")),
                )
            )

    seen_players: list[str] = list(players or ())
    for g in norm_games:
        if g.black not in seen_players:
            seen_players.append(g.black)
        if g.white not in seen_players:
            seen_players.append(g.white)

    stats: dict[str, dict[str, Any]] = {
        p: {
            "name": p,
            "games": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "points": 0.0,
            "score_pct": 0.0,
            "sb": 0.0,
            "elo": anchor_elo,
        }
        for p in seen_players
    }
    pair_wins: dict[tuple[str, str], float] = {}
    pair_games: dict[tuple[str, str], int] = {}
    pair_wdl: dict[tuple[str, str], list[int]] = {}
    terminations: Counter[str] = Counter()

    for g in norm_games:
        if g.termination:
            terminations[g.termination] += 1
        if g.result not in ("1-0", "0-1", "1/2-1/2"):
            continue
        b, w = g.black, g.white
        if g.result == "1-0":
            b_pts, w_pts = 1.0, 0.0
            stats[b]["wins"] += 1
            stats[w]["losses"] += 1
        elif g.result == "0-1":
            b_pts, w_pts = 0.0, 1.0
            stats[w]["wins"] += 1
            stats[b]["losses"] += 1
        else:
            b_pts, w_pts = 0.5, 0.5
            stats[b]["draws"] += 1
            stats[w]["draws"] += 1

        stats[b]["games"] += 1
        stats[w]["games"] += 1
        stats[b]["points"] += b_pts
        stats[w]["points"] += w_pts

        pair_wins[(b, w)] = pair_wins.get((b, w), 0.0) + b_pts
        pair_wins[(w, b)] = pair_wins.get((w, b), 0.0) + w_pts
        pair_games[(b, w)] = pair_games.get((b, w), 0) + 1
        pair_games[(w, b)] = pair_games.get((w, b), 0) + 1
        bw = pair_wdl.setdefault((b, w), [0, 0, 0])
        wb = pair_wdl.setdefault((w, b), [0, 0, 0])
        if b_pts == 1.0:
            bw[0] += 1
            wb[2] += 1
        elif b_pts == 0.0:
            bw[2] += 1
            wb[0] += 1
        else:
            bw[1] += 1
            wb[1] += 1

    # Sonneborn-Berger: sum over opponents of (points_vs_opp * opp_total_points)
    for p in seen_players:
        sb = 0.0
        for q in seen_players:
            if p == q:
                continue
            pts_pq = pair_wins.get((p, q), 0.0)
            if pts_pq > 0.0:
                sb += pts_pq * stats[q]["points"]
        stats[p]["sb"] = round(sb, 2)
        g_cnt = stats[p]["games"]
        stats[p]["score_pct"] = round(100.0 * stats[p]["points"] / g_cnt, 2) if g_cnt else 0.0

    elos = _bradley_terry_elos(
        seen_players, pair_wins, pair_games, anchor_elo=anchor_elo
    )
    for p, r in elos.items():
        stats[p]["elo"] = r

    ranked = sorted(
        stats.values(),
        key=lambda row: (-row["points"], -row["sb"], -row["wins"], row["name"]),
    )
    for rank, row in enumerate(ranked, start=1):
        row["rank"] = rank

    order = [row["name"] for row in ranked]
    matrix: list[dict[str, Any]] = []
    for p in order:
        cells: dict[str, Any] = {}
        for q in order:
            if p == q:
                cells[q] = None
            else:
                g_cnt = pair_games.get((p, q), 0)
                pts = pair_wins.get((p, q), 0.0)
                wdl = pair_wdl.get((p, q), [0, 0, 0])
                cells[q] = {
                    "games": g_cnt,
                    "points": pts,
                    "wins": wdl[0],
                    "draws": wdl[1],
                    "losses": wdl[2],
                }
        matrix.append({"name": p, "cells": cells})

    finished = sum(1 for g in norm_games if g.result in ("1-0", "0-1", "1/2-1/2"))
    avg_plies = (
        round(sum(g.plies for g in norm_games) / len(norm_games), 1)
        if norm_games
        else 0.0
    )
    return {
        "total_games": len(norm_games),
        "finished_games": finished,
        "avg_plies": avg_plies,
        "terminations": dict(sorted(terminations.items())),
        "standings": ranked,
        "matrix": matrix,
    }


def export_tournament_markdown(
    title: str,
    crosstable: Mapping[str, Any],
    *,
    meta: Mapping[str, Any] | None = None,
    match_stats: Mapping[str, Any] | None = None,
    sprt: Mapping[str, Any] | None = None,
) -> str:
    """Export a clean GitHub-flavored Markdown tournament report."""
    lines: list[str] = [f"# {title}", ""]
    if meta:
        for k, v in meta.items():
            lines.append(f"- **{k}:** {v}")
        lines.append("")

    if match_stats:
        lines.append(
            f"**Head-to-Head:** `{match_stats['wins']}W - {match_stats['draws']}D - "
            f"{match_stats['losses']}L` (`{match_stats['score_pct']}%`), "
            f"Pentanomial `{match_stats['pentanomial']}`, "
            f"Elo `{match_stats['elo_display']}`"
        )
        if sprt:
            lines.append(
                f"**SPRT** (`H0={sprt['elo0']}, H1={sprt['elo1']}`): "
                f"`LLR = {sprt['llr']:+.4f}` (`[{sprt['lower_bound']}, {sprt['upper_bound']}]`) "
                f"-> **`{sprt['decision']}`**"
            )
        lines.append("")

    lines.append("## Standings")
    lines.append("")
    lines.append("| Rank | Engine | Games | W | D | L | Points | Score % | S-B | Est. Elo |")
    lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for row in crosstable.get("standings", ()):
        lines.append(
            f"| {row['rank']} | {row['name']} | {row['games']} | {row['wins']} | "
            f"{row['draws']} | {row['losses']} | {row['points']:.1f} | "
            f"{row['score_pct']:.2f}% | {row['sb']:.2f} | {row['elo']:.1f} |"
        )
    lines.append("")

    standings = crosstable.get("standings", ())
    if len(standings) >= 2:
        names = [r["name"] for r in standings]
        lines.append("## Pairwise Matrix")
        lines.append("")
        lines.append("| Engine | " + " | ".join(names) + " |")
        lines.append("|---|" + "|".join("---:" for _ in names) + "|")
        for mrow in crosstable.get("matrix", ()):
            cols: list[str] = []
            for opp in names:
                cell = mrow["cells"].get(opp)
                if cell is None:
                    cols.append("—")
                elif cell["games"] == 0:
                    cols.append("0/0")
                else:
                    cols.append(f"{cell['points']:.1f}/{cell['games']}")
            lines.append(f"| {mrow['name']} | " + " | ".join(cols) + " |")
        lines.append("")

    return "\n".join(lines)


def export_tournament_html(
    title: str,
    crosstable: Mapping[str, Any],
    *,
    meta: Mapping[str, Any] | None = None,
    match_stats: Mapping[str, Any] | None = None,
    sprt: Mapping[str, Any] | None = None,
) -> str:
    """Export a self-contained modern HTML tournament crosstable (zero external CDN)."""
    esc = html.escape
    meta_html = ""
    if meta:
        items = "".join(
            f"<li><strong>{esc(str(k))}:</strong> {esc(str(v))}</li>"
            for k, v in meta.items()
        )
        meta_html = f"<ul class='meta'>{items}</ul>"

    banner_html = ""
    if match_stats:
        sprt_part = ""
        if sprt:
            sprt_part = (
                f" | <strong>SPRT:</strong> LLR {sprt['llr']:+.4f} "
                f"[{sprt['lower_bound']}, {sprt['upper_bound']}] "
                f"<strong>{esc(str(sprt['decision']))}</strong>"
            )
        banner_html = (
            f"<div class='banner'><strong>H2H:</strong> "
            f"{match_stats['wins']}W-{match_stats['draws']}D-{match_stats['losses']}L "
            f"({match_stats['score_pct']}%) | Penta {esc(str(match_stats['pentanomial']))} | "
            f"Elo {esc(str(match_stats['elo_display']))}{sprt_part}</div>"
        )

    rows_html = "".join(
        "<tr>"
        f"<td>{r['rank']}</td>"
        f"<td class='left'>{esc(str(r['name']))}</td>"
        f"<td>{r['games']}</td><td>{r['wins']}</td><td>{r['draws']}</td><td>{r['losses']}</td>"
        f"<td><strong>{r['points']:.1f}</strong></td>"
        f"<td>{r['score_pct']:.2f}%</td><td>{r['sb']:.2f}</td><td>{r['elo']:.1f}</td>"
        "</tr>"
        for r in crosstable.get("standings", ())
    )

    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{esc(title)}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#11161f;color:#e5edf7;margin:24px;}"
        "h1{margin:0 0 12px;font-size:22px;} .meta{list-style:none;padding:0;margin:0 0 14px;display:flex;flex-wrap:wrap;gap:14px;font-size:13px;color:#a9b8cc;}"
        ".banner{background:#1b2433;border:1px solid #2c3b54;border-radius:8px;padding:10px 14px;margin:0 0 16px;font-size:14px;}"
        "table{border-collapse:collapse;width:100%;max-width:980px;background:#161d29;border-radius:8px;overflow:hidden;}"
        "th,td{padding:8px 12px;border-bottom:1px solid #253145;text-align:right;font-size:14px;}"
        "th{background:#1e293b;color:#93c5fd;font-weight:600;} td.left,th.left{text-align:left;}"
        "tr:hover td{background:#1d2738;}"
        "</style></head><body>"
        f"<h1>{esc(title)}</h1>{meta_html}{banner_html}"
        "<table><thead><tr>"
        "<th>#</th><th class='left'>Engine</th><th>G</th><th>W</th><th>D</th><th>L</th>"
        "<th>Pts</th><th>%</th><th>S-B</th><th>Elo</th>"
        f"</tr></thead><tbody>{rows_html}</tbody></table>"
        "</body></html>"
    )


def export_tournament_csv(crosstable: Mapping[str, Any]) -> str:
    """Export tournament standings as UTF-8 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Rank", "Engine", "Games", "Wins", "Draws", "Losses", "Points", "ScorePct", "SB", "Elo"])
    for r in crosstable.get("standings", ()):
        writer.writerow([
            r["rank"],
            r["name"],
            r["games"],
            r["wins"],
            r["draws"],
            r["losses"],
            f"{r['points']:.1f}",
            f"{r['score_pct']:.2f}",
            f"{r['sb']:.2f}",
            f"{r['elo']:.1f}",
        ])
    return buf.getvalue()
