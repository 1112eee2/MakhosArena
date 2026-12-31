"""Headless offscreen Qt6 GUI test suite for MakhosArena Native Desktop App."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

# Must be set before importing PySide6/QApplication so tests run cleanly headless
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMenu

from makhos_arena import desktop
from makhos_arena.core import format_position, initial_state
from makhos_arena.gui.bridge import ArenaController
from makhos_arena.gui.dialogs import (
    AboutDialog,
    AppearanceDialog,
    AutoAnalysisDialog,
    DebugLogDialog,
    EngineManagerDialog,
    EngineOptionsDialog,
    GameDataDialog,
    LevelsDialog,
    PdnBrowserDialog,
    SetupPositionDialog,
    TournamentDialog,
    VariationBoardDialog,
)
from makhos_arena.gui.main_window import ArenaMainWindow


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["makhos-arena-test"])
    assert isinstance(app, QApplication)
    return app


def _collect_menu_texts(menu: QMenu) -> list[str]:
    texts: list[str] = []
    for act in menu.actions():
        if act.isSeparator():
            continue
        t = act.text().replace("&", "").strip()
        if t:
            texts.append(t)
        sub = act.menu()
        if sub is not None:
            texts.extend(_collect_menu_texts(sub))
    return texts


class TestNativeQtArenaGUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="makhos_qt_test_")
        self.data_dir = Path(self._tmp.name)
        self.controller = ArenaController(data_dir=self.data_dir)
        self.win = ArenaMainWindow(controller=self.controller, width=1280, height=800)
        self.win.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        try:
            self.win.close()
            self.app.processEvents()
        finally:
            self.controller.shutdown()
            self._tmp.cleanup()

    def test_startup_themes_languages_and_layout_swaps(self) -> None:
        # Native OS menu bar with all Arena top-level menus
        menus = [a.text().replace("&", "").strip() for a in self.win.menuBar().actions()]
        self.assertGreaterEqual(len(menus), 10)

        # Theme switching across all 3 Arena themes
        for theme in ("arena_warm", "arena_blue", "obsidian"):
            self.controller.update_settings({"theme": theme})
            self.app.processEvents()
            self.assertEqual(self.controller.settings.theme, theme)
            self.assertEqual(self.win._theme.name, theme)

        # Language switching TH <-> EN
        for lang in ("en", "th", "en"):
            self.controller.update_settings({"language": lang})
            self.app.processEvents()
            self.assertEqual(self.controller.settings.language, lang)

        # Layout swaps: Board Left/Right, Clocks Top/Bottom, Analysis Top/Bottom, 2-col, Toolbar Left/Top
        self.controller.update_settings(
            {
                "board_side": "right",
                "clocks_position": "bottom",
                "analysis_position": "top",
                "analysis_columns": 2,
                "toolbar_position": "left",
            }
        )
        self.app.processEvents()
        self.assertIs(self.win.top_h_splitter.widget(1), self.win.board_container)
        self.assertIs(self.win.right_v_splitter.widget(1), self.win.clocks_widget)
        self.assertIs(self.win.main_v_splitter.widget(0), self.win.engine_dock)

        self.controller.update_settings(
            {
                "board_side": "left",
                "clocks_position": "top",
                "analysis_position": "bottom",
                "analysis_columns": 1,
                "toolbar_position": "top",
            }
        )
        self.app.processEvents()
        self.assertIs(self.win.top_h_splitter.widget(0), self.win.board_container)
        self.assertIs(self.win.right_v_splitter.widget(0), self.win.clocks_widget)
        self.assertIs(self.win.main_v_splitter.widget(1), self.win.engine_dock)

    def test_game_moves_annotations_temp_and_live_engine_pv(self) -> None:
        self.controller.play_human_vs_human(reset_game=True)
        self.controller.new_game(rules_profile="project")
        self.controller.make_move_by_notation("25-22")
        self.controller.make_move_by_notation("6-10")
        self.controller.make_move_by_notation("22-18")
        self.app.processEvents()

        payload = self.controller.get_game_payload()
        self.assertEqual(payload["ply"], 3)
        self.assertEqual(self.win.right_workspace.move_table.rowCount(), 2)

        # Annotations: NAG, comment, diagram mark
        self.controller.set_move_nag(1, "!")
        self.controller.set_move_comment(1, "Strong central push")
        self.controller.toggle_diagram_mark(1)
        self.app.processEvents()
        meta0 = self.controller.get_game_payload()["moves"][0]
        self.assertEqual(meta0["nag"], "!")
        self.assertEqual(meta0["comment"], "Strong central push")
        self.assertTrue(meta0["diagram"])

        # Jump & Undo
        self.controller.jump_to_ply(1)
        self.assertEqual(self.controller.session.view_ply, 1)
        self.controller.undo(1)
        self.assertEqual(self.controller.get_game_payload()["ply"], 2)

        # Temp scratchpad
        self.controller.copy_game_to_temp("UnitTest Temp")
        temps = self.controller.list_temp_games()
        self.assertEqual(len(temps), 1)
        self.assertEqual(temps[0]["name"], "UnitTest Temp")

        # Live engine_info_received -> EngineSlotBox PV table populated
        self.controller.engine_info_received.emit(
            {
                "slot": "engine1",
                "slot_num": 1,
                "engine_id": "mock-uci",
                "depth": 16,
                "seldepth": 22,
                "multipv": 1,
                "score_cp": 45,
                "eval_first_mover_cp": 45,
                "score_text": "+0.45",
                "nodes": 250000,
                "nps": 1250000,
                "time_ms": 200,
                "pv": ["26-22", "10-14", "22-18"],
                "pv_first_path": [25, 21],
                "raw_line": "info depth 16 score cp 45 pv 26-22 10-14 22-18",
            }
        )
        self.app.processEvents()
        pv_table = self.win.engine_dock.slot_boxes[1].pv_table
        self.assertGreaterEqual(pv_table.rowCount(), 1)
        self.assertIn("26-22", pv_table.item(0, 5).text())

    def test_all_arena_native_context_menus(self) -> None:
        # Switch to English for predictable action text checks
        self.controller.update_settings({"language": "en"})
        self.app.processEvents()

        captured: list[tuple[str, list[str]]] = []

        class _CapturingMenu(QMenu):
            def exec(self, *args, **kwargs):
                captured.append((self.objectName() or "QMenu", _collect_menu_texts(self)))
                return None

            exec_ = exec

        ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(50, 50))
        with (
            patch("makhos_arena.gui.board_widget.QMenu", _CapturingMenu),
            patch("makhos_arena.gui.clocks_widget.QMenu", _CapturingMenu),
            patch("makhos_arena.gui.movelist_widget.QMenu", _CapturingMenu),
            patch("makhos_arena.gui.engine_dock.QMenu", _CapturingMenu),
            patch("makhos_arena.gui.main_window.QMenu", _CapturingMenu),
        ):
            # 1. Board context menu (BrettPopupMenu)
            self.win.board_container._show_board_context_menu(QPoint(50, 50))
            # 2. Clocks context menu (UhrenPopupMenu)
            self.win.clocks_widget.contextMenuEvent(ev)
            # 3. Move List context menu (ZuglistePopupMenu)
            self.win.right_workspace._show_movelist_context_menu(QPoint(50, 50))
            # 4. Eval Graph context menu (StatistiPopupMenu)
            self.win.right_workspace.eval_graph.contextMenuEvent(ev)
            # 5. Opening / FEN context menu (EroeffPopupMenu)
            self.win.right_workspace._show_eroeff_context_menu(QPoint(50, 50))
            # 6. Engine Output context menu (EnginePopupMenu)
            self.win.engine_dock.slot_boxes[1]._show_engine_context_menu(QPoint(50, 50))
            # 7. Toolbar context menu (ToolbarPopupMenu)
            self.win._show_toolbar_context_menu(QPoint(50, 50))
            # 8. Status Bar context menu (ModusPopupMenu)
            self.win._show_modus_context_menu(QPoint(50, 50))

        self.assertEqual(len(captured), 8)
        expected_snippets = [
            "New Game",          # Board
            "Clock Paused",      # Clocks
            "Fixed 2-Column",    # Move List
            "Permanent",         # Eval Graph
            "Copy FEN",          # Opening/FEN
            "Configure Options...",  # Engine Slot
            "Toolbar",           # Toolbar
            "Infinite",          # Status Bar
        ]
        for idx, (snippet, (_name, items)) in enumerate(zip(expected_snippets, captured)):
            self.assertGreaterEqual(len(items), 3, f"Context menu #{idx} too sparse: {items}")
            joined = " | ".join(items)
            self.assertIn(snippet, joined, f"Missing {snippet!r} in menu #{idx}: {joined}")
            # Strictly ZERO browser context menu leakage
            for forbidden in ("Inspect", "View Page Source", "Reload", "Print..."):
                self.assertNotIn(forbidden, joined)

    def test_all_12_arena_dialogs_instantiate_cleanly(self) -> None:
        start_fen = format_position(initial_state())
        dialogs = [
            EngineManagerDialog(self.controller, parent=self.win, initial_tab=0),
            EngineOptionsDialog(self.controller, 1, parent=self.win),
            TournamentDialog(self.controller, parent=self.win),
            LevelsDialog(self.controller, parent=self.win),
            SetupPositionDialog(self.controller, parent=self.win),
            PdnBrowserDialog(self.controller, parent=self.win, initial_path=None),
            AutoAnalysisDialog(self.controller, parent=self.win),
            DebugLogDialog(self.controller, parent=self.win),
            AppearanceDialog(self.controller, parent=self.win, initial_section=0),
            GameDataDialog(self.controller, parent=self.win),
            VariationBoardDialog(
                self.controller,
                start_fen,
                ["25-22", "6-10"],
                engine_name="MockEngine",
                parent=self.win,
            ),
            AboutDialog(self.controller, parent=self.win),
        ]
        self.assertEqual(len(dialogs), 12)
        for dlg in dialogs:
            dlg.show()
            self.app.processEvents()
            dlg.close()

    def test_desktop_mode_uses_native_qt_and_never_spawns_browser(self) -> None:
        import subprocess
        import sys

        with (
            patch("makhos_arena.gui.main_window.run_qt_app", return_value=0) as mock_qt,
            patch("webbrowser.open") as mock_wb,
            patch("makhos_arena.server.ArenaServer") as mock_srv,
        ):
            rc = desktop.launch_desktop(data_dir=self.data_dir, mode="desktop", width=1280, height=800)
            self.assertEqual(rc, 0)
            mock_qt.assert_called_once_with(data_dir=self.data_dir, width=1280, height=800)
            mock_wb.assert_not_called()
            mock_srv.assert_not_called()

        # Verify in a clean subprocess that desktop mode keeps aiohttp completely unimported
        code = (
            "import sys; from unittest.mock import patch; "
            "from makhos_arena import desktop; "
            "assert 'aiohttp' not in sys.modules; "
            "p = patch('makhos_arena.gui.main_window.run_qt_app', return_value=0); "
            "p.start(); "
            "rc = desktop.launch_desktop(mode='desktop'); "
            "p.stop(); "
            "assert rc == 0; "
            "assert 'aiohttp' not in sys.modules, 'aiohttp was imported in desktop mode!'"
        )
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=str(Path(__file__).resolve().parents[1]),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"desktop aiohttp check failed: {proc.stderr}")

    def test_bundled_engine_discovery_and_play_vs_bot_modes(self) -> None:
        import sys
        import time

        from makhos_arena.config import ConfigStore, EngineConfig, RELOC_TOKEN
        from makhos_arena.presets import discover_bundled_engines

        with tempfile.TemporaryDirectory(prefix="makhos_bundle_test_") as td:
            root = Path(td)
            eng_dir = root / "engines" / "freed-v2"
            eng_dir.mkdir(parents=True)
            exe_name = "freed.exe" if sys.platform == "win32" else "freed"
            (eng_dir / exe_name).write_bytes(b"stub")
            (eng_dir / "model.mknnue").write_bytes(b"stub")

            found = discover_bundled_engines(app_root=root)
            self.assertEqual(len(found), 1)
            cfg = found[0]
            self.assertEqual(cfg.id, "freed-v2")
            self.assertEqual(cfg.working_dir, f"{RELOC_TOKEN}/engines/freed-v2")
            self.assertEqual(cfg.command[0], f"{RELOC_TOKEN}/engines/freed-v2/{exe_name}")
            self.assertIn("--nnue-model", cfg.command)

            # Register a fast mock UCI engine in a fresh data_dir and verify auto-attach + auto-reply
            mock_script = root / "mock_uci.py"
            mock_script.write_text(
                "import sys\n"
                "move_count = 0\n"
                "for raw in sys.stdin:\n"
                "    line = raw.strip()\n"
                "    if line == 'uci':\n"
                "        print('id name MockFreed', flush=True)\n"
                "        print('uciok', flush=True)\n"
                "    elif line == 'isready':\n"
                "        print('readyok', flush=True)\n"
                "    elif line.startswith('position '):\n"
                "        toks = line.split()\n"
                "        move_count = len(toks[toks.index('moves') + 1:]) if 'moves' in toks else 0\n"
                "    elif line.startswith('go '):\n"
                "        mv = '25-22' if move_count == 0 else '6-10'\n"
                "        print(f'info depth 1 score cp 0 nodes 1 nps 1000 time 1 pv {mv}', flush=True)\n"
                "        print(f'bestmove {mv}', flush=True)\n"
                "    elif line == 'quit':\n"
                "        break\n",
                encoding="utf-8",
            )
            d_dir = root / "data"
            store = ConfigStore(data_dir=d_dir)
            store.upsert_engine(
                EngineConfig(
                    id="freed-v2",
                    name="Freed V2 Mock",
                    protocol="uci",
                    command=[sys.executable, "-B", str(mock_script)],
                    working_dir=str(root),
                )
            )
            ctrl = ArenaController(data_dir=d_dir)
            try:
                # Startup auto-attaches Freed V2 as opponent (Human 1st vs Bot 2nd)
                self.assertEqual(ctrl.black_controller, "human")
                self.assertEqual(ctrl.red_controller, "freed-v2")
                self.assertEqual(ctrl.play_mode_info()["mode"], "vs_bot_black")

                # Human makes move 1 -> engine automatically replies!
                ctrl.make_move_by_notation("25-22")
                deadline = time.monotonic() + 8.0
                while ctrl.get_game_payload()["ply"] < 2 and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(ctrl.get_game_payload()["ply"], 2)

                # Switch to Bot Moves 1st (Human plays Red) -> Bot opens automatically!
                ctrl.play_vs_engine(human_side="red", reset_game=True)
                self.assertEqual(ctrl.play_mode_info()["mode"], "vs_bot_red")
                deadline = time.monotonic() + 8.0
                while ctrl.get_game_payload()["ply"] < 1 and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(ctrl.get_game_payload()["ply"], 1)

                # Switch to Human vs Human
                ctrl.play_human_vs_human(reset_game=True)
                self.assertEqual(ctrl.play_mode_info()["mode"], "hvh")
                self.assertEqual(ctrl.black_controller, "human")
                self.assertEqual(ctrl.red_controller, "human")
            finally:
                ctrl.shutdown()

    def test_stale_engine_move_discarded_after_new_game(self) -> None:
        import sys
        import time

        from makhos_arena.config import ConfigStore, EngineConfig

        with tempfile.TemporaryDirectory(prefix="makhos_stale_test_") as td:
            root = Path(td)
            mock_script = root / "delayed_uci.py"
            mock_script.write_text(
                "import sys, time\n"
                "for raw in sys.stdin:\n"
                "    line = raw.strip()\n"
                "    if line == 'uci':\n"
                "        print('id name DelayedMock', flush=True)\n"
                "        print('uciok', flush=True)\n"
                "    elif line == 'isready':\n"
                "        print('readyok', flush=True)\n"
                "    elif line.startswith('go '):\n"
                "        time.sleep(0.45)\n"
                "        print('info depth 2 score cp 0 nodes 10 nps 100 time 450 pv 6-10', flush=True)\n"
                "        print('bestmove 6-10', flush=True)\n"
                "    elif line == 'quit':\n"
                "        break\n",
                encoding="utf-8",
            )
            d_dir = root / "data"
            store = ConfigStore(data_dir=d_dir)
            store.upsert_engine(
                EngineConfig(
                    id="freed-v2",
                    name="DelayedMock",
                    protocol="uci",
                    command=[sys.executable, "-B", str(mock_script)],
                    working_dir=str(root),
                )
            )
            ctrl = ArenaController(data_dir=d_dir)
            try:
                ctrl.make_move_by_notation("25-22")
                self.assertEqual(ctrl.get_game_payload()["ply"], 1)
                time.sleep(0.08)
                ctrl.new_game()
                self.assertEqual(ctrl.get_game_payload()["ply"], 0)

                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(ctrl.get_game_payload()["ply"], 0)
            finally:
                ctrl.shutdown()

    def test_gui_bridge_has_no_server_or_aiohttp_import(self) -> None:
        bridge_src = (Path(__file__).resolve().parents[1] / "makhos_arena" / "gui" / "bridge.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("from ..server import", bridge_src)
        self.assertNotIn("import aiohttp", bridge_src)

    def test_demo_starts_and_stops_cleanly_restoring_controllers(self) -> None:
        import sys
        import time

        from makhos_arena.config import ConfigStore, EngineConfig

        with tempfile.TemporaryDirectory(prefix="makhos_demo_test_") as td:
            root = Path(td)
            mock_script = root / "demo_uci.py"
            mock_script.write_text(
                "import sys, time\n"
                "SEQ = ['25-22', '6-10', '22-18', '10-15', '29-25', '4-8']\n"
                "mc = 0\n"
                "for raw in sys.stdin:\n"
                "    line = raw.strip()\n"
                "    if line == 'uci':\n"
                "        print('id name DemoMock', flush=True)\n"
                "        print('option name Threads type spin default 1 min 1 max 16', flush=True)\n"
                "        print('uciok', flush=True)\n"
                "    elif line == 'isready':\n"
                "        print('readyok', flush=True)\n"
                "    elif line.startswith('position '):\n"
                "        toks = line.split()\n"
                "        mc = len(toks[toks.index('moves') + 1:]) if 'moves' in toks else 0\n"
                "    elif line.startswith('go '):\n"
                "        time.sleep(0.06)\n"
                "        mv = SEQ[mc] if mc < len(SEQ) else '(none)'\n"
                "        if mv != '(none)':\n"
                "            print(f'info depth 3 score cp 10 nodes 100 nps 1000 time 60 pv {mv}', flush=True)\n"
                "        print(f'bestmove {mv}', flush=True)\n"
                "    elif line == 'quit':\n"
                "        break\n",
                encoding="utf-8",
            )
            d_dir = root / "data"
            store = ConfigStore(data_dir=d_dir)
            store.upsert_engine(
                EngineConfig(
                    id="demo-mock",
                    name="DemoMock",
                    protocol="uci",
                    command=[sys.executable, "-B", str(mock_script)],
                    working_dir=str(Path(__file__).resolve().parents[1]),
                )
            )
            ctrl = ArenaController(data_dir=d_dir)
            try:
                self.assertEqual(ctrl.black_controller, "human")
                self.assertEqual(ctrl.red_controller, "demo-mock")

                # Start demo -> both sides become engines and play moves
                ctrl.start_demo()
                self.assertTrue(ctrl.demo_running)
                deadline = time.monotonic() + 8.0
                while ctrl.get_game_payload()["ply"] < 2 and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertGreaterEqual(ctrl.get_game_payload()["ply"], 2)

                # Stop demo -> MUST stop immediately and restore Human vs Bot
                ctrl.stop_demo()
                self.app.processEvents()
                self.assertFalse(ctrl.demo_running)
                self.assertEqual(ctrl.black_controller, "human")
                self.assertEqual(ctrl.red_controller, "demo-mock")

                ply_at_stop = ctrl.get_game_payload()["ply"]
                time.sleep(0.35)
                self.app.processEvents()
                self.assertEqual(
                    ctrl.get_game_payload()["ply"],
                    ply_at_stop,
                    "Engine kept playing moves after stop_demo()!",
                )
            finally:
                ctrl.shutdown()

    def test_threads_live_update_smp_stats_and_no_deadlock_during_analysis(self) -> None:
        import sys
        import time

        from makhos_arena.config import ConfigStore, EngineConfig
        from makhos_arena.engines.base import parse_info_line

        # Verify smp_stats parser computes aggregate nodes & NPS
        smp = parse_info_line("info string smp_stats agg_nodes 12000000 leader_nodes 1000000 depth 32 time 500")
        self.assertIsNotNone(smp)
        self.assertEqual(smp.nodes, 12_000_000)
        self.assertEqual(smp.time_ms, 500)
        self.assertEqual(smp.nps, 24_000_000)

        with tempfile.TemporaryDirectory(prefix="makhos_threads_test_") as td:
            root = Path(td)
            log_file = root / "opts.log"
            mock_script = root / "threads_uci.py"
            mock_script.write_text(
                "import sys, threading, time\n"
                f"LOG = {str(log_file)!r}\n"
                "threads = 1\n"
                "stop_ev = threading.Event()\n"
                "def _search(infinite):\n"
                "    stop_ev.clear()\n"
                "    if infinite:\n"
                "        while not stop_ev.is_set():\n"
                "            print(f'info depth 10 score cp 5 nodes {1000} nps {10000} time 100 pv 25-22', flush=True)\n"
                "            time.sleep(0.05)\n"
                "    else:\n"
                "        time.sleep(0.05)\n"
                "        print(f'info depth 10 score cp 5 nodes {1000} nps {10000} time 100 pv 25-22', flush=True)\n"
                "    print(f'info string smp_stats agg_nodes {threads * 100000} leader_nodes 100000 depth 10 time 100', flush=True)\n"
                "    print('bestmove 25-22', flush=True)\n"
                "for raw in sys.stdin:\n"
                "    line = raw.strip()\n"
                "    if line == 'uci':\n"
                "        print('id name ThreadsMock', flush=True)\n"
                "        print('option name Threads type spin default 1 min 1 max 16', flush=True)\n"
                "        print('option name Hash type spin default 64 min 4 max 1024', flush=True)\n"
                "        print('uciok', flush=True)\n"
                "    elif line.startswith('setoption '):\n"
                "        with open(LOG, 'a', encoding='utf-8') as f:\n"
                "            f.write(line + '\\n')\n"
                "        toks = line.split()\n"
                "        if 'Threads' in toks and 'value' in toks:\n"
                "            threads = int(toks[toks.index('value') + 1])\n"
                "    elif line == 'isready':\n"
                "        print('readyok', flush=True)\n"
                "    elif line == 'go infinite':\n"
                "        threading.Thread(target=_search, args=(True,), daemon=True).start()\n"
                "    elif line.startswith('go '):\n"
                "        _search(False)\n"
                "    elif line == 'stop':\n"
                "        stop_ev.set()\n"
                "    elif line == 'quit':\n"
                "        stop_ev.set()\n"
                "        break\n",
                encoding="utf-8",
            )
            d_dir = root / "data"
            store = ConfigStore(data_dir=d_dir)
            store.upsert_engine(
                EngineConfig(
                    id="threads-mock",
                    name="ThreadsMock",
                    protocol="uci",
                    command=[sys.executable, "-B", str(mock_script)],
                    working_dir=str(root),
                    options={"Threads": 1, "Hash": 64},
                )
            )
            ctrl = ArenaController(data_dir=d_dir)
            try:
                # Start live infinite analysis on Slot 1
                ctrl.start_analysis(1, "threads-mock")
                deadline = time.monotonic() + 6.0
                while ctrl.engine_manager.get_slot("engine1") is None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertIsNotNone(ctrl.engine_manager.get_slot("engine1"))
                time.sleep(0.12)

                # Update per-engine Threads -> 8 WHILE infinite analysis is active (must NOT deadlock!)
                ctrl.update_engine("threads-mock", {"options": {"Threads": 8}})
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    self.app.processEvents()
                    if log_file.is_file() and "setoption name Threads value 8" in log_file.read_text(encoding="utf-8"):
                        break
                    time.sleep(0.03)
                self.assertIn("setoption name Threads value 8", log_file.read_text(encoding="utf-8"))

                # Update Global Overrides -> Threads=12 -> must apply live immediately!
                ctrl.update_overrides({"enabled": True, "threads": 12, "hash_mb": 256})
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    self.app.processEvents()
                    if "setoption name Threads value 12" in log_file.read_text(encoding="utf-8"):
                        break
                    time.sleep(0.03)
                self.assertIn("setoption name Threads value 12", log_file.read_text(encoding="utf-8"))

                # SpeedTest should reflect aggregate SMP nodes (12 * 100000 = 1,200,000) & threads=12
                st_res = ctrl.engine_manager.run_speedtest("threads-mock", movetime_ms=100)
                self.assertEqual(st_res["engine"]["threads"], 12)
                self.assertEqual(st_res["engine"]["nodes"], 1_200_000)
                self.assertGreaterEqual(st_res["engine"]["nps"], 10_000_000)

                # Stop infinite analysis and confirm final smp_stats flush reaches engine_info_received
                received_infos: list[dict] = []
                ctrl.engine_info_received.connect(received_infos.append)
                ctrl.stop_analysis(1)
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    self.app.processEvents()
                    if any(int(i.get("nodes", 0)) >= 1_200_000 for i in received_infos):
                        break
                    time.sleep(0.02)
                self.assertTrue(
                    any(int(i.get("nodes", 0)) >= 1_200_000 for i in received_infos),
                    f"Final smp_stats flush dropped on stop_analysis! Got: {received_infos[-3:]}",
                )
            finally:
                ctrl.shutdown()

    def test_tournament_event_updates_right_workspace_and_loads_game(self) -> None:
        from makhos_arena.tournament.payload import normalize_tournament_payload

        sample_raw = {
            "meta": {"id": "t1", "title": "Freed Cup", "format": "match", "status": "completed", "spec": {"rules_profile": "project"}},
            "summary": {
                "id": "t1",
                "title": "Freed Cup",
                "format": "match",
                "status": "completed",
                "completed_games": 1,
                "total_games": 2,
                "crosstable": {
                    "standings": [
                        {"name": "Freed V3.1", "points": 1.0, "games": 1, "wins": 1, "draws": 0, "losses": 0},
                        {"name": "Freed V2", "points": 0.0, "games": 1, "wins": 0, "draws": 0, "losses": 1},
                    ]
                },
                "match_stats": {"elo": 120.0, "elo_ci95": 40.0, "elo_display": "+120.0 ± 40.0"},
            },
            "recent_games": [
                {
                    "round": 1,
                    "black": "Freed V3.1",
                    "white": "Freed V2",
                    "result": "1-0",
                    "plies": 2,
                    "termination": "adjudication_resign",
                    "moves": ["25-22", "6-10"],
                }
            ],
        }
        norm = normalize_tournament_payload(sample_raw)
        self.assertEqual(len(norm["standings"]), 2)
        self.win.right_workspace.update_tournament(norm)
        self.app.processEvents()
        self.assertIn("Freed V3.1", self.win.right_workspace.table_memo.toPlainText())
        self.assertEqual(self.win.right_workspace.results_table.rowCount(), 1)
        self.assertIn("Freed V3.1 vs Freed V2", self.win.right_workspace.results_table.item(0, 1).text())

        # Double-clicking result row reconstructs PDN and loads the 2-ply game onto the board
        self.win.right_workspace._on_result_row_activated(0, 1)
        self.app.processEvents()
        self.assertEqual(self.controller.get_game_payload()["ply"], 2)

    def test_submit_bg_gui_thread_marshalling_and_post_shutdown_suppression(self) -> None:
        import threading
        import time
        from PySide6.QtCore import QThread

        done_threads: list[QThread] = []
        err_threads: list[QThread] = []
        done_ev = threading.Event()
        err_ev = threading.Event()

        def _on_done(_val):
            done_threads.append(QThread.currentThread())
            done_ev.set()

        def _on_err(_exc):
            err_threads.append(QThread.currentThread())
            err_ev.set()

        self.controller._submit_bg(lambda: 42, on_done=_on_done)
        self.controller._submit_bg(lambda: (_ for _ in ()).throw(RuntimeError("boom")), on_error=_on_err)

        deadline = time.monotonic() + 3.0
        while (not done_ev.is_set() or not err_ev.is_set()) and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)

        self.assertEqual(done_threads, [self.app.thread()])
        self.assertEqual(err_threads, [self.app.thread()])

        # Post-shutdown callbacks must be suppressed
        with tempfile.TemporaryDirectory(prefix="makhos_shut_test_") as td:
            ctrl2 = ArenaController(data_dir=Path(td))
            fired: list[str] = []
            gate = threading.Event()
            ctrl2._submit_bg(
                lambda: (gate.wait(timeout=1.0), "late")[1],
                on_done=lambda _v: fired.append("done"),
                on_error=lambda _e: fired.append("err"),
            )
            ctrl2.shutdown()
            gate.set()
            time.sleep(0.1)
            self.app.processEvents()
            self.assertEqual(fired, [])

    def test_f2_multi_game_pdn_overwrite_protection(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        multi_pdn = (
            '[Event "G1"]\n[Result "1-0"]\n\n1. 25-22 6-10 1-0\n\n'
            '[Event "G2"]\n[Result "0-1"]\n\n1. 26-22 7-11 0-1\n'
        )
        pdn_path = self.data_dir / "multi.pdn"
        pdn_path.write_text(multi_pdn, encoding="utf-8")

        self.win._current_pdn_path = pdn_path
        self.win._current_pdn_is_multi = True
        self.win._is_headless = False
        try:
            with (
                patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Cancel) as mock_warn,
                patch.object(self.win, "_action_save_pdn_as") as mock_save_as,
            ):
                self.win._action_save_pdn()
                mock_warn.assert_called_once()
                mock_save_as.assert_not_called()
            # Original multi-game PDN file must remain intact
            self.assertEqual(pdn_path.read_text(encoding="utf-8"), multi_pdn)
        finally:
            self.win._is_headless = True

    def test_setup_position_dialog_reversible_plies_and_invalid_board_rejection(self) -> None:
        from makhos_arena.core import BLACK_MAN, EMPTY, RED_MAN

        dlg = SetupPositionDialog(self.controller, parent=self.win)
        try:
            # 0-piece / single-side board rejected
            dlg.canvas.board = [EMPTY] * 32
            dlg.canvas.board[24] = BLACK_MAN
            st_none, err_msg = dlg._validate_state()
            self.assertIsNone(st_none)
            self.assertTrue(bool(err_msg))

            # 0-legal-move board rejected: Black man at 28 (row 7, col 0), Red men at 24 (6,1) and 21 (5,2) -> 0 legal moves
            dlg.canvas.board = [EMPTY] * 32
            dlg.canvas.board[28] = BLACK_MAN
            dlg.canvas.board[24] = RED_MAN
            dlg.canvas.board[21] = RED_MAN
            dlg.rb_black.setChecked(True)
            st_stuck, err_stuck = dlg._validate_state()
            self.assertIsNone(st_stuck)
            self.assertTrue(bool(err_stuck))

            # Valid position preserves reversible_plies
            dlg.canvas.board = [EMPTY] * 32
            dlg.canvas.board[24] = BLACK_MAN
            dlg.canvas.board[5] = RED_MAN
            dlg.sp_rev.setValue(19)
            st_ok, err_ok = dlg._validate_state()
            self.assertIsNotNone(st_ok)
            self.assertEqual(err_ok, "")
            assert st_ok is not None
            self.assertEqual(st_ok.reversible_plies, 19)
        finally:
            dlg.close()

    def test_movetime_preservation_red_eval_sign_options_slot_debug_filter_and_auto_cancel(self) -> None:
        from makhos_arena.config import EngineConfig

        # 1. F7/F11 active movetime preserved when update_settings does NOT change default_movetime_ms
        self.controller.set_time_control({"mode": "movetime", "movetime_ms": 3333})
        cur_default = int(self.controller.settings.default_movetime_ms)
        self.controller.update_settings({"sounds": False, "default_movetime_ms": cur_default})
        self.assertEqual(self.controller.time_control.movetime_ms, 3333)

        # 2. Red-turn EvalBar sign uses score_text_first_mover (Black perspective)
        self.controller.play_human_vs_human(reset_game=True)
        self.controller.make_move_by_notation("25-22")  # Now Red's turn
        self.controller.engine_info_received.emit(
            {
                "slot": "engine1",
                "slot_num": 1,
                "engine_id": "mock",
                "depth": 12,
                "multipv": 1,
                "score_cp": 250,
                "eval_first_mover_cp": -250,
                "score_text": "+2.50",
                "score_text_first_mover": "-2.50",
                "nodes": 1000,
                "nps": 10000,
                "time_ms": 100,
                "pv": ["6-10"],
            }
        )
        self.app.processEvents()
        self.assertEqual(self.win.board_container._last_eval_cp, -250)
        self.assertEqual(self.win.board_container._last_eval_text, "-2.50")

        # 3. EngineOptionsDialog strict slot matching (slot1 holds eng-a, opening for eng-b must NOT bind slot1)
        self.controller.store.upsert_engine(EngineConfig(id="eng-a", name="EngA", protocol="uci", command=["python", "-V"]))
        self.controller.store.upsert_engine(EngineConfig(id="eng-b", name="EngB", protocol="uci", command=["python", "-V"]))
        with patch.object(
            self.controller,
            "get_loaded_slots",
            return_value={"engine1": {"engine_id": "eng-a", "id": "eng-a", "name": "EngA", "running": True}},
        ):
            opt_dlg = EngineOptionsDialog(self.controller, 1, parent=self.win, engine_id="eng-b")
            try:
                self.assertFalse(opt_dlg._slot_info)
            finally:
                opt_dlg.close()

        # 4. DebugLogDialog strict filter accuracy (engine1..4 vs other)
        dbg_dlg = DebugLogDialog(self.controller, parent=self.win)
        try:
            dbg_dlg._set_filter(1)
            self.assertTrue(dbg_dlg._matches_filter({"slot": "engine1"}))
            self.assertFalse(dbg_dlg._matches_filter({"slot": "engine2"}))
            self.assertFalse(dbg_dlg._matches_filter({"slot": "play"}))
            dbg_dlg._set_filter("other")
            self.assertTrue(dbg_dlg._matches_filter({"slot": "play"}))
            self.assertTrue(dbg_dlg._matches_filter({"slot": "tournament"}))
            self.assertFalse(dbg_dlg._matches_filter({"slot": "engine1"}))
        finally:
            dbg_dlg.close()

        # 5. AutoAnalysisDialog close() cancels active auto-annotation
        aa_dlg = AutoAnalysisDialog(self.controller, parent=self.win)
        with patch.object(self.controller, "cancel_auto_annotate") as mock_cancel:
            aa_dlg._running = True
            aa_dlg.close()
            self.app.processEvents()
            mock_cancel.assert_called_once()

    def test_play_button_advances_single_ply_only_in_vs_bot_mode(self) -> None:
        import sys
        import time

        from makhos_arena.config import ConfigStore, EngineConfig

        with tempfile.TemporaryDirectory(prefix="makhos_1ply_test_") as td:
            root = Path(td)
            mock_script = root / "oneply_uci.py"
            mock_script.write_text(
                "import sys\n"
                "move_count = 0\n"
                "for raw in sys.stdin:\n"
                "    line = raw.strip()\n"
                "    if line == 'uci':\n"
                "        print('id name OnePlyMock', flush=True)\n"
                "        print('uciok', flush=True)\n"
                "    elif line == 'isready':\n"
                "        print('readyok', flush=True)\n"
                "    elif line.startswith('position'):\n"
                "        toks = line.split()\n"
                "        move_count = len(toks[toks.index('moves') + 1:]) if 'moves' in toks else 0\n"
                "    elif line.startswith('go '):\n"
                "        mv = '25-22' if move_count == 0 else '6-10'\n"
                "        print(f'info depth 1 score cp 0 nodes 1 nps 1000 time 1 pv {mv}', flush=True)\n"
                "        print(f'bestmove {mv}', flush=True)\n"
                "    elif line == 'quit':\n"
                "        break\n",
                encoding="utf-8",
            )
            d_dir = root / "data"
            store = ConfigStore(data_dir=d_dir)
            store.upsert_engine(
                EngineConfig(
                    id="freed-v2",
                    name="OnePlyMock",
                    protocol="uci",
                    command=[sys.executable, "-B", str(mock_script)],
                    working_dir=str(root),
                )
            )
            ctrl = ArenaController(data_dir=d_dir)
            win = ArenaMainWindow(ctrl)
            try:
                # Default mode is Human (Black) vs Bot (Red)
                self.assertEqual(ctrl.black_controller, "human")
                self.assertEqual(ctrl.red_controller, "freed-v2")
                self.assertEqual(ctrl.get_game_payload()["ply"], 0)

                # Clicking Play/Start button ("เริ่ม") must play strictly 1 ply (Black only)
                win.board_container.nav_bar.btn_play.click()
                deadline = time.monotonic() + 8.0
                while ctrl.get_game_payload()["ply"] < 1 and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(ctrl.get_game_payload()["ply"], 1)

                # Wait briefly to prove Red bot does NOT auto-reply with a 2nd ply
                quiet_until = time.monotonic() + 0.6
                while time.monotonic() < quiet_until:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(ctrl.get_game_payload()["ply"], 1)
                self.assertEqual(ctrl.get_game_payload()["turn"], "red")

                # Second click advances strictly 1 more ply (Red only)
                win._dispatch_action("play_or_move_now", None)
                deadline = time.monotonic() + 8.0
                while ctrl.get_game_payload()["ply"] < 2 and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(ctrl.get_game_payload()["ply"], 2)
                self.assertEqual(ctrl.get_game_payload()["turn"], "black")
            finally:
                win.close()
                ctrl.shutdown()


if __name__ == "__main__":
    unittest.main()
