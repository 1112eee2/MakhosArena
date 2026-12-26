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
        with (
            patch("makhos_arena.gui.main_window.run_qt_app", return_value=0) as mock_qt,
            patch("webbrowser.open") as mock_wb,
            patch("makhos_arena.desktop.ArenaServer") as mock_srv,
        ):
            rc = desktop.launch_desktop(data_dir=self.data_dir, mode="desktop", width=1280, height=800)
            self.assertEqual(rc, 0)
            mock_qt.assert_called_once_with(data_dir=self.data_dir, width=1280, height=800)
            mock_wb.assert_not_called()
            mock_srv.assert_not_called()

    def test_bundled_engine_discovery_and_play_vs_bot_modes(self) -> None:
        import sys
        import time

        from makhos_arena.config import ConfigStore, EngineConfig, RELOC_TOKEN
        from makhos_arena.presets import discover_bundled_engines

        with tempfile.TemporaryDirectory(prefix="makhos_bundle_test_") as td:
            root = Path(td)
            eng_dir = root / "engines" / "freed-v3"
            eng_dir.mkdir(parents=True)
            exe_name = "freed.exe" if sys.platform == "win32" else "freed"
            (eng_dir / exe_name).write_bytes(b"stub")
            (eng_dir / "model.mknnue").write_bytes(b"stub")

            found = discover_bundled_engines(app_root=root)
            self.assertEqual(len(found), 1)
            cfg = found[0]
            self.assertEqual(cfg.id, "freed-v3")
            self.assertEqual(cfg.working_dir, f"{RELOC_TOKEN}/engines/freed-v3")
            self.assertEqual(cfg.command[0], f"{RELOC_TOKEN}/engines/freed-v3/{exe_name}")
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
                    id="freed-v3",
                    name="Freed V3 Mock",
                    protocol="uci",
                    command=[sys.executable, "-B", str(mock_script)],
                    working_dir=str(root),
                )
            )
            ctrl = ArenaController(data_dir=d_dir)
            try:
                # Startup auto-attaches Freed V3 as opponent (Human 1st vs Bot 2nd)
                self.assertEqual(ctrl.black_controller, "human")
                self.assertEqual(ctrl.red_controller, "freed-v3")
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
                    id="freed-v3",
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


if __name__ == "__main__":
    unittest.main()
