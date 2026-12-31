"""Arena 3.5.1 Right Workspace (`RUPanel`): Move List, Tabs, Eval Graph & Material/FEN Strip.

Implements:
- Top `QTabWidget` with 6 Arena tabs:
  1. Movelist (Fixed 2-column table OR Free-format clickable notation with active yellow
     highlight, NAGs, inline eval/depth/time, comments, diagram mark, plus 37px
     `ZuegeNaviPanel` with Arena right-click power actions)
  2. Tournament (live log, progress bar, Cancel / Last Game / Tournament... buttons)
  3. Table (monospace crosstable + SPRT/LLR/Elo summary)
  4. Results (per-game table: No | B/R | Result | Plies | Reason)
  5. HTML (HTML report preview + Copy HTML / Copy Table to Clipboard)
  6. Temp (scratchpad saved games with `AblagePopupMenu`: Load / Delete / Clear All)
- Bottom `KommStatEroeffPanel` (~110px beveled container):
  - Move Comment box (editable + `ZuglistePopupMenu`)
  - Permanent Eval Graph (`QPainter` clickable bar chart + `StatistiPopupMenu`)
  - 45px bottom strip: Material Difference visual counters | Opening/FEN readout
    (`EroeffPopupMenu`) | Direct Keyboard Move Input `QLineEdit`.
"""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
    QColor,
    QContextMenuEvent,
    QFont,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core import BLACK_KING, BLACK_MAN, RED_KING, RED_MAN, parse_position
from ..pdn import build_pdn_game, format_pdn_game, parse_pdn_fen
from .i18n import tr
from .theme import ThemeTokens, get_theme


class _PowerBtn(QPushButton):
    """Arena navigation button supporting right-click power actions."""

    right_clicked = Signal(QPoint)

    def __init__(self, text: str, tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setToolTip(tooltip)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)


class MoveNavBarWidget(QFrame):
    """Arena 3.5.1 37px `ZuegeNaviPanel` beneath the Move List."""

    nav_action = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("arenaBevelPanel")
        self.setMinimumHeight(37)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 2, 3, 2)
        lay.setSpacing(2)

        self.btn_first = _PowerBtn("|<", "Start (Right-click: -10 plies)")
        self.btn_prev = _PowerBtn("<", "Previous (Right-click: -5 plies)")
        self.btn_next = _PowerBtn(">", "Next (Right-click: +5 plies)")
        self.btn_last = _PowerBtn(">|", "End (Right-click: +10 plies)")
        self.btn_play = _PowerBtn(tr("btn_start"), "Play / Move Now (Right-click: Stop calc)")
        self.btn_demo = _PowerBtn(tr("btn_demo"), "Demo Mode (Right-click: Demo menu)")
        self.btn_analyze = _PowerBtn(tr("btn_analyze"), "Toggle Engine 1 Analysis")
        self.btn_edit = _PowerBtn(tr("btn_edit"), "Set-up a Position (Ctrl+B)")

        for b in (self.btn_first, self.btn_prev, self.btn_next, self.btn_last):
            b.setFixedSize(30, 29)
        self.btn_play.setMinimumSize(46, 29)
        self.btn_demo.setMinimumSize(44, 29)
        self.btn_demo.setCheckable(True)
        self.btn_analyze.setMinimumSize(56, 29)
        self.btn_analyze.setCheckable(True)
        self.btn_edit.setMinimumSize(54, 29)

        for b in (
            self.btn_first,
            self.btn_prev,
            self.btn_next,
            self.btn_last,
            self.btn_play,
            self.btn_demo,
            self.btn_analyze,
            self.btn_edit,
        ):
            lay.addWidget(b)
        lay.addStretch(1)

        self.btn_first.clicked.connect(lambda: self.nav_action.emit("jump_first", None))
        self.btn_prev.clicked.connect(lambda: self.nav_action.emit("step_ply", -1))
        self.btn_next.clicked.connect(lambda: self.nav_action.emit("step_ply", 1))
        self.btn_last.clicked.connect(lambda: self.nav_action.emit("jump_last", None))
        self.btn_play.clicked.connect(lambda: self.nav_action.emit("play_or_move_now", None))
        self.btn_demo.clicked.connect(lambda: self.nav_action.emit("toggle_demo", None))
        self.btn_analyze.clicked.connect(lambda checked: self.nav_action.emit("toggle_analyze", checked))
        self.btn_edit.clicked.connect(lambda: self.nav_action.emit("setup_position", None))

        # Arena 3.5.1 right-click power actions
        self.btn_first.right_clicked.connect(lambda _: self.nav_action.emit("step_ply", -10))
        self.btn_prev.right_clicked.connect(lambda _: self.nav_action.emit("step_ply", -5))
        self.btn_next.right_clicked.connect(lambda _: self.nav_action.emit("step_ply", 5))
        self.btn_last.right_clicked.connect(lambda _: self.nav_action.emit("step_ply", 10))
        self.btn_play.right_clicked.connect(lambda _: self.nav_action.emit("cancel_calculating", None))
        self.btn_demo.right_clicked.connect(self._show_demo_menu)

    def _show_demo_menu(self, gpos: QPoint) -> None:
        menu = QMenu(self)
        a_inf = menu.addAction(tr("ctx_demo_infinite"))
        a_10 = menu.addAction(tr("ctx_demo_start"))
        a_stop = menu.addAction(tr("ctx_demo_stop"))
        menu.addSeparator()
        a_fwd = menu.addAction(tr("act_replay_fwd"))
        a_back = menu.addAction(tr("act_replay_back"))
        chosen = menu.exec(gpos)
        if chosen in (a_inf, a_10):
            self.nav_action.emit("start_demo", None)
        elif chosen == a_stop:
            self.nav_action.emit("stop_demo", None)
        elif chosen == a_fwd:
            self.nav_action.emit("replay_forward", None)
        elif chosen == a_back:
            self.nav_action.emit("replay_backward", None)

    def retranslate(self) -> None:
        self.btn_play.setText(tr("btn_start"))
        self.btn_demo.setText(tr("btn_stop") if self.btn_demo.isChecked() else tr("btn_demo"))
        self.btn_analyze.setText(tr("btn_analyze"))
        self.btn_edit.setText(tr("btn_edit"))

    def set_analyzing(self, active: bool) -> None:
        self.btn_analyze.blockSignals(True)
        self.btn_analyze.setChecked(active)
        self.btn_analyze.blockSignals(False)

    def set_demo_running(self, active: bool) -> None:
        self.btn_demo.blockSignals(True)
        self.btn_demo.setChecked(bool(active))
        self.btn_demo.setText(tr("btn_stop") if active else tr("btn_demo"))
        self.btn_demo.blockSignals(False)


class PermanentEvalGraphWidget(QWidget):
    """Arena 3.5.1 clickable Permanent Eval Graph (`StatistikPanel`)."""

    ply_clicked = Signal(int)
    action_triggered = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._theme = get_theme("arena_warm")
        self._series: list[dict[str, Any]] = []
        self._view_ply: int = 0
        self._scale_cp: int = 400  # 0 = auto, otherwise max cp shown (200/400/800)
        self._settings_snapshot: dict[str, Any] = {}
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self.update()

    def set_settings(self, settings: dict[str, Any]) -> None:
        self._settings_snapshot = dict(settings)

    def set_series(self, series: list[dict[str, Any]], view_ply: int) -> None:
        self._series = list(series)
        self._view_ply = int(view_ply)
        self.update()

    def _effective_scale_cp(self) -> float:
        if self._scale_cp > 0:
            return float(self._scale_cp)
        vals = [abs(int(m["eval_cp"])) for m in self._series if m.get("eval_cp") is not None]
        if not vals:
            return 400.0
        peak = max(vals)
        return float(max(200, min(1200, peak)))

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = self.width(), self.height()
        t = self._theme

        p.fillRect(0, 0, w, h, QColor(t.eval_graph_bg))
        p.setPen(QPen(QColor(t.border), 1))
        p.drawRect(0, 0, w - 1, h - 1)

        mid_y = h / 2.0
        # Zero baseline
        p.setPen(QPen(QColor(t.eval_graph_zero), 1))
        p.drawLine(1, int(mid_y), w - 2, int(mid_y))

        n = len(self._series)
        if n == 0:
            p.setPen(QColor(t.ink_muted))
            f = QFont("Consolas", 7.5)
            p.setFont(f)
            p.drawText(QRectF(4, 2, w - 8, h - 4), Qt.AlignmentFlag.AlignCenter, "Eval Graph")
            return

        pad_x = 3.0
        usable_w = max(10.0, w - 2 * pad_x)
        step_w = min(14.0, usable_w / max(n, 1))
        max_cp = self._effective_scale_cp()
        half_h = max(4.0, (h - 6) / 2.0)

        black_col = QColor(t.eval_graph_black)
        red_col = QColor(t.eval_graph_red)
        sel_col = QColor(t.accent)

        for idx, item in enumerate(self._series):
            ply = int(item.get("ply", idx + 1))
            ev = item.get("eval_cp")
            x = pad_x + idx * step_w
            bw = max(1.0, step_w - 0.8) if step_w >= 2.0 else max(1.0, step_w)
            if ply == self._view_ply:
                hi = QColor(t.move_highlight_bg)
                hi.setAlpha(155)
                p.fillRect(QRectF(x, 1, max(2.0, step_w), h - 2), hi)

            if ev is None:
                # Subtle tick on baseline when eval not recorded
                p.fillRect(QRectF(x, mid_y - 1, bw, 2), QColor(t.border))
                continue

            clamped = max(-max_cp, min(max_cp, float(ev)))
            bar_h = (abs(clamped) / max_cp) * half_h
            bar_h = max(1.5, bar_h)
            if clamped >= 0:
                rect = QRectF(x, mid_y - bar_h, bw, bar_h)
                p.fillRect(rect, sel_col if ply == self._view_ply else black_col)
            else:
                rect = QRectF(x, mid_y, bw, bar_h)
                p.fillRect(rect, sel_col if ply == self._view_ply else red_col)

        # Tiny scale label top-right
        p.setPen(QColor(t.ink_muted))
        p.setFont(QFont("Consolas", 7))
        scale_lbl = f"±{max_cp / 100.0:.0f}"
        p.drawText(QRectF(w - 32, 1, 29, 12), Qt.AlignmentFlag.AlignRight, scale_lbl)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._series:
            n = len(self._series)
            pad_x = 3.0
            usable_w = max(10.0, self.width() - 2 * pad_x)
            step_w = min(14.0, usable_w / max(n, 1))
            idx = int((event.position().x() - pad_x) // step_w) if step_w > 0 else 0
            idx = max(0, min(n - 1, idx))
            ply = int(self._series[idx].get("ply", idx + 1))
            self.ply_clicked.emit(ply)
            event.accept()
            return
        super().mousePressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        s = self._settings_snapshot
        menu = QMenu(self)

        a_stat = menu.addAction(tr("act_show_eval_graph"))
        a_stat.setCheckable(True)
        a_stat.setChecked(bool(s.get("show_eval_graph", True)))
        a_stat.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_eval_graph", checked))
        )

        a_mat = menu.addAction(tr("act_show_material"))
        a_mat.setCheckable(True)
        a_mat.setChecked(bool(s.get("show_material", True)))
        a_mat.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_material", checked))
        )

        scale_menu = menu.addMenu(tr("ctx_scale_stats"))
        grp = QActionGroup(scale_menu)
        grp.setExclusive(True)
        for label, val in (("Auto", 0), ("±2.0", 200), ("±4.0", 400), ("±8.0", 800)):
            act = scale_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(self._scale_cp == val)
            grp.addAction(act)
            act.triggered.connect(lambda _=False, v=val: self._set_scale(v))

        menu.exec(event.globalPos())
        event.accept()

    def _set_scale(self, cp: int) -> None:
        self._scale_cp = cp
        self.update()


class MaterialStripWidget(QWidget):
    """Arena 3.5.1 captured pieces & material difference counter (`GeschlFigPanel`)."""

    context_menu_requested = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(116)
        self.setMaximumWidth(185)
        self.setMinimumHeight(36)
        self._theme = get_theme("arena_warm")
        self._bm = 8
        self._bk = 0
        self._rm = 8
        self._rk = 0
        self._diff = 0

    def set_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self.update()

    def set_board(self, board: list[int]) -> None:
        self._bm = sum(1 for x in board if x == BLACK_MAN)
        self._bk = sum(1 for x in board if x == BLACK_KING)
        self._rm = sum(1 for x in board if x == RED_MAN)
        self._rk = sum(1 for x in board if x == RED_KING)
        self._diff = (self._bm + self._bk * 3) - (self._rm + self._rk * 3)
        self.update()

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        t = self._theme

        p.fillRect(0, 0, w, h, QColor(t.panel_alt_bg))
        p.setPen(QPen(QColor(t.border), 1))
        p.drawRect(0, 0, w - 1, h - 1)

        f = QFont("Consolas", 8.5)
        f.setBold(True)
        p.setFont(f)

        # Row 1: Black count (men + kings)
        p.setPen(QPen(QColor("#555555"), 1))
        p.setBrush(QColor("#1A1C20"))
        p.drawEllipse(QPointF(11, 10), 5.5, 5.5)
        p.setPen(QColor(t.ink))
        b_txt = f"{self._bm}M" + (f" {self._bk}K" if self._bk else "")
        p.drawText(QRectF(21, 2, w - 58, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, b_txt)

        # Row 2: Red count (men + kings)
        p.setPen(QPen(QColor("#7A1210"), 1))
        p.setBrush(QColor("#D02822"))
        p.drawEllipse(QPointF(11, 26), 5.5, 5.5)
        p.setPen(QColor(t.ink))
        r_txt = f"{self._rm}M" + (f" {self._rk}K" if self._rk else "")
        p.drawText(QRectF(21, 18, w - 58, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, r_txt)

        # Material diff badge on right
        diff_txt = f"{self._diff:+d}" if self._diff != 0 else "="
        diff_col = (
            QColor(t.eval_good)
            if self._diff > 0
            else (QColor(t.eval_bad) if self._diff < 0 else QColor(t.ink_muted))
        )
        p.setPen(diff_col)
        p.drawText(QRectF(w - 38, 2, 34, h - 4), Qt.AlignmentFlag.AlignCenter, diff_txt)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_requested.emit(event.globalPos())
        event.accept()


class _CommentEdit(QPlainTextEdit):
    """Editable move comment box using Arena's `ZuglistePopupMenu` (zero default Qt menu leak)."""

    context_menu_requested = Signal(QPoint)
    comment_committed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(tr("ph_move_comment"))
        self.setTabChangesFocus(True)
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(450)
        self._commit_timer.timeout.connect(self._emit_commit)
        self.textChanged.connect(self._on_text_changed)
        self._updating_programmatically = False

    def flush_pending(self) -> None:
        if self._commit_timer.isActive():
            self._commit_timer.stop()
            self._emit_commit()

    def set_text_silent(self, text: str) -> None:
        # Avoid snapping cursor to index 0 when user has trailing whitespace while actively typing
        if self.hasFocus() and self.toPlainText().strip() == str(text or "").strip():
            return
        self._updating_programmatically = True
        self._commit_timer.stop()
        if self.toPlainText() != text:
            self.setPlainText(text)
        self._updating_programmatically = False

    def _on_text_changed(self) -> None:
        if not self._updating_programmatically:
            self._commit_timer.start()

    def _emit_commit(self) -> None:
        if not self._updating_programmatically:
            self.comment_committed.emit(self.toPlainText())

    def focusOutEvent(self, event: Any) -> None:
        self.flush_pending()
        super().focusOutEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_requested.emit(event.globalPos())
        event.accept()


class _FreeNotationView(QTextBrowser):
    """Clickable free-format move notation browser using Arena `ZuglistePopupMenu`."""

    ply_clicked = Signal(int)
    context_menu_requested = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._on_anchor)

    def _on_anchor(self, url: QUrl) -> None:
        if url.scheme() == "ply":
            try:
                self.ply_clicked.emit(int(url.path().lstrip("/") or url.host()))
            except ValueError:
                pass

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_requested.emit(event.globalPos())
        event.accept()


class _ArenaLineEdit(QLineEdit):
    """Direct keyboard move input with suppressed default Qt context menu."""

    context_menu_requested = Signal(QPoint)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_requested.emit(event.globalPos())
        event.accept()


class _ReadOnlyLogView(QPlainTextEdit):
    """Read-only monospace view with clean copy-only native context menu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(QFont("Consolas", 8.5))

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        a_copy = menu.addAction("Copy")
        a_copy.setEnabled(self.textCursor().hasSelection())
        a_copy.triggered.connect(self.copy)
        a_all = menu.addAction("Select All")
        a_all.triggered.connect(self.selectAll)
        menu.exec(event.globalPos())
        event.accept()


class RightWorkspaceWidget(QWidget):
    """Arena 3.5.1 `RUPanel`: Tabbed Move List / Tournament / Table / Results / HTML / Temp + Bottom Stats Strip."""

    ply_selected = Signal(int)
    move_notation_entered = Signal(str)
    action_triggered = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = get_theme("arena_warm")
        self._settings_snapshot: dict[str, Any] = {}
        self._game_payload: dict[str, Any] = {}
        self._view_ply: int = 0
        self._last_tournament: dict[str, Any] | None = None
        self._temp_games: list[dict[str, Any]] = []
        self._current_fen: str = ""
        self._current_opening: str = ""
        self._flushing_comment: bool = False
        self._flush_updated_self: bool = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.v_splitter = QSplitter(Qt.Orientation.Vertical, self)
        root.addWidget(self.v_splitter)

        # ---- Top: QTabWidget (6 Arena Tabs) ----
        self.tabs = QTabWidget(self.v_splitter)
        self._build_movelist_tab()
        self._build_tournament_tab()
        self._build_table_tab()
        self._build_results_tab()
        self._build_html_tab()
        self._build_temp_tab()

        # ---- Bottom: KommStatEroeffPanel ----
        self.bottom_panel = QFrame(self.v_splitter)
        self.bottom_panel.setObjectName("arenaBevelPanel")
        bot_lay = QVBoxLayout(self.bottom_panel)
        bot_lay.setContentsMargins(3, 3, 3, 3)
        bot_lay.setSpacing(3)

        self.komm_stat_splitter = QSplitter(Qt.Orientation.Horizontal, self.bottom_panel)
        self.comment_edit = _CommentEdit(self.komm_stat_splitter)
        self.comment_edit.setMinimumWidth(110)
        self.comment_edit.comment_committed.connect(self._on_comment_committed)
        self.comment_edit.context_menu_requested.connect(self._show_movelist_context_menu)

        self.eval_graph = PermanentEvalGraphWidget(self.komm_stat_splitter)
        self.eval_graph.ply_clicked.connect(self.ply_selected)
        self.eval_graph.action_triggered.connect(self.action_triggered)
        self.komm_stat_splitter.setSizes([160, 260])

        # Bottom 45px strip: Material | Opening/FEN | Keyboard Move Input
        self.strip_widget = QWidget(self.bottom_panel)
        self.strip_widget.setMinimumHeight(40)
        strip_lay = QHBoxLayout(self.strip_widget)
        strip_lay.setContentsMargins(0, 0, 0, 0)
        strip_lay.setSpacing(4)

        self.material_strip = MaterialStripWidget(self.strip_widget)
        self.material_strip.context_menu_requested.connect(self._show_eroeff_context_menu)

        self.opening_fen_frame = QFrame(self.strip_widget)
        self.opening_fen_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self.opening_fen_frame.setMinimumWidth(60)
        self.opening_fen_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        of_lay = QVBoxLayout(self.opening_fen_frame)
        of_lay.setContentsMargins(5, 1, 5, 1)
        of_lay.setSpacing(0)
        self.opening_lbl = QLabel("Thai Makhos (8v8)")
        self.opening_lbl.setStyleSheet("font-weight: 600; font-size: 8.5pt; background: transparent;")
        self.opening_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.fen_lbl = QLabel("")
        self.fen_lbl.setStyleSheet("font-family: Consolas; font-size: 7.5pt; background: transparent;")
        self.fen_lbl.setWordWrap(False)
        self.fen_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        of_lay.addWidget(self.opening_lbl)
        of_lay.addWidget(self.fen_lbl)
        self.opening_fen_frame.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.opening_fen_frame.customContextMenuRequested.connect(
            lambda pt: self._show_eroeff_context_menu(self.opening_fen_frame.mapToGlobal(pt))
        )

        self.kbd_input = _ArenaLineEdit(self.strip_widget)
        self.kbd_input.setFixedWidth(84)
        self.kbd_input.setFixedHeight(32)
        self.kbd_input.setPlaceholderText("25-22")
        self.kbd_input.setToolTip("Keyboard move input (e.g. 25-22 or 10x17) + Enter")
        self.kbd_input.setFont(QFont("Consolas", 9.5, QFont.Weight.Bold))
        self.kbd_input.returnPressed.connect(self._on_kbd_move_entered)
        self.kbd_input.context_menu_requested.connect(self._show_eroeff_context_menu)

        strip_lay.addWidget(self.material_strip)
        strip_lay.addWidget(self.opening_fen_frame, 1)
        strip_lay.addWidget(self.kbd_input)

        bot_lay.addWidget(self.komm_stat_splitter, 1)
        bot_lay.addWidget(self.strip_widget)

        self.v_splitter.setStretchFactor(0, 4)
        self.v_splitter.setStretchFactor(1, 1)
        self.v_splitter.setSizes([380, 118])

    # ------------------------------------------------------------------
    # Tab Builders
    # ------------------------------------------------------------------
    def _build_movelist_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)

        self.move_stack = QStackedWidget(tab)

        # Page 0: Fixed 2-column table (# | Black | Red)
        self.move_table = QTableWidget(0, 3, self.move_stack)
        self.move_table.setHorizontalHeaderLabels([tr("col_move_no"), tr("col_black"), tr("col_red")])
        self.move_table.verticalHeader().setVisible(False)
        self.move_table.verticalHeader().setDefaultSectionSize(21)
        self.move_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.move_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.move_table.setAlternatingRowColors(True)
        self.move_table.setShowGrid(True)
        hdr = self.move_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.move_table.setColumnWidth(0, 34)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.move_table.cellClicked.connect(self._on_move_table_clicked)
        self.move_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.move_table.customContextMenuRequested.connect(
            lambda pt: self._show_movelist_context_menu(self.move_table.viewport().mapToGlobal(pt))
        )

        # Page 1: Free-format clickable notation
        self.free_view = _FreeNotationView(self.move_stack)
        self.free_view.ply_clicked.connect(self.ply_selected)
        self.free_view.context_menu_requested.connect(self._show_movelist_context_menu)

        self.move_stack.addWidget(self.move_table)
        self.move_stack.addWidget(self.free_view)

        self.nav_bar = MoveNavBarWidget(tab)
        self.nav_bar.nav_action.connect(self.action_triggered)

        lay.addWidget(self.move_stack, 1)
        lay.addWidget(self.nav_bar)
        self.tabs.addTab(tab, tr("tab_movelist"))

    def _build_tournament_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)

        self.tourn_progress = QProgressBar(tab)
        self.tourn_progress.setRange(0, 100)
        self.tourn_progress.setValue(0)
        self.tourn_progress.setFixedHeight(18)
        self.tourn_progress.setFormat("No active tournament")

        self.tourn_info = _ReadOnlyLogView(tab)
        self.tourn_info.setPlainText("No tournament running. Press F9 to configure a Tournament / Gauntlet / SPRT.")

        btn_bar = QHBoxLayout()
        btn_bar.setContentsMargins(0, 0, 0, 0)
        btn_bar.setSpacing(4)
        self.btn_tourn_cancel = QPushButton(tr("btn_cancel"))
        self.btn_tourn_last = QPushButton(tr("btn_last_game"))
        self.btn_tourn_open = QPushButton(tr("tab_tournament") + "...")
        self.btn_tourn_cancel.clicked.connect(lambda: self.action_triggered.emit("stop_tournament", None))
        self.btn_tourn_last.clicked.connect(self._load_last_tournament_game)
        self.btn_tourn_open.clicked.connect(lambda: self.action_triggered.emit("open_tournament", None))
        btn_bar.addWidget(self.btn_tourn_cancel)
        btn_bar.addWidget(self.btn_tourn_last)
        btn_bar.addStretch(1)
        btn_bar.addWidget(self.btn_tourn_open)

        lay.addWidget(self.tourn_progress)
        lay.addWidget(self.tourn_info, 1)
        lay.addLayout(btn_bar)
        self.tabs.addTab(tab, tr("tab_tournament"))

    def _build_table_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(3, 3, 3, 3)
        self.table_memo = _ReadOnlyLogView(tab)
        self.table_memo.setPlainText("Tournament crosstable & SPRT summary will appear here.")
        lay.addWidget(self.table_memo)
        self.tabs.addTab(tab, tr("tab_table"))

    def _build_results_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(3, 3, 3, 3)
        self.results_table = QTableWidget(0, 5, tab)
        self.results_table.setHorizontalHeaderLabels(
            [tr("col_no"), tr("col_br"), tr("col_result"), tr("col_plies"), tr("col_reason")]
        )
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.verticalHeader().setDefaultSectionSize(20)
        self.results_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results_table.setAlternatingRowColors(True)
        hdr = self.results_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.results_table.setColumnWidth(0, 36)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.cellDoubleClicked.connect(self._on_result_row_activated)
        lay.addWidget(self.results_table)
        self.tabs.addTab(tab, tr("tab_results"))

    def _build_html_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)
        self.html_preview = QTextBrowser(tab)
        self.html_preview.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self._last_html_source: str = ""
        bar = QHBoxLayout()
        self.btn_copy_html = QPushButton(tr("btn_copy_html"))
        self.btn_copy_html.clicked.connect(self._copy_html_to_clipboard)
        bar.addStretch(1)
        bar.addWidget(self.btn_copy_html)
        lay.addWidget(self.html_preview, 1)
        lay.addLayout(bar)
        self.tabs.addTab(tab, tr("tab_html"))

    def _build_temp_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(3, 3, 3, 3)
        self.temp_table = QTableWidget(0, 4, tab)
        self.temp_table.setHorizontalHeaderLabels(
            [tr("col_name"), tr("col_result"), tr("col_plies"), tr("col_date")]
        )
        self.temp_table.verticalHeader().setVisible(False)
        self.temp_table.verticalHeader().setDefaultSectionSize(21)
        self.temp_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.temp_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.temp_table.setAlternatingRowColors(True)
        hdr = self.temp_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.temp_table.cellDoubleClicked.connect(
            lambda r, _c: self.action_triggered.emit("load_temp_game", r)
        )
        self.temp_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.temp_table.customContextMenuRequested.connect(
            lambda pt: self._show_temp_context_menu(self.temp_table.viewport().mapToGlobal(pt))
        )
        lay.addWidget(self.temp_table)
        self.tabs.addTab(tab, tr("tab_temp"))

    # ------------------------------------------------------------------
    # Settings, Theme & i18n Updates
    # ------------------------------------------------------------------
    def apply_settings(self, settings: dict[str, Any], theme: ThemeTokens) -> None:
        self._settings_snapshot = dict(settings)
        self._theme = theme
        self.eval_graph.set_theme(theme)
        self.eval_graph.set_settings(settings)
        self.material_strip.set_theme(theme)

        fixed = bool(settings.get("fixed_movelist_format", True))
        self.move_stack.setCurrentIndex(0 if fixed else 1)
        self.nav_bar.setVisible(bool(settings.get("show_movelist_nav", True)))
        self.eval_graph.setVisible(bool(settings.get("show_eval_graph", True)))
        self.material_strip.setVisible(bool(settings.get("show_material", True)))
        self.kbd_input.setVisible(bool(settings.get("show_kbd_input", True)))
        self.opening_fen_frame.setVisible(bool(settings.get("show_opening_fen", True)))

        self.retranslate()
        self._refresh_opening_fen_labels()
        if self._game_payload:
            self._render_movelist()

    def retranslate(self) -> None:
        self.tabs.setTabText(0, tr("tab_movelist"))
        self.tabs.setTabText(1, tr("tab_tournament"))
        self.tabs.setTabText(2, tr("tab_table"))
        self.tabs.setTabText(3, tr("tab_results"))
        self.tabs.setTabText(4, tr("tab_html"))
        self.tabs.setTabText(5, tr("tab_temp"))
        self.move_table.setHorizontalHeaderLabels([tr("col_move_no"), tr("col_black"), tr("col_red")])
        self.results_table.setHorizontalHeaderLabels(
            [tr("col_no"), tr("col_br"), tr("col_result"), tr("col_plies"), tr("col_reason")]
        )
        self.temp_table.setHorizontalHeaderLabels(
            [tr("col_name"), tr("col_result"), tr("col_plies"), tr("col_date")]
        )
        self.comment_edit.setPlaceholderText(tr("ph_move_comment"))
        self.nav_bar.retranslate()
        self.btn_tourn_cancel.setText(tr("btn_cancel"))
        self.btn_tourn_last.setText(tr("btn_last_game"))
        self.btn_tourn_open.setText(tr("tab_tournament") + "...")
        self.btn_copy_html.setText(tr("btn_copy_html"))

    def set_analyzing(self, active: bool) -> None:
        self.nav_bar.set_analyzing(active)

    def set_demo_running(self, active: bool) -> None:
        self.nav_bar.set_demo_running(active)

    # ------------------------------------------------------------------
    # Game State Rendering
    # ------------------------------------------------------------------
    def update_from_game(self, payload: dict[str, Any]) -> None:
        new_view_ply = int(payload.get("view_ply", payload.get("ply", 0)))
        if (
            not self._flushing_comment
            and self.comment_edit._commit_timer.isActive()
            and self._view_ply >= 1
            and new_view_ply != self._view_ply
        ):
            old_moves = self._game_payload.get("moves") or []
            new_moves = payload.get("moves") or []
            if (
                self._view_ply <= len(old_moves)
                and self._view_ply <= len(new_moves)
                and old_moves[self._view_ply - 1].get("notation")
                == new_moves[self._view_ply - 1].get("notation")
            ):
                self._flushing_comment = True
                self._flush_updated_self = False
                try:
                    self.comment_edit.flush_pending()
                finally:
                    self._flushing_comment = False
                if self._flush_updated_self:
                    return
        elif self._flushing_comment:
            self._flush_updated_self = True

        self._game_payload = payload
        self._view_ply = new_view_ply
        states = payload.get("states") or []
        snap = states[self._view_ply] if 0 <= self._view_ply < len(states) else payload

        self._current_fen = str(snap.get("fen") or payload.get("fen") or "")
        moves = payload.get("moves") or []
        if moves:
            opening_moves = " ".join(m["notation"] for m in moves[:4])
            self._current_opening = f"Opening: {opening_moves}"
        else:
            profile = payload.get("rules_profile", "project")
            self._current_opening = f"Thai Makhos ({profile})"

        self.material_strip.set_board(list(snap.get("board") or []))
        self._refresh_opening_fen_labels()
        self._render_movelist()

        # Sync comment edit to current view_ply
        if 1 <= self._view_ply <= len(moves):
            cur_meta = moves[self._view_ply - 1]
            self.comment_edit.set_text_silent(str(cur_meta.get("comment") or ""))
            self.comment_edit.setEnabled(True)
        else:
            self.comment_edit.set_text_silent("")
            self.comment_edit.setEnabled(False)

        # Update Permanent Eval Graph
        series = [
            {
                "ply": m.get("ply", idx + 1),
                "eval_cp": m.get("eval_cp"),
            }
            for idx, m in enumerate(moves)
        ]
        self.eval_graph.set_series(series, self._view_ply)

    def _format_move_cell(self, meta: dict[str, Any]) -> str:
        s = self._settings_snapshot
        show_evals = bool(s.get("show_evals_in_movelist", True))
        show_comm = bool(s.get("show_comments_in_movelist", True))

        text = str(meta.get("notation") or "")
        nag = str(meta.get("nag") or "")
        if nag:
            text += nag
        if meta.get("diagram"):
            text += " ▣"

        extras: list[str] = []
        if show_evals:
            ev = meta.get("eval_cp")
            d = meta.get("depth")
            t_ms = meta.get("time_ms")
            if ev is not None:
                extras.append(f"{int(ev) / 100.0:+.2f}" + (f"/d{d}" if d else ""))
            elif d:
                extras.append(f"d{d}")
            if t_ms is not None and int(t_ms) > 0:
                extras.append(f"{int(t_ms) / 1000.0:.1f}s")
        if extras:
            text += f" ({' '.join(extras)})"
        if show_comm and meta.get("comment"):
            short_c = str(meta["comment"]).replace("\n", " ").strip()
            if len(short_c) > 18:
                short_c = short_c[:17] + "…"
            text += f" {{{short_c}}}"
        return text

    def _render_movelist(self) -> None:
        moves = self._game_payload.get("moves") or []
        t = self._theme
        hi_bg = QBrush(QColor(t.move_highlight_bg))
        hi_fg = QBrush(QColor(t.move_highlight_ink))

        # 1. Fixed 2-column table
        rows = (len(moves) + 1) // 2
        self.move_table.setRowCount(rows)
        active_item: QTableWidgetItem | None = None
        for r in range(rows):
            no_item = QTableWidgetItem(f"{r + 1}.")
            no_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            no_item.setForeground(QColor(t.ink_muted))
            self.move_table.setItem(r, 0, no_item)

            b_idx = r * 2
            r_idx = r * 2 + 1
            for col, m_idx in ((1, b_idx), (2, r_idx)):
                if m_idx < len(moves):
                    meta = moves[m_idx]
                    ply = m_idx + 1
                    item = QTableWidgetItem(self._format_move_cell(meta))
                    item.setData(Qt.ItemDataRole.UserRole, ply)
                    if ply == self._view_ply:
                        item.setBackground(hi_bg)
                        item.setForeground(hi_fg)
                        f = item.font()
                        f.setBold(True)
                        item.setFont(f)
                        active_item = item
                    self.move_table.setItem(r, col, item)
                else:
                    empty_item = QTableWidgetItem("")
                    empty_item.setData(Qt.ItemDataRole.UserRole, None)
                    self.move_table.setItem(r, col, empty_item)

        if active_item is not None:
            self.move_table.scrollToItem(active_item)

        # 2. Free-format clickable HTML notation
        parts: list[str] = [
            f"<style>body {{ font-family: {t.ui_font}; font-size: 9pt; color: {t.ink}; }} "
            f"a {{ text-decoration: none; color: {t.ink}; padding: 1px 2px; }} "
            f"a.active {{ background-color: {t.move_highlight_bg}; color: {t.move_highlight_ink}; font-weight: bold; }} "
            f".num {{ color: {t.ink_muted}; font-weight: 600; }} "
            f".eval {{ color: {t.ink_muted}; font-size: 8pt; font-family: Consolas; }} "
            f".comm {{ color: {t.accent}; font-style: italic; }}</style><body>"
        ]
        s = self._settings_snapshot
        show_evals = bool(s.get("show_evals_in_movelist", True))
        show_comm = bool(s.get("show_comments_in_movelist", True))

        for idx, meta in enumerate(moves):
            ply = idx + 1
            if ply % 2 == 1:
                parts.append(f'<span class="num">{(ply + 1) // 2}.</span> ')
            is_cur = ply == self._view_ply
            cls = ' class="active"' if is_cur else ""
            tok = html.escape(str(meta.get("notation") or "") + str(meta.get("nag") or ""))
            if meta.get("diagram"):
                tok += " &#9635;"
            if is_cur:
                parts.append('<a name="cur"></a>')
            parts.append(f'<a href="ply://{ply}"{cls}><b>{tok}</b></a> ')
            if show_evals and meta.get("eval_cp") is not None:
                ev = int(meta["eval_cp"]) / 100.0
                d = meta.get("depth")
                parts.append(f'<span class="eval">[{ev:+.2f}' + (f'/d{d}' if d else '') + ']</span> ')
            if show_comm and meta.get("comment"):
                parts.append(f'<span class="comm">{{{html.escape(str(meta["comment"]))}}}</span> ')
        res = str(self._game_payload.get("result") or "*")
        if res != "*":
            parts.append(f" <b>{html.escape(res)}</b>")
        parts.append("</body>")
        self.free_view.setHtml("".join(parts))
        if self._view_ply >= 1:
            self.free_view.scrollToAnchor("cur")

    def _refresh_opening_fen_labels(self) -> None:
        mode = str(self._settings_snapshot.get("opening_fen_mode", "both")).lower()
        if mode == "opening":
            self.opening_lbl.setVisible(True)
            self.fen_lbl.setVisible(False)
        elif mode == "fen":
            self.opening_lbl.setVisible(False)
            self.fen_lbl.setVisible(True)
        else:  # "both" or "auto"
            self.opening_lbl.setVisible(True)
            self.fen_lbl.setVisible(True)
        self.opening_lbl.setText(self._current_opening)
        self.fen_lbl.setText(self._current_fen)
        self.opening_fen_frame.setToolTip(f"{self._current_opening}\n{self._current_fen}")

    # ------------------------------------------------------------------
    # Tournament / Table / Results / HTML / Temp Updaters
    # ------------------------------------------------------------------
    def update_tournament(self, data: dict[str, Any]) -> None:
        self._last_tournament = data
        meta = data.get("meta") or data
        summary = data.get("summary") or {}
        title = str(data.get("title") or data.get("name") or meta.get("title") or "Tournament")
        fmt = str(data.get("format") or meta.get("format") or summary.get("format") or "")
        status = str(data.get("status") or meta.get("status") or "idle")
        completed = int(data.get("completed_games", summary.get("completed_games", 0)))
        total = int(data.get("total_games", summary.get("total_games", meta.get("total_games", 0))))
        pct = int((completed * 100) / total) if total > 0 else 0
        self.tourn_progress.setValue(pct)
        self.tourn_progress.setFormat(f"{title}: {completed}/{total} ({status})")

        lines = [
            f"Name:    {title}",
            f"Format:  {fmt} | Status: {status}",
            f"Games:   {completed} / {total}",
        ]
        if summary.get("time_control"):
            lines.append(f"TC:      {summary['time_control']} | Rules: {summary.get('rules_profile', 'project')}")
        sprt = data.get("sprt") or summary.get("sprt") or {}
        if isinstance(sprt, dict) and sprt and ("llr" in sprt or sprt.get("enabled")):
            lines.append(
                f"SPRT:    LLR={float(sprt.get('llr', 0.0)):.3f} "
                f"[{float(sprt.get('lower_bound', -2.94)):.2f}, {float(sprt.get('upper_bound', 2.94)):.2f}] "
                f"-> {sprt.get('status') or sprt.get('decision', 'CONTINUE')}"
            )
        ms = data.get("match_stats") or summary.get("match_stats") or data.get("elo") or {}
        if isinstance(ms, dict):
            if ms.get("elo_display"):
                lines.append(f"Elo:     {ms['elo_display']}")
            elif ms.get("elo") is not None:
                err = ms.get("elo_error") or ms.get("elo_ci95") or ms.get("error_margin") or 0.0
                lines.append(f"Elo:     {float(ms['elo']):+.1f} ± {float(err):.1f}")
        err_msg = str(data.get("error") or meta.get("error") or summary.get("error") or "").strip()
        if err_msg:
            lines.append(f"Error:   {err_msg}")
        self.tourn_info.setPlainText("\n".join(lines))

        # Monospace crosstable
        standings = (
            data.get("standings")
            or (data.get("crosstable") or {}).get("standings")
            or (summary.get("crosstable") or {}).get("standings")
            or []
        )
        tbl_lines = [
            f"{'#':>2}  {'Engine':<24} {'Pts':>6} {'G':>4} {'W':>4} {'D':>4} {'L':>4} {'Score%':>7}",
            "-" * 64,
        ]
        for idx, row in enumerate(standings, start=1):
            name = str(row.get("name") or row.get("engine_id") or "")[:24]
            pts = float(row.get("points", 0.0))
            g = int(row.get("games", 0))
            w_c = int(row.get("wins", 0))
            d_c = int(row.get("draws", 0))
            l_c = int(row.get("losses", 0))
            pct_s = (pts / g * 100.0) if g > 0 else 0.0
            tbl_lines.append(f"{idx:>2}  {name:<24} {pts:>6.1f} {g:>4} {w_c:>4} {d_c:>4} {l_c:>4} {pct_s:>6.1f}%")
        if isinstance(sprt, dict) and sprt and ("llr" in sprt or sprt.get("enabled")):
            tbl_lines.append("")
            tbl_lines.append(
                f"SPRT LLR: {float(sprt.get('llr', 0.0)):.3f}  Status: {sprt.get('status') or sprt.get('decision', 'CONTINUE')}"
            )
        self.table_memo.setPlainText("\n".join(tbl_lines))

        # Results per-game table
        games = data.get("games") or []
        self.results_table.setRowCount(len(games))
        for idx, gm in enumerate(games):
            no = str(gm.get("round") or gm.get("game_no") or (idx + 1))
            b_nm = gm.get("black") or gm.get("black_name") or gm.get("black_id") or "?"
            w_nm = gm.get("white") or gm.get("white_name") or gm.get("white_id") or "?"
            br = f"{b_nm} vs {w_nm}"
            res = str(gm.get("result", "*"))
            plies = str(gm.get("plies", 0))
            rsn = str(gm.get("termination") or gm.get("reason") or "")
            for col, val in enumerate((no, br, res, plies, rsn)):
                it = QTableWidgetItem(val)
                if col in (0, 2, 3):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.results_table.setItem(idx, col, it)

        # HTML preview
        html_rows = []
        for idx, row in enumerate(standings, start=1):
            g = int(row.get("games", 0))
            pts = float(row.get("points", 0.0))
            pct_s = f"{(pts / g * 100.0):.1f}%" if g > 0 else "0.0%"
            html_rows.append(
                f"<tr><td>{idx}</td><td>{html.escape(str(row.get('name', '')))}</td>"
                f"<td>{pts:.1f}</td><td>{g}</td><td>{row.get('wins', 0)}</td>"
                f"<td>{row.get('draws', 0)}</td><td>{row.get('losses', 0)}</td><td>{pct_s}</td></tr>"
            )
        self._last_html_source = (
            f"<h3>{html.escape(title)}</h3>"
            f"<table border='1' cellspacing='0' cellpadding='4'>"
            f"<tr><th>#</th><th>Engine</th><th>Pts</th><th>G</th><th>W</th><th>D</th><th>L</th><th>%</th></tr>"
            + "".join(html_rows)
            + "</table>"
        )
        self.html_preview.setHtml(self._last_html_source)

    def update_temp_games(self, items: list[dict[str, Any]]) -> None:
        self._temp_games = list(items)
        self.temp_table.setRowCount(len(items))
        for r, item in enumerate(items):
            vals = (
                str(item.get("name", "")),
                str(item.get("result", "*")),
                str(item.get("plies", 0)),
                str(item.get("created_utc", "")),
            )
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (1, 2):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.temp_table.setItem(r, c, it)

    # ------------------------------------------------------------------
    # Handlers & Context Menus
    # ------------------------------------------------------------------
    def _on_move_table_clicked(self, row: int, col: int) -> None:
        item = self.move_table.item(row, col)
        if item is None:
            return
        ply = item.data(Qt.ItemDataRole.UserRole)
        if ply is not None:
            self.ply_selected.emit(int(ply))

    def _on_comment_committed(self, text: str) -> None:
        if self._view_ply >= 1:
            self.action_triggered.emit("set_move_comment", (self._view_ply, text))

    def _on_kbd_move_entered(self) -> None:
        text = self.kbd_input.text().strip()
        if not text:
            return
        self.kbd_input.clear()
        self.move_notation_entered.emit(text)

    def _game_record_to_pdn(self, gm: dict[str, Any]) -> str | None:
        if gm.get("pdn"):
            return str(gm["pdn"])
        moves = gm.get("moves")
        if not isinstance(moves, list):
            return None
        try:
            start_st = None
            if gm.get("start_fen"):
                try:
                    start_st = parse_pdn_fen(gm["start_fen"])
                except Exception:
                    start_st = parse_position(gm["start_fen"])
            meta = (self._last_tournament or {}).get("meta") or {}
            spec = meta.get("spec") or {}
            rules_prof = str(spec.get("rules_profile") or "project")
            tags = {
                "Event": str((self._last_tournament or {}).get("title") or "MakhosArena Tournament"),
                "Site": "MakhosArena",
                "Round": str(gm.get("round") or "?"),
                "Black": str(gm.get("black") or gm.get("black_id") or "Black"),
                "White": str(gm.get("white") or gm.get("white_id") or "White"),
                "Result": str(gm.get("result") or "*"),
                "Termination": str(gm.get("termination") or ""),
            }
            pdn_game = build_pdn_game(
                moves,
                tags=tags,
                comments=gm.get("comments"),
                start=start_st,
                result=tags["Result"],
                rules_profile=rules_prof,
            )
            return format_pdn_game(pdn_game, include_comments=True)
        except Exception:
            return None

    def _load_last_tournament_game(self) -> None:
        if not self._last_tournament:
            return
        games = self._last_tournament.get("games") or []
        if games:
            pdn_txt = self._game_record_to_pdn(games[-1])
            if pdn_txt:
                self.action_triggered.emit("import_pdn_text", pdn_txt)

    def _on_result_row_activated(self, row: int, _col: int) -> None:
        if not self._last_tournament:
            return
        games = self._last_tournament.get("games") or []
        if 0 <= row < len(games):
            pdn_txt = self._game_record_to_pdn(games[row])
            if pdn_txt:
                self.action_triggered.emit("import_pdn_text", pdn_txt)

    def _copy_html_to_clipboard(self) -> None:
        if self._last_html_source:
            QApplication.clipboard().setText(self._last_html_source)
            self.action_triggered.emit("status_msg", "Copied HTML table to clipboard")

    def _edit_long_comment_dialog(self, ply: int) -> None:
        moves = self._game_payload.get("moves") or []
        if not (1 <= ply <= len(moves)):
            return
        current = str(moves[ply - 1].get("comment") or "")
        text, ok = QInputDialog.getMultiLineText(
            self,
            tr("ctx_long_comment"),
            f"Ply {ply} ({moves[ply - 1].get('notation', '')}):",
            current,
        )
        if ok:
            self.action_triggered.emit("set_move_comment", (ply, text))

    # ------------------------------------------------------------------
    # Native Context Menu: `ZuglistePopupMenu` (exact Arena 3.5.1 §3b)
    # ------------------------------------------------------------------
    def _show_movelist_context_menu(self, global_pos: QPoint) -> None:
        s = self._settings_snapshot
        moves = self._game_payload.get("moves") or []
        ply = self._view_ply
        has_move = 1 <= ply <= len(moves)
        cur_meta = moves[ply - 1] if has_move else {}

        menu = QMenu(self)

        nag_menu = menu.addMenu(tr("ctx_short_comment"))
        nag_menu.setEnabled(has_move)
        cur_nag = str(cur_meta.get("nag") or "")
        for sym, label in (
            ("!", "!  Good move"),
            ("?", "?  Mistake"),
            ("!?", "!? Interesting"),
            ("?!", "?! Dubious"),
            ("+-", "+- Black winning"),
            ("-+", "-+ Red winning"),
            ("", "(none)"),
        ):
            act = nag_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(cur_nag == sym)
            act.triggered.connect(
                lambda _=False, p=ply, n=sym: self.action_triggered.emit("set_move_nag", (p, n))
            )

        a_long = menu.addAction(tr("ctx_long_comment"), lambda: self._edit_long_comment_dialog(ply))
        a_long.setEnabled(has_move)

        a_diag = menu.addAction(tr("ctx_print_diagram"))
        a_diag.setCheckable(True)
        a_diag.setChecked(bool(cur_meta.get("diagram", False)))
        a_diag.setEnabled(has_move)
        a_diag.triggered.connect(lambda: self.action_triggered.emit("toggle_diagram_mark", ply))

        a_del_ev = menu.addAction(tr("ctx_del_move_eval"))
        a_del_ev.setEnabled(has_move)
        a_del_ev.triggered.connect(lambda: self.action_triggered.emit("clear_move_engine_output", ply))

        menu.addSeparator()
        menu.addAction(tr("act_cut_beginning"), lambda: self.action_triggered.emit("cut_beginning", ply))
        menu.addAction(tr("act_cut_end"), lambda: self.action_triggered.emit("cut_end", ply))

        menu.addSeparator()
        menu.addAction(tr("act_replay_fwd"), lambda: self.action_triggered.emit("replay_forward", None))
        menu.addAction(tr("act_replay_back"), lambda: self.action_triggered.emit("replay_backward", None))

        menu.addSeparator()
        disp_menu = menu.addMenu(tr("ctx_display"))
        a_evals = disp_menu.addAction(tr("ctx_disp_evals"))
        a_evals.setCheckable(True)
        a_evals.setChecked(bool(s.get("show_evals_in_movelist", True)))
        a_evals.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_evals_in_movelist", checked))
        )
        a_comm = disp_menu.addAction(tr("ctx_disp_comments"))
        a_comm.setCheckable(True)
        a_comm.setChecked(bool(s.get("show_comments_in_movelist", True)))
        a_comm.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_comments_in_movelist", checked))
        )

        a_fixed = menu.addAction(tr("ctx_fixed_format"))
        a_fixed.setCheckable(True)
        a_fixed.setChecked(bool(s.get("fixed_movelist_format", True)))
        a_fixed.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("fixed_movelist_format", checked))
        )

        a_nav = menu.addAction(tr("act_show_movelist_nav"))
        a_nav.setCheckable(True)
        a_nav.setChecked(bool(s.get("show_movelist_nav", True)))
        a_nav.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_movelist_nav", checked))
        )

        a_stat = menu.addAction(tr("act_show_eval_graph"))
        a_stat.setCheckable(True)
        a_stat.setChecked(bool(s.get("show_eval_graph", True)))
        a_stat.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_eval_graph", checked))
        )

        menu.exec(global_pos)

    # ------------------------------------------------------------------
    # Native Context Menu: `EroeffPopupMenu` (Opening / FEN / Material strip)
    # ------------------------------------------------------------------
    def _show_eroeff_context_menu(self, global_pos: QPoint) -> None:
        s = self._settings_snapshot
        cur_mode = str(s.get("opening_fen_mode", "both")).lower()
        menu = QMenu(self)

        grp = QActionGroup(menu)
        grp.setExclusive(True)
        for key, mode in (
            ("ctx_show_opening", "opening"),
            ("ctx_show_fen", "fen"),
            ("ctx_show_auto", "auto"),
            ("ctx_show_both", "both"),
        ):
            act = menu.addAction(tr(key))
            act.setCheckable(True)
            act.setChecked(cur_mode == mode)
            grp.addAction(act)
            act.triggered.connect(
                lambda _=False, m=mode: self.action_triggered.emit("toggle_setting", ("opening_fen_mode", m))
            )

        menu.addSeparator()
        a_copy_fen = menu.addAction(tr("act_copy_fen") + " (Ctrl+F6)")
        a_copy_fen.triggered.connect(lambda: self.action_triggered.emit("copy_fen", None))

        menu.addSeparator()
        a_mat = menu.addAction(tr("act_show_material"))
        a_mat.setCheckable(True)
        a_mat.setChecked(bool(s.get("show_material", True)))
        a_mat.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_material", checked))
        )
        a_kbd = menu.addAction(tr("act_show_kbd_input"))
        a_kbd.setCheckable(True)
        a_kbd.setChecked(bool(s.get("show_kbd_input", True)))
        a_kbd.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_kbd_input", checked))
        )

        menu.exec(global_pos)

    # ------------------------------------------------------------------
    # Native Context Menu: `AblagePopupMenu` (Temp Scratchpad Tab)
    # ------------------------------------------------------------------
    def _show_temp_context_menu(self, global_pos: QPoint) -> None:
        row = self.temp_table.currentRow()
        has_sel = 0 <= row < len(self._temp_games)
        menu = QMenu(self)
        a_load = menu.addAction(tr("ctx_temp_load"))
        a_load.setEnabled(has_sel)
        a_load.triggered.connect(lambda: self.action_triggered.emit("load_temp_game", row))

        a_del = menu.addAction(tr("ctx_temp_delete"))
        a_del.setEnabled(has_sel)
        a_del.triggered.connect(lambda: self.action_triggered.emit("delete_temp_game", row))

        menu.addSeparator()
        a_copy = menu.addAction(tr("act_copy_temp"))
        a_copy.triggered.connect(lambda: self.action_triggered.emit("copy_to_temp", None))
        menu.exec(global_pos)
