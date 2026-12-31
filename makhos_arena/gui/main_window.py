"""Authentic Arena 3.5.1 Native Qt6 Main Window (`ArenaMainWindow`) & App Entrypoint.

Replicates Arena 3.5.1's `TForm1` desktop workstation architecture:
- Native OS `QMenuBar` with all Arena 3.5.1 top-level menus & hotkeys
- Dockable 27px `QToolBar` with crisp QPainter vector icons & `ToolbarPopupMenu`
- Multi-splitter workspace dynamically supporting Board Left/Right, Clocks Top/Bottom,
  Analysis Top/Bottom, Toolbar Top/Left, and persisted geometry/splitter states
- 5-panel 20px `QStatusBar` with `ModusPopupMenu` right-click level switcher
- Instant Theme (`arena_warm`, `arena_blue`, `obsidian`) & Language (`th`/`en`) switching
- Native Windows sound cues, Boss Key (`Ctrl+0`), clean `closeEvent` shutdown.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import platform
import random
import sys
import threading
from typing import Any

from PySide6.QtCore import QByteArray, QLocale, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QToolBar,
)

from ..config import APP_ROOT, BUNDLE_ROOT
from ..core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    EMPTY,
    RED_KING,
    RED_MAN,
    coord_to_index,
    index_to_coord,
)
from ..openings import generate_openings
from ..pdn import index_pdn_games
from .board_widget import BoardContainerWidget
from .bridge import ArenaController
from .clocks_widget import ClocksBannerWidget
from .engine_dock import EngineAnalysisDockWidget
from .i18n import LANG_EN, LANG_TH, bi, set_language, tr
from .movelist_widget import RightWorkspaceWidget
from .theme import ThemeTokens, build_stylesheet, get_theme, resolve_theme_name

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Crisp Programmatic Vector QIcons for the 27px Arena Toolbar
# ------------------------------------------------------------------
def _make_toolbar_icon(kind: str, fg_hex: str, accent_hex: str) -> QIcon:
    """Render a crisp 20x20 HiDPI QPainter vector icon (zero missing files)."""
    pm = QPixmap(20, 20)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    fg = QColor(fg_hex)
    ac = QColor(accent_hex)
    pen = QPen(fg, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    ac_pen = QPen(ac, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    if kind == "new":
        p.drawRect(QRectF(4, 2.5, 11, 15))
        p.setPen(ac_pen)
        p.drawLine(QPointF(9.5, 7), QPointF(9.5, 13))
        p.drawLine(QPointF(6.5, 10), QPointF(12.5, 10))
    elif kind == "open":
        p.drawPolygon(
            QPolygonF([QPointF(2.5, 5), QPointF(8, 5), QPointF(9.5, 7), QPointF(17.5, 7), QPointF(16, 16), QPointF(2.5, 16)])
        )
    elif kind == "save":
        p.drawRect(QRectF(3, 3, 14, 14))
        p.drawRect(QRectF(6, 3, 7, 5))
        p.setBrush(ac)
        p.drawRect(QRectF(6, 11, 8, 6))
    elif kind == "infinite":
        p.setPen(ac_pen)
        p.drawEllipse(QPointF(6.5, 10), 3.6, 3.6)
        p.drawEllipse(QPointF(13.5, 10), 3.6, 3.6)
    elif kind == "level_up":
        p.drawEllipse(QPointF(9, 10.5), 6.5, 6.5)
        p.drawLine(QPointF(9, 10.5), QPointF(9, 6.5))
        p.drawLine(QPointF(9, 10.5), QPointF(12, 11.5))
        p.setPen(ac_pen)
        p.drawLine(QPointF(16, 4), QPointF(16, 9))
        p.drawLine(QPointF(13.5, 6.5), QPointF(18.5, 6.5))
    elif kind == "level_down":
        p.drawEllipse(QPointF(9, 10.5), 6.5, 6.5)
        p.drawLine(QPointF(9, 10.5), QPointF(9, 6.5))
        p.drawLine(QPointF(9, 10.5), QPointF(12, 11.5))
        p.setPen(ac_pen)
        p.drawLine(QPointF(13.5, 6.5), QPointF(18.5, 6.5))
    elif kind == "replay":
        p.setBrush(ac)
        p.setPen(ac_pen)
        p.drawPolygon(QPolygonF([QPointF(5, 4), QPointF(16, 10), QPointF(5, 16)]))
    elif kind == "flip":
        p.drawLine(QPointF(6, 4), QPointF(6, 16))
        p.drawLine(QPointF(6, 4), QPointF(3.5, 7))
        p.drawLine(QPointF(6, 4), QPointF(8.5, 7))
        p.setPen(ac_pen)
        p.drawLine(QPointF(14, 16), QPointF(14, 4))
        p.drawLine(QPointF(14, 16), QPointF(11.5, 13))
        p.drawLine(QPointF(14, 16), QPointF(16.5, 13))
    elif kind == "setup":
        for r in range(3):
            for c in range(3):
                if (r + c) % 2 == 1:
                    p.fillRect(QRectF(3 + c * 4.5, 3 + r * 4.5, 4.5, 4.5), fg)
        p.drawRect(QRectF(3, 3, 13.5, 13.5))
    elif kind == "appearance":
        p.setBrush(ac)
        p.drawEllipse(QPointF(10, 10), 6.5, 6.5)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(7.5, 8), 1.5, 1.5)
        p.drawEllipse(QPointF(12.5, 8), 1.5, 1.5)
        p.drawEllipse(QPointF(10, 12.5), 1.5, 1.5)
    elif kind == "engines":
        p.drawEllipse(QPointF(10, 10), 4.2, 4.2)
        for dx, dy in ((0, -7), (0, 7), (-7, 0), (7, 0), (-5, -5), (5, -5), (-5, 5), (5, 5)):
            p.drawLine(QPointF(10 + dx * 0.62, 10 + dy * 0.62), QPointF(10 + dx, 10 + dy))
    elif kind == "tournament":
        p.setPen(ac_pen)
        p.drawRect(QRectF(5, 3.5, 10, 6.5))
        p.drawLine(QPointF(10, 10), QPointF(10, 15))
        p.drawLine(QPointF(6.5, 16), QPointF(13.5, 16))
    elif kind == "debug":
        p.drawRect(QRectF(2.5, 3.5, 15, 13))
        p.setPen(ac_pen)
        p.drawLine(QPointF(5, 8), QPointF(8.5, 10.5))
        p.drawLine(QPointF(8.5, 10.5), QPointF(5, 13))
        p.drawLine(QPointF(10.5, 13), QPointF(14.5, 13))
    elif kind == "bot":
        p.drawRoundedRect(QRectF(4, 5.5, 12, 9.5), 2.2, 2.2)
        p.drawLine(QPointF(10, 2.5), QPointF(10, 5.5))
        p.setBrush(ac)
        p.setPen(ac_pen)
        p.drawEllipse(QPointF(7.6, 10.2), 1.3, 1.3)
        p.drawEllipse(QPointF(12.4, 10.2), 1.3, 1.3)
        p.setPen(pen)
        p.drawLine(QPointF(7, 17), QPointF(13, 17))
    elif kind == "maximize":
        p.drawRect(QRectF(3, 3, 14, 14))
        p.setPen(ac_pen)
        p.drawLine(QPointF(6, 6), QPointF(14, 14))
        p.drawLine(QPointF(10, 6), QPointF(14, 6))
        p.drawLine(QPointF(14, 6), QPointF(14, 10))

    p.end()
    return QIcon(pm)


def _find_app_icon() -> QIcon:
    for root in (APP_ROOT, BUNDLE_ROOT):
        ico = root / "assets" / "makhos_arena.ico"
        if ico.is_file():
            return QIcon(str(ico))
    return QIcon()


class ArenaMainWindow(QMainWindow):
    """Native Qt6 Arena 3.5.1 Desktop Workstation Main Window (`TForm1`)."""

    def __init__(
        self,
        controller: ArenaController | None = None,
        *,
        data_dir: str | Path | None = None,
        width: int = 1440,
        height: int = 900,
    ) -> None:
        QLocale.setDefault(QLocale.c())
        super().__init__()
        self.setLocale(QLocale.c())
        self._owns_controller = controller is None
        self.controller = controller if controller is not None else ArenaController(data_dir=data_dir)
        self._theme: ThemeTokens = get_theme(self.controller.settings.theme)
        self._current_pdn_path: Path | None = None
        self._current_pdn_is_multi: bool = False
        self._last_viewed_fen: str = ""
        self._epd_positions: list[str] = []
        self._epd_index: int = -1
        self._board_maximized: bool = False
        self._pre_max_visibility: dict[str, bool] = {}
        self._modeless_dialogs: list[Any] = []
        self._debug_log_dialog: Any = None
        self._last_ply_count: int = 0
        self._is_headless = os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal")

        # Initialize language before building menus/widgets
        set_language(self.controller.settings.language)
        self.setWindowTitle(tr("app_title"))
        icon = _find_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(width, height)

        # ---- Build Central Multi-Splitter Workspace (`TForm1` hierarchy) ----
        self.main_v_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.setCentralWidget(self.main_v_splitter)

        self.top_h_splitter = QSplitter(Qt.Orientation.Horizontal, self.main_v_splitter)
        self.board_container = BoardContainerWidget(self.top_h_splitter)

        # Right panel (`RPanel`): clocks + movelist/stats workspace
        self.right_v_splitter = QSplitter(Qt.Orientation.Vertical, self.top_h_splitter)
        self.clocks_widget = ClocksBannerWidget(self.right_v_splitter)
        self.right_workspace = RightWorkspaceWidget(self.right_v_splitter)
        self.right_v_splitter.setStretchFactor(0, 0)
        self.right_v_splitter.setStretchFactor(1, 1)

        self.top_h_splitter.setStretchFactor(0, 5)
        self.top_h_splitter.setStretchFactor(1, 4)

        self.engine_dock = EngineAnalysisDockWidget(self.main_v_splitter)
        self.main_v_splitter.setStretchFactor(0, 4)
        self.main_v_splitter.setStretchFactor(1, 1)

        # ---- Native Toolbar (27px) ----
        self.toolbar = QToolBar("Arena Toolbar", self)
        self.toolbar.setObjectName("arenaMainToolbar")
        self.toolbar.setMovable(True)
        self.toolbar.setIconSize(QSize(18, 18))
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.toolbar.customContextMenuRequested.connect(
            lambda pt: self._show_toolbar_context_menu(self.toolbar.mapToGlobal(pt))
        )
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

        # ---- 5-Panel 20px Native Status Bar ----
        self._build_status_bar()

        # ---- Build Menus & Toolbar Actions ----
        self._rebuild_menubar()
        self._rebuild_toolbar()

        # ---- Global Hotkeys not in menubar ----
        self._sc_copy_fen_short = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        self._sc_copy_fen_short.activated.connect(self._copy_fen_to_clipboard)

        # ---- Wire Widget & Controller Signals ----
        self._connect_signals()

        # ---- Apply Initial Settings, Theme, Layout & Data ----
        self._apply_all_settings(self.controller.settings.to_dict(), restore_geometry=True)
        self._on_game_changed(self.controller.get_game_payload())
        self._on_clock_tick(self.controller.get_clock_state())
        self._on_loaded_slots_changed(self.controller.get_loaded_slots())
        self.right_workspace.update_temp_games(self.controller.list_temp_games())

        # Refresh existing tournaments if any
        try:
            tlist = self.controller.list_tournaments()
            if tlist:
                latest_id = tlist[0].get("id")
                if latest_id:
                    self.right_workspace.update_tournament(self.controller.get_tournament(latest_id))
        except Exception:
            logger.debug("Failed to preload latest tournament on startup", exc_info=True)

    # ------------------------------------------------------------------
    # Signal Wiring
    # ------------------------------------------------------------------
    def _connect_signals(self) -> None:
        c = self.controller
        c.game_changed.connect(self._on_game_changed)
        c.clock_tick.connect(self._on_clock_tick)
        c.engine_list_changed.connect(lambda _lst: self._rebuild_menubar())
        c.engine_loaded_changed.connect(self._on_loaded_slots_changed)
        c.engine_info_received.connect(self._on_engine_info)
        c.engine_bestmove.connect(self._on_engine_bestmove)
        c.engine_status_changed.connect(self._on_engine_status)
        c.play_mode_changed.connect(self._on_play_mode_changed)
        c.pdn_source_changed.connect(self._on_pdn_source_changed)
        c.tournament_event.connect(self._on_tournament_event)
        c.settings_changed.connect(self._on_settings_changed)
        c.status_message.connect(self._set_status_msg)
        c.error_occurred.connect(self._on_error)

        self.board_container.move_requested.connect(self._on_board_move_requested)
        self.board_container.action_triggered.connect(self._dispatch_action)
        self.clocks_widget.action_triggered.connect(self._dispatch_action)
        self.right_workspace.ply_selected.connect(self.controller.jump_to_ply)
        self.right_workspace.move_notation_entered.connect(self._on_kbd_notation_move)
        self.right_workspace.action_triggered.connect(self._dispatch_action)
        self.engine_dock.action_triggered.connect(self._dispatch_action)

    # ------------------------------------------------------------------
    # 5-Panel 20px Native Status Bar (`StatusBar1` + `ModusPopupMenu`)
    # ------------------------------------------------------------------
    def _build_status_bar(self) -> None:
        sb = QStatusBar(self)
        sb.setSizeGripEnabled(True)
        sb.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        sb.customContextMenuRequested.connect(
            lambda pt: self._show_modus_context_menu(sb.mapToGlobal(pt))
        )
        self.setStatusBar(sb)

        self.st_turn = QLabel(tr("turn_black"))
        self.st_turn.setMinimumWidth(118)
        self.st_state = QLabel("Idle")
        self.st_state.setMinimumWidth(105)
        self.st_level = QLabel(self.controller.level_summary_text())
        self.st_level.setMinimumWidth(165)
        self.st_msg = QLabel(tr("ready"))
        self.st_msg.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.st_ply = QLabel("Ply 0/0 | project")
        self.st_ply.setMinimumWidth(120)
        self.st_ply.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        for lbl in (self.st_turn, self.st_state, self.st_level, self.st_msg, self.st_ply):
            lbl.setContentsMargins(5, 0, 5, 0)

        sb.addWidget(self.st_turn)
        sb.addWidget(self.st_state)
        sb.addWidget(self.st_level)
        sb.addWidget(self.st_msg, 1)
        sb.addPermanentWidget(self.st_ply)

    def _show_modus_context_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(
            tr("act_levels_infinite") + " (Ctrl+U)",
            lambda: self.controller.set_time_control({"mode": "infinite"}, label="Infinite"),
        )
        menu.addSeparator()
        for idx, lvl in enumerate(self.controller.settings.preferred_levels):
            name = str(lvl.get("name") or f"Level {idx + 1}")
            menu.addAction(name, lambda _=False, i=idx: self.controller.apply_preferred_level(i))
        menu.addSeparator()
        menu.addAction(tr("act_levels_adjust"), self._open_levels_dialog)
        menu.exec(global_pos)

    # ------------------------------------------------------------------
    # Native OS `QMenuBar` (All Arena 3.5.1 Top-Level Menus & Hotkeys)
    # ------------------------------------------------------------------
    def _rebuild_menubar(self) -> None:
        mb = self.menuBar()
        mb.clear()
        s = self.controller.settings

        # 1. File
        m_file = mb.addMenu(tr("menu_file"))
        m_file.addAction(tr("act_new_game"), QKeySequence("Ctrl+N"), self._action_new_game)
        m_var = m_file.addMenu(tr("act_new_variant"))
        for prof, label in (
            ("project", "Standard FMJD / Thai King-Halt (project)"),
            ("tca2025", "TCA 2025 King-32 Draw (tca2025)"),
            ("invincible2", "Clockless / Invincible2 (invincible2)"),
        ):
            m_var.addAction(label, lambda _=False, p=prof: self._action_new_game(rules_profile=p))
        m_file.addSeparator()
        m_file.addAction(tr("act_open_file"), QKeySequence("F3"), self._action_open_pdn_file)
        self._menu_recent = m_file.addMenu(tr("act_open_recent"))
        self._rebuild_recent_menu()
        m_file.addSeparator()
        m_file.addAction(tr("act_save"), QKeySequence("F2"), self._action_save_pdn)
        m_file.addAction(tr("act_save_as"), QKeySequence("Ctrl+F2"), self._action_save_pdn_as)
        m_file.addSeparator()
        m_file.addAction(tr("act_exit"), self.close)

        # 2. PDN/PGN
        m_pgn = mb.addMenu(tr("menu_pgn"))
        m_pgn.addAction(tr("act_pgn_new"), self._action_new_game)
        m_pgn.addAction(tr("act_pgn_open"), QKeySequence("Ctrl+P"), self._open_pdn_browser)
        m_pgn.addAction(tr("act_pgn_list"), self._open_pdn_browser)
        m_pgn.addAction(tr("act_pgn_show_text"), self._show_pdn_text_dialog)
        m_pgn.addSeparator()
        m_pgn.addAction(tr("act_pgn_save_current"), self._action_save_pdn_as)

        # 3. EPD (Position Lists)
        m_epd = mb.addMenu(tr("menu_epd"))
        m_epd.addAction(tr("act_epd_open"), QKeySequence("Ctrl+E"), self._action_open_epd)
        m_epd.addAction(tr("act_epd_add_current"), self._action_epd_add_current)
        m_epd.addAction(tr("act_epd_add_clip"), self._action_epd_add_clip)
        m_epd.addSeparator()
        m_epd.addAction(tr("act_epd_prev"), QKeySequence("Ctrl+Alt+F11"), lambda: self._step_epd(-1))
        m_epd.addAction(tr("act_epd_next"), QKeySequence("Ctrl+Alt+F12"), lambda: self._step_epd(1))
        m_epd.addSeparator()
        m_epd.addAction(tr("act_epd_save"), self._action_save_epd)

        # 4. Game
        m_game = mb.addMenu(tr("menu_game"))
        pm = self.controller.play_mode_info()
        pm_grp = QActionGroup(m_game)
        pm_grp.setExclusive(True)
        self._act_play_vs_bot_first = m_game.addAction(
            tr("act_play_vs_bot_first"), lambda: self._action_play_vs_bot("black")
        )
        self._act_play_vs_bot_first.setCheckable(True)
        self._act_play_vs_bot_first.setChecked(pm["mode"] == "vs_bot_black")
        pm_grp.addAction(self._act_play_vs_bot_first)

        self._act_play_vs_bot_second = m_game.addAction(
            tr("act_play_vs_bot_second"), lambda: self._action_play_vs_bot("red")
        )
        self._act_play_vs_bot_second.setCheckable(True)
        self._act_play_vs_bot_second.setChecked(pm["mode"] == "vs_bot_red")
        pm_grp.addAction(self._act_play_vs_bot_second)

        self._act_play_hvh = m_game.addAction(
            tr("act_play_hvh"), self._action_play_hvh
        )
        self._act_play_hvh.setCheckable(True)
        self._act_play_hvh.setChecked(pm["mode"] == "hvh")
        pm_grp.addAction(self._act_play_hvh)

        # Opponent Engine selector submenu
        m_opp = m_game.addMenu(tr("act_play_mode") + " — " + tr("menu_engines").replace("&", ""))
        opp_grp = QActionGroup(m_opp)
        opp_grp.setExclusive(True)
        active_bot_id = pm.get("engine_id") or ""
        engines_list = self.controller.list_engines()
        if not engines_list:
            no_eng = m_opp.addAction("(No engines)")
            no_eng.setEnabled(False)
        else:
            for eng in engines_list:
                eid = str(eng.get("id") or "")
                ename = str(eng.get("name") or eid)
                act = m_opp.addAction(
                    ename,
                    lambda _=False, target_id=eid: self._action_select_bot_engine(target_id),
                )
                act.setCheckable(True)
                act.setChecked(eid == active_bot_id)
                opp_grp.addAction(act)
        m_game.addSeparator()

        m_game.addAction(tr("act_game_data"), QKeySequence("F8"), self._open_game_data_dialog)
        self._act_demo = m_game.addAction(tr("act_demo"), QKeySequence("Ctrl+D"), self._toggle_demo)
        self._act_demo.setCheckable(True)
        self._act_demo.setChecked(bool(self.controller.demo_running))
        m_game.addAction(tr("act_move_now"), QKeySequence("Ctrl+Z"), self.controller.move_now)
        m_game.addAction(tr("act_cancel_calc"), self.controller.cancel_calculating)
        m_game.addSeparator()
        m_adj = m_game.addMenu(tr("act_adjudicate"))
        m_adj.addAction(tr("act_adj_black"), lambda: self.controller.adjudicate("1-0"))
        m_adj.addAction(tr("act_adj_red"), lambda: self.controller.adjudicate("0-1"))
        m_adj.addAction(tr("act_adj_draw"), lambda: self.controller.adjudicate("1/2-1/2"))
        m_game.addAction(tr("act_resign"), QKeySequence("Alt+F8"), lambda: self.controller.resign())
        m_game.addAction(tr("act_offer_draw"), QKeySequence("Alt+R"), self.controller.offer_draw)
        m_game.addSeparator()
        m_game.addAction(tr("act_goto_move"), QKeySequence("Ctrl+G"), self._action_goto_move)
        m_game.addAction(tr("act_undo"), QKeySequence("Ctrl+Backspace"), self.controller.take_back_turn)
        m_game.addAction(
            tr("act_replay_fwd"), QKeySequence("Ctrl+Y"), lambda: self.controller.start_auto_replay(1)
        )
        m_game.addAction(
            tr("act_replay_back"), QKeySequence("Ctrl+R"), lambda: self.controller.start_auto_replay(-1)
        )
        m_cut = m_game.addMenu(tr("act_cut"))
        m_cut.addAction(tr("act_cut_beginning"), lambda: self.controller.cut_beginning())
        m_cut.addAction(tr("act_cut_end"), lambda: self.controller.cut_end())
        m_maint = m_game.addMenu(tr("act_maintenance"))
        m_maint.addAction(tr("act_del_diagrams"), self.controller.delete_all_diagram_marks)
        m_maint.addAction(tr("act_del_comments"), self.controller.delete_all_comments)
        m_maint.addAction(tr("act_del_nags"), self.controller.delete_all_short_comments)
        m_maint.addAction(tr("act_del_engine_out"), self.controller.delete_all_engine_output)
        m_game.addSeparator()
        m_clip = m_game.addMenu(tr("act_export_clip"))
        m_clip.addAction(tr("act_copy_pgn"), QKeySequence("F5"), self._copy_pdn_to_clipboard)
        m_clip.addAction(tr("act_copy_notation"), QKeySequence("Shift+F5"), self._copy_notation_to_clipboard)
        m_game.addAction(tr("act_paste_pgn"), QKeySequence("Shift+F6"), self._paste_pdn_from_clipboard)
        m_game.addAction(tr("act_copy_temp"), self._copy_game_to_temp)

        # 5. Position
        m_pos = mb.addMenu(tr("menu_position"))
        m_pos.addAction(tr("act_setup_pos"), QKeySequence("Ctrl+B"), self._open_setup_position)
        m_pos.addAction(tr("act_analyze_now"), lambda: self.controller.start_analysis(1))
        m_pos.addAction(tr("act_hint"), lambda: self.controller.request_hint())
        m_pos.addSeparator()
        m_pos.addAction(tr("act_mirror_h"), self._mirror_board_horizontal)
        m_pos.addAction(tr("act_mirror_v"), self._mirror_board_vertical)
        m_pos.addAction(tr("act_switch_colors"), self._switch_board_colors)
        m_pos.addSeparator()
        m_pos.addAction(tr("act_copy_analyses"), QKeySequence("Ctrl+Shift+F6"), self._copy_analyses_to_clipboard)
        m_pos.addAction(tr("act_copy_fen"), QKeySequence("Ctrl+F6"), self._copy_fen_to_clipboard)
        m_pos.addAction(tr("act_paste_fen"), QKeySequence("F6"), self._paste_fen_from_clipboard)

        # 6. Levels
        m_lvl = mb.addMenu(tr("menu_levels"))
        m_lvl.addAction(tr("act_levels_adjust"), QKeySequence("Ctrl+L"), self._open_levels_dialog)
        a_inf = m_lvl.addAction(tr("act_levels_infinite"), QKeySequence("Ctrl+U"), self._toggle_infinite_level)
        a_inf.setCheckable(True)
        a_inf.setChecked(self.controller.time_control.mode == "infinite")
        self._act_infinite = a_inf
        m_lvl.addSeparator()
        m_pref = m_lvl.addMenu(tr("act_preferred_levels"))
        for idx, lvl in enumerate(s.preferred_levels):
            m_pref.addAction(
                str(lvl.get("name") or f"Level {idx + 1}"),
                lambda _=False, i=idx: self.controller.apply_preferred_level(i),
            )
        m_tpres = m_lvl.addMenu(tr("act_tournament_presets"))
        for mins, inc in ((1, 1), (3, 2), (5, 3), (10, 5), (15, 10), (30, 10)):
            m_tpres.addAction(
                f"Blitz/Rapid {mins} min + {inc}s",
                lambda _=False, m=mins, ic=inc: self.controller.set_time_control(
                    {
                        "mode": "fischer",
                        "btime_ms": m * 60_000,
                        "wtime_ms": m * 60_000,
                        "binc_ms": ic * 1000,
                        "winc_ms": ic * 1000,
                    },
                    label=f"{m}m+{ic}s",
                ),
            )

        # 7. Engines
        m_eng = mb.addMenu(tr("menu_engines"))
        m_eng.addAction(tr("act_eng_manage"), QKeySequence("F11"), lambda: self._open_engine_manager(0))
        m_eng.addAction(tr("act_eng_load"), lambda: self._open_engine_manager(0))
        m_eng.addAction(tr("act_eng_install"), lambda: self._open_engine_manager(1))
        m_eng.addAction(tr("act_eng_discover"), self.controller.auto_discover_engines)
        a_ponder = m_eng.addAction(tr("act_eng_ponder"), QKeySequence("Ctrl+Shift+P"))
        a_ponder.setCheckable(True)
        a_ponder.setChecked(False)
        a_ponder.setEnabled(False)
        a_ponder.setToolTip(
            bi("Not yet supported by current engines", "เอนจินปัจจุบันยังไม่รองรับการคิดล่วงหน้า (Ponder)")
        )
        m_eng.addSeparator()
        m_eng.addAction(tr("act_eng_auto_analyze"), QKeySequence("Ctrl+Shift+A"), self._open_auto_analysis)
        m_eng.addSeparator()
        self._engine_slot_menus: list[QMenu] = []
        for slot_i in range(1, 5):
            sm = m_eng.addMenu(f"Engine {slot_i}")
            start_key = QKeySequence("Shift+F11") if slot_i == 1 else QKeySequence(f"Ctrl+Shift+F{slot_i}")
            sm.addAction(
                tr("act_eng_start"),
                start_key,
                lambda _=False, n=slot_i: self.controller.start_analysis(n),
            )
            sm.addAction(
                tr("act_eng_configure"),
                QKeySequence(f"Ctrl+{slot_i}"),
                lambda _=False, n=slot_i: self._open_engine_options(n),
            )
            sm.addAction(
                tr("act_eng_stop"),
                lambda _=False, n=slot_i: self.controller.stop_analysis(n),
            )
            sm.addSeparator()
            sm.addAction(
                tr("act_eng_close"),
                lambda _=False, n=slot_i: self.controller.unload_engine_slot(n),
            )
            self._engine_slot_menus.append(sm)
        m_eng.addSeparator()
        m_eng.addAction(tr("act_eng_tournament"), QKeySequence("F9"), self._open_tournament_dialog)
        m_eng.addAction(tr("act_eng_log"), QKeySequence("F4"), self._open_debug_log_dialog)

        # 8. Book
        m_book = mb.addMenu(tr("menu_book"))
        m_book.addAction(tr("act_book_generate"), self._action_generate_balanced_opening)
        m_book.addAction(tr("act_book_manage"), QKeySequence("Ctrl+Alt+B"), self._open_pdn_browser)

        # 9. Options
        m_opt = mb.addMenu(tr("menu_options"))
        m_opt.addAction(tr("act_appearance"), QKeySequence("F7"), lambda: self._open_appearance_dialog(0))
        m_opt.addAction(tr("act_flip_board"), QKeySequence("F12"), self._toggle_flip_board)

        a_cp = m_opt.addAction(tr("act_clock_paused"))
        a_cp.setCheckable(True)
        a_cp.setChecked(bool(s.clock_paused))
        a_cp.triggered.connect(self.controller.set_clock_paused)

        a_af = m_opt.addAction(tr("act_autoflag"))
        a_af.setCheckable(True)
        a_af.setChecked(bool(s.autoflag))
        a_af.triggered.connect(lambda checked: self.controller.update_settings({"autoflag": checked}))

        m_opt.addSeparator()
        m_scheme = m_opt.addMenu(tr("act_colour_scheme"))
        th_grp = QActionGroup(m_scheme)
        th_grp.setExclusive(True)
        cur_th = resolve_theme_name(s.theme)
        for key, tr_key in (
            ("arena_warm", "theme_arena_warm"),
            ("arena_blue", "theme_arena_blue"),
            ("obsidian", "theme_obsidian"),
        ):
            act = m_scheme.addAction(tr(tr_key))
            act.setCheckable(True)
            act.setChecked(cur_th == key)
            th_grp.addAction(act)
            act.triggered.connect(
                lambda _=False, k=key: self.controller.update_settings({"theme": k})
            )

        m_opt.addAction(tr("act_variation_board"), QKeySequence("Ctrl+F12"), self._open_variation_board_default)
        m_opt.addSeparator()

        for tr_key, s_key, default_val in (
            ("act_show_toolbar", "show_toolbar", True),
            ("act_show_clocks", "show_clocks", True),
            ("act_show_movelist", "show_movelist", True),
            ("act_show_player_bars", "show_player_bars", False),
            ("act_show_board_nav", "show_board_nav", False),
            ("act_show_movelist_nav", "show_movelist_nav", True),
            ("act_show_analysis", "show_analysis", True),
            ("act_show_coords", "show_coords", True),
            ("act_show_pv_arrows", "show_pv_arrows", True),
            ("act_show_attacked", "show_attacked_pieces", False),
            ("act_sound_enabled", "sound_enabled", True),
        ):
            act = m_opt.addAction(tr(tr_key))
            act.setCheckable(True)
            act.setChecked(bool(getattr(s, s_key, default_val)))
            act.triggered.connect(
                lambda checked, k=s_key: self.controller.update_settings({k: checked})
            )

        # 10. Extras
        m_ext = mb.addMenu(tr("menu_extras"))
        m_ext.addAction(tr("act_speedtest"), self._action_speedtest)
        m_ext.addAction(tr("act_system_info"), self._show_system_info)
        m_ext.addAction(tr("act_boss_key"), QKeySequence("Ctrl+0"), self.showMinimized)
        m_ext.addSeparator()
        m_lang = m_ext.addMenu(tr("act_choose_lang"))
        lang_grp = QActionGroup(m_lang)
        lang_grp.setExclusive(True)
        for code, key in ((LANG_TH, "lang_th"), (LANG_EN, "lang_en")):
            act = m_lang.addAction(tr(key))
            act.setCheckable(True)
            act.setChecked(s.language == code)
            lang_grp.addAction(act)
            act.triggered.connect(
                lambda _=False, c=code: self.controller.update_settings({"language": c})
            )

        # 11. Help
        m_help = mb.addMenu(tr("menu_help"))
        a_att = m_help.addAction(tr("act_show_attacked"))
        a_att.setCheckable(True)
        a_att.setChecked(bool(s.show_attacked_pieces))
        a_att.triggered.connect(
            lambda checked: self.controller.update_settings({"show_attacked_pieces": checked})
        )
        m_help.addSeparator()
        m_help.addAction(tr("act_about"), QKeySequence("Shift+F1"), self._open_about_dialog)

        # Preserve loaded Engine 1..4 submenu titles whenever menubar rebuilds
        self._refresh_engine_menu_titles()

    def _refresh_engine_menu_titles(self, loaded: dict[str, dict[str, Any]] | None = None) -> None:
        data = loaded if loaded is not None else self.controller.get_loaded_slots()
        for idx, sm in enumerate(getattr(self, "_engine_slot_menus", []), start=1):
            meta = data.get(f"engine{idx}")
            if meta and meta.get("name"):
                sm.setTitle(f"Engine {idx}: {meta['name']}")
            else:
                sm.setTitle(f"Engine {idx}")

    def _rebuild_recent_menu(self) -> None:
        if not hasattr(self, "_menu_recent"):
            return
        self._menu_recent.clear()
        recent = self.controller.settings.recent_files
        if not recent:
            a = self._menu_recent.addAction(tr("act_no_recent"))
            a.setEnabled(False)
            return
        for idx, p in enumerate(recent[:16], start=1):
            label = f"&{idx}. {Path(p).name}  ({p})"
            self._menu_recent.addAction(label, lambda _=False, path=p: self._open_recent_file(path))

    # ------------------------------------------------------------------
    # Customizable 27px Native `QToolBar` (`ToolbarPanel`)
    # ------------------------------------------------------------------
    def _rebuild_toolbar(self) -> None:
        tb = self.toolbar
        tb.clear()
        fg = self._theme.ink
        ac = self._theme.accent

        def _add(kind: str, tip: str, slot: Any, *, checkable: bool = False) -> QAction:
            act = tb.addAction(_make_toolbar_icon(kind, fg, ac), tip)
            act.setToolTip(tip)
            act.setCheckable(checkable)
            act.triggered.connect(slot)
            return act

        _add("new", tr("act_new_game") + " (Ctrl+N)", self._action_new_game)
        _add("open", tr("act_open_file") + " (F3)", self._action_open_pdn_file)
        _add("save", tr("act_save") + " (F2)", self._action_save_pdn)
        self._tb_bot = _add("bot", tr("act_play_mode"), self._show_play_mode_popup)
        tb.addSeparator()

        self._tb_infinite = _add(
            "infinite", tr("act_levels_infinite") + " (Ctrl+U)", self._toggle_infinite_level, checkable=True
        )
        self._tb_infinite.setChecked(self.controller.time_control.mode == "infinite")
        _add("level_up", "Level + (More Time)", lambda: self._nudge_level(+1))
        _add("level_down", "Level - (Faster)", lambda: self._nudge_level(-1))
        tb.addSeparator()

        _add("replay", tr("act_replay_fwd") + " (Ctrl+Y)", self._toggle_replay)
        _add("flip", tr("act_flip_board") + " (F12)", self._toggle_flip_board)
        _add("setup", tr("act_setup_pos") + " (Ctrl+B)", self._open_setup_position)
        _add("appearance", tr("act_appearance") + " (F7)", lambda: self._open_appearance_dialog(0))
        tb.addSeparator()

        _add("engines", tr("act_eng_manage") + " (F11)", lambda: self._open_engine_manager(0))
        _add("tournament", tr("act_eng_tournament") + " (F9)", self._open_tournament_dialog)
        _add("debug", tr("act_eng_log") + " (F4)", self._open_debug_log_dialog)
        tb.addSeparator()

        self._tb_max = _add("maximize", "Maximize Board", self._toggle_maximize_board, checkable=True)
        self._tb_max.setChecked(self._board_maximized)

    def _show_toolbar_context_menu(self, global_pos: QPoint) -> None:
        s = self.controller.settings
        menu = QMenu(self)
        menu.addAction(tr("act_appearance"), lambda: self._open_appearance_dialog(0))
        menu.addAction(tr("act_game_data"), self._open_game_data_dialog)
        menu.addAction(tr("act_levels_adjust"), self._open_levels_dialog)
        menu.addSeparator()

        a_show = menu.addAction(tr("act_show_toolbar"))
        a_show.setCheckable(True)
        a_show.setChecked(bool(s.show_toolbar))
        a_show.triggered.connect(lambda checked: self.controller.update_settings({"show_toolbar": checked}))

        pos_grp = QActionGroup(menu)
        pos_grp.setExclusive(True)
        a_top = menu.addAction(tr("act_toolbar_top"))
        a_top.setCheckable(True)
        a_top.setChecked(s.toolbar_position == "top")
        pos_grp.addAction(a_top)
        a_top.triggered.connect(lambda: self.controller.update_settings({"toolbar_position": "top"}))

        a_left = menu.addAction(tr("act_toolbar_left"))
        a_left.setCheckable(True)
        a_left.setChecked(s.toolbar_position == "left")
        pos_grp.addAction(a_left)
        a_left.triggered.connect(lambda: self.controller.update_settings({"toolbar_position": "left"}))
        menu.exec(global_pos)

    # ------------------------------------------------------------------
    # Dynamic Layout Swapping, Theme & Language Application
    # ------------------------------------------------------------------
    def _apply_all_settings(self, settings: dict[str, Any], *, restore_geometry: bool = False) -> None:
        new_lang = str(settings.get("language", LANG_TH)).lower()
        lang_changed = new_lang != (LANG_EN if tr("menu_file") == "&File" else LANG_TH)
        set_language(new_lang)

        theme_name = resolve_theme_name(settings.get("theme", "arena_warm"))
        self._theme = get_theme(theme_name)

        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(theme_name))
        else:
            self.setStyleSheet(build_stylesheet(theme_name))

        self.setWindowTitle(tr("app_title"))

        # Toolbar docking & visibility
        self.toolbar.setVisible(bool(settings.get("show_toolbar", True)))
        tb_area = (
            Qt.ToolBarArea.LeftToolBarArea
            if str(settings.get("toolbar_position", "top")).lower() == "left"
            else Qt.ToolBarArea.TopToolBarArea
        )
        if self.toolBarArea(self.toolbar) != tb_area:
            self.addToolBar(tb_area, self.toolbar)

        # Panel visibility (respect Maximize Board state)
        if self._board_maximized:
            self._pre_max_visibility = {
                "clocks": bool(settings.get("show_clocks", True)),
                "right": bool(settings.get("show_movelist", True)),
                "analysis": bool(settings.get("show_analysis", True)),
            }
            self.right_v_splitter.setVisible(False)
            self.engine_dock.setVisible(False)
        else:
            self.clocks_widget.setVisible(bool(settings.get("show_clocks", True)))
            self.right_v_splitter.setVisible(bool(settings.get("show_movelist", True)))
            self.engine_dock.setVisible(bool(settings.get("show_analysis", True)))

        # Dynamic splitter reordering: Board Left/Right, Clocks Top/Bottom, Analysis Top/Bottom
        board_side = str(settings.get("board_side", "left")).lower()
        desired_h = (
            [self.board_container, self.right_v_splitter]
            if board_side == "left"
            else [self.right_v_splitter, self.board_container]
        )
        if self.top_h_splitter.widget(0) is not desired_h[0]:
            sizes = self.top_h_splitter.sizes()
            self.top_h_splitter.insertWidget(0, desired_h[0])
            self.top_h_splitter.insertWidget(1, desired_h[1])
            if len(sizes) == 2 and sum(sizes) > 0:
                self.top_h_splitter.setSizes([sizes[1], sizes[0]])

        clocks_pos = str(settings.get("clocks_position", "top")).lower()
        desired_r = (
            [self.clocks_widget, self.right_workspace]
            if clocks_pos == "top"
            else [self.right_workspace, self.clocks_widget]
        )
        if self.right_v_splitter.widget(0) is not desired_r[0]:
            self.right_v_splitter.insertWidget(0, desired_r[0])
            self.right_v_splitter.insertWidget(1, desired_r[1])

        ana_pos = str(settings.get("analysis_position", "bottom")).lower()
        desired_m = (
            [self.engine_dock, self.top_h_splitter]
            if ana_pos == "top"
            else [self.top_h_splitter, self.engine_dock]
        )
        if self.main_v_splitter.widget(0) is not desired_m[0]:
            self.main_v_splitter.insertWidget(0, desired_m[0])
            self.main_v_splitter.insertWidget(1, desired_m[1])

        # Propagate settings + theme tokens to every child panel
        self.board_container.apply_settings(settings, self._theme)
        self.clocks_widget.apply_settings(settings, self._theme)
        self.right_workspace.apply_settings(settings, self._theme)
        self.engine_dock.apply_settings(settings, self._theme)

        # Rebuild menus & toolbar icons so theme tint & language update instantly
        self._rebuild_menubar()
        self._rebuild_toolbar()
        if lang_changed:
            self._refresh_status_bar_from_game(self.controller.get_game_payload())

        if restore_geometry:
            self._restore_layout_geometry(settings)

    def _restore_layout_geometry(self, settings: dict[str, Any]) -> None:
        b64 = str(settings.get("window_geometry_b64") or "").strip()
        if b64:
            try:
                self.restoreGeometry(QByteArray.fromBase64(b64.encode("ascii")))
            except Exception:
                logger.debug("Failed to restore window geometry", exc_info=True)
        sp_map = settings.get("splitter_states") or {}
        if isinstance(sp_map, dict) and any(sp_map.values()):
            for key, widget in (
                ("main_v", self.main_v_splitter),
                ("top_h", self.top_h_splitter),
                ("right_v", self.right_v_splitter),
                ("movelist_v", self.right_workspace.v_splitter),
            ):
                raw = sp_map.get(key)
                if raw:
                    try:
                        widget.restoreState(QByteArray.fromBase64(str(raw).encode("ascii")))
                    except Exception:
                        logger.debug("Failed to restore splitter state %s", key, exc_info=True)
        else:
            self.main_v_splitter.setSizes([660, 175])
            self.top_h_splitter.setSizes([760, 620])

    def _save_layout_geometry(self) -> None:
        try:
            geom_b64 = bytes(self.saveGeometry().toBase64()).decode("ascii")
            splitters = {
                "main_v": bytes(self.main_v_splitter.saveState().toBase64()).decode("ascii"),
                "top_h": bytes(self.top_h_splitter.saveState().toBase64()).decode("ascii"),
                "right_v": bytes(self.right_v_splitter.saveState().toBase64()).decode("ascii"),
                "movelist_v": bytes(self.right_workspace.v_splitter.saveState().toBase64()).decode("ascii"),
            }
            self.controller.store.update_settings(
                {"window_geometry_b64": geom_b64, "splitter_states": splitters}
            )
        except Exception:
            logger.debug("Failed to save window/splitter layout geometry", exc_info=True)

    # ------------------------------------------------------------------
    # Controller Signal Handlers
    # ------------------------------------------------------------------
    def _on_settings_changed(self, settings: dict[str, Any]) -> None:
        self._apply_all_settings(settings, restore_geometry=False)

    def _on_game_changed(self, payload: dict[str, Any]) -> None:
        ply_count = int(payload.get("ply", 0))
        if ply_count > self._last_ply_count:
            moves = payload.get("moves") or []
            was_capture = bool(moves[-1].get("is_capture")) if moves else False
            self._play_sound("capture" if was_capture else "move")
        self._last_ply_count = ply_count

        states = payload.get("states") or []
        vp = int(payload.get("view_ply", payload.get("ply", 0)))
        cur_fen = str(states[vp]["fen"] if 0 <= vp < len(states) else payload.get("fen") or "")
        pos_changed = cur_fen != self._last_viewed_fen
        self._last_viewed_fen = cur_fen
        self.engine_dock.set_current_fen(cur_fen)
        if pos_changed:
            self.board_container.set_hint_arrow(None)
            loaded = self.controller.get_loaded_slots()
            for s_num in range(1, 5):
                meta = loaded.get(f"engine{s_num}") or {}
                if not meta.get("locked"):
                    self.board_container.set_pv_arrow(s_num, None)

        self.board_container.update_from_game(payload)
        self.clocks_widget.update_players(
            str(payload.get("black_name") or tr("human")),
            str(payload.get("white_name") or tr("human")),
        )
        self.right_workspace.update_from_game(payload)
        self.right_workspace.update_temp_games(self.controller.list_temp_games())
        self._refresh_status_bar_from_game(payload)

    def _refresh_status_bar_from_game(self, payload: dict[str, Any]) -> None:
        if payload.get("terminal"):
            self.st_turn.setText(
                tr(
                    "game_over_fmt",
                    result=payload.get("result", "*"),
                    reason=payload.get("reason", ""),
                )
            )
        else:
            turn = payload.get("turn", "black")
            self.st_turn.setText(tr("turn_black") if turn == "black" else tr("turn_red"))
        self.st_level.setText(self.controller.level_summary_text())
        ply = int(payload.get("view_ply", payload.get("ply", 0)))
        total = int(payload.get("ply", 0))
        prof = str(payload.get("rules_profile", "project"))
        self.st_ply.setText(f"{tr('ply_fmt', ply=ply, total=total)} | {prof}")
        self._refresh_play_mode_indicators()

    def _refresh_play_mode_indicators(self) -> None:
        pm = self.controller.play_mode_info()
        mode = pm["mode"]
        demo_active = bool(self.controller.demo_running)
        if hasattr(self, "_act_play_vs_bot_first"):
            self._act_play_vs_bot_first.setChecked(mode == "vs_bot_black")
            self._act_play_vs_bot_second.setChecked(mode == "vs_bot_red")
            self._act_play_hvh.setChecked(mode == "hvh")
        if hasattr(self, "_act_demo"):
            self._act_demo.setChecked(demo_active)
        self.board_container.set_demo_running(demo_active)
        self.right_workspace.set_demo_running(demo_active)

        state_parts: list[str] = []
        if demo_active:
            state_parts.append("Demo")
        if self.controller._engine_thinking:
            state_parts.append("Thinking...")
        elif not demo_active:
            if mode in ("vs_bot_black", "vs_bot_red"):
                state_parts.append(f"vs {pm['engine_name']}")
            elif mode == "demo":
                state_parts.append("Demo")
            else:
                state_parts.append("2 Players")

        loaded = self.controller.get_loaded_slots()
        if any(bool(v.get("analyzing")) for v in loaded.values()):
            state_parts.append("Analyzing")
        if any(bool(v.get("locked")) for v in loaded.values()):
            state_parts.append("Locked")
        self.st_state.setText(" | ".join(state_parts))

    def _on_clock_tick(self, state: dict[str, Any]) -> None:
        self.clocks_widget.update_clocks(state)
        self.board_container.update_clocks(state)
        if state.get("level_summary"):
            self.st_level.setText(str(state["level_summary"]))
        is_inf = str(state.get("mode") or self.controller.time_control.mode).lower() == "infinite"
        if hasattr(self, "_act_infinite"):
            self._act_infinite.blockSignals(True)
            self._act_infinite.setChecked(is_inf)
            self._act_infinite.blockSignals(False)
        if hasattr(self, "_tb_infinite"):
            self._tb_infinite.blockSignals(True)
            self._tb_infinite.setChecked(is_inf)
            self._tb_infinite.blockSignals(False)

    def _on_loaded_slots_changed(self, loaded: dict[str, dict[str, Any]]) -> None:
        self.engine_dock.update_loaded_slots(loaded)
        any_analyzing = any(bool(v.get("analyzing")) for v in loaded.values())
        self.board_container.set_analyzing(any_analyzing)
        self.right_workspace.set_analyzing(any_analyzing)
        self._refresh_play_mode_indicators()
        self._refresh_engine_menu_titles(loaded)

    def _on_engine_info(self, info: dict[str, Any]) -> None:
        self.engine_dock.on_engine_info(info)
        slot_num = int(info.get("slot_num") or 1)
        mpv = int(info.get("multipv") or 1)
        if mpv == 1:
            path = info.get("pv_first_path")
            if path and len(path) >= 2:
                self.board_container.set_pv_arrow(slot_num, path)
            if slot_num == 1 and info.get("eval_first_mover_cp") is not None:
                self.board_container.set_eval(
                    int(info["eval_first_mover_cp"]),
                    str(info.get("score_text_first_mover") or info.get("score_text") or ""),
                )

    def _on_engine_bestmove(self, res: dict[str, Any]) -> None:
        if not res.get("auto_applied"):
            path = res.get("path")
            if path and len(path) >= 2:
                self.board_container.set_hint_arrow(path)

    def _on_engine_status(self, status: dict[str, Any]) -> None:
        state = str(status.get("state") or "")
        if state == "analysis_starting":
            slot_num = int(status.get("slot_num") or 0)
            if 1 <= slot_num <= 4:
                self.engine_dock.slot_boxes[slot_num].clear_window()
                self.board_container.set_pv_arrow(slot_num, None)
            return
        if state == "thinking":
            slot_num = int(status.get("slot_num") or 0)
            if 1 <= slot_num <= 4:
                self.engine_dock.prepare_play_slot(
                    slot_num, str(status.get("engine_name") or "")
                )
                self.board_container.set_pv_arrow(slot_num, None)
            self._refresh_play_mode_indicators()
            return
        if state in ("idle", "error", "demo_started", "demo_stopped"):
            self._refresh_play_mode_indicators()
            return
        if state == "speedtest_done":
            if status.get("source") == "dialog":
                return
            res = status.get("result") or {}
            lines = [
                f"Core Perft(5): {res.get('core_perft_nodes', 0):,} nodes in {res.get('core_perft_ms', 0):.1f} ms "
                f"({'OK' if res.get('core_perft_exact') else 'MISMATCH'})",
            ]
            eng = res.get("engine")
            if isinstance(eng, dict):
                lines.extend(
                    [
                        "",
                        f"Engine:  {eng.get('name', status.get('engine_id', ''))}",
                        f"Threads: {eng.get('threads', 1)}",
                        f"Depth:   {eng.get('depth', 0)}",
                        f"Nodes:   {eng.get('nodes', 0):,}",
                        f"NPS:     {eng.get('nps', 0):,} ({eng.get('nps', 0) / 1000.0:,.1f} kN/s)",
                        f"Time:    {eng.get('elapsed_ms', 0):.1f} ms",
                        f"Best:    {eng.get('best_move', '-')}",
                    ]
                )
            else:
                lines.append("\n(No runnable engine found for engine benchmark)")
            if not self._is_headless:
                QMessageBox.information(self, tr("dlg_speedtest"), "\n".join(lines))

    def _on_play_mode_changed(self, info: dict[str, Any]) -> None:
        if info.get("reset_game"):
            self._current_pdn_path = None
            self._current_pdn_is_multi = False
        mode = str(info.get("mode") or "")
        if mode == "vs_bot_red":
            self.board_container.set_flipped(True)
        elif mode == "vs_bot_black":
            self.board_container.set_flipped(False)
        self.engine_dock.clear_transient_play_slots()
        self._rebuild_menubar()
        self._refresh_play_mode_indicators()

    def _on_pdn_source_changed(self, path: Any, is_multi: bool) -> None:
        self._current_pdn_path = Path(path) if path is not None else None
        self._current_pdn_is_multi = bool(is_multi) if path is not None else False

    def _on_tournament_event(self, ev: dict[str, Any]) -> None:
        t = ev.get("tournament")
        if isinstance(t, dict):
            self.right_workspace.update_tournament(t)

    def _set_status_msg(self, text: str) -> None:
        self.st_msg.setText(str(text))

    def _on_error(self, title: str, message: str) -> None:
        self.st_msg.setText(f"{title}: {message}")
        if not self._is_headless:
            QMessageBox.warning(self, title, message)

    # ------------------------------------------------------------------
    # Unified Action Dispatcher (from Context Menus & Nav Bars)
    # ------------------------------------------------------------------
    def _dispatch_action(self, action: str, payload: Any) -> None:
        c = self.controller
        if action == "toggle_setting":
            key, val = payload
            c.update_settings({key: val})
        elif action == "new_game":
            self._action_new_game()
        elif action == "copy_to_temp":
            self._copy_game_to_temp()
        elif action == "load_temp_game":
            c.load_temp_game(int(payload))
        elif action == "delete_temp_game":
            c.delete_temp_game(int(payload))
            self.right_workspace.update_temp_games(c.list_temp_games())
        elif action == "open_appearance":
            self._open_appearance_dialog(int(payload or 0))
        elif action == "setup_position":
            self._open_setup_position()
        elif action == "open_game_data":
            self._open_game_data_dialog()
        elif action == "open_engine_manager":
            self._open_engine_manager(int(payload or 0))
        elif action == "open_levels":
            self._open_levels_dialog()
        elif action == "open_tournament":
            self._open_tournament_dialog()
        elif action == "stop_tournament":
            c.stop_tournament()
        elif action == "jump_first":
            c.jump_to_ply(0)
        elif action == "jump_last":
            c.jump_to_ply(c.session.total_plies)
        elif action == "step_ply":
            c.step_ply(int(payload))
        elif action == "replay_forward":
            c.start_auto_replay(1)
        elif action == "replay_backward":
            c.start_auto_replay(-1)
        elif action == "play_or_move_now":
            if c._engine_thinking:
                c.move_now()
            else:
                c.request_engine_move(apply_move_flag=True, auto_continue=False)
        elif action == "cancel_calculating":
            c.cancel_calculating()
        elif action == "toggle_demo":
            self._toggle_demo()
        elif action == "start_demo":
            c.start_demo()
        elif action == "stop_demo":
            c.stop_demo()
        elif action == "toggle_analyze":
            if payload:
                c.start_analysis(1)
            else:
                c.stop_analysis(None)
        elif action == "set_clock_paused":
            c.set_clock_paused(bool(payload))
        elif action == "adjust_clocks":
            b_ms, r_ms = payload
            c.adjust_clocks(black_ms=b_ms, red_ms=r_ms)
        elif action == "reset_clocks":
            c.reset_clocks()
        elif action == "set_move_comment":
            ply, text = payload
            c.set_move_comment(int(ply), str(text))
        elif action == "set_move_nag":
            ply, nag = payload
            c.set_move_nag(int(ply), str(nag))
        elif action == "toggle_diagram_mark":
            c.toggle_diagram_mark(int(payload))
        elif action == "clear_move_engine_output":
            c.clear_move_engine_output(int(payload))
        elif action == "cut_beginning":
            c.cut_beginning(int(payload))
        elif action == "cut_end":
            c.cut_end(int(payload))
        elif action == "copy_fen":
            self._copy_fen_to_clipboard()
        elif action == "import_pdn_text":
            try:
                c.import_pdn(str(payload))
            except Exception as exc:
                self._on_error("Import PDN Failed", str(exc))
        elif action == "status_msg":
            self._set_status_msg(str(payload))
        elif action == "slot_start_analysis":
            c.start_analysis(int(payload))
        elif action == "slot_stop_analysis":
            c.stop_analysis(int(payload))
        elif action == "slot_analyze_only":
            slot_num = int(payload)
            for i in range(1, 5):
                if i != slot_num:
                    c.stop_analysis(i)
            c.start_analysis(slot_num)
        elif action == "slot_lock":
            slot_num, locked = payload
            c.set_slot_locked(int(slot_num), bool(locked))
        elif action == "slot_goto_lock":
            fen = c.get_slot_lock_fen(int(payload))
            if fen:
                c.set_position_fen(fen)
        elif action == "slot_pause":
            slot_num, paused = payload
            c.set_slot_paused(int(slot_num), bool(paused))
        elif action == "slot_configure":
            self._open_engine_options(int(payload))
        elif action == "slot_clear_hash":
            c.clear_hash(int(payload))
        elif action == "slot_multipv":
            slot_num, mpv = payload
            c.set_slot_multipv(int(slot_num), int(mpv))
        elif action == "slot_close":
            c.unload_engine_slot(int(payload))
        elif action == "slot_restart":
            c.restart_engine_slot(int(payload))
        elif action == "open_variation_board":
            if isinstance(payload, (tuple, list)) and len(payload) >= 3:
                pv_notations, eng_name, slot_num = payload[0], payload[1], int(payload[2])
            else:
                pv_notations, eng_name = payload
                slot_num = None
            self._open_variation_board(pv_notations, eng_name, slot_num=slot_num)
        elif action == "make_analyzed_move":
            if payload:
                self._on_kbd_notation_move(str(payload))

    # ------------------------------------------------------------------
    # Board & Move Actions
    # ------------------------------------------------------------------
    def _on_board_move_requested(self, path: list[int]) -> None:
        try:
            self.controller.make_move_by_path(path, truncate_at_view=True)
        except Exception as exc:
            self._on_error("Illegal Move", str(exc))

    def _on_kbd_notation_move(self, notation: str) -> None:
        try:
            self.controller.make_move_by_notation(notation, truncate_at_view=True)
        except Exception as exc:
            self._on_error("Invalid Move Notation", str(exc))

    def _action_new_game(self, rules_profile: str | None = None) -> None:
        self._current_pdn_path = None
        self._current_pdn_is_multi = False
        self.controller.new_game(rules_profile=rules_profile)

    def _action_play_vs_bot(self, human_side: str = "black", engine_id: str | None = None) -> None:
        self._current_pdn_path = None
        self._current_pdn_is_multi = False
        self.board_container.set_flipped(human_side == "red")
        self.controller.play_vs_engine(engine_id=engine_id, human_side=human_side, reset_game=True)

    def _action_select_bot_engine(self, engine_id: str) -> None:
        pm = self.controller.play_mode_info()
        human_side = "red" if pm["mode"] == "vs_bot_red" else "black"
        self.controller.play_vs_engine(engine_id=engine_id, human_side=human_side, reset_game=False)

    def _action_play_hvh(self) -> None:
        self.controller.play_human_vs_human(reset_game=False)

    def _show_play_mode_popup(self) -> None:
        pm = self.controller.play_mode_info()
        menu = QMenu(self)
        grp = QActionGroup(menu)
        grp.setExclusive(True)
        for tr_key, mode_key, handler in (
            ("act_play_vs_bot_first", "vs_bot_black", lambda: self._action_play_vs_bot("black")),
            ("act_play_vs_bot_second", "vs_bot_red", lambda: self._action_play_vs_bot("red")),
            ("act_play_hvh", "hvh", self._action_play_hvh),
        ):
            act = menu.addAction(tr(tr_key), handler)
            act.setCheckable(True)
            act.setChecked(pm["mode"] == mode_key)
            grp.addAction(act)

        engines_list = self.controller.list_engines()
        if engines_list:
            menu.addSeparator()
            active_bot_id = pm.get("engine_id") or ""
            opp_grp = QActionGroup(menu)
            opp_grp.setExclusive(True)
            for eng in engines_list:
                eid = str(eng.get("id") or "")
                ename = str(eng.get("name") or eid)
                act = menu.addAction(
                    f"Bot: {ename}",
                    lambda _=False, target_id=eid: self._action_select_bot_engine(target_id),
                )
                act.setCheckable(True)
                act.setChecked(eid == active_bot_id)
                opp_grp.addAction(act)

        geom = self.toolbar.actionGeometry(self._tb_bot) if hasattr(self, "_tb_bot") else None
        if geom is not None and not geom.isNull():
            gpos = self.toolbar.mapToGlobal(geom.bottomLeft())
        else:
            gpos = self.toolbar.mapToGlobal(QPoint(96, self.toolbar.height()))
        menu.exec(gpos)

    def _action_open_pdn_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("act_open_file"),
            str(self.controller.saved_games_dir),
            "PDN/PGN Files (*.pdn *.pgn);;All Files (*.*)",
        )
        if not path:
            return
        self._open_recent_file(path)

    def _open_recent_file(self, path: str) -> None:
        try:
            self.controller.open_pdn_file(path, index=0)
            self._rebuild_recent_menu()
        except Exception as exc:
            self._on_error("Open File Failed", str(exc))

    def _check_pdn_game_count(self, path: Path) -> int:
        if not path.is_file():
            return 0
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            return len(index_pdn_games(text))
        except Exception:
            return 0

    def _action_save_pdn(self) -> None:
        if self._current_pdn_path is not None:
            game_count = self._check_pdn_game_count(self._current_pdn_path)
            if self._current_pdn_is_multi or game_count > 1:
                if not self._is_headless:
                    reply = QMessageBox.warning(
                        self,
                        tr("act_save"),
                        bi(
                            f"'{self._current_pdn_path.name}' is a multi-game PDN database ({max(game_count, 2)} games).\n"
                            "Saving directly would overwrite and delete the other games.\n\n"
                            "Choose 'Save As...' to save the current game to a new file?",
                            f"'{self._current_pdn_path.name}' เป็นไฟล์ฐานข้อมูลหลายเกม ({max(game_count, 2)} เกม)\n"
                            "การบันทึกทับโดยตรงจะลบเกมอื่นทั้งหมดในไฟล์\n\n"
                            "ต้องการใช้ 'บันทึกเป็น...' เพื่อบันทึกเกมนี้เป็นไฟล์ใหม่หรือไม่?",
                        ),
                        QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
                        QMessageBox.StandardButton.Save,
                    )
                    if reply != QMessageBox.StandardButton.Save:
                        return
                self._action_save_pdn_as()
                return
            try:
                self.controller.save_pdn_file(self._current_pdn_path)
                self._rebuild_recent_menu()
                return
            except Exception as exc:
                self._on_error("Save Failed", str(exc))
                return
        self._action_save_pdn_as()

    def _action_save_pdn_as(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("act_save_as"),
            str(self.controller.saved_games_dir / "game.pdn"),
            "PDN Files (*.pdn);;PGN Files (*.pgn);;All Files (*.*)",
        )
        if not path:
            return
        try:
            self._current_pdn_path = self.controller.save_pdn_file(path)
            self._current_pdn_is_multi = False
            self._rebuild_recent_menu()
        except Exception as exc:
            self._on_error("Save As Failed", str(exc))

    def _copy_pdn_to_clipboard(self) -> None:
        QApplication.clipboard().setText(self.controller.export_pdn())
        self._set_status_msg("Copied PDN/PGN to clipboard")

    def _copy_notation_to_clipboard(self) -> None:
        QApplication.clipboard().setText(self.controller.export_notation())
        self._set_status_msg("Copied notation to clipboard")

    def _paste_pdn_from_clipboard(self) -> None:
        text = QApplication.clipboard().text().strip()
        if not text:
            return
        try:
            self.controller.import_pdn(text)
            self._set_status_msg("Loaded PDN/PGN from clipboard")
        except Exception as exc:
            self._on_error("Paste PDN Failed", str(exc))

    def _copy_game_to_temp(self) -> None:
        self.controller.copy_game_to_temp()
        self.right_workspace.update_temp_games(self.controller.list_temp_games())

    def _copy_fen_to_clipboard(self) -> None:
        payload = self.controller.get_game_payload()
        states = payload.get("states") or []
        vp = int(payload.get("view_ply", payload.get("ply", 0)))
        fen = states[vp]["fen"] if 0 <= vp < len(states) else payload.get("fen", "")
        QApplication.clipboard().setText(str(fen))
        self._set_status_msg(f"Copied FEN: {fen}")

    def _paste_fen_from_clipboard(self) -> None:
        fen = QApplication.clipboard().text().strip()
        if not fen:
            return
        try:
            self.controller.set_position_fen(fen)
            self._set_status_msg(f"Loaded FEN: {fen}")
        except Exception as exc:
            self._on_error("Paste FEN Failed", str(exc))

    def _copy_analyses_to_clipboard(self) -> None:
        text = self.engine_dock.copy_all_analyses()
        QApplication.clipboard().setText(text)
        self._set_status_msg("Copied engine analyses to clipboard")

    def _action_goto_move(self) -> None:
        total = self.controller.session.total_plies
        ply, ok = QInputDialog.getInt(
            self,
            tr("act_goto_move"),
            f"Ply (0..{total}):",
            self.controller.session.view_ply,
            0,
            max(0, total),
        )
        if ok:
            self.controller.jump_to_ply(ply)

    def _toggle_demo(self) -> None:
        if self.controller.demo_running or (
            self.controller.black_controller != "human"
            and self.controller.red_controller != "human"
        ):
            self.controller.stop_demo()
        else:
            self.controller.start_demo()

    def _toggle_replay(self) -> None:
        if self.controller.auto_replay_running:
            self.controller.stop_auto_replay()
        else:
            self.controller.start_auto_replay(1)

    def _toggle_flip_board(self) -> None:
        self.board_container.set_flipped(not self.board_container.is_flipped())

    def _toggle_infinite_level(self) -> None:
        if self.controller.time_control.mode == "infinite":
            self.controller.set_time_control(
                {"mode": "movetime", "movetime_ms": self.controller.settings.default_movetime_ms},
                label="",
            )
            self.controller.stop_analysis(1)
        else:
            self.controller.set_time_control({"mode": "infinite"}, label="Infinite")
            if self.controller.list_engines():
                self.controller.start_analysis(1)
        is_inf = self.controller.time_control.mode == "infinite"
        if hasattr(self, "_act_infinite"):
            self._act_infinite.setChecked(is_inf)
        if hasattr(self, "_tb_infinite"):
            self._tb_infinite.setChecked(is_inf)

    def _nudge_level(self, delta: int) -> None:
        tc = self.controller.time_control
        if tc.mode == "movetime":
            new_ms = max(50, min(60_000, int(tc.movetime_ms * (1.5 if delta > 0 else 0.67))))
            self.controller.set_time_control({"mode": "movetime", "movetime_ms": new_ms})
        elif tc.mode == "depth":
            new_d = max(1, min(30, int((tc.depth or 8) + delta)))
            self.controller.set_time_control({"mode": "depth", "depth": new_d})
        elif tc.mode == "fischer":
            factor = 1.5 if delta > 0 else 0.67
            new_base = max(10_000, min(3_600_000, int(tc.btime_ms * factor)))
            self.controller.set_time_control(
                {
                    "mode": "fischer",
                    "btime_ms": new_base,
                    "wtime_ms": new_base,
                    "binc_ms": tc.binc_ms,
                    "winc_ms": tc.winc_ms,
                    "move_overhead_ms": tc.move_overhead_ms,
                }
            )
        else:
            self.controller.set_time_control({"mode": "movetime", "movetime_ms": 500 if delta > 0 else 200})

    def _toggle_maximize_board(self, checked: bool) -> None:
        self._board_maximized = bool(checked)
        if self._board_maximized:
            self._pre_max_visibility = {
                "clocks": self.clocks_widget.isVisible(),
                "right": self.right_v_splitter.isVisible(),
                "analysis": self.engine_dock.isVisible(),
            }
            self.right_v_splitter.setVisible(False)
            self.engine_dock.setVisible(False)
        else:
            self.right_v_splitter.setVisible(self._pre_max_visibility.get("right", True))
            self.clocks_widget.setVisible(self._pre_max_visibility.get("clocks", True))
            self.engine_dock.setVisible(self._pre_max_visibility.get("analysis", True))

    # ------------------------------------------------------------------
    # Board Transformations (Position Menu)
    # ------------------------------------------------------------------
    def _current_board_turn(self) -> tuple[list[int], str]:
        st = self.controller.session.viewed_state
        return list(st.board), ("black" if st.turn == BLACK else "red")

    def _mirror_board_horizontal(self) -> None:
        board, turn = self._current_board_turn()
        new_b = [EMPTY] * 32
        for sq, piece in enumerate(board):
            if piece == EMPTY:
                continue
            r, c = index_to_coord(sq)
            mc = 7 - c
            # If mirrored col is light square (shouldn't happen on odd-parity rows when flipped? Actually (r+(7-c))%2 == 1-(r+c)%2 -> flip row too?
            # In checkers 8x8 horizontal mirror maps dark (r,c) -> light (r,7-c), so 180-deg flip or rank-preserving shift!
            # Preserving playable dark squares: map offset o -> 3 - o within same row.
            offset = sq % 4
            new_sq = (sq - offset) + (3 - offset)
            new_b[new_sq] = piece
        try:
            self.controller.set_position_board(new_b, turn=turn)
        except Exception as exc:
            self._on_error("Mirror Horizontal", str(exc))

    def _mirror_board_vertical(self) -> None:
        board, turn = self._current_board_turn()
        new_b = [EMPTY] * 32
        for sq, piece in enumerate(board):
            if piece == EMPTY:
                continue
            r, c = index_to_coord(sq)
            # 180-degree vertical+color mirror onto valid dark square
            nr, nc = 7 - r, 7 - c
            nsq = coord_to_index(nr, nc)
            if nsq is not None:
                # Avoid illegal man on promotion row by promoting if needed
                if piece == BLACK_MAN and nr == 0:
                    piece = BLACK_KING
                elif piece == RED_MAN and nr == 7:
                    piece = RED_KING
                new_b[nsq] = piece
        try:
            self.controller.set_position_board(new_b, turn=turn)
        except Exception as exc:
            self._on_error("Mirror Vertical", str(exc))

    def _switch_board_colors(self) -> None:
        board, turn = self._current_board_turn()
        swap = {
            EMPTY: EMPTY,
            BLACK_MAN: RED_MAN,
            RED_MAN: BLACK_MAN,
            BLACK_KING: RED_KING,
            RED_KING: BLACK_KING,
        }
        new_b = [EMPTY] * 32
        for sq, piece in enumerate(board):
            if piece == EMPTY:
                continue
            r, c = index_to_coord(sq)
            nsq = coord_to_index(7 - r, 7 - c)
            if nsq is not None:
                new_b[nsq] = swap[piece]
        new_turn = "red" if turn == "black" else "black"
        try:
            self.controller.set_position_board(new_b, turn=new_turn)
        except Exception as exc:
            self._on_error("Switch Colors", str(exc))

    # ------------------------------------------------------------------
    # EPD Position List & Balanced Opening Helpers
    # ------------------------------------------------------------------
    def _action_open_epd(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("act_epd_open"),
            str(self.controller.saved_games_dir),
            "Position Files (*.epd *.fen *.txt);;All Files (*.*)",
        )
        if not path:
            return
        lines = [
            ln.strip()
            for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        if not lines:
            return
        self._epd_positions = lines
        self._epd_index = 0
        try:
            self.controller.set_position_fen(lines[0])
            self._set_status_msg(f"EPD 1/{len(lines)}: {Path(path).name}")
        except Exception as exc:
            self._on_error("Open EPD Failed", str(exc))

    def _action_epd_add_current(self) -> None:
        fen = self.controller.get_game_payload().get("fen", "")
        if fen:
            self._epd_positions.append(str(fen))
            self._epd_index = len(self._epd_positions) - 1
            self._set_status_msg(f"Added position #{len(self._epd_positions)} to EPD list")

    def _action_epd_add_clip(self) -> None:
        fen = QApplication.clipboard().text().strip()
        if fen:
            self._epd_positions.append(fen)
            self._epd_index = len(self._epd_positions) - 1
            self._set_status_msg(f"Added clipboard FEN #{len(self._epd_positions)}")

    def _step_epd(self, delta: int) -> None:
        if not self._epd_positions:
            return
        self._epd_index = (self._epd_index + delta) % len(self._epd_positions)
        try:
            self.controller.set_position_fen(self._epd_positions[self._epd_index])
            self._set_status_msg(f"EPD {self._epd_index + 1}/{len(self._epd_positions)}")
        except Exception as exc:
            self._on_error("EPD Navigation Failed", str(exc))

    def _action_save_epd(self) -> None:
        if not self._epd_positions:
            self._action_epd_add_current()
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("act_epd_save"),
            str(self.controller.saved_games_dir / "positions.epd"),
            "EPD Files (*.epd *.fen);;All Files (*.*)",
        )
        if path:
            Path(path).write_text("\n".join(self._epd_positions) + "\n", encoding="utf-8")
            self._set_status_msg(f"Saved {len(self._epd_positions)} positions to {Path(path).name}")

    def _action_generate_balanced_opening(self) -> None:
        lines = generate_openings(16, opening_plies=2, seed=random.randint(1, 999999))
        if not lines:
            return
        self._current_pdn_path = None
        self._current_pdn_is_multi = False
        chosen = random.choice(lines)
        self.controller.apply_opening_moves(list(chosen.moves), label=chosen.label)

    def _action_speedtest(self) -> None:
        self.controller.speedtest_engine_async(source="menu")

    def _show_pdn_text_dialog(self) -> None:
        from .dialogs.pdn_browser import _RawPdnPopup

        dlg = _RawPdnPopup(
            "PDN / PGN",
            self.controller.export_pdn(),
            self.controller.settings.theme,
            parent=self,
        )
        dlg.exec()

    def _show_system_info(self) -> None:
        info = (
            f"MakhosArena Native Qt6 Desktop\n"
            f"OS: {platform.platform()}\n"
            f"Python: {sys.version.split()[0]}\n"
            f"CPU Cores: {os.cpu_count() or 1}\n"
            f"Data Dir: {self.controller.store.data_dir}"
        )
        QMessageBox.information(self, tr("act_system_info"), info)

    # ------------------------------------------------------------------
    # Lazy Dialog Openers (exact contract with `makhos_arena.gui.dialogs`)
    # ------------------------------------------------------------------
    def _open_engine_manager(self, initial_tab: int = 0) -> None:
        from .dialogs import EngineManagerDialog

        dlg = EngineManagerDialog(self.controller, parent=self, initial_tab=initial_tab)
        dlg.exec()

    def _open_engine_options(self, slot_num: int) -> None:
        from .dialogs import EngineOptionsDialog

        dlg = EngineOptionsDialog(self.controller, slot_num, parent=self)
        dlg.exec()

    def _open_tournament_dialog(self) -> None:
        from .dialogs import TournamentDialog

        dlg = TournamentDialog(self.controller, parent=self)
        if dlg.exec() == dlg.DialogCode.Accepted:
            self.right_workspace.tabs.setCurrentIndex(1)

    def _open_levels_dialog(self) -> None:
        from .dialogs import LevelsDialog

        dlg = LevelsDialog(self.controller, parent=self)
        dlg.exec()
        self.st_level.setText(self.controller.level_summary_text())

    def _open_setup_position(self) -> None:
        from .dialogs import SetupPositionDialog

        dlg = SetupPositionDialog(self.controller, parent=self)
        dlg.exec()

    def _track_modeless_dialog(self, dlg: Any) -> None:
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._modeless_dialogs.append(dlg)

        def _prune(_obj: Any = None, target: Any = dlg) -> None:
            try:
                self._modeless_dialogs.remove(target)
            except ValueError:
                pass
            if self._debug_log_dialog is target:
                self._debug_log_dialog = None

        if hasattr(dlg, "finished"):
            dlg.finished.connect(_prune)
        dlg.destroyed.connect(_prune)

    def _open_pdn_browser(self) -> None:
        from .dialogs import PdnBrowserDialog

        dlg = PdnBrowserDialog(
            self.controller,
            parent=self,
            initial_path=str(self._current_pdn_path) if self._current_pdn_path else None,
        )
        self._track_modeless_dialog(dlg)
        dlg.show()

    def _open_auto_analysis(self) -> None:
        from .dialogs import AutoAnalysisDialog

        dlg = AutoAnalysisDialog(self.controller, parent=self)
        dlg.exec()

    def _open_debug_log_dialog(self) -> None:
        if self._debug_log_dialog is not None:
            try:
                self._debug_log_dialog.show()
                self._debug_log_dialog.raise_()
                self._debug_log_dialog.activateWindow()
                return
            except RuntimeError:
                self._debug_log_dialog = None

        from .dialogs import DebugLogDialog

        dlg = DebugLogDialog(self.controller, parent=self)
        self._debug_log_dialog = dlg
        self._track_modeless_dialog(dlg)
        dlg.show()

    def _open_appearance_dialog(self, initial_section: int = 0) -> None:
        from .dialogs import AppearanceDialog

        dlg = AppearanceDialog(self.controller, parent=self, initial_section=initial_section)
        dlg.exec()

    def _open_game_data_dialog(self) -> None:
        from .dialogs import GameDataDialog

        dlg = GameDataDialog(self.controller, parent=self)
        dlg.exec()

    def _open_variation_board_default(self) -> None:
        pv = self.engine_dock.slot_boxes[1].latest_best_pv()
        name = self.engine_dock.slot_boxes[1]._slot_meta.get("name") or "Engine 1"
        self._open_variation_board(pv, str(name), slot_num=1)

    def _open_variation_board(
        self,
        pv_notations: list[str],
        engine_name: str = "",
        *,
        slot_num: int | None = None,
    ) -> None:
        from .dialogs import VariationBoardDialog

        fen = ""
        if slot_num is not None:
            locked_fen = self.controller.get_slot_lock_fen(slot_num)
            if locked_fen:
                fen = locked_fen
        if not fen:
            payload = self.controller.get_game_payload()
            states = payload.get("states") or []
            vp = int(payload.get("view_ply", payload.get("ply", 0)))
            fen = str(states[vp]["fen"] if 0 <= vp < len(states) else payload.get("fen", ""))
        dlg = VariationBoardDialog(
            self.controller,
            str(fen),
            list(pv_notations),
            engine_name=engine_name,
            parent=self,
        )
        self._track_modeless_dialog(dlg)
        dlg.show()

    def _open_about_dialog(self) -> None:
        from .dialogs import AboutDialog

        dlg = AboutDialog(self.controller, parent=self)
        dlg.exec()

    # ------------------------------------------------------------------
    # Subtle Windows Native Sound Cues (non-blocking, silent headless)
    # ------------------------------------------------------------------
    def _play_sound(self, kind: str) -> None:
        if self._is_headless or not self.controller.settings.sound_enabled:
            return
        if sys.platform != "win32":
            return

        def _beep() -> None:
            try:
                import winsound

                if kind == "capture":
                    winsound.Beep(620, 42)
                else:
                    winsound.Beep(440, 28)
            except Exception:
                pass

        threading.Thread(target=_beep, daemon=True).start()

    # ------------------------------------------------------------------
    # Clean Shutdown & Geometry Persistence
    # ------------------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_layout_geometry()
        for dlg in list(self._modeless_dialogs):
            try:
                dlg.close()
            except Exception:
                pass
        self._modeless_dialogs.clear()
        if self._owns_controller:
            self.controller.shutdown()
        super().closeEvent(event)


def run_qt_app(
    data_dir: str | Path | None = None,
    width: int = 1440,
    height: int = 900,
) -> int:
    """Launch the native Qt6 MakhosArena desktop workstation."""
    QLocale.setDefault(QLocale.c())
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("MakhosArena")
    app.setOrganizationName("MakhosArena")
    app.setStyle("Fusion")

    icon = _find_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    win = ArenaMainWindow(data_dir=data_dir, width=width, height=height)
    win.show()
    return int(app.exec())
