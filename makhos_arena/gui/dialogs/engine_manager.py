"""Arena 3.5.1 Engine Management (F11) & Per-Engine Options (Ctrl+1..4) Dialogs."""

from __future__ import annotations

from pathlib import Path
import copy
import os
import shlex
from typing import Any
import warnings

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import bi, tr
from ..theme import engine_color, get_theme


def _format_cli_args(args: list[str]) -> str:
    """Format CLI argument tokens preserving quotes around arguments containing whitespace."""
    out: list[str] = []
    for tok in args:
        s = str(tok)
        if not s or any(ch.isspace() or ch in "\"'" for ch in s):
            escaped = s.replace('"', '\\"')
            out.append(f'"{escaped}"')
        else:
            out.append(s)
    return " ".join(out)


def _parse_cli_args(args_text: str) -> list[str]:
    """Parse CLI argument string cleanly while preserving quoted paths containing spaces."""
    text = str(args_text or "").strip()
    if not text:
        return []
    try:
        raw_args = shlex.split(text, posix=False)
    except ValueError:
        return text.split()
    out: list[str] = []
    for tok in raw_args:
        if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
            inner = tok[1:-1].replace('\\"', '"')
            out.append(inner)
        else:
            out.append(tok)
    return out


class EngineManagerDialog(QDialog):
    """Arena 3.5.1 Engine Management dialog (F11) with 4 classic tabs."""

    def __init__(
        self,
        controller: Any,
        parent: QWidget | None = None,
        initial_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._engines: list[dict[str, Any]] = []
        self._selected_detail_id: str | None = None
        self._signals_disconnected: bool = False

        self.setWindowTitle(tr("dlg_engine_mgmt"))
        self.resize(780, 540)
        self.setMinimumSize(640, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_select_tab(), bi("Select", "เลือกเอนจิน (Select)"))
        self.tabs.addTab(self._build_details_tab(), bi("Details", "รายละเอียด (Details)"))
        self.tabs.addTab(
            self._build_overrides_tab(),
            bi("UCI / TCI Global", "ตั้งค่ากลาง UCI / TCI"),
        )
        self.tabs.addTab(self._build_options_tab(), bi("Options", "ตัวเลือก (Options)"))
        root.addWidget(self.tabs, 1)

        # Dialog button box
        btn_row = QHBoxLayout()
        self.status_lbl = QLabel("", self)
        btn_row.addWidget(self.status_lbl, 1)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setText(tr("btn_ok"))
        self.button_box.button(QDialogButtonBox.StandardButton.Apply).setText(tr("btn_apply"))
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("btn_cancel"))
        self.button_box.accepted.connect(self._on_ok)
        self.button_box.rejected.connect(self.reject)
        self.button_box.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            self._apply_global_and_options
        )
        btn_row.addWidget(self.button_box)
        root.addLayout(btn_row)

        # Wire controller signals
        self.controller.engine_list_changed.connect(self._on_engine_list_changed)
        self.controller.engine_loaded_changed.connect(self._on_slots_changed)
        self.controller.engine_status_changed.connect(self._on_engine_status)

        # Populate initial data
        self._reload_engines()
        self._reload_slots()
        self._load_overrides_and_options()

        tab_idx = max(0, min(self.tabs.count() - 1, int(initial_tab)))
        self.tabs.setCurrentIndex(tab_idx)

    # ------------------------------------------------------------------
    # Tab 1: Select (Loaded Slots 1..4 vs Installed Engines)
    # ------------------------------------------------------------------
    def _build_select_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(6, 6, 6, 6)
        vbox.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal, page)

        # Left pane: Loaded Engine Slots 1..4
        left_box = QGroupBox(bi("Loaded Engine Slots (1-4)", "เอนจินที่โหลดอยู่ (ช่อง 1-4)"), page)
        left_lay = QVBoxLayout(left_box)
        left_lay.setContentsMargins(6, 8, 6, 6)
        self.slots_list = QListWidget(left_box)
        self.slots_list.setAlternatingRowColors(True)
        self.slots_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.slots_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.slots_list.setMinimumWidth(220)
        left_lay.addWidget(self.slots_list, 1)

        slot_btn_row = QHBoxLayout()
        self.btn_unload = QPushButton(bi("Unload Slot", "ยกเลิกโหลดช่องนี้"), left_box)
        self.btn_unload.clicked.connect(self._unload_selected_slot)
        self.btn_cfg_slot = QPushButton(bi("Configure...", "ตั้งค่าเอนจิน..."), left_box)
        self.btn_cfg_slot.clicked.connect(self._configure_selected_slot)
        slot_btn_row.addWidget(self.btn_unload)
        slot_btn_row.addWidget(self.btn_cfg_slot)
        left_lay.addLayout(slot_btn_row)
        splitter.addWidget(left_box)

        # Middle transfer column
        mid_widget = QWidget(page)
        mid_lay = QVBoxLayout(mid_widget)
        mid_lay.setContentsMargins(2, 24, 2, 6)
        mid_lay.setSpacing(5)
        for slot_num in range(1, 5):
            btn = QPushButton(bi(f"<- Slot {slot_num}", f"<- ช่อง {slot_num}"), mid_widget)
            btn.setToolTip(
                bi(
                    f"Load selected engine into Slot {slot_num}",
                    f"โหลดเอนจินที่เลือกเข้าสู่ช่องที่ {slot_num}",
                )
            )
            color = engine_color(slot_num)
            btn.setStyleSheet(f"border-left: 4px solid {color}; text-align: left; padding-left: 6px;")
            btn.clicked.connect(lambda _=False, s=slot_num: self._load_selected_to_slot(s))
            mid_lay.addWidget(btn)
        mid_lay.addStretch(1)
        splitter.addWidget(mid_widget)

        # Right pane: Installed Engines
        right_box = QGroupBox(bi("Installed Engines", "เอนจินที่ลงทะเบียนไว้"), page)
        right_lay = QVBoxLayout(right_box)
        right_lay.setContentsMargins(6, 8, 6, 6)
        self.installed_list = QListWidget(right_box)
        self.installed_list.setAlternatingRowColors(True)
        self.installed_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.installed_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.installed_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.installed_list.customContextMenuRequested.connect(self._show_installed_context_menu)
        self.installed_list.itemDoubleClicked.connect(lambda _: self._load_selected_to_slot(1))
        right_lay.addWidget(self.installed_list, 1)

        action_row = QHBoxLayout()
        self.btn_discover = QPushButton(
            bi("Auto-Discover Local Engines", "ค้นหาเอนจินอัตโนมัติ"), right_box
        )
        self.btn_discover.setProperty("accent", True)
        self.btn_discover.clicked.connect(self._on_auto_discover)

        self.btn_verify = QPushButton(bi("Verify Engine", "ตรวจสอบเอนจิน"), right_box)
        self.btn_verify.clicked.connect(self._on_verify_selected)

        self.btn_cfg_selected = QPushButton(bi("Options...", "ปรับค่า..."), right_box)
        self.btn_cfg_selected.clicked.connect(self._configure_selected_installed)

        self.btn_speedtest = QPushButton(bi("FreedMark SpeedTest", "ทดสอบความเร็ว FreedMark"), right_box)
        self.btn_speedtest.clicked.connect(self._on_speedtest_selected)

        action_row.addWidget(self.btn_discover)
        action_row.addWidget(self.btn_verify)
        action_row.addWidget(self.btn_cfg_selected)
        action_row.addWidget(self.btn_speedtest)
        right_lay.addLayout(action_row)
        splitter.addWidget(right_box)

        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 0)
        splitter.setStretchFactor(2, 6)
        vbox.addWidget(splitter, 1)

        # Compact diagnostic output strip for Verify / FreedMark SpeedTest
        self.diag_output = QPlainTextEdit(page)
        self.diag_output.setReadOnly(True)
        self.diag_output.setMaximumHeight(92)
        self.diag_output.setPlaceholderText(
            bi(
                "Verify & FreedMark SpeedTest results will appear here...",
                "ผลการตรวจสอบเอนจินและทดสอบความเร็ว FreedMark จะแสดงที่นี่...",
            )
        )
        t = get_theme(self.controller.get_settings().theme)
        self.diag_output.setStyleSheet(f"font-family: {t.mono_font}; font-size: 8.5pt;")
        vbox.addWidget(self.diag_output)

        return page

    # ------------------------------------------------------------------
    # Tab 2: Details (CRUD editor)
    # ------------------------------------------------------------------
    def _build_details_tab(self) -> QWidget:
        page = QWidget(self)
        hbox = QHBoxLayout(page)
        hbox.setContentsMargins(6, 6, 6, 6)
        hbox.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal, page)

        # Left: engine list + New / Duplicate / Delete
        left_w = QWidget(page)
        left_lay = QVBoxLayout(left_w)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(4)
        self.detail_filter = QLineEdit(left_w)
        self.detail_filter.setPlaceholderText(bi("Filter engines...", "ค้นหาเอนจิน..."))
        self.detail_filter.textChanged.connect(self._refresh_detail_list)
        left_lay.addWidget(self.detail_filter)

        self.detail_list = QListWidget(left_w)
        self.detail_list.setAlternatingRowColors(True)
        self.detail_list.currentItemChanged.connect(self._on_detail_selection_changed)
        left_lay.addWidget(self.detail_list, 1)

        crud_row = QHBoxLayout()
        self.btn_new = QPushButton(bi("New", "ใหม่"), left_w)
        self.btn_new.clicked.connect(self._on_new_engine)
        self.btn_dup = QPushButton(bi("Duplicate", "ทำสำเนา"), left_w)
        self.btn_dup.clicked.connect(self._on_duplicate_engine)
        self.btn_del = QPushButton(bi("Delete", "ลบ"), left_w)
        self.btn_del.clicked.connect(self._on_delete_engine)
        crud_row.addWidget(self.btn_new)
        crud_row.addWidget(self.btn_dup)
        crud_row.addWidget(self.btn_del)
        left_lay.addLayout(crud_row)
        splitter.addWidget(left_w)

        # Right: editable form
        right_box = QGroupBox(bi("Engine Configuration", "ข้อมูลเอนจิน"), page)
        right_lay = QVBoxLayout(right_box)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(6)

        self.ed_name = QLineEdit(right_box)
        self.ed_id = QLineEdit(right_box)
        self.ed_id.setPlaceholderText(bi("auto-generated from name if blank", "สร้างอัตโนมัติจากชื่อ"))

        exe_row = QHBoxLayout()
        self.ed_exe = QLineEdit(right_box)
        self.btn_browse_exe = QPushButton("...", right_box)
        self.btn_browse_exe.setFixedWidth(30)
        self.btn_browse_exe.clicked.connect(self._browse_executable)
        exe_row.addWidget(self.ed_exe, 1)
        exe_row.addWidget(self.btn_browse_exe)

        self.ed_args = QLineEdit(right_box)
        self.ed_args.setPlaceholderText(bi("Optional CLI arguments", "อาร์กิวเมนต์เสริม (ถ้ามี)"))

        wd_row = QHBoxLayout()
        self.ed_workdir = QLineEdit(right_box)
        self.btn_browse_wd = QPushButton("...", right_box)
        self.btn_browse_wd.setFixedWidth(30)
        self.btn_browse_wd.clicked.connect(self._browse_workdir)
        wd_row.addWidget(self.ed_workdir, 1)
        wd_row.addWidget(self.btn_browse_wd)

        self.cb_protocol = QComboBox(right_box)
        self.cb_protocol.addItems(["uci", "tci", "adapter"])

        self.ed_author = QLineEdit(right_box)
        self.ed_country = QLineEdit(right_box)
        self.ed_country.setPlaceholderText("TH / INTL")
        self.chk_enabled = QCheckBox(bi("Enabled", "เปิดใช้งาน"), right_box)
        self.chk_enabled.setChecked(True)
        self.ed_notes = QLineEdit(right_box)

        form.addRow(bi("Name:", "ชื่อเอนจิน:"), self.ed_name)
        form.addRow(bi("Engine ID:", "รหัส (ID):"), self.ed_id)
        form.addRow(bi("Executable / Adapter:", "ไฟล์รัน / Adapter:"), exe_row)
        form.addRow(bi("Arguments:", "พารามิเตอร์ (Args):"), self.ed_args)
        form.addRow(bi("Working Dir:", "โฟลเดอร์ทำงาน:"), wd_row)
        form.addRow(bi("Protocol:", "โปรโตคอล:"), self.cb_protocol)
        form.addRow(bi("Author:", "ผู้พัฒนา:"), self.ed_author)
        form.addRow(bi("Country:", "ประเทศ:"), self.ed_country)
        form.addRow(bi("Notes:", "หมายเหตุ:"), self.ed_notes)
        form.addRow("", self.chk_enabled)
        right_lay.addLayout(form)
        right_lay.addStretch(1)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.btn_save_engine = QPushButton(bi("Save Engine", "บันทึกเอนจิน"), right_box)
        self.btn_save_engine.setProperty("accent", True)
        self.btn_save_engine.clicked.connect(self._on_save_engine)
        save_row.addWidget(self.btn_save_engine)
        right_lay.addLayout(save_row)

        splitter.addWidget(right_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 5)
        hbox.addWidget(splitter)
        return page

    # ------------------------------------------------------------------
    # Tab 3: UCI / TCI Global Overrides
    # ------------------------------------------------------------------
    def _build_overrides_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(8, 8, 8, 8)
        vbox.setSpacing(8)

        grp = QGroupBox(
            bi("Common UCI / TCI Overrides (Applied to All Engines)", "ค่ากลาง UCI / TCI (บังคับใช้กับทุกเอนจิน)"),
            page,
        )
        form = QFormLayout(grp)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(7)

        self.chk_ovr_enabled = QCheckBox(
            bi("Enable Global Common Overrides", "เปิดใช้งานค่ากลางสำหรับทุกเอนจิน"), grp
        )
        self.chk_ovr_enabled.toggled.connect(self._sync_override_widgets_enabled)
        self.sp_ovr_hash = QSpinBox(grp)
        self.sp_ovr_hash.setRange(1, 32768)
        self.sp_ovr_hash.setSuffix(" MB")

        self.sp_ovr_threads = QSpinBox(grp)
        self.sp_ovr_threads.setRange(1, 256)

        eval_row = QHBoxLayout()
        self.ed_ovr_eval = QLineEdit(grp)
        self.ed_ovr_eval.setPlaceholderText(bi("Optional common NNUE / EvalFile path", "เส้นทางไฟล์ NNUE / EvalFile (ถ้ามี)"))
        self.btn_ovr_eval = QPushButton("...", grp)
        self.btn_ovr_eval.setFixedWidth(30)
        self.btn_ovr_eval.clicked.connect(self._browse_eval_file)
        eval_row.addWidget(self.ed_ovr_eval, 1)
        eval_row.addWidget(self.btn_ovr_eval)

        tb_row = QHBoxLayout()
        self.ed_ovr_tb = QLineEdit(grp)
        self.ed_ovr_tb.setPlaceholderText(bi("Tablebase directory (egbb / syzygy / makhos TB)", "โฟลเดอร์ Tablebase"))
        self.btn_ovr_tb = QPushButton("...", grp)
        self.btn_ovr_tb.setFixedWidth(30)
        self.btn_ovr_tb.clicked.connect(self._browse_tb_dir)
        tb_row.addWidget(self.ed_ovr_tb, 1)
        tb_row.addWidget(self.btn_ovr_tb)

        self.sp_move_overhead = QSpinBox(grp)
        self.sp_move_overhead.setRange(0, 5000)
        self.sp_move_overhead.setSuffix(" ms")

        self.chk_ovr_own_book = QCheckBox(bi("Allow Engine OwnBook", "อนุญาตให้เอนจินใช้ Book ของตัวเอง"), grp)

        form.addRow("", self.chk_ovr_enabled)
        form.addRow(bi("Common Hash:", "ขนาด Hash กลาง:"), self.sp_ovr_hash)
        form.addRow(bi("Common Threads / Cores:", "จำนวน Threads / Cores:"), self.sp_ovr_threads)
        form.addRow(bi("Common EvalFile / NNUE:", "ไฟล์ EvalFile / NNUE:"), eval_row)
        form.addRow(bi("Common Tablebase Path:", "โฟลเดอร์ Tablebase:"), tb_row)
        form.addRow(bi("Move Overhead:", "เวลาเผื่อการส่งตา (Overhead):"), self.sp_move_overhead)
        form.addRow("", self.chk_ovr_own_book)

        vbox.addWidget(grp)

        note = QLabel(
            bi(
                "Tip: Use Ctrl+1..4 (or 'Configure...' on a loaded slot) to customize engine-specific UCI/TCI options.",
                "คำแนะนำ: กด Ctrl+1..4 หรือคลิก 'ตั้งค่าเอนจิน...' เพื่อปรับตัวเลือกเฉพาะของแต่ละเอนจิน",
            ),
            page,
        )
        note.setWordWrap(True)
        vbox.addWidget(note)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 4: General Engine Options
    # ------------------------------------------------------------------
    def _build_options_tab(self) -> QWidget:
        page = QWidget(self)
        vbox = QVBoxLayout(page)
        vbox.setContentsMargins(8, 8, 8, 8)
        vbox.setSpacing(8)

        grp = QGroupBox(bi("Default Engine & Match Options", "ตั้งค่าเอนจินและกติกาเริ่มต้น"), page)
        form = QFormLayout(grp)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setSpacing(8)

        self.cb_def_rules = QComboBox(grp)
        self.cb_def_rules.addItem("project (FMJD / 80-ply + 3-fold)", "project")
        self.cb_def_rules.addItem("invincible2 (Clockless + 3-fold)", "invincible2")
        self.cb_def_rules.addItem("tca2025 (TCA 2025 / 32-ply King)", "tca2025")

        self.sp_def_movetime = QSpinBox(grp)
        self.sp_def_movetime.setRange(20, 600_000)
        self.sp_def_movetime.setSingleStep(100)
        self.sp_def_movetime.setSuffix(" ms")

        self.chk_ponder = QCheckBox(bi("Enable Ponder (think on opponent's time)", "เปิดคิดล่วงหน้า (Ponder)"), grp)
        self.chk_ponder.setChecked(False)
        self.chk_ponder.setEnabled(False)
        self.chk_ponder.setToolTip(
            bi("Not yet supported by current engines", "เอนจินปัจจุบันยังไม่รองรับการคิดล่วงหน้า (Ponder)")
        )
        self.chk_autoflag = QCheckBox(bi("Autoflag (adjudicate loss on time forfeit)", "ปรับแพ้อัตโนมัติเมื่อหมดเวลา (Autoflag)"), grp)

        form.addRow(bi("Default Rules Profile:", "กติกามาตรฐาน:"), self.cb_def_rules)
        form.addRow(bi("Default Move Time:", "เวลาต่อตาเริ่มต้น:"), self.sp_def_movetime)
        form.addRow("", self.chk_ponder)
        form.addRow("", self.chk_autoflag)

        vbox.addWidget(grp)
        vbox.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Data Loading & Sync
    # ------------------------------------------------------------------
    def _reload_engines(self) -> None:
        self._engines = list(self.controller.list_engines() or [])
        self.installed_list.clear()
        for eng in self._engines:
            verified = " [OK]" if eng.get("verified") else ""
            disabled = " [OFF]" if not eng.get("enabled", True) else ""
            label = f"{eng.get('name', eng.get('id'))}  ({eng.get('protocol', 'uci').upper()}){verified}{disabled}"
            item = QListWidgetItem(label)
            item.setToolTip(label)
            item.setData(Qt.ItemDataRole.UserRole, eng.get("id", ""))
            self.installed_list.addItem(item)
        self._refresh_detail_list()

    def _refresh_detail_list(self) -> None:
        needle = self.detail_filter.text().strip().lower()
        prev_id = self._selected_detail_id
        self.detail_list.blockSignals(True)
        self.detail_list.clear()
        select_row = -1
        for eng in self._engines:
            name = str(eng.get("name") or eng.get("id") or "")
            eid = str(eng.get("id") or "")
            if needle and needle not in name.lower() and needle not in eid.lower():
                continue
            item = QListWidgetItem(f"{name} ({eng.get('protocol', 'uci').upper()})")
            item.setData(Qt.ItemDataRole.UserRole, eid)
            self.detail_list.addItem(item)
            if eid == prev_id:
                select_row = self.detail_list.count() - 1
        self.detail_list.blockSignals(False)
        if select_row >= 0:
            self.detail_list.setCurrentRow(select_row)
        elif self.detail_list.count() > 0 and prev_id is None:
            self.detail_list.setCurrentRow(0)

    def _reload_slots(self, slots: dict[str, dict[str, Any]] | None = None) -> None:
        data = slots if slots is not None else (self.controller.get_loaded_slots() or {})
        self.slots_list.clear()
        for num in range(1, 5):
            key = f"engine{num}"
            info = data.get(key)
            if info and info.get("engine_id"):
                state = bi("Analyzing", "กำลังวิเคราะห์") if info.get("analyzing") else (
                    bi("Loaded", "พร้อม") if info.get("running") else bi("Loading...", "กำลังโหลด...")
                )
                text = f"Slot {num}: {info.get('name') or info.get('engine_id')} [{state}]"
            else:
                text = f"Slot {num}: " + bi("(empty)", "(ว่าง)")
            item = QListWidgetItem(text)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, num)
            self.slots_list.addItem(item)

    def _sync_override_widgets_enabled(self, enabled: bool) -> None:
        for w in (
            self.sp_ovr_hash,
            self.sp_ovr_threads,
            self.ed_ovr_eval,
            self.btn_ovr_eval,
            self.ed_ovr_tb,
            self.btn_ovr_tb,
            self.chk_ovr_own_book,
        ):
            w.setEnabled(bool(enabled))

    def _load_overrides_and_options(self) -> None:
        s = self.controller.get_settings()
        ovr = s.global_overrides
        self.chk_ovr_enabled.setChecked(bool(ovr.enabled))
        self.sp_ovr_hash.setValue(int(ovr.hash_mb or 64))
        self.sp_ovr_threads.setValue(int(ovr.threads or 1))
        self.ed_ovr_eval.setText(str(getattr(ovr, "eval_file", "") or ""))
        self.ed_ovr_tb.setText(str(ovr.tb_dir or ""))
        self.chk_ovr_own_book.setChecked(bool(ovr.own_book))
        self._sync_override_widgets_enabled(bool(ovr.enabled))
        self.sp_move_overhead.setValue(int(s.move_overhead_ms))

        idx = self.cb_def_rules.findData(s.default_rules_profile)
        if idx >= 0:
            self.cb_def_rules.setCurrentIndex(idx)
        self.sp_def_movetime.setValue(int(s.default_movetime_ms))
        self.chk_ponder.setChecked(False)
        self.chk_autoflag.setChecked(bool(s.autoflag))

    # ------------------------------------------------------------------
    # Select Tab Actions
    # ------------------------------------------------------------------
    def _selected_installed_id(self) -> str | None:
        item = self.installed_list.currentItem()
        if item is None:
            return None
        return str(item.data(Qt.ItemDataRole.UserRole) or "") or None

    def _load_selected_to_slot(self, slot_num: int) -> None:
        eid = self._selected_installed_id()
        if not eid:
            return
        self.controller.load_engine_slot(slot_num, eid)
        self.status_lbl.setText(bi(f"Loading {eid} -> Slot {slot_num}...", f"กำลังโหลด {eid} -> ช่อง {slot_num}..."))

    def _unload_selected_slot(self) -> None:
        item = self.slots_list.currentItem()
        if item is None:
            return
        slot_num = int(item.data(Qt.ItemDataRole.UserRole) or 1)
        self.controller.unload_engine_slot(slot_num)

    def _configure_selected_slot(self) -> None:
        item = self.slots_list.currentItem()
        slot_num = int(item.data(Qt.ItemDataRole.UserRole) or 1) if item is not None else 1
        dlg = EngineOptionsDialog(self.controller, slot_num, parent=self)
        dlg.exec()

    def _configure_selected_installed(self) -> None:
        eid = self._selected_installed_id()
        if not eid:
            QMessageBox.information(
                self,
                tr("dlg_engine_mgmt"),
                bi("Select an installed engine first.", "กรุณาเลือกเอนจินจากรายการก่อน"),
            )
            return
        dlg = EngineOptionsDialog(self.controller, 1, engine_id=eid, parent=self)
        dlg.exec()

    def _show_installed_context_menu(self, pos: Any) -> None:
        item = self.installed_list.itemAt(pos)
        if item is None:
            return
        self.installed_list.setCurrentItem(item)
        eid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not eid:
            return
        menu = QMenu(self)
        act_play_b = QAction(bi("Play vs this Engine (You 1st — Black)", "เล่นกับเอนจินนี้ (คุณเดินก่อน — ดำ)"), menu)
        act_play_b.triggered.connect(lambda: self.controller.play_vs_engine(engine_id=eid, human_side="black", reset_game=True))
        menu.addAction(act_play_b)
        act_play_r = QAction(bi("Play vs this Engine (Bot 1st — Red)", "เล่นกับเอนจินนี้ (บอทเดินก่อน — แดง)"), menu)
        act_play_r.triggered.connect(lambda: self.controller.play_vs_engine(engine_id=eid, human_side="red", reset_game=True))
        menu.addAction(act_play_r)
        act_opts = QAction(bi("Configure Options (Threads/Hash)...", "ตั้งค่าตัวเลือก (Threads/Hash)..."), menu)
        act_opts.triggered.connect(lambda: EngineOptionsDialog(self.controller, 1, engine_id=eid, parent=self).exec())
        menu.addAction(act_opts)
        menu.addSeparator()
        for s in range(1, 5):
            act = QAction(bi(f"Use as Engine {s}", f"ใช้งานเป็นเอนจินช่อง {s}"), menu)
            act.triggered.connect(lambda _=False, slot=s: self.controller.load_engine_slot(slot, eid))
            menu.addAction(act)
        menu.addSeparator()
        act_verify = QAction(bi("Verify Engine", "ตรวจสอบเอนจิน"), menu)
        act_verify.triggered.connect(lambda: self.controller.verify_engine_async(eid))
        menu.addAction(act_verify)
        act_speed = QAction(bi("FreedMark SpeedTest", "ทดสอบความเร็ว FreedMark"), menu)
        act_speed.triggered.connect(lambda: self.controller.speedtest_engine_async(eid, source="dialog"))
        menu.addAction(act_speed)
        menu.addSeparator()
        act_rm = QAction(bi("Remove", "ลบออกจากรายการ"), menu)
        act_rm.triggered.connect(lambda: self._confirm_delete_engine(eid))
        menu.addAction(act_rm)
        menu.exec(self.installed_list.mapToGlobal(pos))

    def _on_auto_discover(self) -> None:
        self.diag_output.appendPlainText(bi("Running local engine auto-discovery...", "กำลังค้นหาเอนจินในเครื่อง..."))
        self.controller.auto_discover_engines(save=True)

    def _on_verify_selected(self) -> None:
        eid = self._selected_installed_id()
        if not eid:
            QMessageBox.information(
                self,
                tr("dlg_engine_mgmt"),
                bi("Select an installed engine first.", "กรุณาเลือกเอนจินจากรายการก่อน"),
            )
            return
        self.diag_output.appendPlainText(f"Verifying {eid} ...")
        self.controller.verify_engine_async(eid)

    def _on_speedtest_selected(self) -> None:
        eid = self._selected_installed_id()
        self.diag_output.appendPlainText(
            f"Running FreedMark SpeedTest ({eid or 'Core Perft only'}) ..."
        )
        self.controller.speedtest_engine_async(eid, source="dialog")

    # ------------------------------------------------------------------
    # Details Tab Actions
    # ------------------------------------------------------------------
    def _on_detail_selection_changed(
        self, current: QListWidgetItem | None, _prev: QListWidgetItem | None
    ) -> None:
        if current is None:
            self._selected_detail_id = None
            return
        eid = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self._selected_detail_id = eid
        eng = next((e for e in self._engines if e.get("id") == eid), None)
        if eng is None:
            return
        self.ed_name.setText(str(eng.get("name", "")))
        self.ed_id.setText(str(eng.get("id", "")))
        proto = str(eng.get("protocol", "uci")).lower()
        idx = self.cb_protocol.findText(proto)
        if idx >= 0:
            self.cb_protocol.setCurrentIndex(idx)
        cmd = list(eng.get("command") or [])
        if proto == "adapter" and eng.get("adapter_path"):
            self.ed_exe.setText(str(eng.get("adapter_path", "")))
            self.ed_args.setText(_format_cli_args(cmd))
        else:
            self.ed_exe.setText(cmd[0] if cmd else "")
            self.ed_args.setText(_format_cli_args(cmd[1:]) if len(cmd) > 1 else "")
        self.ed_workdir.setText(str(eng.get("working_dir", "")))
        self.ed_author.setText(str(eng.get("author", "")))
        meta = eng.get("metadata") or {}
        self.ed_country.setText(str(meta.get("country", "")))
        self.ed_notes.setText(str(eng.get("notes", "")))
        self.chk_enabled.setChecked(bool(eng.get("enabled", True)))

    def _on_new_engine(self) -> None:
        self._selected_detail_id = None
        self.detail_list.clearSelection()
        self.ed_name.clear()
        self.ed_id.clear()
        self.ed_exe.clear()
        self.ed_args.clear()
        self.ed_workdir.clear()
        self.cb_protocol.setCurrentIndex(0)
        self.ed_author.clear()
        self.ed_country.setText("TH")
        self.ed_notes.clear()
        self.chk_enabled.setChecked(True)
        self.ed_name.setFocus()

    def _on_duplicate_engine(self) -> None:
        if not self._selected_detail_id:
            return
        eng = next((e for e in self._engines if e.get("id") == self._selected_detail_id), None)
        if not eng:
            return
        existing_ids = {str(e.get("id") or "").strip().lower() for e in self._engines}
        base_slug = f"{eng.get('id', 'engine')}-copy"
        cand_id = base_slug
        suffix = 1
        while cand_id.lower() in existing_ids:
            suffix += 1
            cand_id = f"{base_slug}-{suffix}"
        copy_data = copy.deepcopy(eng)
        copy_data["id"] = cand_id
        copy_data["name"] = (
            f"{eng.get('name', 'Engine')} (Copy)"
            if suffix == 1
            else f"{eng.get('name', 'Engine')} (Copy {suffix})"
        )
        copy_data["verified"] = False
        created = self.controller.register_engine(copy_data)
        self._selected_detail_id = created.get("id")
        self._reload_engines()

    def _on_delete_engine(self) -> None:
        if self._selected_detail_id:
            self._confirm_delete_engine(self._selected_detail_id)

    def _confirm_delete_engine(self, eid: str) -> None:
        reply = QMessageBox.question(
            self,
            bi("Delete Engine", "ลบเอนจิน"),
            bi(f"Remove engine '{eid}' from MakhosArena?", f"ต้องการลบเอนจิน '{eid}' ออกจากรายการหรือไม่?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.controller.delete_engine(eid)
            if self._selected_detail_id == eid:
                self._selected_detail_id = None
            self._reload_engines()

    def _on_save_engine(self) -> None:
        name = self.ed_name.text().strip()
        if not name:
            QMessageBox.warning(
                self,
                tr("dlg_engine_mgmt"),
                bi("Engine name is required.", "กรุณาระบุชื่อเอนจิน"),
            )
            return
        proto = self.cb_protocol.currentText().strip().lower()
        exe = self.ed_exe.text().strip()
        args_list = _parse_cli_args(self.ed_args.text())

        if proto == "adapter":
            cmd = args_list
            adapter_path = exe
        else:
            cmd = ([exe] if exe else []) + args_list
            adapter_path = ""

        existing = (
            next((e for e in self._engines if e.get("id") == self._selected_detail_id), None)
            if self._selected_detail_id
            else None
        )
        merged_meta = dict((existing or {}).get("metadata") or {})
        merged_meta["country"] = self.ed_country.text().strip()

        target_id = self.ed_id.text().strip()
        if existing is not None and not target_id:
            target_id = str(existing.get("id") or "")

        payload: dict[str, Any] = {
            "id": target_id,
            "name": name,
            "protocol": proto,
            "command": cmd,
            "working_dir": self.ed_workdir.text().strip(),
            "adapter_path": adapter_path,
            "author": self.ed_author.text().strip(),
            "notes": self.ed_notes.text().strip(),
            "enabled": self.chk_enabled.isChecked(),
            "metadata": merged_meta,
        }
        try:
            if existing is not None and self._selected_detail_id == target_id:
                # Only send actually changed fields so editing name/notes does not reload running slots
                diff_patch: dict[str, Any] = {}
                for k in (
                    "name",
                    "protocol",
                    "command",
                    "working_dir",
                    "adapter_path",
                    "author",
                    "notes",
                    "enabled",
                    "metadata",
                ):
                    if payload[k] != existing.get(k):
                        diff_patch[k] = payload[k]
                saved = self.controller.update_engine(self._selected_detail_id, diff_patch)
            else:
                if existing is not None:
                    # Preserve existing engine options & discovered metadata when saving under a new ID
                    for preserve_key in (
                        "options",
                        "discovered_options",
                        "env",
                        "adapter_kwargs",
                        "verified",
                        "verified_utc",
                    ):
                        if preserve_key in existing:
                            payload[preserve_key] = copy.deepcopy(existing[preserve_key])
                saved = self.controller.register_engine(payload)
            self._selected_detail_id = saved.get("id")
            self.status_lbl.setText(bi(f"Saved engine: {saved.get('name')}", f"บันทึกเอนจินแล้ว: {saved.get('name')}"))
            self._reload_engines()
        except Exception as exc:
            QMessageBox.critical(self, bi("Save Failed", "บันทึกไม่สำเร็จ"), str(exc))

    def _browse_executable(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            bi("Select Engine Executable or Adapter", "เลือกไฟล์เอนจิน"),
            self.ed_workdir.text() or "",
            "Executables (*.exe *.py *.bat *.cmd);;All Files (*)",
        )
        if path:
            self.ed_exe.setText(path)
            if not self.ed_workdir.text().strip():
                self.ed_workdir.setText(str(Path(path).parent))
            if not self.ed_name.text().strip():
                self.ed_name.setText(Path(path).stem)

    def _browse_workdir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, bi("Select Working Directory", "เลือกโฟลเดอร์ทำงาน"), self.ed_workdir.text() or ""
        )
        if folder:
            self.ed_workdir.setText(folder)

    def _browse_eval_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            bi("Select Common EvalFile / NNUE", "เลือกไฟล์ NNUE / EvalFile"),
            "",
            "NNUE / Network (*.nnue *.bin *.net *.pt *.onnx);;All Files (*)",
        )
        if path:
            self.ed_ovr_eval.setText(path)

    def _browse_tb_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, bi("Select Tablebase Directory", "เลือกโฟลเดอร์ Tablebase"), self.ed_ovr_tb.text() or ""
        )
        if folder:
            self.ed_ovr_tb.setText(folder)

    # ------------------------------------------------------------------
    # Global Overrides & Options Apply
    # ------------------------------------------------------------------
    def _apply_global_and_options(self) -> None:
        ovr_patch: dict[str, Any] = {
            "enabled": self.chk_ovr_enabled.isChecked(),
            "hash_mb": int(self.sp_ovr_hash.value()),
            "threads": int(self.sp_ovr_threads.value()),
            "tb_dir": self.ed_ovr_tb.text().strip(),
            "eval_file": self.ed_ovr_eval.text().strip(),
            "own_book": self.chk_ovr_own_book.isChecked(),
        }
        self.controller.update_overrides(ovr_patch)
        self.controller.update_settings(
            {
                "move_overhead_ms": int(self.sp_move_overhead.value()),
                "default_rules_profile": str(self.cb_def_rules.currentData() or "project"),
                "default_movetime_ms": int(self.sp_def_movetime.value()),
                "ponder_enabled": self.chk_ponder.isChecked(),
                "autoflag": self.chk_autoflag.isChecked(),
            }
        )
        self.status_lbl.setText(bi("Settings applied.", "บันทึกการตั้งค่าแล้ว"))

    def _on_ok(self) -> None:
        self._apply_global_and_options()
        self.accept()

    # ------------------------------------------------------------------
    # Signal Slots & Cleanup
    # ------------------------------------------------------------------
    @Slot(list)
    def _on_engine_list_changed(self, _engines: list[Any]) -> None:
        self._reload_engines()

    @Slot(dict)
    def _on_slots_changed(self, slots: dict[str, Any]) -> None:
        self._reload_slots(slots)

    @Slot(dict)
    def _on_engine_status(self, payload: dict[str, Any]) -> None:
        slot = payload.get("slot")
        state = payload.get("state")
        if slot == "verify" and state in ("verified", "failed"):
            res = payload.get("result") or {}
            checks = res.get("checks") or []
            ok_cnt = sum(1 for c in checks if c.get("passed"))
            summary = (
                f"[Verify] {res.get('name', payload.get('engine_id'))}: "
                f"{'PASS' if res.get('verified') else 'FAIL'} "
                f"({ok_cnt}/{len(checks)} checks, {res.get('elapsed_ms', 0)} ms)"
            )
            if res.get("error"):
                summary += f" | Error: {res['error']}"
            self.diag_output.appendPlainText(summary)
        elif slot == "speedtest" and state == "speedtest_done":
            res = payload.get("result") or {}
            line = (
                f"[FreedMark] Core Perft(5)={res.get('core_perft_nodes')} "
                f"({'OK' if res.get('core_perft_exact') else 'MISMATCH'}) "
                f"in {res.get('core_perft_ms')} ms"
            )
            eng = res.get("engine")
            if isinstance(eng, dict):
                line += (
                    f" | {eng.get('name')} [T{eng.get('threads', 1)}]: depth {eng.get('depth')}, "
                    f"{eng.get('nodes', 0):,} nodes, {eng.get('nps', 0):,} nps, "
                    f"best={eng.get('best_move')}"
                )
            self.diag_output.appendPlainText(line)

    def closeEvent(self, event: Any) -> None:
        self._disconnect_signals()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._disconnect_signals()
        super().done(result)

    def _disconnect_signals(self) -> None:
        if self._signals_disconnected:
            return
        self._signals_disconnected = True
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for sig, fn in (
                (self.controller.engine_list_changed, self._on_engine_list_changed),
                (self.controller.engine_loaded_changed, self._on_slots_changed),
                (self.controller.engine_status_changed, self._on_engine_status),
            ):
                try:
                    sig.disconnect(fn)
                except (RuntimeError, TypeError):
                    pass


class EngineOptionsDialog(QDialog):
    """Dynamic UCI / TCI per-engine options dialog (Arena Ctrl+1..4)."""

    def __init__(
        self,
        controller: Any,
        slot_num: int,
        parent: QWidget | None = None,
        *,
        engine_id: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.slot_num = max(1, min(4, int(slot_num)))
        self._option_widgets: dict[str, tuple[str, QWidget]] = {}

        slots = self.controller.get_loaded_slots() or {}
        slot_key = f"engine{self.slot_num}"
        raw_slot_info = dict(slots.get(slot_key) or {})
        explicit_eid = str(engine_id or "").strip()

        if explicit_eid:
            self._engine_id = explicit_eid
            if raw_slot_info.get("engine_id") == self._engine_id:
                self._slot_info = raw_slot_info
            else:
                matched_slot: dict[str, Any] = {}
                for s_num in range(1, 5):
                    cand = slots.get(f"engine{s_num}") or {}
                    if cand.get("engine_id") == self._engine_id:
                        matched_slot = dict(cand)
                        self.slot_num = s_num
                        break
                self._slot_info = matched_slot
        else:
            self._slot_info = raw_slot_info
            self._engine_id = str(self._slot_info.get("engine_id") or "").strip()

        # Fallback: if Slot 1 is not loaded yet, configure active bot opponent or first registered engine
        if not self._engine_id and self.slot_num == 1:
            for cand in (
                getattr(self.controller, "red_controller", ""),
                getattr(self.controller, "black_controller", ""),
            ):
                if cand and cand != "human" and self.controller.get_engine(cand) is not None:
                    self._engine_id = cand
                    break
            if not self._engine_id:
                engines = self.controller.list_engines() or []
                if engines:
                    self._engine_id = str(engines[0].get("id") or "")

        self._slot_live = bool(
            self._slot_info.get("running")
            and self._engine_id
            and self._slot_info.get("engine_id") == self._engine_id
        )

        self._engine_cfg = (
            self.controller.get_engine(self._engine_id) if self._engine_id else None
        )
        engine_name = (
            (self._engine_cfg.name if self._engine_cfg else "")
            or self._slot_info.get("name")
            or f"Slot {self.slot_num}"
        )

        self.setWindowTitle(tr("dlg_engine_opts", name=engine_name))
        self.resize(520, 460)
        self.setMinimumSize(430, 340)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        proto_label = str(
            (self._engine_cfg.protocol if self._engine_cfg else None)
            or self._slot_info.get("protocol")
            or "-"
        ).upper()
        if self._slot_info and self._slot_info.get("engine_id") == self._engine_id:
            hdr_html = f"<b>Slot {self.slot_num}</b>: {engine_name} ({proto_label})"
        else:
            hdr_html = (
                f"<b>{engine_name}</b> ({proto_label}) — "
                + bi("not loaded in analysis slot", "ยังไม่ได้โหลดในช่องวิเคราะห์")
            )
        header = QLabel(hdr_html, self)
        root.addWidget(header)

        ovr = self.controller.get_settings().global_overrides
        if ovr.enabled:
            warn = QLabel(
                bi(
                    f"Note: Global Overrides are ENABLED (Threads={ovr.threads}, Hash={ovr.hash_mb} MB) and override per-engine values. "
                    "Disable Global Overrides in Engine Management (F11 -> UCI/TCI Global) to use per-engine Threads/Hash.",
                    f"หมายเหตุ: เปิดใช้งาน 'ตั้งค่ากลาง UCI/TCI' อยู่ (Threads={ovr.threads}, Hash={ovr.hash_mb} MB) "
                    "ซึ่งจะทับค่าของแต่ละเอนจิน หากต้องการใช้ค่าเฉพาะเอนจินให้ปิดตั้งค่ากลางที่ F11 -> ตั้งค่ากลาง UCI/TCI",
                ),
                self,
            )
            warn.setWordWrap(True)
            warn.setStyleSheet("color: #B45309; font-weight: 600; font-size: 8.5pt;")
            root.addWidget(warn)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        container = QWidget(scroll)
        self._form = QFormLayout(container)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self._form.setSpacing(6)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        self._populate_options()

        # Bottom row: Clear Hash + OK/Apply/Cancel
        bottom = QHBoxLayout()
        self.btn_clear_hash = QPushButton(tr("act_eng_clear_hash"), self)
        self.btn_clear_hash.clicked.connect(lambda: self.controller.clear_hash(self.slot_num))
        self.btn_clear_hash.setEnabled(self._slot_live)
        bottom.addWidget(self.btn_clear_hash)
        bottom.addStretch(1)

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
        btns.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply_options)
        bottom.addWidget(btns)
        root.addLayout(bottom)

    def _synthesize_options_from_saved(self, saved_vals: dict[str, Any]) -> list[dict[str, Any]]:
        """Synthesize editable option specs from saved config options when not yet probed."""
        max_cpu = max(32, int(os.cpu_count() or 8))
        out: list[dict[str, Any]] = []
        for name, val in saved_vals.items():
            low = name.lower()
            if isinstance(val, bool):
                out.append({"name": name, "opt_type": "check", "default": val})
            elif isinstance(val, int):
                if low == "threads":
                    out.append({"name": name, "opt_type": "spin", "default": val, "min_val": 1, "max_val": max_cpu})
                elif low == "hash":
                    out.append({"name": name, "opt_type": "spin", "default": val, "min_val": 4, "max_val": 8192})
                else:
                    out.append({"name": name, "opt_type": "spin", "default": val, "min_val": 0, "max_val": 2_147_483_647})
            elif low == "rules":
                out.append({"name": name, "opt_type": "combo", "default": str(val), "var_values": ["project", "invincible2"]})
            else:
                out.append({"name": name, "opt_type": "string", "default": str(val)})
        return out

    def _populate_options(self) -> None:
        options_list: list[Any] = []
        if self._slot_info.get("engine_id") == self._engine_id:
            options_list = list(self._slot_info.get("options") or [])
        if not options_list and self._engine_cfg is not None:
            options_list = list(self._engine_cfg.discovered_options or [])
        saved_vals = dict(self._engine_cfg.options) if self._engine_cfg is not None else {}
        if not options_list and saved_vals:
            options_list = self._synthesize_options_from_saved(saved_vals)

        if not options_list:
            msg = (
                bi(
                    f"No engine loaded in Slot {self.slot_num}, or engine reported no UCI/TCI options.\n"
                    "Load or verify an engine via Engine Management (F11) first.",
                    f"ยังไม่ได้โหลดเอนจินในช่อง {self.slot_num} หรือเอนจินไม่มีตัวเลือก UCI/TCI\n"
                    "กรุณาโหลดหรือตรวจสอบเอนจินผ่านหน้าต่างจัดการเอนจิน (F11) ก่อน",
                )
            )
            lbl = QLabel(msg, self)
            lbl.setWordWrap(True)
            self._form.addRow(lbl)
            return

        saved_lower = {str(k).strip().lower(): v for k, v in saved_vals.items()}
        for raw_opt in options_list:
            opt = raw_opt if isinstance(raw_opt, dict) else getattr(raw_opt, "to_dict", lambda: {})()
            name = str(opt.get("name") or "").strip()
            if not name:
                continue
            otype = str(opt.get("opt_type") or opt.get("type") or "string").lower()
            default_val = opt.get("default")
            cur_val = saved_lower.get(name.lower(), default_val)

            if otype == "spin":
                w = QSpinBox(self)
                lo = int(opt["min_val"]) if opt.get("min_val") is not None else -1_000_000
                hi = int(opt["max_val"]) if opt.get("max_val") is not None else 1_000_000
                w.setRange(lo, hi)
                try:
                    w.setValue(int(cur_val if cur_val is not None else lo))
                except (TypeError, ValueError):
                    w.setValue(lo)
                self._form.addRow(f"{name}:", w)
                self._option_widgets[name] = (otype, w)
            elif otype == "check":
                w = QCheckBox(self)
                if isinstance(cur_val, str):
                    checked = cur_val.strip().lower() in ("true", "1", "yes", "on")
                else:
                    checked = bool(cur_val)
                w.setChecked(checked)
                self._form.addRow(f"{name}:", w)
                self._option_widgets[name] = (otype, w)
            elif otype == "combo":
                w = QComboBox(self)
                vals = [str(v) for v in (opt.get("var_values") or [])]
                if not vals and cur_val is not None:
                    vals = [str(cur_val)]
                w.addItems(vals)
                if cur_val is not None:
                    idx = w.findText(str(cur_val))
                    if idx >= 0:
                        w.setCurrentIndex(idx)
                self._form.addRow(f"{name}:", w)
                self._option_widgets[name] = (otype, w)
            elif otype == "button":
                w = QPushButton(name, self)
                w.setEnabled(self._slot_live)
                w.clicked.connect(lambda _=False, n=name: self._trigger_button_option(n))
                self._form.addRow("", w)
                self._option_widgets[name] = (otype, w)
            else:
                w = QLineEdit(self)
                w.setText("" if cur_val is None else str(cur_val))
                self._form.addRow(f"{name}:", w)
                self._option_widgets[name] = (otype, w)

    def _trigger_button_option(self, opt_name: str) -> None:
        if not self._slot_live:
            return
        self.controller.send_raw_command(self.slot_num, f"setoption name {opt_name}")

    def _collect_option_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for name, (otype, widget) in self._option_widgets.items():
            if otype == "spin" and isinstance(widget, QSpinBox):
                values[name] = int(widget.value())
            elif otype == "check" and isinstance(widget, QCheckBox):
                values[name] = bool(widget.isChecked())
            elif otype == "combo" and isinstance(widget, QComboBox):
                values[name] = widget.currentText()
            elif otype == "string" and isinstance(widget, QLineEdit):
                values[name] = widget.text()
        return values

    def _apply_options(self) -> None:
        if not self._engine_id or not self._option_widgets:
            return
        vals = self._collect_option_values()
        if vals:
            try:
                # update_engine persists options AND safely pushes live setoption to ALL running slots
                # (engine1..4, play_black, play_white, play_hint) without _io_lock deadlock.
                self.controller.update_engine(self._engine_id, {"options": vals})
            except Exception as exc:
                QMessageBox.warning(self, bi("Save Options", "บันทึกตัวเลือก"), str(exc))
                return

    def _on_ok(self) -> None:
        self._apply_options()
        self.accept()
