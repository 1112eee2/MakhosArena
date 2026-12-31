"""Comprehensive unit & integration tests for MakhosArena engines & tournaments."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import textwrap
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from makhos_arena.analysis import annotate_game
from makhos_arena.config import (
    APP_ROOT,
    ArenaSettings,
    ConfigStore,
    EngineConfig,
    GlobalOverrides,
    resolve_relocatable_path,
    to_relocatable_path,
)
from makhos_arena.core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    EMPTY,
    RED,
    RED_MAN,
    State,
    apply_move,
    coord_to_index,
    initial_state,
    legal_moves,
)
from makhos_arena.engines import (
    AdapterDriver,
    EngineInfo,
    EngineManager,
    TciDriver,
    TimeControl,
    UciDriver,
    parse_info_line,
    parse_uci_option_line,
    state_to_tci_fen,
)
from makhos_arena.pdn import build_pdn_game, parse_pdn_games
from makhos_arena.presets import discover_local_engines
from makhos_arena.tournament import (
    AdjudicationConfig,
    SprtConfig,
    TournamentRunner,
    TournamentSpec,
    TournamentStore,
)


MOCK_UCI_SCRIPT = textwrap.dedent(
    """
    import random, sys, time
    sys.path.insert(0, {repo_root!r})
    from makhos_arena.core import apply_move, initial_state, legal_moves, parse_position

    state = initial_state()
    rng = random.Random(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
    pick_mode = sys.argv[2] if len(sys.argv) > 2 else "first"

    def send(s):
        sys.stdout.write(s + "\\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        toks = line.split()
        cmd = toks[0]
        if cmd == "uci":
            send("id name MockUCI-" + pick_mode)
            send("id author MockAuthor")
            send("option name Threads type spin default 1 min 1 max 16")
            send("option name Hash type spin default 64 min 1 max 1024")
            send("option name Rules type combo default project var project var invincible2")
            send("option name OwnBook type check default false")
            send("uciok")
        elif cmd == "isready":
            send("readyok")
        elif cmd == "setoption":
            pass
        elif cmd == "ucinewgame":
            state = initial_state()
        elif cmd == "position":
            if len(toks) >= 2 and toks[1] == "startpos":
                state = initial_state()
                rest = toks[2:]
            elif len(toks) >= 3 and toks[1] == "fen":
                state = parse_position(toks[2])
                rest = toks[3:]
            else:
                rest = []
            if rest and rest[0] == "moves":
                for mtxt in rest[1:]:
                    mv = next(m for m in legal_moves(state) if m.notation == mtxt)
                    state = apply_move(state, mv, validate=False)
        elif cmd == "go":
            ms = legal_moves(state)
            if not ms:
                send("bestmove (none)")
                continue
            if pick_mode == "last":
                mv = ms[-1]
            elif pick_mode == "random":
                mv = rng.choice(ms)
            else:
                mv = ms[0]
            if "infinite" in toks:
                send(f"info depth 4 score cp 18 nodes 1200 nps 120000 time 10 pv {{mv.notation}}")
                # Wait briefly for stop
                continue
            send(f"info depth 6 seldepth 9 multipv 1 score cp 24 nodes 4800 nps 480000 time 10 pv {{mv.notation}}")
            send(f"bestmove {{mv.notation}}")
        elif cmd == "stop":
            ms = legal_moves(state)
            send(f"bestmove {{ms[0].notation if ms else '(none)'}}")
        elif cmd == "quit":
            break
    """
)

MOCK_TCI_SCRIPT = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {repo_root!r})
    from makhos_arena.core import (
        BLACK, RED, EMPTY, BLACK_MAN, BLACK_KING, RED_MAN, RED_KING,
        State, apply_move, initial_state, legal_moves,
    )

    state = initial_state()

    def parse_tci_fen(fen):
        parts = fen.split(":")
        turn = BLACK if parts[0] == "W" else RED
        board = [EMPTY] * 32
        for sec in parts[1:]:
            if not sec:
                continue
            side = sec[0]
            if side not in ("W", "B"):
                continue
            body = sec[1:]
            if not body:
                continue
            for item in body.split(","):
                if not item:
                    continue
                is_k = item.startswith("K")
                sq = int(item[1:] if is_k else item) - 1
                if side == "W":
                    board[sq] = BLACK_KING if is_k else BLACK_MAN
                else:
                    board[sq] = RED_KING if is_k else RED_MAN
        return State(board=tuple(board), turn=turn)

    def send(s):
        sys.stdout.write(s + "\\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        toks = line.split()
        cmd = toks[0]
        if cmd == "tci":
            send("id name MockTCI 1.0")
            send("id author MockTCI")
            send("option name Hash type spin default 64 min 1 max 2048")
            send("option name MultiPV type spin default 1 min 1 max 5")
            send("option name RuleSet type combo default thai var thai")
            send("tciok")
        elif cmd == "isready":
            send("readyok")
        elif cmd == "tcinewgame":
            state = initial_state()
        elif cmd == "setoption":
            pass
        elif cmd == "position":
            if len(toks) >= 2 and toks[1] == "startpos":
                state = initial_state()
                rest = toks[2:]
            elif len(toks) >= 3 and toks[1] == "fen":
                state = parse_tci_fen(toks[2])
                rest = toks[3:]
            else:
                rest = []
            if rest and rest[0] == "moves":
                for mtxt in rest[1:]:
                    mv = next(m for m in legal_moves(state) if m.notation == mtxt)
                    state = apply_move(state, mv, validate=False)
        elif cmd == "go":
            ms = legal_moves(state)
            if not ms:
                send("bestmove (none)")
                continue
            mv = ms[0]
            send(f"info depth 7 seldepth 11 multipv 1 score cp -12 nodes 7000 nps 700000 time 10 pv {{mv.notation}}")
            if "infinite" not in toks:
                send(f"bestmove {{mv.notation}}")
        elif cmd == "stop":
            ms = legal_moves(state)
            send(f"bestmove {{ms[0].notation if ms else '(none)'}}")
        elif cmd == "quit":
            break
    """
)

MOCK_ADAPTER_SCRIPT = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {repo_root!r})
    from makhos_arena.core import State as GameState, Move, legal_moves

    class MockPluginAdapter:
        def __init__(self, pick="first"):
            self._pick = pick
            self.last_stats = {{}}

        @property
        def name(self):
            return f"MockPlugin-{{self._pick}}"

        def metadata(self):
            return {{"language": "Python Mock", "strength_config": f"pick={{self._pick}}"}}

        def start_game(self, opening_moves):
            pass

        def choose_move(self, state, movetime_ms, history):
            ms = legal_moves(state)
            mv = ms[-1] if self._pick == "last" else ms[0]
            self.last_stats = {{"sims": 42, "chosen_visits": 30, "root_visits": 42, "chosen_q": 0.12}}
            return mv

        def close(self):
            pass

    def create_adapter(**kwargs):
        return MockPluginAdapter(**kwargs)
    """
)


class TestConfigAndParsers(unittest.TestCase):
    def test_atomic_config_store_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ConfigStore(td)
            cfg = EngineConfig(
                id="mock-uci",
                name="Mock UCI",
                protocol="uci",
                command=[sys.executable, "-V"],
                options={"Threads": 2, "Hash": 128},
            )
            store.upsert_engine(cfg)
            loaded = store.get_engine("mock-uci")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.name, "Mock UCI")
            self.assertEqual(loaded.options["Hash"], 128)

            s = store.update_settings(
                {
                    "theme": "light",
                    "language": "en",
                    "global_overrides": {"enabled": True, "hash_mb": 256, "threads": 2},
                }
            )
            self.assertEqual(s.theme, "light")
            self.assertEqual(s.language, "en")
            self.assertTrue(s.global_overrides.enabled)
            self.assertEqual(s.global_overrides.hash_mb, 256)
            self.assertTrue(store.delete_engine("mock-uci"))
            self.assertIsNone(store.get_engine("mock-uci"))

    def test_relocatable_path(self) -> None:
        p = APP_ROOT / "data" / "engines.json"
        rel = to_relocatable_path(p)
        self.assertTrue(rel.startswith("%ArenaPath%/"))
        self.assertEqual(Path(resolve_relocatable_path(rel)), p.resolve())

    def test_option_and_info_parsers(self) -> None:
        opt = parse_uci_option_line(
            "option name Rules type combo default project var project var invincible2"
        )
        self.assertIsNotNone(opt)
        assert opt is not None
        self.assertEqual(opt.name, "Rules")
        self.assertEqual(opt.opt_type, "combo")
        self.assertEqual(opt.default, "project")
        self.assertEqual(opt.var_values, ["project", "invincible2"])

        info = parse_info_line(
            "info depth 14 seldepth 21 multipv 2 score cp -45 nodes 123456 nps 2469120 time 50 pv 25-22 6-10",
            engine_id="freed",
            slot="engine1",
        )
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.depth, 14)
        self.assertEqual(info.seldepth, 21)
        self.assertEqual(info.multipv, 2)
        self.assertEqual(info.score_cp, -45)
        self.assertEqual(info.nodes, 123456)
        self.assertEqual(info.pv_moves, ["25-22", "6-10"])

        fen = state_to_tci_fen(initial_state())
        self.assertTrue(fen.startswith("W:W25,26,27,28,29,30,31,32:B1,2,3,4,5,6,7,8"))


class TestMockDriversAndTournament(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.uci_script = self.tmp_dir / "mock_uci.py"
        self.tci_script = self.tmp_dir / "mock_tci.py"
        self.adapter_script = self.tmp_dir / "mock_adapter.py"
        self.uci_script.write_text(MOCK_UCI_SCRIPT.format(repo_root=str(REPO_ROOT)), encoding="utf-8")
        self.tci_script.write_text(MOCK_TCI_SCRIPT.format(repo_root=str(REPO_ROOT)), encoding="utf-8")
        self.adapter_script.write_text(MOCK_ADAPTER_SCRIPT.format(repo_root=str(REPO_ROOT)), encoding="utf-8")

        self.store = ConfigStore(self.tmp_dir / "data")
        self.mgr = EngineManager(self.store)
        self.mgr.register_engine(
            EngineConfig(
                id="mock-uci-1",
                name="MockUCI-First",
                protocol="uci",
                command=[sys.executable, "-B", str(self.uci_script), "11", "first"],
                options={"Threads": 1, "Hash": 32},
            )
        )
        self.mgr.register_engine(
            EngineConfig(
                id="mock-uci-2",
                name="MockUCI-Random",
                protocol="uci",
                command=[sys.executable, "-B", str(self.uci_script), "22", "random"],
                options={"Threads": 1, "Hash": 32},
            )
        )
        self.mgr.register_engine(
            EngineConfig(
                id="mock-tci",
                name="MockTCI",
                protocol="tci",
                command=[sys.executable, "-B", str(self.tci_script)],
                options={"Hash": 32},
            )
        )
        self.mgr.register_engine(
            EngineConfig(
                id="mock-adapter",
                name="MockAdapter",
                protocol="adapter",
                adapter_path=str(self.adapter_script),
                adapter_kwargs={"pick": "last"},
            )
        )

    def tearDown(self) -> None:
        self.mgr.close()
        self._tmp.cleanup()

    def test_all_three_protocols_probe_and_verify(self) -> None:
        for eid in ("mock-uci-1", "mock-tci", "mock-adapter"):
            res = self.mgr.probe_and_verify(eid, movetime_ms=30)
            self.assertTrue(res["verified"], f"{eid} failed verify: {res}")
            self.assertEqual(len(res["checks"]), 3)
            self.assertTrue(all(c["passed"] for c in res["checks"]))

        cfg = self.mgr.get_engine("mock-uci-1")
        assert cfg is not None
        self.assertTrue(cfg.verified)
        self.assertGreaterEqual(len(cfg.discovered_options), 3)

    def test_multi_slot_analysis_debug_and_speedtest(self) -> None:
        debug_lines: list[dict] = []
        self.mgr.add_debug_listener(debug_lines.append)

        self.mgr.load_slot("engine1", "mock-uci-1")
        self.mgr.load_slot("engine2", "mock-tci")
        self.mgr.load_slot("slot3", "mock-adapter")
        self.assertEqual(len(self.mgr.slot_status()), 3)

        infos: list[EngineInfo] = []
        st = initial_state()
        self.mgr.start_analysis("engine1", st, [], on_info=infos.append)
        self.mgr.start_analysis("engine2", st, [], on_info=infos.append)
        deadline = time.perf_counter() + 3.0
        while len(infos) < 2 and time.perf_counter() < deadline:
            time.sleep(0.05)
        self.mgr.stop_analysis()
        self.assertGreaterEqual(len(infos), 2)
        self.assertGreater(len(debug_lines), 4)

        # Verify raw console command
        self.mgr.send_raw("engine1", "isready")
        self.assertGreater(len(self.mgr.debug_log("engine1")), 0)

        # Verify SpeedTest ("FreedMark") exact perft(5) == 26592
        bench = self.mgr.run_speedtest("mock-uci-1", movetime_ms=100)
        self.assertTrue(bench["core_perft_exact"])
        self.assertEqual(bench["core_perft_nodes"], 26592)
        self.assertIsNotNone(bench["engine"])
        self.assertGreater(bench["engine"]["nodes"], 0)

    def test_analysis_py_interop_with_uci_driver(self) -> None:
        drv = self.mgr.spawn_driver("mock-uci-1")
        try:
            drv.start()
            game = build_pdn_game(["25-22", "6-10", "22-18", "10-14"], result="*")
            review = annotate_game(game, drv, movetime_ms=25)
            self.assertEqual(len(review.plies), 4)
            self.assertIn("25-22", review.to_pdn())
        finally:
            drv.close()

    def test_concurrent_gauntlet_exports_and_resume(self) -> None:
        tstore = TournamentStore(self.tmp_dir / "tournaments")
        events: list[dict] = []
        runner = TournamentRunner(self.mgr, tstore, on_event=events.append)
        try:
            created = runner.create_tournament(
                TournamentSpec(
                    title="Mock 2W Gauntlet",
                    format="gauntlet",
                    engine_ids=["mock-uci-1", "mock-tci", "mock-adapter"],
                    anchor_engine_id="mock-uci-1",
                    pairs_per_matchup=1,
                    workers=2,
                    rules_profile="project",
                    time_control=TimeControl(mode="movetime", movetime_ms=20),
                    adjudication=AdjudicationConfig(max_plies=80),
                )
            )
            tid = created["meta"]["id"]
            runner.start(tid)
            done = runner.wait_until_done(timeout=30.0)
            self.assertIsNotNone(done)
            assert done is not None
            self.assertEqual(done["meta"]["status"], "completed")
            self.assertEqual(done["summary"]["completed_games"], 4)
            self.assertEqual(done["summary"]["total_games"], 4)

            # Verify exported .pgn, .md, .html, .csv
            for ext in ("pgn", "md", "html", "csv"):
                fname, content = runner.get_export_content(tid, ext)
                self.assertTrue(fname.endswith(f".{ext}"))
                self.assertGreater(len(content), 20)
            _, pgn_text = runner.get_export_content(tid, "pgn")
            parsed_games = parse_pdn_games(pgn_text)
            self.assertEqual(len(parsed_games), 4)

            # Verify crash-safe resume: drop last 2 games from games.jsonl and re-start!
            games = tstore.load_games(tid)
            gp = tstore.tournament_dir(tid) / "games.jsonl"
            import json
            gp.write_text(
                "\n".join(json.dumps(g) for g in games[:2]) + "\n", encoding="utf-8"
            )
            tstore.update_meta(tid, status="paused")
            runner.resume(tid)
            resumed = runner.wait_until_done(timeout=30.0)
            assert resumed is not None
            self.assertEqual(resumed["meta"]["status"], "completed")
            self.assertEqual(resumed["summary"]["completed_games"], 4)
        finally:
            runner.close()

    def test_sprt_and_fischer_match(self) -> None:
        tstore = TournamentStore(self.tmp_dir / "tournaments_sprt")
        runner = TournamentRunner(self.mgr, tstore)
        try:
            created = runner.create_tournament(
                TournamentSpec(
                    title="Mock SPRT Fischer",
                    format="sprt",
                    engine_ids=["mock-uci-1", "mock-uci-2"],
                    anchor_engine_id="mock-uci-1",
                    pairs_per_matchup=2,
                    workers=2,
                    rules_profile="tca2025",
                    time_control=TimeControl(
                        mode="fischer", btime_ms=5000, wtime_ms=5000, binc_ms=50, winc_ms=50
                    ),
                    adjudication=AdjudicationConfig(max_plies=60),
                    sprt=SprtConfig(elo0=0.0, elo1=10.0),
                )
            )
            tid = created["meta"]["id"]
            runner.start(tid)
            done = runner.wait_until_done(timeout=30.0)
            assert done is not None
            self.assertEqual(done["meta"]["status"], "completed")
            self.assertEqual(done["summary"]["completed_games"], 4)
            self.assertIsNotNone(done["summary"]["sprt"])
            self.assertIn(done["summary"]["sprt"]["decision"], ("PASS", "FAIL", "CONTINUE"))
        finally:
            runner.close()


class TestLocalEngineIntegration(unittest.TestCase):
    """Live verification against local Freed V2 UCI + MakHosFish TCI when present."""

    def test_discover_and_verify_real_engines(self) -> None:
        detected = discover_local_engines()
        by_id = {e.id: e for e in detected}
        if "freed-v2-b9-td2" not in by_id and "makhosfish-e2" not in by_id:
            self.skipTest("No local Freed V2 or MakHosFish binaries found on this machine")

        with tempfile.TemporaryDirectory() as td:
            mgr = EngineManager(ConfigStore(td))
            try:
                mgr.auto_discover(save=True)
                if "makhosfish-e2" in by_id:
                    res_mhf = mgr.probe_and_verify("makhosfish-e2", movetime_ms=50)
                    self.assertTrue(res_mhf["verified"], f"MakHosFish verify failed: {res_mhf}")
                if "freed-v2-b9-td2" in by_id:
                    res_freed = mgr.probe_and_verify("freed-v2-b9-td2", movetime_ms=50)
                    self.assertTrue(res_freed["verified"], f"Freed verify failed: {res_freed}")
                    # Verify streaming analyze_infinite on Freed UCI
                    drv = mgr.load_slot("engine1", "freed-v2-b9-td2")
                    infos: list[EngineInfo] = []
                    drv.analyze_infinite(initial_state(), [], on_info=infos.append)
                    deadline = time.perf_counter() + 5.0
                    while not infos and time.perf_counter() < deadline:
                        time.sleep(0.05)
                    drv.stop_search()
                    self.assertGreaterEqual(len(infos), 1)
                    self.assertGreater(infos[0].depth, 0)
            finally:
                mgr.close()


class TestBackendHardening(unittest.TestCase):
    """Regression tests for StdoutLineReader and thread-safe stop_search()."""

    def test_stdout_line_reader_timeout_preserves_order(self) -> None:
        import queue
        import threading
        from makhos_arena.engines.base import EngineTimeoutError, StdoutLineReader

        class _DelayedStream:
            def __init__(self) -> None:
                self._items: queue.Queue[str] = queue.Queue()

            def push(self, line: str) -> None:
                self._items.put(line)

            def readline(self) -> str:
                return self._items.get()

        stream = _DelayedStream()
        reader = StdoutLineReader(stream, name="test-reader")
        try:
            threads_before = threading.active_count()
            with self.assertRaises(EngineTimeoutError):
                reader.readline(0.05)
            stream.push("line-1\n")
            stream.push("line-2\n")
            stream.push("")
            self.assertEqual(reader.readline(1.0), "line-1\n")
            self.assertEqual(reader.readline(1.0), "line-2\n")
            self.assertEqual(reader.readline(1.0), "")
            self.assertLessEqual(threading.active_count(), threads_before)
        finally:
            reader.close()

    def test_uci_stop_search_interrupts_active_go(self) -> None:
        import threading

        with tempfile.TemporaryDirectory(prefix="makhos_stop_test_") as td:
            script = Path(td) / "slow_uci.py"
            script.write_text(
                textwrap.dedent(
                    """
                    import sys, threading
                    stop_evt = threading.Event()
                    def reader():
                        for raw in sys.stdin:
                            cmd = raw.strip()
                            if cmd == "uci":
                                print("id name SlowMock", flush=True)
                                print("uciok", flush=True)
                            elif cmd == "isready":
                                print("readyok", flush=True)
                            elif cmd.startswith("go "):
                                stop_evt.clear()
                                def _search():
                                    stop_evt.wait(timeout=15.0)
                                    print("info depth 5 score cp 0 nodes 100 nps 1000 time 100 pv 25-22", flush=True)
                                    print("bestmove 25-22", flush=True)
                                threading.Thread(target=_search, daemon=True).start()
                            elif cmd == "stop":
                                stop_evt.set()
                            elif cmd == "quit":
                                stop_evt.set()
                                return
                    reader()
                    """
                ),
                encoding="utf-8",
            )
            cfg = EngineConfig(
                id="slow-mock",
                name="SlowMock",
                protocol="uci",
                command=[sys.executable, "-B", str(script)],
                working_dir=td,
            )
            drv = UciDriver(cfg)
            result_box: list[object] = []
            err_box: list[BaseException] = []
            try:
                drv.start()

                def _run_go() -> None:
                    try:
                        result_box.append(
                            drv.go(initial_state(), [], TimeControl(mode="movetime", movetime_ms=15000))
                        )
                    except BaseException as exc:
                        err_box.append(exc)

                t0 = time.perf_counter()
                worker = threading.Thread(target=_run_go, daemon=True)
                worker.start()
                deadline = time.perf_counter() + 2.0
                while not drv._searching.is_set() and time.perf_counter() < deadline:
                    time.sleep(0.01)
                time.sleep(0.1)
                drv.stop_search()
                worker.join(timeout=2.0)
                elapsed = time.perf_counter() - t0

                self.assertFalse(worker.is_alive(), "go() did not stop promptly on stop_search()")
                self.assertEqual(err_box, [])
                self.assertEqual(len(result_box), 1)
                self.assertLess(elapsed, 2.0)
                self.assertEqual(result_box[0].move.notation, "25-22")
            finally:
                drv.close()


class TestPhase2EnginesAndTournamentRegressions(unittest.TestCase):
    def test_adapter_infinite_self_stop_timeout_and_non_mutating_set_option(self) -> None:
        import threading
        from makhos_arena.engines.base import EngineTimeoutError

        with tempfile.TemporaryDirectory(prefix="makhos_adapter_reg_") as td:
            root = Path(td)
            ad_script = root / "reg_adapter.py"
            ad_script.write_text(
                textwrap.dedent(
                    f"""
                    import sys, time
                    sys.path.insert(0, {str(REPO_ROOT)!r})
                    from makhos_arena.core import legal_moves

                    class RegAdapter:
                        def __init__(self, delay_sec=0.0, tag="orig"):
                            self.delay_sec = float(delay_sec)
                            self.tag = tag
                            self.last_stats = {{}}

                        @property
                        def name(self):
                            return f"RegAdapter-{{self.tag}}"

                        def metadata(self):
                            return {{"id": "spoofed-id", "engine_id": "spoofed-eid", "custom": "kept"}}

                        def start_game(self, opening_moves):
                            pass

                        def choose_move(self, state, movetime_ms, history):
                            if self.delay_sec > 0:
                                time.sleep(self.delay_sec)
                            self.last_stats = {{"sims": 10, "chosen_q": 0.05}}
                            return legal_moves(state)[0]

                        def close(self):
                            pass

                    def create_adapter(**kwargs):
                        return RegAdapter(**kwargs)
                    """
                ),
                encoding="utf-8",
            )

            # 1. analyze_infinite stop_search called from on_info callback (same thread) must NOT self-join error
            cfg = EngineConfig(
                id="reg-adapter-1",
                name="RegAdapter",
                protocol="adapter",
                adapter_path=str(ad_script),
                adapter_kwargs={"delay_sec": 0.01, "tag": "orig"},
            )
            drv = AdapterDriver(cfg)
            cb_done = threading.Event()
            cb_err: list[BaseException] = []
            try:
                drv.start()
                meta = drv.metadata()
                self.assertEqual(meta["id"], "reg-adapter-1")
                self.assertEqual(meta["engine_id"], "reg-adapter-1")
                self.assertEqual(meta["custom"], "kept")

                # set_option must NOT mutate shared EngineConfig.adapter_kwargs
                drv.set_option("tag", "mutated")
                self.assertEqual(cfg.adapter_kwargs["tag"], "orig")

                def _on_info(_info: EngineInfo) -> None:
                    try:
                        drv.stop_search()
                    except BaseException as exc:
                        cb_err.append(exc)
                    finally:
                        cb_done.set()

                drv.analyze_infinite(initial_state(), [], on_info=_on_info)
                self.assertTrue(cb_done.wait(timeout=3.0), "Adapter analyze_infinite callback never fired")
                self.assertEqual(cb_err, [])
                drv.stop_search()
            finally:
                drv.close()

            # 2. Hard timeout raises EngineTimeoutError promptly (hard_timeout_ms floors at 2.0s)
            slow_cfg = EngineConfig(
                id="reg-adapter-slow",
                name="RegAdapterSlow",
                protocol="adapter",
                adapter_path=str(ad_script),
                adapter_kwargs={"delay_sec": 3.5, "tag": "slow"},
            )
            slow_drv = AdapterDriver(slow_cfg)
            try:
                slow_drv.start()
                t0 = time.perf_counter()
                with self.assertRaises(EngineTimeoutError):
                    slow_drv.go(
                        initial_state(),
                        [],
                        TimeControl(mode="movetime", movetime_ms=50, hard_timeout_ms=2000),
                    )
                self.assertLess(time.perf_counter() - t0, 3.0)
            finally:
                slow_drv.close()

    def test_uci_multipv_wdl_send_raw_seq_start_state_and_nps_scaling(self) -> None:
        with tempfile.TemporaryDirectory(prefix="makhos_uci_reg_") as td:
            root = Path(td)
            stdin_log = root / "stdin.log"
            script = root / "reg_uci.py"
            script.write_text(
                textwrap.dedent(
                    f"""
                    import sys, threading, time
                    sys.path.insert(0, {str(REPO_ROOT)!r})
                    from makhos_arena.core import apply_move, initial_state, legal_moves, parse_position

                    LOG = {str(stdin_log)!r}
                    state = initial_state()
                    stop_ev = threading.Event()
                    emit_smp = len(sys.argv) > 1 and sys.argv[1] == "smp"

                    def send(s):
                        sys.stdout.write(s + "\\n")
                        sys.stdout.flush()

                    for raw in sys.stdin:
                        line = raw.strip()
                        if not line:
                            continue
                        with open(LOG, "a", encoding="utf-8") as f:
                            f.write(line + "\\n")
                        toks = line.split()
                        cmd = toks[0]
                        if cmd == "uci":
                            send("id name SmpMock" if emit_smp else "id name Freed MockPython")
                            send("option name Threads type spin default 4 min 1 max 16")
                            send("option name MultiPV type spin default 2 min 1 max 5")
                            send("uciok")
                        elif cmd == "isready":
                            send("readyok")
                        elif cmd == "pingraw":
                            send("pongraw ok")
                        elif cmd == "position":
                            if len(toks) >= 2 and toks[1] == "startpos":
                                state = initial_state()
                                rest = toks[2:]
                            elif len(toks) >= 3 and toks[1] == "fen":
                                state = parse_position(toks[2])
                                rest = toks[3:]
                            else:
                                rest = []
                            if rest and rest[0] == "moves":
                                for mtxt in rest[1:]:
                                    mv = next(m for m in legal_moves(state) if m.notation == mtxt)
                                    state = apply_move(state, mv, validate=False)
                        elif cmd == "go":
                            ms = legal_moves(state)
                            mv0 = ms[0].notation
                            mv1 = ms[-1].notation
                            if "infinite" in toks:
                                stop_ev.clear()
                                def _inf():
                                    send(f"info depth 8 multipv 1 score cp 35 wdl 600 350 50 nodes 10000 nps 100000 time 100 pv {{mv0}}")
                                    send("info depth 8 multipv 1 wdl 650 300 50")
                                    if emit_smp:
                                        send("info string smp_stats agg_nodes 40000 leader_nodes 10000 depth 8 time 100")
                                    stop_ev.wait(timeout=5.0)
                                    send(f"bestmove {{mv0}}")
                                threading.Thread(target=_inf, daemon=True).start()
                            else:
                                send(f"info depth 6 multipv 1 score cp 42 nodes 5000 nps 50000 time 100 pv {{mv0}}")
                                send(f"info depth 6 multipv 2 score cp -99 nodes 5000 nps 50000 time 100 pv {{mv1}}")
                                send(f"bestmove {{mv0}}")
                        elif cmd == "stop":
                            stop_ev.set()
                        elif cmd == "quit":
                            stop_ev.set()
                            break
                    """
                ),
                encoding="utf-8",
            )

            cfg = EngineConfig(
                id="freed-py-mock",
                name="Freed MockPython",
                protocol="uci",
                command=[sys.executable, "-B", str(script)],
                options={"Threads": 4, "MultiPV": 2},
            )
            drv = UciDriver(cfg)
            try:
                drv.start()
                # Python wrapper with "Freed" in name must NOT enable 4x leader-only fake inflation
                self.assertFalse(drv._leader_only_live_info)
                meta = drv.metadata()
                self.assertEqual(meta["id"], "freed-py-mock")
                self.assertEqual(meta["engine_id"], "freed-py-mock")

                # go() resets MultiPV=1, selects multipv==1 info (cp=42, NOT -99), and honors custom start_state
                custom_start = State(board=initial_state().board, turn=BLACK)
                # Use a distinct custom start FEN so `position fen ... moves ...` is emitted
                from makhos_arena.core import parse_position
                custom_start = parse_position("B:BM25,26:RM6,7")
                m1 = next(m for m in legal_moves(custom_start) if m.notation == "25-22")
                st_after = apply_move(custom_start, m1, validate=False)
                sr = drv.go(
                    st_after,
                    [m1],
                    TimeControl(mode="movetime", movetime_ms=100),
                    start_state=custom_start,
                )
                self.assertEqual(sr.info.multipv, 1)
                self.assertEqual(sr.info.score_cp, 42)
                self.assertEqual(sr.info.nps, 50000)  # no 4x fake inflation

                log_text = stdin_log.read_text(encoding="utf-8")
                self.assertIn("setoption name MultiPV value 1", log_text)
                self.assertIn("position fen B:BM25,26:RM6,7 moves 25-22", log_text)

                # send_raw drains immediate response and debug entries have strictly monotonic seq
                drv.send_raw("pingraw")
                entries = drv.debug_log(limit=500)
                seqs = [e["seq"] for e in entries]
                self.assertEqual(seqs, sorted(seqs))
                self.assertEqual(len(seqs), len(set(seqs)))
                self.assertTrue(any("pongraw ok" in e["line"] for e in entries))
            finally:
                drv.close()

            # WDL-only update preservation + smp_stats auto-detect enabling leader scaling
            cfg_smp = EngineConfig(
                id="smp-mock",
                name="SmpMock",
                protocol="uci",
                command=[sys.executable, "-B", str(script), "smp"],
                options={"Threads": 4},
            )
            drv2 = UciDriver(cfg_smp)
            infos: list[EngineInfo] = []
            try:
                drv2.start()
                self.assertFalse(drv2._leader_only_live_info)
                drv2.analyze_infinite(initial_state(), [], on_info=infos.append)
                deadline = time.perf_counter() + 3.0
                while len(infos) < 2 and time.perf_counter() < deadline:
                    time.sleep(0.02)
                drv2.stop_search()
                self.assertTrue(any(i.wdl == "650 300 50" for i in infos), f"WDL update lost: {infos}")
                self.assertTrue(drv2._leader_only_live_info, "smp_stats should auto-enable leader scaling")
            finally:
                drv2.close()

    def test_engine_manager_replace_options_auto_slug_and_failed_load_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="makhos_mgr_reg_") as td:
            mgr = EngineManager(ConfigStore(td))
            try:
                e1 = mgr.register_engine(
                    {"name": "Same Name", "protocol": "uci", "command": [sys.executable, "-V"], "options": {"Hash": 64, "Threads": 2}}
                )
                e2 = mgr.register_engine(
                    {"name": "Same Name", "protocol": "uci", "command": [sys.executable, "-V"]}
                )
                self.assertNotEqual(e1.id, e2.id)
                self.assertTrue(e2.id.endswith("-2"))

                # Default update merges options; replace_options=True replaces them
                merged = mgr.update_engine(e1.id, {"options": {"Hash": 128}})
                self.assertEqual(merged.options, {"Hash": 128, "Threads": 2})

                replaced = mgr.update_engine(e1.id, {"options": {"Hash": 256}}, replace_options=True)
                self.assertEqual(replaced.options, {"Hash": 256})

                # Failed load_slot must not leak slot or _loading_slots entry
                bad = mgr.register_engine(
                    {"id": "broken-eng", "name": "Broken", "protocol": "uci", "command": ["nonexistent_binary_xyz_999"]}
                )
                with self.assertRaises(Exception):
                    mgr.load_slot("engine1", bad.id)
                self.assertIsNone(mgr.get_slot("engine1"))
                self.assertNotIn("engine1", mgr._loading_slots)
            finally:
                mgr.close()

    def test_tournament_stop_tid_fischer_flag_black_adjudication_and_sprt_validation(self) -> None:
        # SprtConfig validation
        for bad in (
            {"alpha": 0.0},
            {"beta": 1.0},
            {"elo0": 10.0, "elo1": 5.0},
        ):
            with self.assertRaises(ValueError):
                SprtConfig(**bad)

        with tempfile.TemporaryDirectory(prefix="makhos_tourn_reg_") as td:
            root = Path(td)
            # Slow mock for stop(tid) + Fischer flag-before-increment test
            slow_uci = root / "tourn_uci.py"
            slow_uci.write_text(
                textwrap.dedent(
                    f"""
                    import sys, threading, time
                    sys.path.insert(0, {str(REPO_ROOT)!r})
                    from makhos_arena.core import apply_move, initial_state, legal_moves, parse_position

                    mode = sys.argv[1] if len(sys.argv) > 1 else "slow"
                    state = initial_state()
                    stop_ev = threading.Event()
                    ply_seen = 0

                    def send(s):
                        sys.stdout.write(s + "\\n")
                        sys.stdout.flush()

                    for raw in sys.stdin:
                        line = raw.strip()
                        if not line:
                            continue
                        toks = line.split()
                        cmd = toks[0]
                        if cmd == "uci":
                            send("id name TournMock-" + mode)
                            send("uciok")
                        elif cmd == "isready":
                            send("readyok")
                        elif cmd == "ucinewgame":
                            state = initial_state()
                            ply_seen = 0
                        elif cmd == "position":
                            if len(toks) >= 2 and toks[1] == "startpos":
                                state = initial_state()
                                rest = toks[2:]
                            elif len(toks) >= 3 and toks[1] == "fen":
                                state = parse_position(toks[2])
                                rest = toks[3:]
                            else:
                                rest = []
                            if rest and rest[0] == "moves":
                                for mtxt in rest[1:]:
                                    mv = next(m for m in legal_moves(state) if m.notation == mtxt)
                                    state = apply_move(state, mv, validate=False)
                        elif cmd == "go":
                            ms = legal_moves(state)
                            if not ms:
                                send("bestmove (none)")
                                continue
                            mv = ms[0]
                            ply_seen += 1
                            if mode == "slow":
                                stop_ev.clear()
                                def _w(m=mv):
                                    stop_ev.wait(timeout=10.0)
                                    send(f"info depth 2 score cp 0 nodes 10 nps 100 time 10 pv {{m.notation}}")
                                    send(f"bestmove {{m.notation}}")
                                threading.Thread(target=_w, daemon=True).start()
                            elif mode == "flag":
                                time.sleep(0.18)
                                send(f"info depth 2 score cp 0 nodes 10 nps 100 time 180 pv {{mv.notation}}")
                                send(f"bestmove {{mv.notation}}")
                            elif mode == "resign_black_loses":
                                # Emit score from side-to-move perspective: BLACK(2) sees -900, RED(1) sees +900 -> always Black=-900
                                cp = -900 if state.turn == 2 else 900
                                send(f"info depth 6 score cp {{cp}} nodes 100 nps 1000 time 5 pv {{mv.notation}}")
                                send(f"bestmove {{mv.notation}}")
                            elif mode == "draw_none_reset":
                                # Alternate None score (no score token) every 2nd ply so draw_streak=3 never triggers!
                                if ply_seen % 2 == 0:
                                    send(f"info depth 6 nodes 100 nps 1000 time 5 pv {{mv.notation}}")
                                else:
                                    send(f"info depth 6 score cp 0 nodes 100 nps 1000 time 5 pv {{mv.notation}}")
                                send(f"bestmove {{mv.notation}}")
                        elif cmd == "stop":
                            stop_ev.set()
                        elif cmd == "quit":
                            stop_ev.set()
                            break
                    """
                ),
                encoding="utf-8",
            )

            mgr = EngineManager(ConfigStore(root / "data"))
            for mode in ("slow", "flag", "resign_black_loses", "draw_none_reset"):
                for side_suffix in ("a", "b"):
                    mgr.register_engine(
                        EngineConfig(
                            id=f"tm-{mode}-{side_suffix}",
                            name=f"TM-{mode}-{side_suffix}",
                            protocol="uci",
                            command=[sys.executable, "-B", str(slow_uci), mode],
                        )
                    )
            tstore = TournamentStore(root / "tournaments")
            events: list[dict] = []
            runner = TournamentRunner(mgr, tstore, on_event=events.append)
            try:
                # 1. stop(tid=wrong) is a no-op; stop(tid=real) interrupts active slow search promptly
                created = runner.create_tournament(
                    TournamentSpec(
                        title="Stop Test",
                        format="match",
                        engine_ids=["tm-slow-a", "tm-slow-b"],
                        pairs_per_matchup=1,
                        workers=1,
                        time_control=TimeControl(mode="movetime", movetime_ms=10000),
                    )
                )
                tid_slow = created["meta"]["id"]
                runner.start(tid_slow)
                time.sleep(0.35)
                runner.stop(tid="wrong-tid-xyz", wait_sec=1.0)
                self.assertTrue(runner.is_running())
                t0 = time.perf_counter()
                runner.stop(tid=tid_slow, wait_sec=5.0)
                self.assertLess(time.perf_counter() - t0, 4.0)
                self.assertFalse(runner.is_running())

                # 2. Fischer flag-before-increment: btime=100ms, binc=5000ms, move takes 180ms -> MUST forfeit (0-1)
                c_flag = runner.create_tournament(
                    TournamentSpec(
                        title="Fischer Flag",
                        format="match",
                        engine_ids=["tm-flag-a", "tm-flag-b"],
                        pairs_per_matchup=1,
                        workers=1,
                        opening_plies=2,
                        time_control=TimeControl(
                            mode="fischer", btime_ms=100, wtime_ms=5000, binc_ms=5000, winc_ms=5000, movestogo=2, move_overhead_ms=0
                        ),
                        adjudication=AdjudicationConfig(max_plies=10),
                    )
                )
                tid_flag = c_flag["meta"]["id"]
                runner.start(tid_flag)
                done_flag = runner.wait_until_done(timeout=15.0)
                assert done_flag is not None
                g_flag = tstore.load_games(tid_flag)
                self.assertEqual(g_flag[0]["termination"], "black_time_forfeit")
                self.assertEqual(g_flag[0]["result"], "0-1")

                # 3. Black-perspective resign adjudication + tournament_live_move `live_game` + recent_games `index`/`round`
                events.clear()
                c_res = runner.create_tournament(
                    TournamentSpec(
                        title="Resign Sym",
                        format="match",
                        engine_ids=["tm-resign_black_loses-a", "tm-resign_black_loses-b"],
                        pairs_per_matchup=1,
                        workers=1,
                        time_control=TimeControl(mode="movetime", movetime_ms=20),
                        adjudication=AdjudicationConfig(resign_enabled=True, resign_cp=500, resign_plies=3, max_plies=30),
                    )
                )
                tid_res = c_res["meta"]["id"]
                runner.start(tid_res)
                done_res = runner.wait_until_done(timeout=15.0)
                assert done_res is not None
                g_res = tstore.load_games(tid_res)
                self.assertTrue(all(g["termination"] == "adjudication_resign" and g["result"] == "0-1" for g in g_res))
                self.assertTrue(all("index" in g and "round" in g for g in done_res["recent_games"]))
                live_evs = [e for e in events if e.get("type") == "tournament_live_move"]
                self.assertTrue(live_evs and all("live_game" in e for e in live_evs))

                # 4. draw_streak resets when score is None -> hits max_plies instead of adjudication_draw
                c_draw = runner.create_tournament(
                    TournamentSpec(
                        title="Draw None Reset",
                        format="match",
                        engine_ids=["tm-draw_none_reset-a", "tm-draw_none_reset-b"],
                        pairs_per_matchup=1,
                        workers=1,
                        time_control=TimeControl(mode="movetime", movetime_ms=20),
                        adjudication=AdjudicationConfig(draw_enabled=True, draw_min_ply=0, draw_cp=20, draw_plies=3, max_plies=10),
                    )
                )
                tid_draw = c_draw["meta"]["id"]
                runner.start(tid_draw)
                done_draw = runner.wait_until_done(timeout=15.0)
                assert done_draw is not None
                g_draw = tstore.load_games(tid_draw)
                self.assertTrue(all(g["termination"] == "max_plies" for g in g_draw))
            finally:
                runner.close()
                mgr.close()


if __name__ == "__main__":
    unittest.main()
