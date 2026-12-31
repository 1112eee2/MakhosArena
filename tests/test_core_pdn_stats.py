"""Comprehensive unit tests for MakhosArena core, pdn, openings, stats & analysis."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from makhos_arena import analysis, core, openings, pdn, stats  # noqa: E402

GAUNTLET_200G_PGN = Path(
    r"D:\ThaiMakhosEngine\build\runs\gauntlet_os\pgn\freed_open_source_gauntlet_200g.pgn"
)


class CoreRulesTests(unittest.TestCase):
    def test_perft_depths_1_to_6_exact(self) -> None:
        root = core.initial_state()
        expected = {1: 7, 2: 49, 3: 392, 4: 3136, 5: 26592, 6: 218695}
        for d, count in expected.items():
            self.assertEqual(core.perft(root, d), count, f"perft({d}) mismatch")

    def test_thai_king_halt_and_multi_capture(self) -> None:
        # Black king on 29 (row 7, col 0), Red man on 18 (row 4, col 3).
        # Flying king must halt strictly on 15 (row 3, col 4), NOT slide to 11/8.
        st = core.parse_position("B:BK29:RM18")
        moves = core.legal_moves(st)
        self.assertEqual([m.notation for m in moves], ["29x15"])

        # Multi-capture chain with immediate removal: Black man 25 jumps 22->18, then 15->11
        st2 = core.parse_position("B:BM25:RM22,15")
        moves2 = core.legal_moves(st2)
        self.assertEqual([m.notation for m in moves2], ["25x18x11"])

        # Promotion ends turn immediately even if the new king on 1 could jump RM15 -> 18
        st3 = core.parse_position("B:BM10:RM6,15")
        moves3 = core.legal_moves(st3)
        self.assertEqual([m.notation for m in moves3], ["10x1"])
        self.assertTrue(moves3[0].promotes)

    def test_rules_profiles_project_invincible2_tca2025(self) -> None:
        # King-only position with reversible_plies=32:
        # project (80-ply) -> ongoing, invincible2 (clockless) -> ongoing, tca2025 (32-ply king-only) -> draw!
        st_kings = core.parse_position("B:BK29:RK4", reversible_plies=32)
        self.assertFalse(core.outcome(st_kings, rules=core.rules_for_profile("project")).terminal)
        self.assertFalse(core.outcome(st_kings, rules=core.rules_for_profile("invincible2")).terminal)
        tca = core.outcome(st_kings, rules=core.rules_for_profile("tca2025"))
        self.assertTrue(tca.terminal)
        self.assertTrue(tca.is_draw)
        self.assertEqual(tca.reason, "king_only_draw")

        # With a man still on board, tca2025 does NOT trigger 32-ply king-only draw
        st_with_man = core.parse_position("B:BK29:BM25:RK4", reversible_plies=32)
        self.assertFalse(core.outcome(st_with_man, rules=core.rules_for_profile("tca2025")).terminal)

        # 80-ply draw in project vs ongoing in invincible2
        st80 = core.parse_position("B:BK29:BM25:RK4", reversible_plies=80)
        self.assertEqual(core.outcome(st80, rules=core.rules_for_profile("project")).reason, "no_progress")
        self.assertFalse(core.outcome(st80, rules=core.rules_for_profile("invincible2")).terminal)

        # Threefold repetition draws in all 3 profiles
        for prof in ("project", "invincible2", "tca2025"):
            rep = core.outcome(st_with_man, repetition_count=3, rules=core.rules_for_profile(prof))
            self.assertTrue(rep.terminal and rep.is_draw and rep.reason == "repetition")

    def test_board_8x8_and_move_resolution_helpers(self) -> None:
        root = core.initial_state()
        grid = core.board_8x8(root)
        self.assertEqual(core.state_from_8x8(grid, core.BLACK), root)
        counts = core.piece_counts(root)
        self.assertEqual(counts["total"], 16)
        self.assertEqual(counts["black_men"], 8)
        self.assertEqual(counts["red_men"], 8)

        m1 = core.resolve_move_by_notation(root, "25-22")
        m2 = core.resolve_move_by_path(root, [24, 21])
        m3 = core.resolve_move_by_path(root, [25, 22], one_based=True)
        m4 = core.resolve_move_by_coords(root, [(6, 1), (5, 2)])
        self.assertEqual(m1, m2)
        self.assertEqual(m2, m3)
        self.assertEqual(m3, m4)


class PdnCodecAndDatabaseTests(unittest.TestCase):
    def test_roundtrip_annotations_nags_and_custom_fen(self) -> None:
        start = core.parse_position("B:BM25:RM22,15:RK4")
        g = pdn.build_pdn_game(
            ["25x18x11", "4x15"],
            tags={"Event": "Unit Test", "Black": "Freed", "White": "MakHosFish"},
            comments=["cp:+180 d:24 n:50000 t:120ms pv:25x18x11 4x15", "cp:-180 d:22 t:95ms"],
            nags=["!", ""],
            start=start,
            result="1-0",
            rules_profile="invincible2",
        )
        text = pdn.format_pdn_game(g)
        self.assertIn('[SetUp "1"]', text)
        self.assertIn("25x18x11!", text)
        parsed = pdn.parse_pdn_game(text)
        self.assertEqual(parsed.start, start)
        self.assertEqual([m.notation for m in parsed.moves], ["25x18x11", "4x15"])
        self.assertEqual(parsed.moves[0].nag, "!")
        self.assertEqual(parsed.moves[0].annotation["cp"], 180)
        self.assertEqual(parsed.moves[0].annotation["depth"], 24)
        self.assertEqual(parsed.moves[0].annotation["pv"], "25x18x11 4x15")
        self.assertEqual(parsed.rules_profile, "invincible2")
        payload = parsed.to_viewer_payload()
        self.assertEqual(len(payload["states"]), 3)
        self.assertEqual(len(payload["moves"]), 2)

    def test_illegal_and_ambiguous_diamond_rejected(self) -> None:
        # Illegal move
        bad = '[Event "Bad"]\n[Result "*"]\n\n1. 25-1 *\n'
        with self.assertRaises(pdn.PdnError):
            pdn.parse_pdn_game(bad)

        # Ambiguous diamond capture: Black king on 26, Red men on 22, 13, 14, 21 -> 26x17x10 vs 26x19x10
        diamond = core.parse_position("B:BK26:RM22,21,14,13")
        legal = [m.notation for m in core.legal_moves(diamond)]
        if sum(1 for n in legal if n.startswith("26x") and n.endswith("x10")) >= 2:
            ambig_pgn = f'[SetUp "1"]\n[FEN "{core.format_position(diamond)}"]\n[Result "*"]\n\n1. 26x10 *\n'
            with self.assertRaises(pdn.PdnError):
                pdn.parse_pdn_game(ambig_pgn)

    def test_index_filter_and_real_200g_gauntlet_pgn(self) -> None:
        if not GAUNTLET_200G_PGN.is_file():
            self.skipTest("200-game gauntlet PGN not present on disk")
        text = GAUNTLET_200G_PGN.read_text(encoding="utf-8")
        idx = pdn.index_pdn_games(text)
        self.assertEqual(len(idx), 200)
        summary = pdn.summarize_pdn_match(idx)
        self.assertEqual(summary["total_games"], 200)
        freed_row = summary["players"][0]
        self.assertEqual(freed_row["wins"], 183)
        self.assertEqual(freed_row["draws"], 17)
        self.assertEqual(freed_row["losses"], 0)

        draws = pdn.filter_pdn_games(idx, result="1/2-1/2")
        self.assertEqual(len(draws), 17)
        az_games = pdn.filter_pdn_games(idx, player="AlphaZero")
        self.assertEqual(len(az_games), 50)

        # Lazy single-game parse on index 0 & 199
        g0 = pdn.parse_pdn_game_at(text, 0)
        g199 = pdn.parse_pdn_game_at(text, 199)
        self.assertGreater(g0.plies, 10)
        self.assertGreater(g199.plies, 10)


class OpeningsTests(unittest.TestCase):
    def test_deterministic_2ply_and_4ply_expansion(self) -> None:
        o49a = openings.generate_openings(49, opening_plies=2, seed=20261215)
        o49b = openings.generate_openings(49, opening_plies=2, seed=20261215)
        self.assertEqual(o49a, o49b)
        self.assertEqual(len({o.fen for o in o49a}), 49)

        o60 = openings.generate_openings(60, opening_plies=2, seed=20261215)
        self.assertEqual(len(o60), 60)
        self.assertEqual(len({o.fen for o in o60}), 60)

        o_sp = openings.generate_openings(3, opening_plies=2, include_startpos=True)
        self.assertEqual(o_sp[0].moves, ())
        self.assertEqual(o_sp[0].label, "startpos")

    def test_import_fen_moves_and_pgn(self) -> None:
        fen_lines = "# comment\nB:BM25,26:RM6,7\nR:BK29:RM18\n"
        loaded_fen = openings.load_openings_from_text(fen_lines)
        self.assertEqual(len(loaded_fen), 2)

        move_lines = "25-22 6-10\n26-22 8-11\n"
        loaded_mv = openings.load_openings_from_text(move_lines)
        self.assertEqual(len(loaded_mv), 2)
        self.assertEqual(loaded_mv[0].notations, ("25-22", "6-10"))

        pgn_text = pdn.format_pdn_game(pdn.build_pdn_game(["25-22", "6-10", "22-18"], result="*"))
        loaded_pgn = openings.load_openings_from_text(pgn_text, max_plies=2)
        self.assertEqual(len(loaded_pgn), 1)
        self.assertEqual(loaded_pgn[0].notations, ("25-22", "6-10"))


class StatsAndSprtTests(unittest.TestCase):
    def test_match_stats_and_100pct_wilson(self) -> None:
        st_100 = stats.compute_match_stats([(1.0, 1.0)] * 25)
        self.assertEqual(st_100["wins"], 50)
        self.assertEqual(st_100["score_pct"], 100.0)
        self.assertEqual(st_100["pentanomial"], [0, 0, 0, 0, 25])
        self.assertGreater(st_100["elo_lb95"], 400.0)

        st_mix = stats.compute_match_stats(
            [(1.0, 1.0)] * 10 + [(1.0, 0.5)] * 5 + [(0.5, 0.5)] * 5 + [(0.0, 0.5)] * 2
        )
        self.assertGreater(st_mix["elo"], 100.0)
        self.assertIsNotNone(st_mix["elo_ci95"])
        self.assertEqual(st_mix["pentanomial_detail"]["DD"], 5)

    def test_sprt_pass_fail_continue(self) -> None:
        p = stats.compute_sprt([0, 10, 150, 50, 5], elo0=0.0, elo1=5.0)
        self.assertEqual(p["decision"], "PASS")
        self.assertGreater(p["llr"], p["upper_bound"])

        f = stats.compute_sprt([5, 50, 150, 10, 0], elo0=0.0, elo1=5.0)
        self.assertEqual(f["decision"], "FAIL")
        self.assertLess(f["llr"], f["lower_bound"])

        c = stats.compute_sprt([0, 2, 10, 3, 0], elo0=0.0, elo1=5.0)
        self.assertEqual(c["decision"], "CONTINUE")

    def test_crosstable_and_exporters(self) -> None:
        outcomes = [
            stats.GameOutcome("Freed", "MakHosFish", "1-0", 1, "25-22 6-10", 60, "no_legal_move"),
            stats.GameOutcome("MakHosFish", "Freed", "0-1", 1, "25-22 6-10", 58, "no_legal_move"),
            stats.GameOutcome("Freed", "Limakhos", "1-0", 2, "26-22 8-11", 72, "no_legal_move"),
            stats.GameOutcome("Limakhos", "Freed", "1/2-1/2", 2, "26-22 8-11", 90, "repetition"),
            stats.GameOutcome("MakHosFish", "Limakhos", "1/2-1/2", 3, "25-21 5-9", 85, "repetition"),
            stats.GameOutcome("Limakhos", "MakHosFish", "1-0", 3, "25-21 5-9", 77, "no_legal_move"),
        ]
        ct = stats.compute_crosstable(outcomes)
        self.assertEqual(ct["standings"][0]["name"], "Freed")
        self.assertEqual(ct["standings"][0]["points"], 3.5)
        self.assertGreater(ct["standings"][0]["elo"], ct["standings"][2]["elo"])
        md = stats.export_tournament_markdown("Test Cup", ct, meta={"TC": "300ms"})
        self.assertIn("| 1 | Freed |", md)
        html_doc = stats.export_tournament_html("Test Cup", ct)
        self.assertIn("<!DOCTYPE html>", html_doc)
        self.assertIn("Freed", html_doc)
        csv_doc = stats.export_tournament_csv(ct)
        self.assertIn("Rank,Engine,Games", csv_doc)


@dataclass
class _StubResult:
    best_move: core.Move
    score_cp: int
    depth: int = 12
    nodes: int = 10000
    time_ms: int = 50
    pv_moves: tuple[str, ...] = ()


class _StubEngine:
    """Deterministic mock EngineDriver returning scripted evals by ply."""

    def __init__(self, evals_by_ply: dict[int, int]) -> None:
        self._evals = evals_by_ply

    def go(self, state: core.State, history: list[core.Move], tc: dict) -> _StubResult:
        del tc
        mv = core.legal_moves(state)[0]
        cp = self._evals.get(len(history), 0)
        return _StubResult(best_move=mv, score_cp=cp, pv_moves=(mv.notation,))


class AnalysisTests(unittest.TestCase):
    def test_annotate_game_sync_and_async_blunder_detection(self) -> None:
        game = pdn.build_pdn_game(["25-22", "6-10", "22-18", "10-14"], result="*")
        # Ply 0 (Black): +30; Ply 1 (Red): -20 (Black kept +20 -> loss 10cp -> good/best)
        # Ply 2 (Black): +20 -> after ply 3 (Black plays 22-18), Red has +260 (Black eval -260 -> 280cp blunder!)
        engine = _StubEngine({0: 30, 1: -20, 2: 20, 3: 260, 4: -250})
        review = analysis.annotate_game(game, engine, movetime_ms=50)
        self.assertEqual(len(review.plies), 4)
        self.assertEqual(review.plies[2].classification, "blunder")
        self.assertEqual(review.plies[2].nag, "??")
        self.assertIn(3, review.turning_points)
        self.assertGreater(review.black_summary["acpl"], 50.0)
        self.assertIn("??", review.to_pdn())

        # Async wrapper matches sync results identically
        review_async = asyncio.run(analysis.annotate_game_async(game, engine, movetime_ms=50))
        self.assertEqual([p.classification for p in review_async.plies], [p.classification for p in review.plies])


class Phase2CorePdnSessionAnalysisStatsRegressions(unittest.TestCase):
    def test_pdn_symbolic_nags_roundtrip_and_non_nested_comments(self) -> None:
        symbolic = ["+-", "-+", "=", "+=", "=+", "+/-", "-/+"]
        moves = ["25-21", "5-9", "21-17", "1-5", "17-13", "6-10", "13x6"]
        g = pdn.build_pdn_game(
            moves,
            nags=symbolic,
            comments=[
                "cp:+120 d:14 best:25-21 pv:25-21 5-9",
                "comment with [Bracket \"Tag\"] inside",
                "", "", "", "", "",
            ],
            result="*",
        )
        text = pdn.format_pdn_game(g)
        parsed = pdn.parse_pdn_game(text)
        self.assertEqual([m.nag for m in parsed.moves], symbolic)
        # Ensure `best:` token does not corrupt `pv` parsing
        self.assertEqual(parsed.moves[0].annotation.get("pv"), "25-21 5-9")

        # Non-nested `{}` comment containing `[Event ...]` plus `;` EOL comments & header-only game
        multi_raw = (
            '[Event "Game 1"]\n[Result "1-0"]\n\n'
            '; semicolon comment with [Event "Fake"] and {brace}\n'
            '1. 25-22 {brace with [Event "NotNewGame"] and 1-0 inside} 6-10 1-0\n\n'
            '[Event "Header Only"]\n[Result "*"]\n\n'
            '[Event "Game 3"]\n[Result "0-1"]\n\n'
            '1. 26-22 7-11 0-1\n'
        )
        games = pdn.parse_pdn_games(multi_raw)
        self.assertEqual(len(games), 3)
        self.assertEqual(games[0].tags["Event"], "Game 1")
        self.assertEqual(len(games[0].moves), 2)
        self.assertEqual(games[1].tags["Event"], "Header Only")
        self.assertEqual(len(games[1].moves), 0)
        self.assertEqual(games[2].tags["Event"], "Game 3")
        self.assertEqual(len(games[2].moves), 2)

    def test_parse_pdn_fen_reversible_plies_and_pdn_error(self) -> None:
        st = pdn.parse_pdn_fen("B:BK29:RK4", reversible_plies=17)
        self.assertEqual(st.reversible_plies, 17)
        self.assertEqual(st.turn, core.BLACK)

        # Standard PDN 3.0 FEN ("W:W..." / "B:W...") with reversible_plies
        st_pdn3 = pdn.parse_pdn_fen("W:W25,26:B6,7", reversible_plies=9)
        self.assertEqual(st_pdn3.reversible_plies, 9)

        # Malformed square numbers / invalid FEN must raise PdnError (not ValueError)
        for bad_fen in ("B:BM99:RM6", "W:Wabc:B6", "INVALID_FEN", "W:W0:B1"):
            with self.assertRaises(pdn.PdnError, msg=f"Expected PdnError for {bad_fen!r}"):
                pdn.parse_pdn_fen(bad_fen)

    def test_session_post_terminal_load_cut_beginning_and_exports(self) -> None:
        from makhos_arena.session import LiveGameSession

        sess = LiveGameSession()
        # Set king-only position at reversible_plies=31 under tca2025 -> 1 quiet move hits 32-ply king-only draw
        sess.set_position_fen("B:BK29:RK4", rules_profile="tca2025", reversible_plies=31)
        self.assertEqual(sess.current.reversible_plies, 31)
        mv0 = core.legal_moves(sess.current)[0]
        sess.apply(mv0)
        self.assertTrue(sess.to_payload()["terminal"])

        # Applying another move post-terminal must be rejected
        mv1 = core.legal_moves(sess.current)[0]
        with self.assertRaises(ValueError):
            sess.apply(mv1)

        # Ongoing export_pdn omits Termination tag
        sess2 = LiveGameSession()
        sess2.reset(rules_profile="project")
        sess2.apply(core.resolve_move_by_notation(sess2.current, "25-22"))
        pdn_ongoing = sess2.export_pdn()
        self.assertNotIn("[Termination ", pdn_ongoing)

        # load_pdn_game populates time_ms and depth from move comments
        g = pdn.build_pdn_game(
            ["25-22", "6-10", "22-18"],
            comments=["cp:+25 d:14 t:180ms", "cp:-15 d:13 t:210ms", "cp:+40 d:15 t:95ms"],
            result="*",
        )
        sess2.load_pdn_game(g)
        pmoves = sess2.to_payload()["moves"]
        self.assertEqual(pmoves[0]["depth"], 14)
        self.assertEqual(pmoves[0]["time_ms"], 180)
        self.assertEqual(pmoves[1]["depth"], 13)
        self.assertEqual(pmoves[1]["time_ms"], 210)

        # cut_beginning rebases start_state.ply == 0 and keeps remaining moves valid
        sess2.cut_beginning(2)
        self.assertEqual(sess2.start_state.ply, 0)
        self.assertEqual(len(sess2.moves), 1)
        self.assertEqual(sess2.moves[0].notation, "22-18")

        # RED-first notation uses `1...`
        sess3 = LiveGameSession()
        sess3.set_position_fen("R:BM25:RM6", rules_profile="project", reversible_plies=3)
        self.assertEqual(sess3.start_state.reversible_plies, 3)
        sess3.apply(core.legal_moves(sess3.current)[0])
        self.assertTrue(sess3.export_notation_text().startswith("1... "))

    def test_analysis_forwards_rules_profile_and_start_state_and_recovers(self) -> None:
        seen_calls: list[dict] = []

        class _RecordingEngine:
            def __init__(self, fail_on_call: int | None = None) -> None:
                self._n = 0
                self._fail_on_call = fail_on_call

            def go(
                self,
                state: core.State,
                history: list[core.Move],
                tc: dict,
                *,
                rules_profile: str = "project",
                start_state: core.State | None = None,
            ) -> _StubResult:
                self._n += 1
                seen_calls.append(
                    {
                        "rules_profile": rules_profile,
                        "start_state": start_state,
                        "hist_len": len(history),
                    }
                )
                if self._fail_on_call is not None and self._n == self._fail_on_call:
                    raise RuntimeError("simulated transient engine failure")
                mv = core.legal_moves(state)[0]
                return _StubResult(best_move=mv, score_cp=15, pv_moves=(mv.notation,))

        custom_start = core.parse_position("B:BM25,26:RM6,7", reversible_plies=4)
        game = pdn.build_pdn_game(
            ["25-22", "6-10"],
            start=custom_start,
            rules_profile="tca2025",
            result="*",
        )
        eng = _RecordingEngine()
        review = analysis.annotate_game(game, eng, movetime_ms=20)
        self.assertEqual(len(review.plies), 2)
        self.assertGreaterEqual(len(seen_calls), 2)
        self.assertTrue(all(c["rules_profile"] == "tca2025" for c in seen_calls))
        self.assertTrue(all(c["start_state"] == custom_start for c in seen_calls))

        # Invalid sides rejected
        with self.assertRaises(ValueError):
            analysis.annotate_game(game, eng, sides="invalid_side")

        # Per-ply exception on pos 0 recovered cleanly -> remaining ply (pos 1->2) still annotated
        flaky = _RecordingEngine(fail_on_call=1)
        review_rec = analysis.annotate_game(game, flaky, movetime_ms=20)
        self.assertEqual(len(review_rec.plies), 1)
        self.assertEqual(review_rec.plies[0].ply, 2)

    def test_stats_sprt_validation_and_degenerate_match_stats(self) -> None:
        import math

        for bad_kw in (
            {"alpha": 0.0},
            {"alpha": 1.0},
            {"alpha": -0.1},
            {"beta": 0.0},
            {"beta": 1.0},
            {"elo0": 10.0, "elo1": 10.0},
            {"elo0": 15.0, "elo1": 5.0},
        ):
            with self.assertRaises(ValueError, msg=f"compute_sprt accepted {bad_kw}"):
                stats.compute_sprt([0, 2, 10, 3, 0], **bad_kw)

        # Degenerate 100% with extra_single_scores -> finite Wilson fallback (no ZeroDivision/NaN)
        st100 = stats.compute_match_stats([(1.0, 1.0)] * 10, extra_single_scores=(1.0,))
        self.assertEqual(st100["score_pct"], 100.0)
        self.assertIsNotNone(st100["elo_lb95"])
        self.assertTrue(math.isfinite(st100["elo_lb95"]))

        # Degenerate 0% with extra_single_scores -> finite Wilson fallback
        st0 = stats.compute_match_stats([(0.0, 0.0)] * 10, extra_single_scores=(0.0,))
        self.assertEqual(st0["score_pct"], 0.0)
        self.assertIsNotNone(st0["elo_ub95"])
        self.assertTrue(math.isfinite(st0["elo_ub95"]))

        # Many 100% pairs + a single loss -> finite Elo & CI (no inf/nan)
        st_one_loss = stats.compute_match_stats([(1.0, 1.0)] * 20, extra_single_scores=(0.0,))
        self.assertTrue(math.isfinite(st_one_loss["elo"]))
        self.assertIsNotNone(st_one_loss["elo_ci95"])
        self.assertTrue(math.isfinite(st_one_loss["elo_ci95"]))


if __name__ == "__main__":
    unittest.main()
