"""Arena 3.5.1 Multi-Slot Engine Analysis Dock (`AnalyseICSPanel`).

Implements:
- Optional left `Aggregated View` (`aggPanel`) summarizing active Engine 1..4 slots
- Engine 1..4 analysis boxes stacked vertically (1-column) or split into 2 columns
  with draggable splitters and `Equal size` balancing
- Each `EngineSlotBox` features:
  - 22px colored status header strip tinted with Arena's `ENGINE_COLORS[slot]` showing
    color-coded eval symbol, engine name + protocol + Locked/Paused badge,
    depth/seldepth, nodes, kN/s, elapsed time, and compact inline buttons
    (`Analyze`, `Lock`, `Pause`, `Config`)
  - 6-column PV / Mainlines table (`Depth | Time | Nodes | kN/s | Value | Mainline`)
    with alternating stripes, Multi-PV support, and double-click -> Variation Board
- Exact Arena 3.5.1 native right-click context menu (`EnginePopupMenu`).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QColor, QContextMenuEvent, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .i18n import tr
from .theme import ThemeTokens, engine_color, get_theme


def _fmt_nodes(nodes: int | None) -> str:
    if nodes is None or nodes <= 0:
        return "-"
    n = int(nodes)
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000.0:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000.0:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000.0:.1f}k"
    return str(n)


def _fmt_knps(nps: int | None) -> str:
    if nps is None or nps <= 0:
        return "-"
    kn = int(nps) / 1000.0
    if kn >= 1000.0:
        return f"{kn:,.0f}"
    return f"{kn:.1f}"


def _fmt_nps_compact(nps: int | None) -> str:
    if nps is None or nps <= 0:
        return "-"
    v = int(nps)
    if v >= 1_000_000:
        return f"{v / 1_000_000.0:.1f}M/s"
    if v >= 1_000:
        return f"{v / 1_000.0:.0f}k/s"
    return f"{v}/s"


def _fmt_time_ms(ms: int | None) -> str:
    if ms is None or ms < 0:
        return "0.0s"
    sec = int(ms) / 1000.0
    if sec >= 60.0:
        m, s = divmod(int(sec), 60)
        return f"{m}:{s:02d}"
    return f"{sec:.1f}s"


def _eval_symbol(cp: int | None, theme: ThemeTokens) -> tuple[str, str]:
    if cp is None:
        return "=", theme.eval_draw
    if cp >= 250:
        return "++", theme.eval_won
    if cp >= 60:
        return "+", theme.eval_good
    if cp <= -250:
        return "--", theme.eval_bad
    if cp <= -60:
        return "-", theme.eval_bad
    return "=", theme.eval_draw


class _ElidedLabel(QLabel):
    """QLabel that cleanly right-elides long engine names without crowding adjacent stats."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)

    def setText(self, text: str) -> None:
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._apply_elided()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._apply_elided()

    def _apply_elided(self) -> None:
        avail = max(24, self.width() - 2)
        elided = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, avail)
        super().setText(elided)


class EngineSlotBox(QFrame):
    """Single Engine Analysis Box (Slot 1..4) with 22px colored header & 6-col PV table."""

    action_triggered = Signal(str, object)

    def __init__(self, slot_num: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slot_num = int(slot_num)
        self.setObjectName("arenaBevelPanel")
        self._theme = get_theme("arena_warm")
        self._settings_snapshot: dict[str, Any] = {}
        self._slot_meta: dict[str, Any] = {
            "slot": f"engine{self.slot_num}",
            "slot_num": self.slot_num,
            "engine_id": "",
            "name": "",
            "protocol": "",
            "running": False,
            "analyzing": False,
            "locked": False,
            "locked_fen": "",
            "paused": False,
            "multipv": 1,
            "supports_multipv": False,
            "threads": None,
        }
        self._pv_by_idx: dict[int, dict[str, Any]] = {}
        self._history_rows: list[dict[str, Any]] = []
        self._latest_info: dict[str, Any] | None = None
        self._transient_play: bool = False
        self._current_board_fen: str = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)

        # ---- 22px Colored Status Header Strip ----
        self.header_bar = QFrame(self)
        self.header_bar.setObjectName("engineHeaderBar")
        self.header_bar.setMinimumHeight(24)
        h_lay = QHBoxLayout(self.header_bar)
        h_lay.setContentsMargins(4, 1, 4, 1)
        h_lay.setSpacing(3)

        self.color_swatch = QFrame(self.header_bar)
        self.color_swatch.setFixedSize(10, 14)

        self.eval_sym_lbl = QLabel("=")
        self.eval_sym_lbl.setFixedWidth(18)
        self.eval_sym_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.name_lbl = _ElidedLabel(f"Engine {self.slot_num}: (empty)", self.header_bar)
        self.name_lbl.setStyleSheet("font-weight: 700; font-size: 8.5pt; background: transparent;")

        self.badge_lbl = QLabel("")
        self.badge_lbl.setStyleSheet("font-size: 7.5pt; font-weight: 700; background: transparent;")
        self.badge_lbl.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)

        self.stats_lbl = QLabel("d- 0.0s")
        self.stats_lbl.setStyleSheet("font-family: Consolas; font-size: 7.5pt; background: transparent;")
        self.stats_lbl.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        self.stats_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # Compact inline action buttons
        self.btn_analyze = QPushButton(tr("btn_analyze"))
        self.btn_analyze.setCheckable(True)
        self.btn_lock = QPushButton(tr("btn_lock"))
        self.btn_lock.setCheckable(True)
        self.btn_pause = QPushButton(tr("btn_pause"))
        self.btn_pause.setCheckable(True)
        self.btn_config = QPushButton(tr("btn_cfg"))
        for b in (self.btn_analyze, self.btn_lock, self.btn_pause, self.btn_config):
            b.setMinimumHeight(19)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            b.setStyleSheet("padding: 0px 4px; font-size: 7.5pt; min-height: 17px;")

        self.btn_analyze.clicked.connect(self._on_btn_analyze)
        self.btn_lock.clicked.connect(
            lambda checked: self.action_triggered.emit("slot_lock", (self.slot_num, checked))
        )
        self.btn_pause.clicked.connect(
            lambda checked: self.action_triggered.emit("slot_pause", (self.slot_num, checked))
        )
        self.btn_config.clicked.connect(
            lambda: self.action_triggered.emit("slot_configure", self.slot_num)
        )

        h_lay.addWidget(self.color_swatch)
        h_lay.addWidget(self.eval_sym_lbl)
        h_lay.addWidget(self.name_lbl, 1)
        h_lay.addWidget(self.badge_lbl)
        h_lay.addWidget(self.stats_lbl)
        h_lay.addWidget(self.btn_analyze)
        h_lay.addWidget(self.btn_lock)
        h_lay.addWidget(self.btn_pause)
        h_lay.addWidget(self.btn_config)

        # ---- 6-Column PV / Mainlines Table ----
        self.pv_table = QTableWidget(0, 6, self)
        self.pv_table.setHorizontalHeaderLabels(
            [
                tr("col_depth"),
                tr("col_time"),
                tr("col_nodes"),
                tr("col_nps"),
                tr("col_value"),
                tr("col_pv"),
            ]
        )
        self.pv_table.verticalHeader().setVisible(False)
        self.pv_table.verticalHeader().setDefaultSectionSize(20)
        self.pv_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pv_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pv_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.pv_table.setAlternatingRowColors(True)
        self.pv_table.setFont(QFont("Consolas", 8.5))

        hdr = self.pv_table.horizontalHeader()
        for col, width in ((0, 52), (1, 52), (2, 64), (3, 56), (4, 58)):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.pv_table.setColumnWidth(col, width)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)

        self.pv_table.cellDoubleClicked.connect(self._on_pv_double_clicked)
        self.pv_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pv_table.customContextMenuRequested.connect(
            lambda pt: self._show_engine_context_menu(self.pv_table.viewport().mapToGlobal(pt))
        )
        self.header_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.header_bar.customContextMenuRequested.connect(
            lambda pt: self._show_engine_context_menu(self.header_bar.mapToGlobal(pt))
        )

        lay.addWidget(self.header_bar)
        lay.addWidget(self.pv_table, 1)

        self._refresh_header_style()

    def apply_settings(self, settings: dict[str, Any], theme: ThemeTokens) -> None:
        self._settings_snapshot = dict(settings)
        self._theme = theme
        self.retranslate()
        self._refresh_header_style()

    def retranslate(self) -> None:
        self.btn_analyze.setText(tr("btn_analyze"))
        self.btn_lock.setText(tr("btn_lock"))
        self.btn_pause.setText(tr("btn_pause"))
        self.btn_config.setText(tr("btn_cfg"))
        self.pv_table.setHorizontalHeaderLabels(
            [
                tr("col_depth"),
                tr("col_time"),
                tr("col_nodes"),
                tr("col_nps"),
                tr("col_value"),
                tr("col_pv"),
            ]
        )

    def set_current_fen(self, fen: str) -> None:
        self._current_board_fen = str(fen or "")

    def prepare_play_thinking(self, engine_name: str = "") -> None:
        self.clear_window()
        if not self._slot_meta.get("engine_id"):
            self._transient_play = True
            if engine_name:
                self._slot_meta["name"] = str(engine_name)
            self._refresh_header_content()

    def clear_transient_play(self) -> None:
        if self._transient_play and not self._slot_meta.get("engine_id"):
            self._transient_play = False
            self._slot_meta["name"] = ""
            self.clear_window()
            self._refresh_header_content()

    def update_slot_meta(self, meta: dict[str, Any] | None) -> None:
        if meta:
            self._slot_meta = dict(meta)
            if self._slot_meta.get("engine_id"):
                self._transient_play = False
        else:
            transient_name = self._slot_meta.get("name", "") if self._transient_play else ""
            self._slot_meta = {
                "slot": f"engine{self.slot_num}",
                "slot_num": self.slot_num,
                "engine_id": "",
                "name": transient_name,
                "protocol": "",
                "running": False,
                "analyzing": False,
                "locked": False,
                "locked_fen": "",
                "paused": False,
                "multipv": 1,
                "supports_multipv": False,
                "threads": None,
            }
        self._refresh_header_content()

    def clear_window(self) -> None:
        self._pv_by_idx.clear()
        self._history_rows.clear()
        self._latest_info = None
        self.pv_table.setRowCount(0)
        self.stats_lbl.setText("d- 0.0s")
        self.eval_sym_lbl.setText("=")

    def _effective_multipv_limit(self) -> int:
        if not self._slot_meta.get("supports_multipv", False):
            return 1
        return max(1, int(self._slot_meta.get("multipv", 1)))

    def push_info(self, info: dict[str, Any]) -> None:
        self._latest_info = dict(info)
        if info.get("from_play") and not self._slot_meta.get("engine_id"):
            self._transient_play = True
            if info.get("engine_name"):
                self._slot_meta["name"] = str(info["engine_name"])
        mpv = max(1, int(info.get("multipv") or 1))
        self._pv_by_idx[mpv] = dict(info)

        # Keep rolling history for single-PV mode (insert at top like Arena 3.5.1)
        if self._effective_multipv_limit() <= 1:
            pv_str = " ".join(info.get("pv") or [])
            if pv_str:
                if (
                    self._history_rows
                    and self._history_rows[0].get("depth") == info.get("depth")
                ):
                    self._history_rows[0] = dict(info)
                else:
                    self._history_rows.insert(0, dict(info))
                    if len(self._history_rows) > 40:
                        self._history_rows = self._history_rows[:40]

        self._refresh_header_content()
        self._render_pv_rows()

    def latest_best_pv(self) -> list[str]:
        row_info = self._pv_by_idx.get(1) or self._latest_info
        if not row_info:
            return []
        return list(row_info.get("pv") or [])

    def latest_summary(self) -> dict[str, Any]:
        info = self._pv_by_idx.get(1) or self._latest_info or {}
        pv = info.get("pv") or []
        return {
            "slot_num": self.slot_num,
            "name": self._slot_meta.get("name") or f"Engine {self.slot_num}",
            "score_text": info.get("score_text_first_mover") or info.get("score_text", "-"),
            "depth": info.get("depth", "-"),
            "best_move": pv[0] if pv else "-",
            "active": bool(self._slot_meta.get("engine_id") or self._transient_play),
        }

    def copy_analyses_text(self) -> str:
        name = self._slot_meta.get("name") or f"Engine {self.slot_num}"
        lines = [f"=== {name} (Slot {self.slot_num}) ==="]
        for r in range(self.pv_table.rowCount()):
            cols = [
                self.pv_table.item(r, c).text() if self.pv_table.item(r, c) else ""
                for c in range(6)
            ]
            lines.append(f"d{cols[0]:<5} {cols[1]:<6} {cols[2]:<7} {cols[3]:<6} {cols[4]:<7} {cols[5]}")
        return "\n".join(lines)

    def _refresh_header_style(self) -> None:
        accent_hex = engine_color(self.slot_num)
        c = QColor(accent_hex)
        tint = QColor(c.red(), c.green(), c.blue(), 46 if not self._theme.is_dark else 52)
        self.header_bar.setStyleSheet(
            f"QFrame#engineHeaderBar {{ background-color: rgba({tint.red()},{tint.green()},{tint.blue()},{tint.alpha()}); "
            f"border-bottom: 1px solid {self._theme.border}; }}"
        )
        self.color_swatch.setStyleSheet(
            f"background-color: {accent_hex}; border: 1px solid {self._theme.border_strong};"
        )

    def _refresh_header_content(self) -> None:
        m = self._slot_meta
        name = str(m.get("name") or "")
        proto = str(m.get("protocol") or "").upper()
        if name:
            self.name_lbl.setText(f"E{self.slot_num}: {name}" + (f" [{proto}]" if proto else ""))
        else:
            self.name_lbl.setText(f"E{self.slot_num}: (unloaded — right-click to load)")

        badges: list[str] = []
        threads = m.get("threads")
        if threads is not None and int(threads) > 0:
            badges.append(f"T{int(threads)}")
        if m.get("locked"):
            badges.append("LOCKED")
        if m.get("paused"):
            badges.append("PAUSED")
        if self._effective_multipv_limit() > 1:
            badges.append(f"MPV:{m['multipv']}")
        self.badge_lbl.setText(" ".join(f"[{b}]" for b in badges))

        for btn, val in (
            (self.btn_analyze, bool(m.get("analyzing", False))),
            (self.btn_lock, bool(m.get("locked", False))),
            (self.btn_pause, bool(m.get("paused", False))),
        ):
            btn.blockSignals(True)
            btn.setChecked(val)
            btn.blockSignals(False)

        info = self._pv_by_idx.get(1) or self._latest_info
        if info:
            d = info.get("depth")
            sd = info.get("seldepth")
            d_str = f"{d}/{sd}" if (d is not None and sd) else (str(d) if d is not None else "-")
            n_str = _fmt_nodes(info.get("nodes"))
            knps_val = info.get("nps")
            knps_str = _fmt_nps_compact(knps_val)
            t_str = _fmt_time_ms(info.get("time_ms"))
            self.stats_lbl.setText(f"d{d_str} {n_str} {knps_str} {t_str}")
            self.stats_lbl.setToolTip(f"Depth: {d_str} | Nodes: {n_str} | NPS: {knps_str} ({_fmt_knps(knps_val)} kN/s) | Time: {t_str}")

            sym, col = _eval_symbol(info.get("eval_first_mover_cp"), self._theme)
            self.eval_sym_lbl.setText(sym)
            self.eval_sym_lbl.setStyleSheet(
                f"color: {col}; font-weight: 800; font-family: Consolas; background: transparent;"
            )

    def _render_pv_rows(self) -> None:
        mpv_limit = self._effective_multipv_limit()
        if mpv_limit > 1:
            rows = [self._pv_by_idx[k] for k in sorted(self._pv_by_idx.keys())[:mpv_limit]]
        else:
            rows = self._history_rows if self._history_rows else list(self._pv_by_idx.values())

        self.pv_table.setRowCount(len(rows))
        for r, info in enumerate(rows):
            d = info.get("depth")
            sd = info.get("seldepth")
            d_txt = f"{d}/{sd}" if (d is not None and sd) else (str(d) if d is not None else "-")
            t_txt = _fmt_time_ms(info.get("time_ms"))
            n_txt = _fmt_nodes(info.get("nodes"))
            kn_txt = _fmt_knps(info.get("nps"))
            val_txt = str(info.get("score_text_first_mover") or info.get("score_text") or "0.00")
            eval_cp_color = info.get("eval_first_mover_cp")
            if eval_cp_color is None:
                eval_cp_color = info.get("score_cp")
            pv_moves = list(info.get("pv") or [])
            mpv_i = int(info.get("multipv") or 1)
            pv_prefix = f"[{mpv_i}] " if mpv_limit > 1 else ""
            pv_txt = pv_prefix + " ".join(pv_moves)

            vals = (d_txt, t_txt, n_txt, kn_txt, val_txt, pv_txt)
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if c in (0, 1, 2, 3, 4):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if c == 4:
                    _, col_hex = _eval_symbol(eval_cp_color, self._theme)
                    it.setForeground(QColor(col_hex))
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if c == 5:
                    it.setData(Qt.ItemDataRole.UserRole, pv_moves)
                self.pv_table.setItem(r, c, it)

    def _on_btn_analyze(self, checked: bool) -> None:
        if checked:
            self.action_triggered.emit("slot_start_analysis", self.slot_num)
        else:
            self.action_triggered.emit("slot_stop_analysis", self.slot_num)

    def _on_pv_double_clicked(self, row: int, _col: int) -> None:
        item = self.pv_table.item(row, 5)
        pv = item.data(Qt.ItemDataRole.UserRole) if item else self.latest_best_pv()
        if pv:
            name = self._slot_meta.get("name") or f"Engine {self.slot_num}"
            self.action_triggered.emit("open_variation_board", (list(pv), name, self.slot_num))

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self._show_engine_context_menu(event.globalPos())
        event.accept()

    # ------------------------------------------------------------------
    # Native Context Menu: `EnginePopupMenu` (exact Arena 3.5.1 §3c)
    # ------------------------------------------------------------------
    def _show_engine_context_menu(self, global_pos: QPoint) -> None:
        m = self._slot_meta
        s = self._settings_snapshot
        eng_name = str(m.get("name") or f"Engine {self.slot_num}")
        has_engine = bool(m.get("engine_id"))
        best_pv = self.latest_best_pv()

        menu = QMenu(self)

        a_cfg = menu.addAction(tr("act_eng_configure"))
        a_cfg.setEnabled(has_engine or self.slot_num == 1)
        a_cfg.triggered.connect(lambda: self.action_triggered.emit("slot_configure", self.slot_num))

        menu.addAction(
            tr("ctx_replace_engine"),
            lambda: self.action_triggered.emit("open_engine_manager", 0),
        )

        # View submenu
        view_menu = menu.addMenu(tr("ctx_view"))
        a_twocol = view_menu.addAction(tr("ctx_view_two_cols"))
        a_twocol.setCheckable(True)
        a_twocol.setChecked(int(s.get("analysis_columns", 1)) == 2)
        a_twocol.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("analysis_columns", 2 if checked else 1))
        )
        view_menu.addAction(
            tr("ctx_view_equal_size"),
            lambda: self.action_triggered.emit("analysis_equal_size", None),
        )
        view_menu.addSeparator()
        dock_grp = QActionGroup(view_menu)
        dock_grp.setExclusive(True)
        cur_pos = str(s.get("analysis_position", "bottom")).lower()
        a_top = view_menu.addAction(tr("ctx_dock_top"))
        a_top.setCheckable(True)
        a_top.setChecked(cur_pos == "top")
        dock_grp.addAction(a_top)
        a_top.triggered.connect(
            lambda: self.action_triggered.emit("toggle_setting", ("analysis_position", "top"))
        )
        a_bot = view_menu.addAction(tr("ctx_dock_bottom"))
        a_bot.setCheckable(True)
        a_bot.setChecked(cur_pos == "bottom")
        dock_grp.addAction(a_bot)
        a_bot.triggered.connect(
            lambda: self.action_triggered.emit("toggle_setting", ("analysis_position", "bottom"))
        )
        view_menu.addSeparator()
        a_agg = view_menu.addAction(tr("ctx_agg_view"))
        a_agg.setCheckable(True)
        a_agg.setChecked(bool(s.get("_show_agg_view", False)))
        a_agg.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_agg_view", checked)
        )

        menu.addSeparator()
        analyzing = bool(m.get("analyzing", False))
        a_ana = menu.addAction(
            (tr("act_eng_stop") if analyzing else tr("act_eng_start")) + f" ({eng_name})"
        )
        a_ana.triggered.connect(
            lambda: self.action_triggered.emit(
                "slot_stop_analysis" if analyzing else "slot_start_analysis", self.slot_num
            )
        )

        a_only = menu.addAction(tr("ctx_analyze_only_with", name=eng_name))
        a_only.setEnabled(has_engine)
        a_only.triggered.connect(
            lambda: self.action_triggered.emit("slot_analyze_only", self.slot_num)
        )

        a_lock = menu.addAction(tr("ctx_lock_engine", name=eng_name))
        a_lock.setCheckable(True)
        a_lock.setChecked(bool(m.get("locked", False)))
        a_lock.setEnabled(has_engine)
        a_lock.triggered.connect(
            lambda checked: self.action_triggered.emit("slot_lock", (self.slot_num, checked))
        )

        a_goto_lock = menu.addAction(tr("ctx_goto_lock"))
        a_goto_lock.setEnabled(bool(m.get("locked") and m.get("locked_fen")))
        a_goto_lock.triggered.connect(
            lambda: self.action_triggered.emit("slot_goto_lock", self.slot_num)
        )

        a_pause = menu.addAction(tr("ctx_pause_engine"))
        a_pause.setCheckable(True)
        a_pause.setChecked(bool(m.get("paused", False)))
        a_pause.setEnabled(has_engine)
        a_pause.triggered.connect(
            lambda checked: self.action_triggered.emit("slot_pause", (self.slot_num, checked))
        )

        # Commands submenu
        cmd_menu = menu.addMenu(tr("ctx_commands"))
        a_chash = cmd_menu.addAction(tr("act_eng_clear_hash"))
        a_chash.setEnabled(has_engine)
        a_chash.triggered.connect(lambda: self.action_triggered.emit("slot_clear_hash", self.slot_num))
        cmd_menu.addAction(tr("ctx_clear_window"), self.clear_window)
        cmd_menu.addSeparator()
        cmd_menu.addAction(
            "Emergency Stop",
            lambda: self.action_triggered.emit("cancel_calculating", None),
        )

        # Multi-PV submenu
        mpv_menu = menu.addMenu(tr("ctx_multipv"))
        mpv_grp = QActionGroup(mpv_menu)
        mpv_grp.setExclusive(True)
        cur_mpv = int(m.get("multipv", 1))
        for count in (1, 2, 3, 4, 5, 6, 7, 8):
            lbl = tr("ctx_multipv_off") if count == 1 else f"{count} lines"
            act = mpv_menu.addAction(lbl)
            act.setCheckable(True)
            act.setChecked(cur_mpv == count)
            mpv_grp.addAction(act)
            act.triggered.connect(
                lambda _=False, n=count: self.action_triggered.emit("slot_multipv", (self.slot_num, n))
            )

        menu.addSeparator()
        a_var = menu.addAction(tr("act_variation_board"))
        a_var.setEnabled(bool(best_pv))
        a_var.triggered.connect(
            lambda: self.action_triggered.emit("open_variation_board", (best_pv, eng_name, self.slot_num))
        )

        locked_mismatch = bool(
            m.get("locked")
            and m.get("locked_fen")
            and self._current_board_fen
            and m.get("locked_fen") != self._current_board_fen
        )
        a_make = menu.addAction(tr("ctx_make_analyzed_move"))
        a_make.setEnabled(bool(best_pv) and not locked_mismatch)
        a_make.triggered.connect(
            lambda: self.action_triggered.emit("make_analyzed_move", best_pv[0] if best_pv else "")
        )

        a_copy = menu.addAction(tr("act_copy_analyses"))
        a_copy.triggered.connect(self._copy_this_slot)

        menu.addSeparator()
        a_close = menu.addAction(tr("act_eng_close"))
        a_close.setEnabled(has_engine)
        a_close.triggered.connect(lambda: self.action_triggered.emit("slot_close", self.slot_num))

        a_restart = menu.addAction(tr("act_eng_restart"))
        a_restart.setEnabled(has_engine)
        a_restart.triggered.connect(lambda: self.action_triggered.emit("slot_restart", self.slot_num))

        a_term = menu.addAction(tr("act_eng_terminate"))
        a_term.setEnabled(has_engine)
        a_term.triggered.connect(lambda: self.action_triggered.emit("slot_close", self.slot_num))

        menu.exec(global_pos)

    def _copy_this_slot(self) -> None:
        QApplication.clipboard().setText(self.copy_analyses_text())
        self.action_triggered.emit("status_msg", f"Copied Engine {self.slot_num} analyses to clipboard")


class EngineAnalysisDockWidget(QWidget):
    """Arena 3.5.1 `AnalyseICSPanel` supporting 1..4 Engine slots, 1/2 columns & Aggregated View."""

    action_triggered = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(115)
        self._theme = get_theme("arena_warm")
        self._settings_snapshot: dict[str, Any] = {}
        self._two_columns = False
        self._show_agg = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.outer_h_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root.addWidget(self.outer_h_splitter)

        # Optional Left Aggregated View (aggPanel)
        self.agg_panel = QFrame(self.outer_h_splitter)
        self.agg_panel.setObjectName("arenaBevelPanel")
        self.agg_panel.setMinimumWidth(160)
        agg_lay = QVBoxLayout(self.agg_panel)
        agg_lay.setContentsMargins(2, 2, 2, 2)
        agg_lay.setSpacing(2)
        self.agg_hdr = QLabel(tr("lbl_agg_engines"))
        self.agg_hdr.setStyleSheet("font-weight: 700; font-size: 8.5pt; padding: 2px 4px;")
        self.agg_table = QTableWidget(4, 4, self.agg_panel)
        self.agg_table.setHorizontalHeaderLabels(["E#", tr("col_value"), "D", tr("col_best")])
        self.agg_table.verticalHeader().setVisible(False)
        self.agg_table.verticalHeader().setDefaultSectionSize(20)
        self.agg_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.agg_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        ah = self.agg_table.horizontalHeader()
        ah.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        ah.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        ah.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        ah.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        agg_lay.addWidget(self.agg_hdr)
        agg_lay.addWidget(self.agg_table, 1)
        self.agg_panel.setVisible(False)

        # Right: Column Container (1-col or 2-col splitters)
        self.cols_splitter = QSplitter(Qt.Orientation.Horizontal, self.outer_h_splitter)
        self.cols_splitter.setChildrenCollapsible(False)
        self.col1_splitter = QSplitter(Qt.Orientation.Vertical, self.cols_splitter)
        self.col2_splitter = QSplitter(Qt.Orientation.Vertical, self.cols_splitter)
        self.col1_splitter.setChildrenCollapsible(False)
        self.col2_splitter.setChildrenCollapsible(False)

        self.slot_boxes: dict[int, EngineSlotBox] = {}
        for i in range(1, 5):
            box = EngineSlotBox(i, self)
            box.action_triggered.connect(self._on_box_action)
            self.slot_boxes[i] = box

        self._rebuild_column_layout()
        self.outer_h_splitter.setStretchFactor(0, 0)
        self.outer_h_splitter.setStretchFactor(1, 1)

    def _on_box_action(self, name: str, payload: Any) -> None:
        if name == "analysis_equal_size":
            self.equalize_sizes()
            return
        if name == "toggle_agg_view":
            self.set_aggregated_visible(bool(payload))
            return
        self.action_triggered.emit(name, payload)

    def set_aggregated_visible(self, visible: bool) -> None:
        self._show_agg = bool(visible)
        self._settings_snapshot["_show_agg_view"] = self._show_agg
        self.agg_panel.setVisible(self._show_agg)
        for box in self.slot_boxes.values():
            box._settings_snapshot["_show_agg_view"] = self._show_agg

    def _rebuild_column_layout(self) -> None:
        # Place slot boxes cleanly according to 1-col vs 2-col mode
        if self._two_columns:
            self.col1_splitter.addWidget(self.slot_boxes[1])
            self.col1_splitter.addWidget(self.slot_boxes[3])
            self.col2_splitter.addWidget(self.slot_boxes[2])
            self.col2_splitter.addWidget(self.slot_boxes[4])
            self.col2_splitter.setVisible(True)
            self._update_slot_visibility()
            self.cols_splitter.setStretchFactor(0, 1)
            self.cols_splitter.setStretchFactor(1, 1)
            half = max(300, self.cols_splitter.width() // 2)
            self.cols_splitter.setSizes([half, half])
            self.equalize_sizes()
            QTimer.singleShot(0, self.equalize_sizes)
        else:
            for i in range(1, 5):
                self.col1_splitter.addWidget(self.slot_boxes[i])
            self.col2_splitter.setVisible(False)
            self._update_slot_visibility()

    def _update_slot_visibility(self) -> None:
        # Always show Slot 1; show Slot 2..4 when loaded, transiently displaying play thinking, or 2-col Slot 2
        for i, box in self.slot_boxes.items():
            loaded = bool(box._slot_meta.get("engine_id"))
            visible = (i == 1) or loaded or box._transient_play or (self._two_columns and i == 2)
            box.setVisible(visible)

    def set_current_fen(self, fen: str) -> None:
        for box in self.slot_boxes.values():
            box.set_current_fen(fen)

    def prepare_play_slot(self, slot_num: int, engine_name: str = "") -> None:
        if 1 <= slot_num <= 4:
            self.slot_boxes[slot_num].prepare_play_thinking(engine_name)
            self._update_slot_visibility()
            self._refresh_agg_table()

    def clear_transient_play_slots(self) -> None:
        for box in self.slot_boxes.values():
            box.clear_transient_play()
        self._update_slot_visibility()
        self._refresh_agg_table()

    def equalize_sizes(self) -> None:
        for sp in (self.col1_splitter, self.col2_splitter):
            cnt = sp.count()
            if cnt > 0:
                sp.setSizes([100] * cnt)
        if self._two_columns:
            self.cols_splitter.setSizes([100, 100])

    def retranslate(self) -> None:
        self.agg_hdr.setText(tr("lbl_agg_engines"))
        self.agg_table.setHorizontalHeaderLabels(["E#", tr("col_value"), "D", tr("col_best")])

    def apply_settings(self, settings: dict[str, Any], theme: ThemeTokens) -> None:
        merged = dict(settings)
        merged["_show_agg_view"] = self._show_agg
        self._settings_snapshot = merged
        self._theme = theme
        two_cols = int(settings.get("analysis_columns", 1)) == 2
        if two_cols != self._two_columns:
            self._two_columns = two_cols
            self._rebuild_column_layout()
        self.retranslate()
        for box in self.slot_boxes.values():
            box.apply_settings(merged, theme)

    def update_loaded_slots(self, loaded: dict[str, dict[str, Any]]) -> None:
        for i in range(1, 5):
            key = f"engine{i}"
            self.slot_boxes[i].update_slot_meta(loaded.get(key))
        self._update_slot_visibility()
        self._refresh_agg_table()

    def on_engine_info(self, info: dict[str, Any]) -> None:
        slot_num = int(info.get("slot_num") or 1)
        if 1 <= slot_num <= 4:
            self.slot_boxes[slot_num].push_info(info)
            self._update_slot_visibility()
            self._refresh_agg_table()

    def clear_all_windows(self) -> None:
        for box in self.slot_boxes.values():
            box.clear_window()
        self._refresh_agg_table()

    def copy_all_analyses(self) -> str:
        blocks = [
            box.copy_analyses_text()
            for i, box in sorted(self.slot_boxes.items())
            if box.isVisible()
        ]
        return "\n\n".join(blocks)

    def _refresh_agg_table(self) -> None:
        for idx in range(4):
            box = self.slot_boxes[idx + 1]
            s = box.latest_summary()
            vals = (f"E{idx + 1}", str(s["score_text"]), str(s["depth"]), str(s["best_move"]))
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if c == 0:
                    it.setForeground(QColor(engine_color(idx + 1)))
                self.agg_table.setItem(idx, c, it)
