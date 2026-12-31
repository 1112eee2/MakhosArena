"""Arena 3.5.1 Appearance (F7), Game Data (F8), Variation Board (Ctrl+F12), and About (Shift+F1) Dialogs."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ... import __version__ as ARENA_VERSION
from ...core import (
    BLACK,
    EMPTY,
    Move,
    State,
    apply_move,
    coord_to_index,
    initial_state,
    parse_position,
    resolve_move_by_notation,
)
from ...pdn import parse_pdn_fen
from ..board_widget import BOARD_PALETTES
from ..i18n import bi, set_language, tr
from ..theme import ENGINE_COLORS, get_theme, resolve_theme_name
from .setup_position import paint_makhos_piece


class _ThemeSwatchesWidget(QFrame):
    """Live color-swatch preview strip for the selected Arena theme."""

    def __init__(self, theme_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("arenaBevelPanel")
        self.setMinimumHeight(64)
        self._theme = get_theme(theme_name)

    def set_theme_name(self, theme_name: str) -> None:
        self._theme = get_theme(theme_name)
        self.update()

    def paintEvent(self, _event: Any) -> None:
        t = self._theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect().adjusted(4, 4, -4, -4)
        p.fillRect(r, QColor(t.workspace_bg))

        swatches = [
            ("Bg", t.workspace_bg),
            ("Panel", t.panel_bg),
            ("Light", t.board_light),
            ("Dark", t.board_dark),
            ("Accent", t.accent),
            ("Clock", t.clock_bg),
            ("LCD", t.clock_active_fg),
            ("E1", ENGINE_COLORS[0]),
            ("E2", ENGINE_COLORS[1]),
            ("E3", ENGINE_COLORS[2]),
            ("E4", ENGINE_COLORS[3]),
        ]
        gap = 4
        sw_w = max(24.0, (r.width() - gap * (len(swatches) + 1)) / len(swatches))
        sw_h = max(18.0, r.height() - 22.0)
        font = QFont("Segoe UI", 7)
        p.setFont(font)

        for i, (lbl, hex_c) in enumerate(swatches):
            x = r.left() + gap + i * (sw_w + gap)
            box = QRectF(x, r.top() + 4, sw_w, sw_h)
            p.fillRect(box, QColor(hex_c))
            p.setPen(QColor(t.border_strong))
            p.drawRect(box)
            p.setPen(QColor(t.ink))
            p.drawText(
                QRectF(x, box.bottom() + 2, sw_w, 14),
                Qt.AlignmentFlag.AlignCenter,
                lbl,
            )
        p.end()


class AppearanceDialog(QDialog):
    """Arena 3.5.1 Appearance & Preferences dialog (F7) with left section rail."""

    def __init__(
        self,
        controller: Any,
        parent: QWidget | None = None,
        initial_section: int = 0,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._s = self.controller.get_settings()

        self.setWindowTitle(tr("dlg_appearance"))
        self.resize(700, 470)
        self.setMinimumSize(620, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        body = QHBoxLayout()
        body.setSpacing(8)

        # Classic Arena left section rail
        self.rail = QListWidget(self)
        self.rail.setFixedWidth(168)
        sections = [
            bi("Theme & Colors", "ธีมและสีโปรแกรม"),
            bi("Board & Pieces", "กระดานและตัวหมาก"),
            bi("Movelist & Engine Output", "ตารางตาเดินและวิเคราะห์"),
            bi("Sounds & General", "เสียงและตั้งค่าทั่วไป"),
        ]
        for s_lbl in sections:
            item = QListWidgetItem(s_lbl)
            item.setSizeHint(item.sizeHint().expandedTo(self.fontMetrics().size(0, s_lbl)))
            self.rail.addItem(item)
        body.addWidget(self.rail)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_theme_section())
        self.stack.addWidget(self._build_board_section())
        self.stack.addWidget(self._build_movelist_engine_section())
        self.stack.addWidget(self._build_sounds_general_section())
        body.addWidget(self.stack, 1)

        self.rail.currentRowChanged.connect(self.stack.setCurrentIndex)
        root.addLayout(body, 1)

        # OK / Apply / Cancel
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        btns.button(QDialogButtonBox.StandardButton.Ok).setText(tr("btn_ok"))
        btns.button(QDialogButtonBox.StandardButton.Apply).setText(tr("btn_apply"))
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("btn_cancel"))
        btns.accepted.connect(self._on_ok)
        btns.rejected.connect(self.reject)
        btns.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        root.addWidget(btns)

        sec_idx = max(0, min(self.rail.count() - 1, int(initial_section)))
        self.rail.setCurrentRow(sec_idx)

    # ------------------------------------------------------------------
    # Section 0: Theme & Colors
    # ------------------------------------------------------------------
    def _build_theme_section(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(4, 4, 4, 4)
        vbox.setSpacing(8)

        grp_theme = QGroupBox(bi("Color Scheme & Language", "ชุดสีและภาษา"), page)
        form = QFormLayout(grp_theme)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.cb_theme = QComboBox(grp_theme)
        self.cb_theme.addItem(tr("theme_arena_warm"), "arena_warm")
        self.cb_theme.addItem(tr("theme_arena_blue"), "arena_blue")
        self.cb_theme.addItem(tr("theme_obsidian"), "obsidian")
        cur_theme = resolve_theme_name(self._s.theme)
        idx = self.cb_theme.findData(cur_theme)
        if idx >= 0:
            self.cb_theme.setCurrentIndex(idx)

        self.swatches = _ThemeSwatchesWidget(cur_theme, grp_theme)
        self.cb_theme.currentIndexChanged.connect(
            lambda _: self.swatches.set_theme_name(str(self.cb_theme.currentData() or "arena_warm"))
        )

        self.cb_lang = QComboBox(grp_theme)
        self.cb_lang.addItem(tr("lang_th"), "th")
        self.cb_lang.addItem(tr("lang_en"), "en")
        l_idx = self.cb_lang.findData(self._s.language)
        if l_idx >= 0:
            self.cb_lang.setCurrentIndex(l_idx)

        form.addRow(bi("Theme:", "ชุดสีโปรแกรม:"), self.cb_theme)
        form.addRow(bi("Preview:", "ตัวอย่างสี:"), self.swatches)
        form.addRow(bi("Language:", "ภาษา (Language):"), self.cb_lang)
        vbox.addWidget(grp_theme)

        grp_layout = QGroupBox(bi("Workspace Layout", "การจัดวางหน้าต่างหลัก"), page)
        lform = QFormLayout(grp_layout)
        lform.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.cb_board_side = QComboBox(grp_layout)
        self.cb_board_side.addItem(bi("Left (Classic Arena)", "ซ้าย (มาตรฐาน Arena)"), "left")
        self.cb_board_side.addItem(bi("Right", "ขวา"), "right")
        self.cb_board_side.setCurrentIndex(0 if self._s.board_side == "left" else 1)

        self.cb_clocks_pos = QComboBox(grp_layout)
        self.cb_clocks_pos.addItem(bi("Top (Above Movelist)", "ด้านบน (เหนือตารางตาเดิน)"), "top")
        self.cb_clocks_pos.addItem(bi("Bottom (Below Movelist)", "ด้านล่าง"), "bottom")
        self.cb_clocks_pos.setCurrentIndex(0 if self._s.clocks_position == "top" else 1)

        self.cb_toolbar_pos = QComboBox(grp_layout)
        self.cb_toolbar_pos.addItem(bi("Top", "ด้านบน"), "top")
        self.cb_toolbar_pos.addItem(bi("Left", "ด้านซ้าย"), "left")
        self.cb_toolbar_pos.setCurrentIndex(0 if self._s.toolbar_position == "top" else 1)

        lform.addRow(bi("Board Side:", "ตำแหน่งกระดาน:"), self.cb_board_side)
        lform.addRow(bi("Clocks Position:", "ตำแหน่งนาฬิกา:"), self.cb_clocks_pos)
        lform.addRow(bi("Toolbar Position:", "ตำแหน่งแถบเครื่องมือ:"), self.cb_toolbar_pos)
        vbox.addWidget(grp_layout)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Section 1: Board & Pieces
    # ------------------------------------------------------------------
    def _build_board_section(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(4, 4, 4, 4)
        vbox.setSpacing(8)

        grp_style = QGroupBox(bi("Board Style & Overlays", "สไตล์กระดานและตัวช่วยแสดงผล"), page)
        grid = QGridLayout(grp_style)
        grid.setSpacing(6)

        grid.addWidget(QLabel(bi("Board Surface:", "ลายพื้นกระดาน:"), grp_style), 0, 0)
        self.cb_board_theme = QComboBox(grp_style)
        self.cb_board_theme.addItem(bi("Warm Wood (Birch/Teak)", "ไม้คลาสสิก (Wood)"), "wood")
        self.cb_board_theme.addItem(bi("Tournament Slate", "สเลตเทา (Slate)"), "slate")
        self.cb_board_theme.addItem(bi("Emerald Club", "เขียวมรกต (Emerald)"), "emerald")
        bt_idx = self.cb_board_theme.findData(self._s.board_theme)
        if bt_idx >= 0:
            self.cb_board_theme.setCurrentIndex(bt_idx)
        grid.addWidget(self.cb_board_theme, 0, 1)

        self.chk_coords = QCheckBox(tr("act_show_coords"), grp_style)
        self.chk_coords.setChecked(bool(self._s.show_coords))
        self.chk_eval_bar = QCheckBox(bi("Show Evaluation Bar", "แสดงแถบค่าประเมินข้างกระดาน"), grp_style)
        self.chk_eval_bar.setChecked(bool(self._s.show_eval_bar))
        self.chk_pv_arrows = QCheckBox(tr("act_show_pv_arrows"), grp_style)
        self.chk_pv_arrows.setChecked(bool(self._s.show_pv_arrows))
        self.chk_attacked = QCheckBox(tr("act_show_attacked"), grp_style)
        self.chk_attacked.setChecked(bool(self._s.show_attacked_pieces))
        self.chk_player_bars = QCheckBox(tr("act_show_player_bars"), grp_style)
        self.chk_player_bars.setChecked(bool(self._s.show_player_bars))
        self.chk_board_nav = QCheckBox(tr("act_show_board_nav"), grp_style)
        self.chk_board_nav.setChecked(bool(self._s.show_board_nav))

        grid.addWidget(self.chk_coords, 1, 0)
        grid.addWidget(self.chk_eval_bar, 1, 1)
        grid.addWidget(self.chk_pv_arrows, 2, 0)
        grid.addWidget(self.chk_attacked, 2, 1)
        grid.addWidget(self.chk_player_bars, 3, 0)
        grid.addWidget(self.chk_board_nav, 3, 1)
        vbox.addWidget(grp_style)

        grp_chrome = QGroupBox(bi("Workspace Panels", "แผงเครื่องมือในหน้าต่างหลัก"), page)
        cgrid = QGridLayout(grp_chrome)
        self.chk_show_toolbar = QCheckBox(tr("act_show_toolbar"), grp_chrome)
        self.chk_show_toolbar.setChecked(bool(self._s.show_toolbar))
        self.chk_show_clocks = QCheckBox(tr("act_show_clocks"), grp_chrome)
        self.chk_show_clocks.setChecked(bool(self._s.show_clocks))
        self.chk_show_eval_graph = QCheckBox(tr("act_show_eval_graph"), grp_chrome)
        self.chk_show_eval_graph.setChecked(bool(self._s.show_eval_graph))
        self.chk_show_material = QCheckBox(tr("act_show_material"), grp_chrome)
        self.chk_show_material.setChecked(bool(self._s.show_material))
        self.chk_show_kbd = QCheckBox(tr("act_show_kbd_input"), grp_chrome)
        self.chk_show_kbd.setChecked(bool(self._s.show_kbd_input))

        cgrid.addWidget(self.chk_show_toolbar, 0, 0)
        cgrid.addWidget(self.chk_show_clocks, 0, 1)
        cgrid.addWidget(self.chk_show_eval_graph, 1, 0)
        cgrid.addWidget(self.chk_show_material, 1, 1)
        cgrid.addWidget(self.chk_show_kbd, 2, 0)
        vbox.addWidget(grp_chrome)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Section 2: Movelist & Engine Output
    # ------------------------------------------------------------------
    def _build_movelist_engine_section(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(4, 4, 4, 4)
        vbox.setSpacing(8)

        grp_ml = QGroupBox(bi("Movelist Display", "การแสดงผลตารางตาเดิน"), page)
        ml_lay = QVBoxLayout(grp_ml)
        self.chk_fixed_ml = QCheckBox(tr("ctx_fixed_format"), grp_ml)
        self.chk_fixed_ml.setChecked(bool(self._s.fixed_movelist_format))
        self.chk_ml_evals = QCheckBox(
            bi("Show Engine Evals / Times in Movelist", "แสดงค่าประเมิน / เวลาในตารางตาเดิน"), grp_ml
        )
        self.chk_ml_evals.setChecked(bool(self._s.show_evals_in_movelist))
        self.chk_ml_comments = QCheckBox(
            bi("Show Comments in Movelist", "แสดงหมายเหตุในตารางตาเดิน"), grp_ml
        )
        self.chk_ml_comments.setChecked(bool(self._s.show_comments_in_movelist))
        self.chk_ml_nav = QCheckBox(tr("act_show_movelist_nav"), grp_ml)
        self.chk_ml_nav.setChecked(bool(self._s.show_movelist_nav))

        ml_lay.addWidget(self.chk_fixed_ml)
        ml_lay.addWidget(self.chk_ml_evals)
        ml_lay.addWidget(self.chk_ml_comments)
        ml_lay.addWidget(self.chk_ml_nav)
        vbox.addWidget(grp_ml)

        grp_ana = QGroupBox(bi("Engine Analysis Area", "แผงวิเคราะห์เอนจิน"), page)
        aform = QFormLayout(grp_ana)
        aform.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.chk_show_analysis = QCheckBox(tr("act_show_analysis"), grp_ana)
        self.chk_show_analysis.setChecked(bool(self._s.show_analysis))

        self.cb_ana_pos = QComboBox(grp_ana)
        self.cb_ana_pos.addItem(bi("Bottom", "ด้านล่าง"), "bottom")
        self.cb_ana_pos.addItem(bi("Top", "ด้านบน"), "top")
        self.cb_ana_pos.setCurrentIndex(0 if self._s.analysis_position == "bottom" else 1)

        self.cb_ana_cols = QComboBox(grp_ana)
        self.cb_ana_cols.addItem(bi("1 Column (Stacked)", "1 คอลัมน์ (เรียงซ้อนแนวตั้ง)"), 1)
        self.cb_ana_cols.addItem(bi("2 Columns (Side-by-Side)", "2 คอลัมน์ (เคียงข้าง)"), 2)
        self.cb_ana_cols.setCurrentIndex(1 if int(self._s.analysis_columns) == 2 else 0)

        aform.addRow("", self.chk_show_analysis)
        aform.addRow(bi("Analysis Position:", "ตำแหน่งแผงวิเคราะห์:"), self.cb_ana_pos)
        aform.addRow(bi("Analysis Columns:", "จำนวนคอลัมน์:"), self.cb_ana_cols)
        vbox.addWidget(grp_ana)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Section 3: Sounds & General
    # ------------------------------------------------------------------
    def _build_sounds_general_section(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(4, 4, 4, 4)
        vbox.setSpacing(8)

        grp_snd = QGroupBox(bi("Sounds & Behavior", "เสียงและพฤติกรรมโปรแกรม"), page)
        form = QFormLayout(grp_snd)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.chk_sound = QCheckBox(tr("act_sound_enabled"), grp_snd)
        self.chk_sound.setChecked(bool(self._s.sound_enabled))
        self.chk_autoflag = QCheckBox(tr("act_autoflag"), grp_snd)
        self.chk_autoflag.setChecked(bool(self._s.autoflag))
        self.chk_ponder = QCheckBox(tr("act_eng_ponder"), grp_snd)
        self.chk_ponder.setChecked(False)
        self.chk_ponder.setEnabled(False)
        self.chk_ponder.setToolTip(
            bi("Not yet supported by current engines", "เอนจินปัจจุบันยังไม่รองรับการคิดล่วงหน้า (Ponder)")
        )

        self.cb_rules = QComboBox(grp_snd)
        self.cb_rules.addItem("project (FMJD / 80-ply + 3-fold)", "project")
        self.cb_rules.addItem("invincible2 (Clockless + 3-fold)", "invincible2")
        self.cb_rules.addItem("tca2025 (TCA 2025 / 32-ply King)", "tca2025")
        r_idx = self.cb_rules.findData(self._s.default_rules_profile)
        if r_idx >= 0:
            self.cb_rules.setCurrentIndex(r_idx)

        self.sp_def_mt = QSpinBox(grp_snd)
        self.sp_def_mt.setRange(20, 600_000)
        self.sp_def_mt.setSingleStep(100)
        self.sp_def_mt.setValue(int(self._s.default_movetime_ms))
        self.sp_def_mt.setSuffix(" ms")

        self.sp_overhead = QSpinBox(grp_snd)
        self.sp_overhead.setRange(0, 5000)
        self.sp_overhead.setValue(int(self._s.move_overhead_ms))
        self.sp_overhead.setSuffix(" ms")

        form.addRow("", self.chk_sound)
        form.addRow("", self.chk_autoflag)
        form.addRow("", self.chk_ponder)
        form.addRow(bi("Default Rules Profile:", "กติกาเริ่มต้น:"), self.cb_rules)
        form.addRow(bi("Default Move Time:", "เวลาต่อตาเริ่มต้น:"), self.sp_def_mt)
        form.addRow(bi("Move Overhead:", "เวลาเผื่อ (Overhead):"), self.sp_overhead)
        vbox.addWidget(grp_snd)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Apply / Save
    # ------------------------------------------------------------------
    def _apply(self) -> None:
        lang = str(self.cb_lang.currentData() or "th")
        set_language(lang)
        patch = {
            "theme": str(self.cb_theme.currentData() or "arena_warm"),
            "board_theme": str(self.cb_board_theme.currentData() or "wood"),
            "language": lang,
            "board_side": str(self.cb_board_side.currentData() or "left"),
            "clocks_position": str(self.cb_clocks_pos.currentData() or "top"),
            "toolbar_position": str(self.cb_toolbar_pos.currentData() or "top"),
            "analysis_position": str(self.cb_ana_pos.currentData() or "bottom"),
            "analysis_columns": int(self.cb_ana_cols.currentData() or 1),
            "show_coords": self.chk_coords.isChecked(),
            "show_eval_bar": self.chk_eval_bar.isChecked(),
            "show_pv_arrows": self.chk_pv_arrows.isChecked(),
            "show_attacked_pieces": self.chk_attacked.isChecked(),
            "show_player_bars": self.chk_player_bars.isChecked(),
            "show_board_nav": self.chk_board_nav.isChecked(),
            "show_toolbar": self.chk_show_toolbar.isChecked(),
            "show_clocks": self.chk_show_clocks.isChecked(),
            "show_eval_graph": self.chk_show_eval_graph.isChecked(),
            "show_material": self.chk_show_material.isChecked(),
            "show_kbd_input": self.chk_show_kbd.isChecked(),
            "fixed_movelist_format": self.chk_fixed_ml.isChecked(),
            "show_evals_in_movelist": self.chk_ml_evals.isChecked(),
            "show_comments_in_movelist": self.chk_ml_comments.isChecked(),
            "show_movelist_nav": self.chk_ml_nav.isChecked(),
            "show_analysis": self.chk_show_analysis.isChecked(),
            "sound_enabled": self.chk_sound.isChecked(),
            "autoflag": self.chk_autoflag.isChecked(),
            "ponder_enabled": self.chk_ponder.isChecked(),
            "default_rules_profile": str(self.cb_rules.currentData() or "project"),
            "default_movetime_ms": int(self.sp_def_mt.value()),
            "move_overhead_ms": int(self.sp_overhead.value()),
        }
        self.controller.update_settings(patch)

    def _on_ok(self) -> None:
        self._apply()
        self.accept()


class GameDataDialog(QDialog):
    """Arena 3.5.1 Game Data / Header Tags Editor Dialog (F8)."""

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        payload = self.controller.get_game_payload()
        tags = dict(payload.get("tags") or {})

        self.setWindowTitle(tr("dlg_game_data"))
        self.resize(420, 320)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(6)

        self.ed_black = QLineEdit(str(payload.get("black_name") or tags.get("Black", "Human")), self)
        self.ed_red = QLineEdit(str(payload.get("white_name") or tags.get("White", "Human")), self)
        self.ed_event = QLineEdit(str(tags.get("Event", "MakhosArena Game")), self)
        self.ed_site = QLineEdit(str(tags.get("Site", "MakhosArena")), self)
        self.ed_date = QLineEdit(str(tags.get("Date", "")), self)
        self.ed_date.setPlaceholderText("YYYY.MM.DD")
        self.ed_round = QLineEdit(str(tags.get("Round", "1")), self)

        self.cb_result = QComboBox(self)
        self.cb_result.addItems(["*", "1-0", "0-1", "1/2-1/2"])
        cur_res = str(payload.get("result") or tags.get("Result") or "*")
        r_idx = self.cb_result.findText(cur_res)
        if r_idx >= 0:
            self.cb_result.setCurrentIndex(r_idx)

        self.cb_rules = QComboBox(self)
        self.cb_rules.addItem("project", "project")
        self.cb_rules.addItem("invincible2", "invincible2")
        self.cb_rules.addItem("tca2025", "tca2025")
        rp_idx = self.cb_rules.findData(str(payload.get("rules_profile") or "project"))
        if rp_idx >= 0:
            self.cb_rules.setCurrentIndex(rp_idx)

        form.addRow(bi("Black Player (1st):", "ผู้เล่นดำ (เดินก่อน):"), self.ed_black)
        form.addRow(bi("Red Player (2nd):", "ผู้เล่นแดง (เดินหลัง):"), self.ed_red)
        form.addRow(bi("Event:", "รายการแข่งขัน:"), self.ed_event)
        form.addRow(bi("Site:", "สถานที่:"), self.ed_site)
        form.addRow(bi("Date:", "วันที่:"), self.ed_date)
        form.addRow(bi("Round:", "รอบที่:"), self.ed_round)
        form.addRow(bi("Result:", "ผลการแข่ง:"), self.cb_result)
        form.addRow(bi("Rules Profile:", "กติกา:"), self.cb_rules)
        root.addLayout(form)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        btns.button(QDialogButtonBox.StandardButton.Ok).setText(tr("btn_ok"))
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("btn_cancel"))
        btns.accepted.connect(self._on_ok)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _on_ok(self) -> None:
        tags = {
            "Event": self.ed_event.text().strip() or "MakhosArena Game",
            "Site": self.ed_site.text().strip() or "MakhosArena",
            "Date": self.ed_date.text().strip(),
            "Round": self.ed_round.text().strip() or "1",
            "Result": self.cb_result.currentText(),
            "RulesProfile": str(self.cb_rules.currentData() or "project"),
        }
        self.controller.set_game_data(
            black_name=self.ed_black.text().strip() or "Black",
            white_name=self.ed_red.text().strip() or "Red",
            tags=tags,
            rules_profile=tags["RulesProfile"],
            result=tags["Result"],
        )
        self.accept()


class _MiniVariationBoard(QWidget):
    """Read-only mini QPainter Thai Makhos board for VariationBoardDialog."""

    def __init__(
        self,
        theme_name: str,
        parent: QWidget | None = None,
        *,
        board_theme: str = "wood",
    ) -> None:
        super().__init__(parent)
        self._theme = get_theme(theme_name)
        self._board_theme = str(board_theme or "wood").lower()
        self.state: State = initial_state()
        self.last_move: Move | None = None
        self.flipped: bool = False
        self.setMinimumSize(280, 280)

    def _active_colors(self) -> tuple[QColor, QColor, QColor, QColor]:
        if self._board_theme in BOARD_PALETTES:
            l_hex, d_hex, fo_hex, fi_hex = BOARD_PALETTES[self._board_theme]
            return QColor(l_hex), QColor(d_hex), QColor(fo_hex), QColor(fi_hex)
        return (
            QColor(self._theme.board_light),
            QColor(self._theme.board_dark),
            QColor(self._theme.board_frame_outer),
            QColor(self._theme.board_frame_inner),
        )

    def set_state(self, state: State, last_move: Move | None = None) -> None:
        self.state = state
        self.last_move = last_move
        self.update()

    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        side = max(160, min(self.width(), self.height()) - 8)
        rect = QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0, side, side)

        light_c, dark_c, frame_outer, frame_inner = self._active_colors()
        p.fillRect(rect.adjusted(-3, -3, 3, 3), frame_outer)
        p.fillRect(rect.adjusted(-1, -1, 1, 1), frame_inner)

        sq_sz = rect.width() / 8.0
        hl_c = QColor(self._theme.board_last_move)
        hl_c.setAlpha(135)
        coord_font = QFont("Consolas", max(7, int(sq_sz * 0.20)))
        p.setFont(coord_font)

        hl_squares = set()
        if self.last_move is not None:
            hl_squares.add(self.last_move.start)
            hl_squares.add(self.last_move.end)

        for vr in range(8):
            for vc in range(8):
                r = 7 - vr if self.flipped else vr
                c = 7 - vc if self.flipped else vc
                cell = QRectF(rect.left() + vc * sq_sz, rect.top() + vr * sq_sz, sq_sz, sq_sz)
                sq = coord_to_index(r, c)
                p.fillRect(cell, light_c if sq is None else dark_c)
                if sq is not None:
                    if sq in hl_squares:
                        p.fillRect(cell, hl_c)
                    p.setPen(QColor("#FFF6E2"))
                    p.drawText(
                        cell.adjusted(2, 1, -2, -1),
                        Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                        str(sq + 1),
                    )
                    piece = self.state.board[sq]
                    if piece != EMPTY:
                        paint_makhos_piece(p, cell, piece)
        p.end()


class VariationBoardDialog(QDialog):
    """Arena 3.5.1 Floating Variation Board (Ctrl+F12) for stepping through a PV line."""

    def __init__(
        self,
        controller: Any,
        fen: str,
        pv_notations: list[str],
        engine_name: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._pv_raw = [str(x).strip() for x in (pv_notations or []) if str(x).strip()]
        self._states: list[State] = []
        self._moves: list[Move] = []
        self._ply: int = 0

        title = tr("act_variation_board")
        if engine_name:
            title = f"{title} — {engine_name}"
        self.setWindowTitle(title)
        self.resize(480, 520)
        self.setMinimumSize(400, 440)

        # Parse base FEN & build legal PV state chain
        base_state = self._parse_base_state(fen)
        self._states.append(base_state)
        cur = base_state
        for tok in self._pv_raw:
            try:
                mv = resolve_move_by_notation(cur, tok)
                cur = apply_move(cur, mv, validate=False)
                self._moves.append(mv)
                self._states.append(cur)
            except Exception:
                break

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        settings = self.controller.get_settings()
        self.board_widget = _MiniVariationBoard(
            settings.theme, self, board_theme=settings.board_theme
        )
        root.addWidget(self.board_widget, 1)

        # Navigation bar: |< < > >| Flip Copy PV
        nav_row = QHBoxLayout()
        nav_row.setSpacing(4)
        b_first = QPushButton("|<", self)
        b_prev = QPushButton("<", self)
        b_next = QPushButton(">", self)
        b_last = QPushButton(">|", self)
        b_first.setFixedWidth(36)
        b_prev.setFixedWidth(36)
        b_next.setFixedWidth(36)
        b_last.setFixedWidth(36)
        b_first.clicked.connect(lambda: self._go_to_ply(0))
        b_prev.clicked.connect(lambda: self._go_to_ply(self._ply - 1))
        b_next.clicked.connect(lambda: self._go_to_ply(self._ply + 1))
        b_last.clicked.connect(lambda: self._go_to_ply(len(self._states) - 1))

        self.lbl_ply = QLabel("", self)
        self.btn_flip = QPushButton(bi("Flip Board", "กลับกระดาน"), self)
        self.btn_flip.clicked.connect(self._toggle_flip)
        self.btn_copy_pv = QPushButton(bi("Copy PV", "คัดลอก PV"), self)
        self.btn_copy_pv.clicked.connect(self._copy_pv)

        nav_row.addWidget(b_first)
        nav_row.addWidget(b_prev)
        nav_row.addWidget(b_next)
        nav_row.addWidget(b_last)
        nav_row.addSpacing(8)
        nav_row.addWidget(self.lbl_ply, 1)
        nav_row.addWidget(self.btn_flip)
        nav_row.addWidget(self.btn_copy_pv)
        root.addLayout(nav_row)

        # Clickable PV move list
        self.pv_list = QListWidget(self)
        self.pv_list.setMaximumHeight(120)
        self.pv_list.setAlternatingRowColors(True)
        self.pv_list.addItem(bi("0. (Start Position)", "0. (ตำแหน่งเริ่มต้น)"))
        for i, mv in enumerate(self._moves, start=1):
            mover = "B" if self._states[i - 1].turn == BLACK else "R"
            self.pv_list.addItem(f"{i}. [{mover}] {mv.notation}")
        self.pv_list.currentRowChanged.connect(self._on_list_row_changed)
        root.addWidget(self.pv_list)

        self._go_to_ply(0)

    def _parse_base_state(self, fen: str) -> State:
        text = (fen or "").strip()
        if text:
            try:
                return parse_pdn_fen(text)
            except Exception:
                try:
                    return parse_position(text)
                except Exception:
                    pass
        return self.controller.session.viewed_state

    def _go_to_ply(self, ply: int) -> None:
        self._ply = max(0, min(len(self._states) - 1, int(ply)))
        st = self._states[self._ply]
        lm = self._moves[self._ply - 1] if self._ply > 0 else None
        self.board_widget.set_state(st, lm)
        self.lbl_ply.setText(f"Ply {self._ply}/{len(self._moves)}")
        self.pv_list.blockSignals(True)
        self.pv_list.setCurrentRow(self._ply)
        self.pv_list.blockSignals(False)

    def _on_list_row_changed(self, row: int) -> None:
        if row >= 0:
            self._go_to_ply(row)

    def _toggle_flip(self) -> None:
        self.board_widget.flipped = not self.board_widget.flipped
        self.board_widget.update()

    def _copy_pv(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(" ".join(self._pv_raw))

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta > 0:
            self._go_to_ply(self._ply - 1)
        elif delta < 0:
            self._go_to_ply(self._ply + 1)
        event.accept()


class AboutDialog(QDialog):
    """Arena 3.5.1 Information / About & Shortcut Cheat Sheet Dialog (Shift+F1)."""

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle(tr("dlg_about"))
        self.resize(580, 440)
        self.setMinimumSize(500, 380)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        title = QLabel(
            f"<h2 style='margin:0;'>MakhosArena v{ARENA_VERSION}</h2>"
            f"<p style='margin:4px 0 0 0;'>"
            + bi(
                "Native Qt6 / PySide6 Desktop Workstation for Thai Makhos (หมากฮอสไทย) — inspired by Arena Chess GUI 3.5.1.",
                "โปรแกรมหมากฮอสไทยเดสก์ท็อปแบบ Native Qt6 / PySide6 — ออกแบบตามมาตรฐาน Arena Chess GUI 3.5.1",
            )
            + "</p>",
            self,
        )
        title.setWordWrap(True)
        root.addWidget(title)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_overview_tab(), bi("Overview & Rules", "ภาพรวมและกติกา"))
        tabs.addTab(self._build_shortcuts_tab(), bi("Keyboard Shortcuts", "คีย์ลัด (Shortcuts)"))
        root.addWidget(tabs, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        btns.button(QDialogButtonBox.StandardButton.Close).setText(tr("btn_close"))
        btns.rejected.connect(self.accept)
        btns.accepted.connect(self.accept)
        root.addWidget(btns)

    def _build_overview_tab(self) -> QWidget:
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        info = QLabel(
            bi(
                "<b>Thai Makhos Rules Engine (makhos_arena.core):</b><br>"
                "• 8×8 board, 32 playable dark squares (1–32), 8 pieces per side.<br>"
                "• <b>Black</b> moves first (squares 25–32 -> 1–4); <b>Red</b> moves second (squares 1–8 -> 29–32).<br>"
                "• Mandatory captures &amp; immediate capture removal on multi-jump chains.<br>"
                "• <b>Thai King-Halt Rule</b>: Flying kings must land on the square immediately behind the captured piece.<br>"
                "• Reaching the promotion row crowns immediately and ends the turn.<br>"
                "• Rules profiles: <code>project</code> (80-ply + 3-fold), <code>invincible2</code> (clockless + 3-fold), "
                "<code>tca2025</code> (32-ply king-only draw).<br><br>"
                "<b>Supported Engine Protocols:</b> Makhos-UCI (Freed V3.1 / V2), TCI v1 (MakHosFish), Python GauntletAdapter.<br>"
                "<b>Credits:</b> Built for the Thai Makhos engine community with PySide6 Qt6.",
                "<b>เอนจินกติกาหมากฮอสไทย (makhos_arena.core):</b><br>"
                "• กระดาน 8×8 ใช้ 32 ช่องสีเข้ม (เลข 1–32) ฝั่งละ 8 ตัว<br>"
                "• <b>หมากดำ (Black)</b> เดินก่อน (ช่อง 25–32 -> 1–4) | <b>หมากแดง (Red)</b> เดินหลัง (ช่อง 1–8 -> 29–32)<br>"
                "• บังคับกินและหยิบหมากที่ถูกกินออกทันทีในจังหวะกินหลายต่อ<br>"
                "• <b>กติกาฮอสไทย (King-Halt)</b>: ฮอสต้องหยุดลงในช่องแรกถัดจากตัวที่ถูกกินทันที<br>"
                "• เมื่อเดินถึงแถวเข้าฮอส จะกลายเป็นฮอสและจบตาทันที<br>"
                "• รองรับกติกา: <code>project</code> (80-ply + เดินซ้ำ 3 ครั้ง), <code>invincible2</code> (ไม่นับนาฬิกา), "
                "<code>tca2025</code> (ฮอสล้วน 32-ply)<br><br>"
                "<b>โปรโตคอลเอนจินที่รองรับ:</b> Makhos-UCI (Freed V3.1 / V2), TCI v1 (MakHosFish), Python GauntletAdapter<br>"
                "<b>เครดิต:</b> พัฒนาด้วย PySide6 Qt6 สำหรับชุมชนหมากฮอสไทยและการทดสอบเอนจิน",
            ),
            w,
        )
        info.setWordWrap(True)
        info.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(info)
        return w

    def _build_shortcuts_tab(self) -> QWidget:
        shortcuts = [
            ("Ctrl+N", bi("New Game", "เริ่มเกมใหม่")),
            ("F3 / F2 / Ctrl+F2", bi("Open / Save / Save As PDN", "เปิด / บันทึก / บันทึกเป็น PDN")),
            ("Ctrl+P", bi("Open PDN/PGN Game List", "เปิดฐานข้อมูล PDN/PGN")),
            ("F5 / Shift+F6", bi("Copy / Paste PDN", "คัดลอก / วาง PDN")),
            ("Ctrl+F6 / F6", bi("Copy / Paste FEN", "คัดลอก / วาง FEN")),
            ("Ctrl+B", bi("Set-up a Position (Board Editor)", "จัดวางตัวหมาก (Board Editor)")),
            ("Ctrl+L / Ctrl+U", bi("Adjust Level / Infinite Mode", "ตั้งค่าระดับเวลา / ไม่จำกัดเวลา")),
            ("Ctrl+Z / Ctrl+D", bi("Move Now! / Demo Mode", "เดินทันที / โหมดสาธิต")),
            ("F11", bi("Engine Management", "จัดการเอนจิน")),
            ("Ctrl+1 .. Ctrl+4", bi("Configure Engine Slot 1..4", "ตั้งค่าตัวเลือกเอนจินช่อง 1..4")),
            ("Shift+Ctrl+A", bi("Automatic Game Analysis", "วิเคราะห์เกมอัตโนมัติ")),
            ("F9", bi("Tournament / Gauntlet / SPRT", "ทัวร์นาเมนต์ / Gauntlet / SPRT")),
            ("F4", bi("Engine Debug / Log Console", "คอนโซลดีบักเอนจิน")),
            ("F7 / F8", bi("Appearance / Game Data", "รูปลักษณ์และสี / ข้อมูลเกม")),
            ("F12 / Ctrl+F12", bi("Flip Board / Variation Board", "กลับด้านกระดาน / กระดานแยกย่อย")),
            ("Shift+F1", bi("About MakhosArena", "เกี่ยวกับ MakhosArena")),
        ]
        table = QTableWidget(len(shortcuts), 2, self)
        table.setHorizontalHeaderLabels([bi("Shortcut", "คีย์ลัด"), bi("Action", "คำสั่ง")])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        for r, (key, desc) in enumerate(shortcuts):
            table.setItem(r, 0, QTableWidgetItem(key))
            table.setItem(r, 1, QTableWidgetItem(desc))
        hdr = table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        return table
