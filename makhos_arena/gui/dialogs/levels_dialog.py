"""Arena 3.5.1 Adjust Level / Time Control Dialog (Ctrl+L)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...config import default_preferred_levels
from ...engines import TimeControl
from ..i18n import get_language, tr


def _bi(en: str, th: str) -> str:
    return th if get_language() == "th" else en


class LevelsDialog(QDialog):
    """Arena 3.5.1 Adjust Level dialog (Ctrl+L) with Mode picker & 8 Preferred Levels."""

    _MODES = ("movetime", "fischer", "depth", "infinite", "nodes")

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        settings = self.controller.get_settings()
        self._preferred: list[dict[str, Any]] = [
            dict(x) for x in (settings.preferred_levels or default_preferred_levels())
        ]
        while len(self._preferred) < 8:
            defaults = default_preferred_levels()
            self._preferred.append(dict(defaults[len(self._preferred)]))

        self.setWindowTitle(tr("dlg_levels"))
        self.resize(500, 390)
        self.setMinimumSize(460, 350)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # Top split: Left Mode RadioGroup | Right Stacked Settings
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        mode_box = QGroupBox(_bi("Mode", "โหมดเวลา"), self)
        mode_lay = QVBoxLayout(mode_box)
        mode_lay.setSpacing(5)
        self._mode_group = QButtonGroup(self)
        mode_labels = [
            (_bi("Time per Move", "เวลาต่อตาเดิน"), "movetime"),
            (_bi("Blitz / Increment", "นาฬิกาจับเวลา (Blitz/Inc)"), "fischer"),
            (_bi("Fixed Search Depth", "กำหนดความลึก (Depth)"), "depth"),
            (_bi("Infinite Analysis", "ไม่จำกัดเวลา (Infinite)"), "infinite"),
            (_bi("Fixed Nodes", "กำหนดจำนวนโหนด (Nodes)"), "nodes"),
        ]
        self._mode_radios: dict[str, QRadioButton] = {}
        for idx, (lbl, key) in enumerate(mode_labels):
            rb = QRadioButton(lbl, mode_box)
            self._mode_group.addButton(rb, idx)
            self._mode_radios[key] = rb
            mode_lay.addWidget(rb)
        mode_lay.addStretch(1)
        top_row.addWidget(mode_box, 0)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_movetime_page())
        self.stack.addWidget(self._build_blitz_page())
        self.stack.addWidget(self._build_depth_page())
        self.stack.addWidget(self._build_infinite_page())
        self.stack.addWidget(self._build_nodes_page())
        top_row.addWidget(self.stack, 1)

        self._mode_group.idClicked.connect(self.stack.setCurrentIndex)
        root.addLayout(top_row)

        # Bottom: Preferred Levels (1..8)
        pref_box = QGroupBox(_bi("Preferred Levels (1-8)", "ระดับเวลาที่ใช้บ่อย (1-8)"), self)
        pref_lay = QHBoxLayout(pref_box)
        pref_lay.setContentsMargins(6, 8, 6, 6)
        self.pref_list = QListWidget(pref_box)
        self.pref_list.setAlternatingRowColors(True)
        self.pref_list.setMaximumHeight(125)
        self.pref_list.itemDoubleClicked.connect(self._load_selected_preset)
        pref_lay.addWidget(self.pref_list, 1)

        pref_btns = QVBoxLayout()
        pref_btns.setSpacing(4)
        self.btn_load_preset = QPushButton(_bi("Load Preset", "โหลดค่านี้"), pref_box)
        self.btn_load_preset.clicked.connect(self._load_selected_preset)
        self.btn_save_preset = QPushButton(_bi("Save to Slot", "บันทึกทับช่องนี้"), pref_box)
        self.btn_save_preset.clicked.connect(self._save_current_to_preset)
        self.btn_reset_presets = QPushButton(_bi("Reset Defaults", "คืนค่าเริ่มต้น"), pref_box)
        self.btn_reset_presets.clicked.connect(self._reset_presets)
        pref_btns.addWidget(self.btn_load_preset)
        pref_btns.addWidget(self.btn_save_preset)
        pref_btns.addWidget(self.btn_reset_presets)
        pref_btns.addStretch(1)
        pref_lay.addLayout(pref_btns)
        root.addWidget(pref_box, 1)

        # Dialog buttons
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

        self._refresh_presets_list()
        self._load_tc_into_ui(self.controller.time_control)

    # ------------------------------------------------------------------
    # Mode Pages
    # ------------------------------------------------------------------
    def _build_movetime_page(self) -> QWidget:
        box = QGroupBox(_bi("Time per Move", "เวลาต่อตาเดิน"), self)
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.sp_movetime_ms = QSpinBox(box)
        self.sp_movetime_ms.setRange(20, 600_000)
        self.sp_movetime_ms.setSingleStep(100)
        self.sp_movetime_ms.setSuffix(" ms")
        self.sp_movetime_ms.setValue(300)

        self.sp_movetime_sec = QDoubleSpinBox(box)
        self.sp_movetime_sec.setRange(0.02, 600.0)
        self.sp_movetime_sec.setDecimals(2)
        self.sp_movetime_sec.setSingleStep(0.5)
        self.sp_movetime_sec.setSuffix(" s")
        self.sp_movetime_sec.setValue(0.30)

        self.sp_movetime_ms.valueChanged.connect(self._sync_ms_to_sec)
        self.sp_movetime_sec.valueChanged.connect(self._sync_sec_to_ms)

        form.addRow(_bi("Milliseconds:", "มิลลิวินาที:"), self.sp_movetime_ms)
        form.addRow(_bi("Seconds:", "วินาที:"), self.sp_movetime_sec)
        return box

    def _build_blitz_page(self) -> QWidget:
        box = QGroupBox(_bi("Blitz / Fischer Increment", "เวลาพื้นฐาน + เพิ่มเวลาต่อตา"), self)
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.sp_base_min = QSpinBox(box)
        self.sp_base_min.setRange(0, 300)
        self.sp_base_min.setSuffix(" min")
        self.sp_base_min.setValue(3)

        self.sp_base_sec = QSpinBox(box)
        self.sp_base_sec.setRange(0, 59)
        self.sp_base_sec.setSuffix(" s")
        self.sp_base_sec.setValue(0)

        self.sp_inc_sec = QDoubleSpinBox(box)
        self.sp_inc_sec.setRange(0.0, 120.0)
        self.sp_inc_sec.setDecimals(2)
        self.sp_inc_sec.setSingleStep(0.5)
        self.sp_inc_sec.setSuffix(" s")
        self.sp_inc_sec.setValue(2.0)

        form.addRow(_bi("Base Minutes:", "เวลาหลัก (นาที):"), self.sp_base_min)
        form.addRow(_bi("Base Seconds:", "เวลาหลัก (วินาที):"), self.sp_base_sec)
        form.addRow(_bi("Increment / Move:", "เพิ่มเวลาต่อตา:"), self.sp_inc_sec)
        return box

    def _build_depth_page(self) -> QWidget:
        box = QGroupBox(_bi("Fixed Search Depth", "กำหนดความลึกการค้นหา"), self)
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.sp_depth = QSpinBox(box)
        self.sp_depth.setRange(1, 64)
        self.sp_depth.setValue(10)
        self.sp_depth.setSuffix(_bi(" plies", " ชั้น (ply)"))
        form.addRow(_bi("Search Depth:", "ความลึก:"), self.sp_depth)
        return box

    def _build_infinite_page(self) -> QWidget:
        box = QGroupBox(_bi("Infinite Mode", "โหมดวิเคราะห์ไม่จำกัดเวลา"), self)
        lay = QVBoxLayout(box)
        lbl = QLabel(
            _bi(
                "Engine analyzes indefinitely until stopped or 'Move Now!' (Ctrl+Z) is triggered.",
                "เอนจินจะคำนวณต่อเนื่องโดยไม่จำกัดเวลา จนกว่าจะกดหยุดหรือ 'เดินทันที!' (Ctrl+Z)",
            ),
            box,
        )
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        lay.addStretch(1)
        return box

    def _build_nodes_page(self) -> QWidget:
        box = QGroupBox(_bi("Fixed Nodes Budget", "กำหนดจำนวนโหนดสูงสุด"), self)
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.sp_nodes = QSpinBox(box)
        self.sp_nodes.setRange(100, 1_000_000_000)
        self.sp_nodes.setSingleStep(10_000)
        self.sp_nodes.setValue(100_000)
        form.addRow(_bi("Nodes:", "จำนวนโหนด:"), self.sp_nodes)
        return box

    # ------------------------------------------------------------------
    # Synchronization & Presets
    # ------------------------------------------------------------------
    def _sync_ms_to_sec(self, ms: int) -> None:
        self.sp_movetime_sec.blockSignals(True)
        self.sp_movetime_sec.setValue(ms / 1000.0)
        self.sp_movetime_sec.blockSignals(False)

    def _sync_sec_to_ms(self, sec: float) -> None:
        self.sp_movetime_ms.blockSignals(True)
        self.sp_movetime_ms.setValue(max(20, int(round(sec * 1000.0))))
        self.sp_movetime_ms.blockSignals(False)

    def _load_tc_into_ui(self, tc_like: TimeControl | dict[str, Any]) -> None:
        tc = TimeControl.coerce(tc_like)
        mode = tc.mode if tc.mode in self._MODES else "movetime"
        idx = self._MODES.index(mode)
        self._mode_radios[mode].setChecked(True)
        self.stack.setCurrentIndex(idx)

        self.sp_movetime_ms.setValue(max(20, int(tc.movetime_ms or 300)))
        total_sec = max(1, int(tc.btime_ms // 1000))
        mins, secs = divmod(total_sec, 60)
        self.sp_base_min.setValue(mins)
        self.sp_base_sec.setValue(secs)
        self.sp_inc_sec.setValue(max(0.0, float(tc.binc_ms) / 1000.0))
        self.sp_depth.setValue(max(1, int(tc.depth or 10)))
        self.sp_nodes.setValue(max(100, int(tc.nodes or 100_000)))

    def _build_current_tc_dict(self) -> tuple[dict[str, Any], str]:
        idx = self.stack.currentIndex()
        mode = self._MODES[max(0, min(len(self._MODES) - 1, idx))]
        overhead = int(self.controller.get_settings().move_overhead_ms)
        if mode == "movetime":
            ms = int(self.sp_movetime_ms.value())
            label = f"Fixed {ms / 1000.0:g}s / move" if ms >= 1000 else f"Fixed {ms}ms / move"
            return {"mode": "movetime", "movetime_ms": ms, "move_overhead_ms": overhead}, label
        if mode == "fischer":
            base_ms = max(1000, (int(self.sp_base_min.value()) * 60 + int(self.sp_base_sec.value())) * 1000)
            inc_ms = max(0, int(round(self.sp_inc_sec.value() * 1000.0)))
            m_v = int(self.sp_base_min.value())
            s_v = int(self.sp_base_sec.value())
            base_lbl = f"{m_v}m{s_v:02d}s" if s_v else f"{m_v} min"
            label = f"Blitz {base_lbl} + {inc_ms / 1000.0:g}s"
            return {
                "mode": "fischer",
                "btime_ms": base_ms,
                "wtime_ms": base_ms,
                "binc_ms": inc_ms,
                "winc_ms": inc_ms,
                "move_overhead_ms": overhead,
            }, label
        if mode == "depth":
            d = int(self.sp_depth.value())
            return {"mode": "depth", "depth": d, "move_overhead_ms": overhead}, f"Fixed Depth {d}"
        if mode == "nodes":
            n = int(self.sp_nodes.value())
            return {"mode": "nodes", "nodes": n, "move_overhead_ms": overhead}, f"Fixed Nodes {n:,}"
        return {"mode": "infinite", "move_overhead_ms": overhead}, "Infinite Analysis"

    def _refresh_presets_list(self) -> None:
        row = self.pref_list.currentRow()
        self.pref_list.clear()
        for idx, preset in enumerate(self._preferred[:8], start=1):
            name = str(preset.get("name") or f"{idx}. {preset.get('mode', 'movetime')}")
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, idx - 1)
            self.pref_list.addItem(item)
        if 0 <= row < self.pref_list.count():
            self.pref_list.setCurrentRow(row)
        elif self.pref_list.count() > 0:
            self.pref_list.setCurrentRow(0)

    def _load_selected_preset(self) -> None:
        row = self.pref_list.currentRow()
        if 0 <= row < len(self._preferred):
            self._load_tc_into_ui(self._preferred[row])

    def _save_current_to_preset(self) -> None:
        row = self.pref_list.currentRow()
        if row < 0:
            row = 0
        tc_dict, label = self._build_current_tc_dict()
        tc_dict["name"] = f"{row + 1}. {label}"
        self._preferred[row] = tc_dict
        self._refresh_presets_list()
        self.pref_list.setCurrentRow(row)

    def _reset_presets(self) -> None:
        self._preferred = default_preferred_levels()
        self._refresh_presets_list()

    def _apply(self) -> None:
        tc_dict, label = self._build_current_tc_dict()
        self.controller.set_time_control(tc_dict, label=label)
        self.controller.update_settings({"preferred_levels": list(self._preferred[:8])})

    def _on_ok(self) -> None:
        self._apply()
        self.accept()
