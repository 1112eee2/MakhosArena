"""Arena 3.5.1 Engine Debug / Protocol Console Dialog (F4)."""

from __future__ import annotations

from datetime import datetime
import html
from typing import Any
import warnings

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import get_language, tr
from ..theme import engine_color, get_theme


def _bi(en: str, th: str) -> str:
    return th if get_language() == "th" else en


def _slot_to_num(slot_val: Any) -> int:
    if isinstance(slot_val, int):
        return max(1, min(8, slot_val))
    s = str(slot_val or "").strip().lower()
    if s.startswith("engine") and s[6:].isdigit():
        return max(1, min(8, int(s[6:])))
    if s == "play_black":
        return 1
    if s == "play_white":
        return 2
    if s == "play_hint":
        return 3
    if s in ("verify", "speedtest", "annotator"):
        return 4
    return 1


class DebugLogDialog(QDialog):
    """Arena 3.5.1 live color-coded Engine Debug / Protocol Console (F4)."""

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._filter_slot: int | None = None  # None = All, 1..4 = specific slot
        self._entries: list[dict[str, Any]] = []
        self._signals_disconnected: bool = False

        self.setWindowTitle(tr("dlg_debug_log"))
        self.resize(780, 480)
        self.setMinimumSize(620, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Color-coded monospace log viewport
        self.log_view = QPlainTextEdit(self)
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        t = get_theme(self.controller.get_settings().theme)
        self.log_view.setStyleSheet(
            f"QPlainTextEdit {{ background-color: #0D1014; color: #E2E8F0; "
            f"font-family: {t.mono_font}; font-size: 9pt; }}"
        )
        self.log_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.log_view.customContextMenuRequested.connect(self._show_context_menu)
        root.addWidget(self.log_view, 1)

        # Bottom Arena control strip: 2-tab panel + Clear / -> Clipboard
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)

        self.bottom_tabs = QTabWidget(self)
        self.bottom_tabs.setMaximumHeight(92)
        self.bottom_tabs.addTab(self._build_commands_tab(), _bi("Commands", "คำสั่ง (Commands)"))
        self.bottom_tabs.addTab(self._build_options_tab(), _bi("Options", "ตัวเลือก (Options)"))
        bottom_row.addWidget(self.bottom_tabs, 1)

        right_btns = QVBoxLayout()
        right_btns.setSpacing(4)
        self.btn_clear = QPushButton(_bi("Clear", "ล้างหน้าจอ"), self)
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_clipboard = QPushButton(_bi("-> Clipboard", "-> คลิปบอร์ด"), self)
        self.btn_clipboard.clicked.connect(self._on_copy_all)
        right_btns.addWidget(self.btn_clear)
        right_btns.addWidget(self.btn_clipboard)
        right_btns.addStretch(1)
        bottom_row.addLayout(right_btns)
        root.addLayout(bottom_row)

        # Load history & subscribe to live traffic
        self._entries = list(self.controller.get_debug_history(limit=600) or [])
        self._rebuild_view()
        self.controller.engine_debug_line.connect(self._on_debug_line)

    # ------------------------------------------------------------------
    # Bottom Tabs
    # ------------------------------------------------------------------
    def _build_commands_tab(self) -> QWidget:
        w = QWidget(self)
        row = QHBoxLayout(w)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(6)

        row.addWidget(QLabel(_bi("Engine:", "เอนจิน:"), w))
        self.cb_slot = QComboBox(w)
        for s in range(1, 5):
            self.cb_slot.addItem(f"Slot {s}", s)
        self.cb_slot.setFixedWidth(82)
        row.addWidget(self.cb_slot)

        self.cb_cmd = QComboBox(w)
        self.cb_cmd.setEditable(True)
        self.cb_cmd.addItems(
            [
                "uci",
                "isready",
                "ucinewgame",
                "stop",
                "go movetime 1000",
                "d",
            ]
        )
        self.cb_cmd.lineEdit().returnPressed.connect(self._send_command)
        row.addWidget(self.cb_cmd, 1)

        self.btn_send = QPushButton(_bi("Send!", "ส่งคำสั่ง!"), w)
        self.btn_send.setProperty("accent", True)
        self.btn_send.clicked.connect(self._send_command)
        self.btn_go = QPushButton("Go", w)
        self.btn_go.clicked.connect(lambda: self._quick_cmd("go movetime 1000"))
        self.btn_stop = QPushButton("Stop", w)
        self.btn_stop.clicked.connect(lambda: self._quick_cmd("stop"))

        row.addWidget(self.btn_send)
        row.addWidget(self.btn_go)
        row.addWidget(self.btn_stop)
        return w

    def _build_options_tab(self) -> QWidget:
        w = QWidget(self)
        row = QHBoxLayout(w)
        row.setContentsMargins(6, 6, 6, 6)
        row.setSpacing(14)

        self.chk_autoscroll = QCheckBox(_bi("Auto-scroll", "เลื่อนอัตโนมัติ"), w)
        self.chk_autoscroll.setChecked(True)
        self.chk_timestamps = QCheckBox(_bi("Show timestamps", "แสดงเวลา"), w)
        self.chk_timestamps.setChecked(True)
        self.chk_timestamps.toggled.connect(lambda _: self._rebuild_view())
        self.chk_pause = QCheckBox(_bi("Pause capture", "พักการบันทึกชั่วคราว"), w)

        self.lbl_filter_info = QLabel(_bi("Filter: All", "ตัวกรอง: ทั้งหมด"), w)

        row.addWidget(self.chk_autoscroll)
        row.addWidget(self.chk_timestamps)
        row.addWidget(self.chk_pause)
        row.addStretch(1)
        row.addWidget(self.lbl_filter_info)
        return w

    # ------------------------------------------------------------------
    # Rendering & Filtering
    # ------------------------------------------------------------------
    def _matches_filter(self, entry: dict[str, Any]) -> bool:
        if self._filter_slot is None:
            return True
        return _slot_to_num(entry.get("slot")) == self._filter_slot

    def _format_entry_html(self, entry: dict[str, Any]) -> str:
        slot_num = _slot_to_num(entry.get("slot"))
        direction = str(entry.get("direction") or "in").lower()
        raw_line = str(entry.get("line") or "")
        slot_tag = str(entry.get("slot") or f"engine{slot_num}")

        ts_str = ""
        if self.chk_timestamps.isChecked():
            ts_val = entry.get("ts")
            try:
                dt = datetime.fromtimestamp(float(ts_val))
                ts_str = dt.strftime("%H:%M:%S.%f")[:-3] + " "
            except Exception:
                ts_str = ""

        if direction in ("out", "tx", "send"):
            arrow = "&gt;&gt;"
            line_color = "#FFD166"
        elif direction in ("err", "stderr"):
            arrow = "!!"
            line_color = "#FF6B6B"
        elif direction == "sys":
            arrow = "--"
            line_color = "#94A3B8"
        else:
            arrow = "&lt;&lt;"
            line_color = engine_color(slot_num)

        badge_color = engine_color(slot_num)
        return (
            f"<span style='color:#64748B;'>{html.escape(ts_str)}</span>"
            f"<span style='color:{badge_color};font-weight:bold;'>[{html.escape(slot_tag)}]</span> "
            f"<span style='color:{line_color};'>{arrow} {html.escape(raw_line)}</span>"
        )

    def _rebuild_view(self) -> None:
        self.log_view.clear()
        for entry in self._entries:
            if self._matches_filter(entry):
                self.log_view.appendHtml(self._format_entry_html(entry))
        if self.chk_autoscroll.isChecked():
            sb = self.log_view.verticalScrollBar()
            sb.setValue(sb.maximum())

    @Slot(dict)
    def _on_debug_line(self, entry: dict[str, Any]) -> None:
        if self.chk_pause.isChecked():
            return
        self._entries.append(dict(entry))
        if len(self._entries) > 3000:
            self._entries = self._entries[-2500:]
        if self._matches_filter(entry):
            self.log_view.appendHtml(self._format_entry_html(entry))
            if self.chk_autoscroll.isChecked():
                sb = self.log_view.verticalScrollBar()
                sb.setValue(sb.maximum())

    # ------------------------------------------------------------------
    # Context Menu & Commands
    # ------------------------------------------------------------------
    def _show_context_menu(self, pos: Any) -> None:
        menu = QMenu(self)
        grp = QActionGroup(menu)
        grp.setExclusive(True)

        act_all = QAction(_bi("Filter: All", "กรอง: ทั้งหมด"), menu, checkable=True)
        act_all.setChecked(self._filter_slot is None)
        act_all.triggered.connect(lambda: self._set_filter(None))
        grp.addAction(act_all)
        menu.addAction(act_all)

        for s in range(1, 5):
            act = QAction(_bi(f"Filter: Engine {s}", f"กรอง: เอนจินช่อง {s}"), menu, checkable=True)
            act.setChecked(self._filter_slot == s)
            act.triggered.connect(lambda _=False, slot=s: self._set_filter(slot))
            grp.addAction(act)
            menu.addAction(act)

        menu.addSeparator()
        act_copy = QAction(_bi("Copy", "คัดลอก"), menu)
        act_copy.triggered.connect(self._copy_selection_or_all)
        menu.addAction(act_copy)

        act_clear = QAction(_bi("Clear", "ล้างหน้าจอ"), menu)
        act_clear.triggered.connect(self._on_clear)
        menu.addAction(act_clear)

        menu.exec(self.log_view.mapToGlobal(pos))

    def _set_filter(self, slot_num: int | None) -> None:
        self._filter_slot = slot_num
        if slot_num is None:
            self.lbl_filter_info.setText(_bi("Filter: All", "ตัวกรอง: ทั้งหมด"))
        else:
            self.lbl_filter_info.setText(_bi(f"Filter: Engine {slot_num}", f"ตัวกรอง: เอนจินช่อง {slot_num}"))
        self._rebuild_view()

    def _send_command(self) -> None:
        cmd = self.cb_cmd.currentText().strip()
        if not cmd:
            return
        slot_num = int(self.cb_slot.currentData() or 1)
        if self.cb_cmd.findText(cmd) < 0:
            self.cb_cmd.insertItem(0, cmd)
        self.controller.send_raw_command(slot_num, cmd)

    def _quick_cmd(self, cmd: str) -> None:
        slot_num = int(self.cb_slot.currentData() or 1)
        self.controller.send_raw_command(slot_num, cmd)

    def _on_clear(self) -> None:
        self._entries.clear()
        self.log_view.clear()
        self.controller.clear_debug_history()

    def _copy_selection_or_all(self) -> None:
        cursor = self.log_view.textCursor()
        if cursor.hasSelection():
            self.log_view.copy()
        else:
            self._on_copy_all()

    def _on_copy_all(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.log_view.toPlainText())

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
            try:
                self.controller.engine_debug_line.disconnect(self._on_debug_line)
            except (RuntimeError, TypeError):
                pass
