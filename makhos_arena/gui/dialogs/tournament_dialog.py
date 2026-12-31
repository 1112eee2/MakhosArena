"""Arena 3.5.1 Tournament / Gauntlet / Round-Robin / SPRT Studio Dialog (F9)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...engines import TimeControl
from ...tournament import AdjudicationConfig, SprtConfig, TournamentSpec
from ..i18n import bi, tr


class TournamentDialog(QDialog):
    """Arena 3.5.1 multi-tab Tournament Studio (F9)."""

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._engines: list[dict[str, Any]] = list(self.controller.list_engines() or [])

        self.setWindowTitle(tr("dlg_tournament"))
        self.resize(690, 540)
        self.setMinimumSize(620, 480)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_settings_tab(), bi("Settings", "ตั้งค่าทั่วไป"))
        self.tabs.addTab(
            self._build_tc_sprt_tab(), bi("Time Control & SPRT", "เวลาและ SPRT")
        )
        self.tabs.addTab(
            self._build_openings_adj_tab(),
            bi("Openings & Adjudication", "เปิดเกมและตัดสินผล"),
        )
        self.tabs.addTab(
            self._build_past_tab(), bi("Past Tournaments", "ประวัติทัวร์นาเมนต์")
        )
        root.addWidget(self.tabs, 1)

        # Bottom Start / Cancel buttons
        btn_row = QHBoxLayout()
        self.lbl_summary = QLabel("", self)
        btn_row.addWidget(self.lbl_summary, 1)

        self.btn_start = QPushButton(bi("Start Tournament", "เริ่มทัวร์นาเมนต์"), self)
        self.btn_start.setProperty("accent", True)
        self.btn_start.clicked.connect(self._on_start_tournament)

        self.btn_cancel = QPushButton(tr("btn_cancel"), self)
        self.btn_cancel.clicked.connect(self.reject)

        btn_row.addWidget(self.btn_start)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)

        self._populate_engines()
        self._refresh_past_tournaments()
        self._sync_format_ui()

    # ------------------------------------------------------------------
    # Tab 1: Settings
    # ------------------------------------------------------------------
    def _build_settings_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(8, 8, 8, 8)
        vbox.setSpacing(8)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(6)

        self.ed_title = QLineEdit("MakhosArena Gauntlet", page)
        self.cb_format = QComboBox(page)
        self.cb_format.addItem(bi("Gauntlet (Base Engine vs Opponents)", "Gauntlet (เอนจินหลักพบคู่แข่งทั้งหมด)"), "gauntlet")
        self.cb_format.addItem(bi("Round Robin (All vs All)", "พบกันหมด (Round Robin)"), "round_robin")
        self.cb_format.addItem(bi("Head-to-Head Match (2 Engines)", "แมตช์ตัวต่อตัว (Match)"), "match")
        self.cb_format.addItem(bi("Paired-SPRT (Auto-Stop LLR)", "SPRT (หยุดอัตโนมัติตาม LLR)"), "sprt")
        self.cb_format.currentIndexChanged.connect(self._sync_format_ui)

        nums_row = QHBoxLayout()
        self.sp_pairs = QSpinBox(page)
        self.sp_pairs.setRange(1, 5000)
        self.sp_pairs.setValue(10)
        self.sp_pairs.setToolTip(bi("Opening pairs per matchup (2 games per pair)", "จำนวนคู่เปิดเกมต่อคู่แข่ง (2 กระดานต่อคู่)"))

        self.sp_workers = QSpinBox(page)
        self.sp_workers.setRange(1, 4)
        self.sp_workers.setValue(1)
        self.sp_workers.setToolTip(bi("Parallel game workers (1-4)", "จำนวนเกมที่แข่งพร้อมกัน (1-4)"))

        nums_row.addWidget(QLabel(bi("Rounds / Pairs:", "จำนวนคู่เปิดเกม:"), page))
        nums_row.addWidget(self.sp_pairs)
        nums_row.addSpacing(14)
        nums_row.addWidget(QLabel(bi("Concurrency:", "แข่งพร้อมกัน:"), page))
        nums_row.addWidget(self.sp_workers)
        nums_row.addStretch(1)

        self.cb_rules = QComboBox(page)
        self.cb_rules.addItem("project (FMJD / 80-ply + 3-fold)", "project")
        self.cb_rules.addItem("invincible2 (Clockless + 3-fold)", "invincible2")
        self.cb_rules.addItem("tca2025 (TCA 2025 / 32-ply King)", "tca2025")
        def_rules = self.controller.get_settings().default_rules_profile
        r_idx = self.cb_rules.findData(def_rules)
        if r_idx >= 0:
            self.cb_rules.setCurrentIndex(r_idx)

        self.chk_global_ovr = QCheckBox(
            bi("Apply Global UCI/TCI Overrides (Hash/Threads/TB)", "ใช้ค่ากลาง UCI/TCI Overrides"), page
        )
        self.chk_global_ovr.setChecked(True)

        form.addRow(bi("Tournament Name:", "ชื่อทัวร์นาเมนต์:"), self.ed_title)
        form.addRow(bi("Format:", "รูปแบบการแข่ง:"), self.cb_format)
        form.addRow("", nums_row)
        form.addRow(bi("Rules Profile:", "กติกา:"), self.cb_rules)
        form.addRow("", self.chk_global_ovr)
        vbox.addLayout(form)

        # Competitors selector
        comp_box = QGroupBox(bi("Competitors", "ผู้เข้าแข่งขัน (เอนจิน)"), page)
        comp_lay = QVBoxLayout(comp_box)
        comp_lay.setContentsMargins(6, 8, 6, 6)
        comp_lay.setSpacing(6)

        anchor_row = QHBoxLayout()
        self.lbl_anchor = QLabel(bi("Base / Anchor Engine:", "เอนจินหลัก (Base):"), comp_box)
        self.cb_anchor = QComboBox(comp_box)
        anchor_row.addWidget(self.lbl_anchor)
        anchor_row.addWidget(self.cb_anchor, 1)
        comp_lay.addLayout(anchor_row)

        self.comp_list = QListWidget(comp_box)
        self.comp_list.setAlternatingRowColors(True)
        comp_lay.addWidget(self.comp_list, 1)

        sel_row = QHBoxLayout()
        btn_all = QPushButton(bi("Select All", "เลือกทั้งหมด"), comp_box)
        btn_all.clicked.connect(lambda: self._set_all_competitors(True))
        btn_none = QPushButton(bi("Select None", "ไม่เลือกทั้งหมด"), comp_box)
        btn_none.clicked.connect(lambda: self._set_all_competitors(False))
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        sel_row.addStretch(1)
        comp_lay.addLayout(sel_row)

        vbox.addWidget(comp_box, 1)
        return page

    # ------------------------------------------------------------------
    # Tab 2: Time Control & SPRT
    # ------------------------------------------------------------------
    def _build_tc_sprt_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(8, 8, 8, 8)
        vbox.setSpacing(8)

        tc_box = QGroupBox(bi("Time Control", "การควบคุมเวลา"), page)
        tc_lay = QVBoxLayout(tc_box)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel(bi("Mode:", "โหมด:"), tc_box))
        self.cb_tc_mode = QComboBox(tc_box)
        self.cb_tc_mode.addItem(bi("Fixed Time per Move (movetime)", "เวลาคงที่ต่อตา (movetime)"), "movetime")
        self.cb_tc_mode.addItem(bi("Blitz (Base + Increment)", "จับเวลานาฬิกา (Base + Inc)"), "blitz")
        self.cb_tc_mode.addItem(bi("Fixed Search Depth", "กำหนดความลึกคงที่ (Fixed Depth)"), "fixed_depth")
        self.cb_tc_mode.currentIndexChanged.connect(lambda i: self.tc_stack.setCurrentIndex(i))
        mode_row.addWidget(self.cb_tc_mode, 1)
        tc_lay.addLayout(mode_row)

        self.tc_stack = QStackedWidget(tc_box)

        # Page 0: movetime
        p_mt = QWidget(self.tc_stack)
        f_mt = QFormLayout(p_mt)
        self.sp_tc_movetime = QSpinBox(p_mt)
        self.sp_tc_movetime.setRange(20, 600_000)
        self.sp_tc_movetime.setSingleStep(50)
        self.sp_tc_movetime.setValue(int(self.controller.get_settings().default_movetime_ms or 300))
        self.sp_tc_movetime.setSuffix(" ms")
        f_mt.addRow(bi("Move Time:", "เวลาต่อตา:"), self.sp_tc_movetime)
        self.tc_stack.addWidget(p_mt)

        # Page 1: blitz
        p_bl = QWidget(self.tc_stack)
        f_bl = QFormLayout(p_bl)
        self.sp_tc_base_sec = QDoubleSpinBox(p_bl)
        self.sp_tc_base_sec.setRange(1.0, 7200.0)
        self.sp_tc_base_sec.setDecimals(1)
        self.sp_tc_base_sec.setValue(10.0)
        self.sp_tc_base_sec.setSuffix(" s")
        self.sp_tc_inc_sec = QDoubleSpinBox(p_bl)
        self.sp_tc_inc_sec.setRange(0.0, 120.0)
        self.sp_tc_inc_sec.setDecimals(2)
        self.sp_tc_inc_sec.setValue(0.10)
        self.sp_tc_inc_sec.setSuffix(" s")
        f_bl.addRow(bi("Base Time:", "เวลาหลัก:"), self.sp_tc_base_sec)
        f_bl.addRow(bi("Increment:", "เพิ่มต่อตา:"), self.sp_tc_inc_sec)
        self.tc_stack.addWidget(p_bl)

        # Page 2: fixed_depth
        p_dp = QWidget(self.tc_stack)
        f_dp = QFormLayout(p_dp)
        self.sp_tc_depth = QSpinBox(p_dp)
        self.sp_tc_depth.setRange(1, 64)
        self.sp_tc_depth.setValue(8)
        f_dp.addRow(bi("Fixed Depth:", "ความลึก:"), self.sp_tc_depth)
        self.tc_stack.addWidget(p_dp)

        tc_lay.addWidget(self.tc_stack)
        vbox.addWidget(tc_box)

        # SPRT Group
        self.sprt_box = QGroupBox(bi("SPRT Parameters (when Format = SPRT)", "พารามิเตอร์ SPRT"), page)
        sprt_form = QFormLayout(self.sprt_box)
        sprt_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.sp_elo0 = QDoubleSpinBox(self.sprt_box)
        self.sp_elo0.setRange(-200.0, 200.0)
        self.sp_elo0.setDecimals(2)
        self.sp_elo0.setValue(0.0)

        self.sp_elo1 = QDoubleSpinBox(self.sprt_box)
        self.sp_elo1.setRange(-200.0, 200.0)
        self.sp_elo1.setDecimals(2)
        self.sp_elo1.setValue(10.0)

        self.sp_alpha = QDoubleSpinBox(self.sprt_box)
        self.sp_alpha.setRange(0.001, 0.25)
        self.sp_alpha.setDecimals(3)
        self.sp_alpha.setSingleStep(0.01)
        self.sp_alpha.setValue(0.05)

        self.sp_beta = QDoubleSpinBox(self.sprt_box)
        self.sp_beta.setRange(0.001, 0.25)
        self.sp_beta.setDecimals(3)
        self.sp_beta.setSingleStep(0.01)
        self.sp_beta.setValue(0.05)

        self.sp_max_pairs = QSpinBox(self.sprt_box)
        self.sp_max_pairs.setRange(5, 10000)
        self.sp_max_pairs.setValue(200)

        self.chk_pentanomial = QCheckBox(
            bi("Use Generalized Pentanomial LLR (paired openings)", "ใช้ Pentanomial LLR (เปิดใช้งานเสมอ)"),
            self.sprt_box,
        )
        self.chk_pentanomial.setChecked(True)
        self.chk_pentanomial.setEnabled(False)
        self.chk_pentanomial.setToolTip(
            bi(
                "Always enabled for paired-opening SPRT in MakhosArena.",
                "เปิดใช้งานเสมอสำหรับการทดสอบ SPRT แบบเปิดเกมคู่ใน MakhosArena",
            )
        )

        sprt_form.addRow("Elo0 (H0):", self.sp_elo0)
        sprt_form.addRow("Elo1 (H1):", self.sp_elo1)
        sprt_form.addRow("Alpha:", self.sp_alpha)
        sprt_form.addRow("Beta:", self.sp_beta)
        sprt_form.addRow(bi("Max Pairs:", "จำนวนคู่สูงสุด:"), self.sp_max_pairs)
        sprt_form.addRow("", self.chk_pentanomial)

        vbox.addWidget(self.sprt_box)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 3: Openings & Adjudication
    # ------------------------------------------------------------------
    def _build_openings_adj_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(8, 8, 8, 8)
        vbox.setSpacing(8)

        open_box = QGroupBox(bi("Start Position / Opening Suite", "ตำแหน่งเริ่มต้น / ชุดเปิดเกม"), page)
        open_form = QFormLayout(open_box)
        open_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.cb_opening_src = QComboBox(open_box)
        self.cb_opening_src.addItem(bi("Standard Initial Position", "กระดานเริ่มต้นมาตรฐาน"), "standard")
        self.cb_opening_src.addItem(bi("Balanced 2-ply Openings (49 lines)", "สุ่มเปิดเกมสมดุล 2 ตาเดิน"), "balanced_2ply")
        self.cb_opening_src.addItem(bi("Balanced 4-ply Openings", "สุ่มเปิดเกมสมดุล 4 ตาเดิน"), "balanced_4ply")
        self.cb_opening_src.addItem(bi("Balanced 6-ply Openings", "สุ่มเปิดเกมสมดุล 6 ตาเดิน"), "balanced_6ply")
        self.cb_opening_src.addItem(bi("Custom PDN / PGN / FEN File...", "ไฟล์เปิดเกม PDN / PGN / FEN..."), "pdn_file")
        self.cb_opening_src.setCurrentIndex(1)
        self.cb_opening_src.currentIndexChanged.connect(self._sync_opening_ui)

        file_row = QHBoxLayout()
        self.ed_opening_file = QLineEdit(open_box)
        self.ed_opening_file.setPlaceholderText(bi("Path to .pdn / .pgn / .fen opening file", "เส้นทางไฟล์เปิดเกม"))
        self.btn_browse_opening = QPushButton("...", open_box)
        self.btn_browse_opening.setFixedWidth(30)
        self.btn_browse_opening.clicked.connect(self._browse_opening_file)
        file_row.addWidget(self.ed_opening_file, 1)
        file_row.addWidget(self.btn_browse_opening)

        self.chk_swap_colors = QCheckBox(
            bi("Repeat opening with swapped colors (paired fairness)", "เล่นซ้ำเปิดเกมเดิมโดยสลับสีหมาก (เปิดใช้งานเสมอ)"),
            open_box,
        )
        self.chk_swap_colors.setChecked(True)
        self.chk_swap_colors.setEnabled(False)
        self.chk_swap_colors.setToolTip(
            bi(
                "Always enabled: every opening is played twice with swapped colors for fairness.",
                "เปิดใช้งานเสมอ: ทุกชุดเปิดเกมจะแข่งซ้ำสลับสีเพื่อความยุติธรรม",
            )
        )

        self.sp_seed = QSpinBox(open_box)
        self.sp_seed.setRange(0, 2_000_000_000)
        self.sp_seed.setValue(20261215)

        open_form.addRow(bi("Start Position:", "ตำแหน่งเริ่มต้น:"), self.cb_opening_src)
        open_form.addRow(bi("Opening File:", "ไฟล์เปิดเกม:"), file_row)
        open_form.addRow(bi("Shuffle Seed:", "Seed สุ่มเปิดเกม:"), self.sp_seed)
        open_form.addRow("", self.chk_swap_colors)
        vbox.addWidget(open_box)

        # Adjudication
        adj_box = QGroupBox(bi("Draw & Resign Adjudication", "การตัดสินผลอัตโนมัติ (Adjudication)"), page)
        adj_form = QFormLayout(adj_box)
        adj_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.sp_max_plies = QSpinBox(adj_box)
        self.sp_max_plies.setRange(40, 2000)
        self.sp_max_plies.setValue(400)

        self.chk_resign = QCheckBox(bi("Enable Resign Adjudication", "เปิดตัดสินยอมแพ้อัตโนมัติ"), adj_box)
        res_row = QHBoxLayout()
        self.sp_resign_cp = QSpinBox(adj_box)
        self.sp_resign_cp.setRange(100, 10000)
        self.sp_resign_cp.setValue(800)
        self.sp_resign_cp.setSuffix(" cp")
        self.sp_resign_plies = QSpinBox(adj_box)
        self.sp_resign_plies.setRange(2, 40)
        self.sp_resign_plies.setValue(5)
        self.sp_resign_plies.setSuffix(" plies")
        res_row.addWidget(QLabel(bi("Threshold:", "เกณฑ์:"), adj_box))
        res_row.addWidget(self.sp_resign_cp)
        res_row.addWidget(QLabel(bi("Consecutive:", "ต่อเนื่อง:"), adj_box))
        res_row.addWidget(self.sp_resign_plies)
        res_row.addStretch(1)

        self.chk_draw = QCheckBox(bi("Enable Early Draw Adjudication", "เปิดตัดสินเสมออัตโนมัติ"), adj_box)
        draw_row = QHBoxLayout()
        self.sp_draw_cp = QSpinBox(adj_box)
        self.sp_draw_cp.setRange(0, 500)
        self.sp_draw_cp.setValue(15)
        self.sp_draw_cp.setSuffix(" cp")
        self.sp_draw_plies = QSpinBox(adj_box)
        self.sp_draw_plies.setRange(2, 80)
        self.sp_draw_plies.setValue(12)
        self.sp_draw_plies.setSuffix(" plies")
        self.sp_draw_min_ply = QSpinBox(adj_box)
        self.sp_draw_min_ply.setRange(10, 300)
        self.sp_draw_min_ply.setValue(60)
        draw_row.addWidget(QLabel("±", adj_box))
        draw_row.addWidget(self.sp_draw_cp)
        draw_row.addWidget(QLabel(bi("for", "นาน"), adj_box))
        draw_row.addWidget(self.sp_draw_plies)
        draw_row.addWidget(QLabel(bi("after ply", "หลังตา"), adj_box))
        draw_row.addWidget(self.sp_draw_min_ply)
        draw_row.addStretch(1)

        adj_form.addRow(bi("Max Plies Draw:", "เสมอเมื่อเกิน (ply):"), self.sp_max_plies)
        adj_form.addRow("", self.chk_resign)
        adj_form.addRow(bi("Resign Rule:", "เงื่อนไขยอมแพ้:"), res_row)
        adj_form.addRow("", self.chk_draw)
        adj_form.addRow(bi("Draw Rule:", "เงื่อนไขเสมอ:"), draw_row)
        vbox.addWidget(adj_box)
        vbox.addStretch(1)

        self._sync_opening_ui()
        return page

    # ------------------------------------------------------------------
    # Tab 4: Past Tournaments
    # ------------------------------------------------------------------
    def _build_past_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(8, 8, 8, 8)
        vbox.setSpacing(6)

        self.past_table = QTableWidget(0, 5, page)
        self.past_table.setHorizontalHeaderLabels(
            [
                bi("Title", "ชื่อรายการ"),
                bi("Format", "รูปแบบ"),
                bi("Status", "สถานะ"),
                bi("Games", "กระดาน"),
                bi("Updated", "อัปเดตล่าสุด"),
            ]
        )
        self.past_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.past_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.past_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.past_table.setAlternatingRowColors(True)
        self.past_table.verticalHeader().setVisible(False)
        hdr = self.past_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        vbox.addWidget(self.past_table, 1)

        act_row = QHBoxLayout()
        btn_refresh = QPushButton(bi("Refresh", "รีเฟรช"), page)
        btn_refresh.clicked.connect(self._refresh_past_tournaments)
        btn_resume = QPushButton(bi("Resume", "แข่งต่อ (Resume)"), page)
        btn_resume.setProperty("accent", True)
        btn_resume.clicked.connect(self._on_resume_selected)

        act_row.addWidget(btn_refresh)
        act_row.addWidget(btn_resume)
        act_row.addStretch(1)
        for fmt, lbl in (("pgn", "Export PGN"), ("html", "Export HTML"), ("csv", "Export CSV"), ("md", "Export MD")):
            b = QPushButton(lbl, page)
            b.clicked.connect(lambda _=False, f=fmt: self._on_export_selected(f))
            act_row.addWidget(b)
        vbox.addLayout(act_row)
        return page

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _populate_engines(self) -> None:
        self.cb_anchor.clear()
        self.comp_list.clear()
        for eng in self._engines:
            eid = str(eng.get("id") or "")
            name = str(eng.get("name") or eid)
            proto = str(eng.get("protocol", "uci")).upper()
            label = f"{name} ({proto})"
            self.cb_anchor.addItem(label, eid)
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, eid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if eng.get("enabled", True) else Qt.CheckState.Unchecked)
            self.comp_list.addItem(item)

    def _set_all_competitors(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.comp_list.count()):
            self.comp_list.item(i).setCheckState(state)

    def _sync_format_ui(self) -> None:
        fmt = str(self.cb_format.currentData() or "gauntlet")
        is_rr = fmt == "round_robin"
        is_sprt = fmt == "sprt"
        self.lbl_anchor.setEnabled(not is_rr)
        self.cb_anchor.setEnabled(not is_rr)
        self.sprt_box.setEnabled(is_sprt)
        self.sp_pairs.setEnabled(not is_sprt)

    def _sync_opening_ui(self) -> None:
        is_file = str(self.cb_opening_src.currentData() or "") == "pdn_file"
        self.ed_opening_file.setEnabled(is_file)
        self.btn_browse_opening.setEnabled(is_file)

    def _browse_opening_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            bi("Select Opening Suite File", "เลือกไฟล์เปิดเกม"),
            "",
            "PDN / PGN / FEN (*.pdn *.pgn *.fen *.epd *.txt);;All Files (*)",
        )
        if path:
            self.ed_opening_file.setText(path)

    def _refresh_past_tournaments(self) -> None:
        items = list(self.controller.list_tournaments() or [])
        self.past_table.setRowCount(len(items))
        for r, item in enumerate(items):
            tid = str(item.get("id", ""))
            title_item = QTableWidgetItem(str(item.get("title", tid)))
            title_item.setData(Qt.ItemDataRole.UserRole, tid)
            self.past_table.setItem(r, 0, title_item)
            self.past_table.setItem(r, 1, QTableWidgetItem(str(item.get("format", ""))))
            self.past_table.setItem(r, 2, QTableWidgetItem(str(item.get("status", ""))))
            self.past_table.setItem(
                r, 3, QTableWidgetItem(f"{item.get('completed_games', 0)}/{item.get('total_games', 0)}")
            )
            self.past_table.setItem(r, 4, QTableWidgetItem(str(item.get("updated_utc", ""))[:19]))

    def _selected_past_tid(self) -> str | None:
        row = self.past_table.currentRow()
        if row < 0:
            return None
        it = self.past_table.item(row, 0)
        return str(it.data(Qt.ItemDataRole.UserRole) or "") if it is not None else None

    def _on_resume_selected(self) -> None:
        tid = self._selected_past_tid()
        if not tid:
            return
        try:
            self.controller.resume_tournament(tid)
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, bi("Resume Failed", "เริ่มต่อไม่สำเร็จ"), str(exc))

    def _on_export_selected(self, fmt: str) -> None:
        tid = self._selected_past_tid()
        if not tid:
            QMessageBox.information(
                self,
                tr("dlg_tournament"),
                bi("Select a tournament row first.", "กรุณาเลือกทัวร์นาเมนต์จากตารางก่อน"),
            )
            return
        try:
            filename, content = self.controller.export_tournament(tid, fmt)
            out_path, _ = QFileDialog.getSaveFileName(
                self,
                bi(f"Export Tournament ({fmt.upper()})", f"ส่งออกผลทัวร์นาเมนต์ ({fmt.upper()})"),
                filename,
                f"{fmt.upper()} Files (*.{fmt});;All Files (*)",
            )
            if out_path:
                Path(out_path).write_text(content, encoding="utf-8")
                self.lbl_summary.setText(bi(f"Exported: {Path(out_path).name}", f"ส่งออกแล้ว: {Path(out_path).name}"))
        except Exception as exc:
            QMessageBox.critical(self, bi("Export Failed", "ส่งออกไม่สำเร็จ"), str(exc))

    def _build_spec(self) -> TournamentSpec:
        fmt = str(self.cb_format.currentData() or "gauntlet")
        anchor = str(self.cb_anchor.currentData() or "")
        selected_ids: list[str] = []
        for i in range(self.comp_list.count()):
            it = self.comp_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                eid = str(it.data(Qt.ItemDataRole.UserRole) or "")
                if eid and eid not in selected_ids:
                    selected_ids.append(eid)

        if fmt != "round_robin" and anchor:
            if anchor in selected_ids:
                selected_ids.remove(anchor)
            selected_ids.insert(0, anchor)
        if fmt in ("match", "sprt") and len(selected_ids) > 2:
            selected_ids = selected_ids[:2]

        if len(selected_ids) < 2:
            raise ValueError(
                bi(
                    "Select at least 2 engines to start a tournament.",
                    "กรุณาเลือกเอนจินอย่างน้อย 2 ตัวเพื่อเริ่มทัวร์นาเมนต์",
                )
            )

        tc_mode = str(self.cb_tc_mode.currentData() or "movetime")
        overhead = int(self.controller.get_settings().move_overhead_ms)
        if tc_mode == "blitz":
            base_ms = max(1000, int(round(self.sp_tc_base_sec.value() * 1000.0)))
            inc_ms = max(0, int(round(self.sp_tc_inc_sec.value() * 1000.0)))
            tc = TimeControl(
                mode="fischer",
                btime_ms=base_ms,
                wtime_ms=base_ms,
                binc_ms=inc_ms,
                winc_ms=inc_ms,
                move_overhead_ms=overhead,
            )
        elif tc_mode == "fixed_depth":
            tc = TimeControl(
                mode="depth",
                depth=int(self.sp_tc_depth.value()),
                move_overhead_ms=overhead,
            )
        else:
            tc = TimeControl(
                mode="movetime",
                movetime_ms=int(self.sp_tc_movetime.value()),
                move_overhead_ms=overhead,
            )

        open_src = str(self.cb_opening_src.currentData() or "balanced_2ply")
        openings_text = ""
        opening_plies = 2
        include_startpos = False
        if open_src == "standard":
            opening_plies = 0
            include_startpos = True
        elif open_src == "balanced_2ply":
            opening_plies = 2
        elif open_src == "balanced_4ply":
            opening_plies = 4
        elif open_src == "balanced_6ply":
            opening_plies = 6
        elif open_src == "pdn_file":
            fp = self.ed_opening_file.text().strip()
            if not fp or not Path(fp).is_file():
                raise ValueError(bi("Please select a valid opening file.", "กรุณาเลือกไฟล์เปิดเกมที่ถูกต้อง"))
            openings_text = Path(fp).read_text(encoding="utf-8", errors="replace")
            opening_plies = 0

        pairs = int(self.sp_max_pairs.value()) if fmt == "sprt" else int(self.sp_pairs.value())
        adj = AdjudicationConfig(
            resign_enabled=self.chk_resign.isChecked(),
            resign_cp=int(self.sp_resign_cp.value()),
            resign_plies=int(self.sp_resign_plies.value()),
            draw_enabled=self.chk_draw.isChecked(),
            draw_min_ply=int(self.sp_draw_min_ply.value()),
            draw_cp=int(self.sp_draw_cp.value()),
            draw_plies=int(self.sp_draw_plies.value()),
            max_plies=int(self.sp_max_plies.value()),
        )
        sprt = SprtConfig(
            elo0=float(self.sp_elo0.value()),
            elo1=float(self.sp_elo1.value()),
            alpha=float(self.sp_alpha.value()),
            beta=float(self.sp_beta.value()),
        )
        return TournamentSpec(
            title=self.ed_title.text().strip() or "MakhosArena Tournament",
            format=fmt,
            engine_ids=selected_ids,
            anchor_engine_id=anchor or selected_ids[0],
            pairs_per_matchup=pairs,
            workers=int(self.sp_workers.value()),
            rules_profile=str(self.cb_rules.currentData() or "project"),
            time_control=tc,
            opening_plies=opening_plies,
            opening_seed=int(self.sp_seed.value()),
            include_startpos=include_startpos,
            openings_text=openings_text,
            use_global_overrides=self.chk_global_ovr.isChecked(),
            adjudication=adj,
            sprt=sprt,
        )

    def _on_start_tournament(self) -> None:
        try:
            spec = self._build_spec()
            self.controller.create_and_start_tournament(spec, auto_start=True)
            self.accept()
        except Exception as exc:
            QMessageBox.warning(self, tr("dlg_tournament"), str(exc))
