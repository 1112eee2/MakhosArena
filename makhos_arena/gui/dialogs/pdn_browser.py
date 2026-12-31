"""Arena 3.5.1 PDN/PGN Database Browser & Automatic Analysis Dialogs."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import warnings

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...pdn import (
    PdnGameIndex,
    filter_pdn_games,
    format_pdn_game,
    index_pdn_games,
    parse_pdn_game_at,
    summarize_pdn_match,
)
from ...stats import GameOutcome, compute_crosstable, compute_match_stats
from ..i18n import bi, tr
from ..theme import get_theme


class _NumericItem(QTableWidgetItem):
    """QTableWidgetItem that sorts numerically on UserRole value."""

    def __init__(self, text: str, num_val: int) -> None:
        super().__init__(text)
        self.setData(Qt.ItemDataRole.UserRole, int(num_val))

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = self.data(Qt.ItemDataRole.UserRole)
        b = other.data(Qt.ItemDataRole.UserRole)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return super().__lt__(other)


class _RawPdnPopup(QDialog):
    def __init__(self, title: str, text: str, theme_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(620, 440)
        lay = QVBoxLayout(self)
        ed = QPlainTextEdit(self)
        ed.setReadOnly(True)
        ed.setPlainText(text)
        t = get_theme(theme_name)
        ed.setStyleSheet(f"font-family: {t.mono_font}; font-size: 9pt;")
        lay.addWidget(ed, 1)

        row = QHBoxLayout()
        btn_copy = QPushButton(bi("Copy PDN", "คัดลอก PDN"), self)
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(text) if QApplication.clipboard() else None)
        btn_close = QPushButton(tr("btn_close"), self)
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_copy)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)


class _EloStatPopup(QDialog):
    """Arena-style ELOStat / Match Statistics summary popup using makhos_arena.stats."""

    def __init__(
        self,
        games: list[PdnGameIndex],
        file_label: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(bi(f"ELOStat / Match Stats — {file_label}", f"สถิติและค่า Elo — {file_label}"))
        self.resize(700, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        outcomes = [
            GameOutcome(
                black=g.black,
                white=g.white,
                result=g.result,
                opening=g.opening,
                plies=g.plies,
                termination=g.termination,
            )
            for g in games
        ]
        ct = compute_crosstable(outcomes)
        summary = summarize_pdn_match(games)

        res = summary["results"]
        header_lines = [
            f"<b>Games:</b> {summary['total_games']}  |  "
            f"<b>1-0 (Black):</b> {res['1-0']}  |  "
            f"<b>0-1 (Red):</b> {res['0-1']}  |  "
            f"<b>Draw:</b> {res['1/2-1/2']}  |  "
            f"<b>Avg Plies:</b> {summary['avg_plies']}"
        ]
        if summary.get("head_to_head"):
            h2h = summary["head_to_head"]
            a_name = h2h["player_a"]
            singles: list[float] = []
            for g in games:
                if g.result not in ("1-0", "0-1", "1/2-1/2"):
                    continue
                if g.black == a_name:
                    singles.append(1.0 if g.result == "1-0" else (0.5 if g.result == "1/2-1/2" else 0.0))
                elif g.white == a_name:
                    singles.append(1.0 if g.result == "0-1" else (0.5 if g.result == "1/2-1/2" else 0.0))
            pairs = [(singles[i], singles[i + 1]) for i in range(0, len(singles) - 1, 2)]
            extra = singles[-1:] if len(singles) % 2 == 1 else []
            ms = compute_match_stats(pairs, extra_single_scores=extra)
            header_lines.append(
                f"<b>H2H ({a_name} vs {h2h['player_b']}):</b> "
                f"{ms['wins']}W-{ms['draws']}D-{ms['losses']}L ({ms['score_pct']}%) | "
                f"Penta {ms['pentanomial']} | <b>Elo:</b> {ms['elo_display']}"
            )

        lbl = QLabel("<br>".join(header_lines), self)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)

        standings = ct.get("standings", [])
        table = QTableWidget(len(standings), 10, self)
        table.setHorizontalHeaderLabels(
            ["#", "Player", "G", "W", "D", "L", "Pts", "Score %", "S-B", "Est. Elo"]
        )
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        for r, row in enumerate(standings):
            vals = [
                str(row["rank"]),
                str(row["name"]),
                str(row["games"]),
                str(row["wins"]),
                str(row["draws"]),
                str(row["losses"]),
                f"{row['points']:.1f}",
                f"{row['score_pct']:.2f}%",
                f"{row['sb']:.2f}",
                f"{row['elo']:.1f}",
            ]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c != 1:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(r, c, it)
        hdr = table.horizontalHeader()
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3, 4, 5, 6, 7, 8, 9):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(table, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        btns.rejected.connect(self.accept)
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)


class PdnBrowserDialog(QDialog):
    """Arena 3.5.1 PGN/PDN Database Game List dialog (~920x460)."""

    def __init__(
        self,
        controller: Any,
        parent: QWidget | None = None,
        initial_path: str | Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._file_path: Path | None = None
        self._raw_text: str = ""
        self._all_entries: list[PdnGameIndex] = []
        self._visible_entries: list[PdnGameIndex] = []

        self.setWindowTitle(tr("dlg_pgn_list"))
        self.resize(920, 470)
        self.setMinimumSize(720, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # File header bar
        top_row = QHBoxLayout()
        self.lbl_file = QLabel(bi("No file opened", "ยังไม่ได้เปิดไฟล์"), self)
        self.btn_open = QPushButton(bi("Open PDN/PGN...", "เปิดไฟล์ PDN/PGN..."), self)
        self.btn_open.clicked.connect(self._browse_open_file)
        self.btn_reload = QPushButton(bi("Reload", "โหลดใหม่"), self)
        self.btn_reload.clicked.connect(self._reload_from_disk)
        top_row.addWidget(self.lbl_file, 1)
        top_row.addWidget(self.btn_open)
        top_row.addWidget(self.btn_reload)
        root.addLayout(top_row)

        # Sortable game list table
        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            [
                "No",
                bi("Black", "ดำ (Black)"),
                bi("Red", "แดง (Red)"),
                bi("Result", "ผล"),
                bi("Date", "วันที่"),
                bi("Event", "รายการ"),
                bi("Plies", "จำนวนตา"),
            ]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.itemDoubleClicked.connect(lambda _: self._load_selected_game())
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 170)
        root.addWidget(self.table, 1)

        # Quick Search & Filter bar
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        search_row.addWidget(QLabel(bi("Search:", "ค้นหา:"), self))
        self.ed_search = QLineEdit(self)
        self.ed_search.setPlaceholderText(bi("Player, event, result...", "ชื่อผู้เล่น, รายการ, ผล..."))
        self.ed_search.returnPressed.connect(self._apply_filter)
        search_row.addWidget(self.ed_search, 1)

        self._scope_group = QButtonGroup(self)
        self.rb_black = QRadioButton(bi("Black", "ดำ"), self)
        self.rb_red = QRadioButton(bi("Red", "แดง"), self)
        self.rb_both = QRadioButton(bi("Both", "ทั้งคู่"), self)
        self.rb_both.setChecked(True)
        self._scope_group.addButton(self.rb_black)
        self._scope_group.addButton(self.rb_red)
        self._scope_group.addButton(self.rb_both)
        search_row.addWidget(self.rb_black)
        search_row.addWidget(self.rb_red)
        search_row.addWidget(self.rb_both)

        self.btn_filter = QPushButton(bi("Filter", "กรอง"), self)
        self.btn_filter.clicked.connect(self._apply_filter)
        self.btn_clear_filter = QPushButton(bi("Clear", "ล้าง"), self)
        self.btn_clear_filter.clicked.connect(self._clear_filter)
        self.lbl_count = QLabel("0 / 0", self)
        search_row.addWidget(self.btn_filter)
        search_row.addWidget(self.btn_clear_filter)
        search_row.addWidget(self.lbl_count)
        root.addLayout(search_row)

        # Bottom action buttons
        act_row = QHBoxLayout()
        self.btn_load = QPushButton(bi("Load Game", "โหลดเกมนี้"), self)
        self.btn_load.setProperty("accent", True)
        self.btn_load.clicked.connect(self._load_selected_game)

        self.btn_raw = QPushButton(bi("View Raw PDN", "ดูข้อความ PDN"), self)
        self.btn_raw.clicked.connect(self._view_selected_raw_pdn)

        self.btn_elostat = QPushButton(bi("ELOStat / Match Stats", "สถิติ / ELOStat"), self)
        self.btn_elostat.clicked.connect(self._open_elostat)

        self.btn_close = QPushButton(tr("btn_close"), self)
        self.btn_close.clicked.connect(self.accept)

        act_row.addWidget(self.btn_load)
        act_row.addWidget(self.btn_raw)
        act_row.addWidget(self.btn_elostat)
        act_row.addStretch(1)
        act_row.addWidget(self.btn_close)
        root.addLayout(act_row)

        if initial_path:
            self.load_file(initial_path)

    # ------------------------------------------------------------------
    # File Loading & Table Population
    # ------------------------------------------------------------------
    def _browse_open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            bi("Open PDN / PGN Database", "เปิดไฟล์ฐานข้อมูล PDN / PGN"),
            str(self._file_path.parent) if self._file_path else "",
            "PDN / PGN Files (*.pdn *.pgn);;All Files (*)",
        )
        if path:
            self.load_file(path)

    def load_file(self, path: str | Path) -> None:
        p = Path(path)
        if not p.is_file():
            QMessageBox.warning(self, tr("dlg_pgn_list"), f"File not found: {p}")
            return
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
            entries = index_pdn_games(text)
        except Exception as exc:
            QMessageBox.critical(self, bi("Parse Error", "อ่านไฟล์ไม่สำเร็จ"), str(exc))
            return
        self._file_path = p
        self._raw_text = text
        self._all_entries = entries
        self.lbl_file.setText(f"{p.name}  ({len(entries)} games)")
        self._apply_filter()

    def _reload_from_disk(self) -> None:
        if self._file_path is not None:
            self.load_file(self._file_path)

    def _apply_filter(self) -> None:
        q = self.ed_search.text().strip()
        if not q:
            self._visible_entries = list(self._all_entries)
        elif self.rb_black.isChecked():
            self._visible_entries = filter_pdn_games(self._all_entries, black=q)
        elif self.rb_red.isChecked():
            self._visible_entries = filter_pdn_games(self._all_entries, white=q)
        else:
            self._visible_entries = filter_pdn_games(self._all_entries, query=q)
        self._populate_table()

    def _clear_filter(self) -> None:
        self.ed_search.clear()
        self.rb_both.setChecked(True)
        self._apply_filter()

    def _populate_table(self) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._visible_entries))
        for row, entry in enumerate(self._visible_entries):
            no_item = _NumericItem(str(entry.index + 1), entry.index + 1)
            no_item.setData(Qt.ItemDataRole.UserRole + 1, entry.index)
            no_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 0, no_item)
            self.table.setItem(row, 1, QTableWidgetItem(entry.black))
            self.table.setItem(row, 2, QTableWidgetItem(entry.white))
            res_it = QTableWidgetItem(entry.result)
            res_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 3, res_it)
            self.table.setItem(row, 4, QTableWidgetItem(entry.date))
            self.table.setItem(row, 5, QTableWidgetItem(entry.event))
            plies_it = _NumericItem(str(entry.plies), entry.plies)
            plies_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 6, plies_it)
        self.table.setSortingEnabled(True)
        self.lbl_count.setText(f"{len(self._visible_entries)} / {len(self._all_entries)}")

    def _selected_game_index(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        if it is None:
            return None
        val = it.data(Qt.ItemDataRole.UserRole + 1)
        return int(val) if val is not None else None

    def _get_selected_pdn_text(self) -> str | None:
        idx = self._selected_game_index()
        if idx is None or not self._raw_text:
            return None
        game = parse_pdn_game_at(self._raw_text, idx)
        return format_pdn_game(game, include_comments=True)

    # ------------------------------------------------------------------
    # Actions & Context Menu
    # ------------------------------------------------------------------
    def _load_selected_game(self) -> None:
        idx = self._selected_game_index()
        if idx is None or self._file_path is None:
            return
        try:
            self.controller.open_pdn_file(self._file_path, index=idx)
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, bi("Load Game Failed", "โหลดเกมไม่สำเร็จ"), str(exc))

    def _view_selected_raw_pdn(self) -> None:
        try:
            text = self._get_selected_pdn_text()
        except Exception as exc:
            QMessageBox.warning(self, tr("dlg_pgn_list"), str(exc))
            return
        if not text:
            return
        idx = self._selected_game_index()
        dlg = _RawPdnPopup(
            f"PDN Game #{(idx or 0) + 1}",
            text,
            self.controller.get_settings().theme,
            parent=self,
        )
        dlg.exec()

    def _copy_selected_pdn(self) -> None:
        try:
            text = self._get_selected_pdn_text()
        except Exception:
            text = None
        if text and QApplication.clipboard() is not None:
            QApplication.clipboard().setText(text)

    def _open_elostat(self) -> None:
        target = self._visible_entries or self._all_entries
        if not target:
            QMessageBox.information(
                self,
                tr("dlg_pgn_list"),
                bi("Open a PDN/PGN file with at least 1 game first.", "กรุณาเปิดไฟล์ PDN/PGN ที่มีเกมอย่างน้อย 1 เกม"),
            )
            return
        label = self._file_path.name if self._file_path else "Database"
        dlg = _EloStatPopup(target, label, parent=self)
        dlg.exec()

    def _show_context_menu(self, pos: Any) -> None:
        item = self.table.itemAt(pos)
        if item is not None:
            self.table.selectRow(item.row())
        menu = QMenu(self)
        act_load = QAction(bi("Load game", "โหลดเกมนี้"), menu)
        act_load.triggered.connect(self._load_selected_game)
        act_text = QAction(bi("Show game text", "แสดงข้อความ PDN"), menu)
        act_text.triggered.connect(self._view_selected_raw_pdn)
        act_copy = QAction(bi("Copy PDN", "คัดลอก PDN"), menu)
        act_copy.triggered.connect(self._copy_selected_pdn)
        menu.addAction(act_load)
        menu.addAction(act_text)
        menu.addAction(act_copy)
        menu.addSeparator()
        act_reload = QAction(bi("Reload from disk", "โหลดไฟล์ใหม่จากดิสก์"), menu)
        act_reload.triggered.connect(self._reload_from_disk)
        menu.addAction(act_reload)
        menu.exec(self.table.viewport().mapToGlobal(pos))


class AutoAnalysisDialog(QDialog):
    """Arena 3.5.1 Automatic Game Analysis / Auto-Annotate Dialog (Shift+Ctrl+A)."""

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._running = False
        self._signals_disconnected: bool = False

        self.setWindowTitle(tr("dlg_auto_analyze"))
        self.resize(520, 360)
        self.setMinimumSize(460, 320)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        cfg_box = QGroupBox(bi("Analysis Configuration", "ตั้งค่าการวิเคราะห์เกม"), self)
        form = QFormLayout(cfg_box)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.cb_engine = QComboBox(cfg_box)
        for eng in self.controller.list_engines() or []:
            eid = str(eng.get("id") or "")
            label = f"{eng.get('name', eid)} ({str(eng.get('protocol', 'uci')).upper()})"
            self.cb_engine.addItem(label, eid)

        self.sp_movetime = QSpinBox(cfg_box)
        self.sp_movetime.setRange(20, 60_000)
        self.sp_movetime.setSingleStep(50)
        self.sp_movetime.setValue(120)
        self.sp_movetime.setSuffix(" ms")

        form.addRow(bi("Engine:", "เอนจิน:"), self.cb_engine)
        form.addRow(bi("Time per Move:", "เวลาต่อตาเดิน:"), self.sp_movetime)
        root.addWidget(cfg_box)

        # Progress
        prog_box = QGroupBox(bi("Progress", "ความคืบหน้า"), self)
        prog_lay = QVBoxLayout(prog_box)
        self.progress_bar = QProgressBar(prog_box)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.lbl_status = QLabel(bi("Ready to analyze current game.", "พร้อมวิเคราะห์เกมปัจจุบัน"), prog_box)
        prog_lay.addWidget(self.progress_bar)
        prog_lay.addWidget(self.lbl_status)
        root.addWidget(prog_box)

        # Review Summary
        sum_box = QGroupBox(bi("Game Review Summary (ACPL / Accuracy / Blunders)", "สรุปผลการวิเคราะห์"), self)
        sum_lay = QVBoxLayout(sum_box)
        self.txt_summary = QPlainTextEdit(sum_box)
        self.txt_summary.setReadOnly(True)
        t = get_theme(self.controller.get_settings().theme)
        self.txt_summary.setStyleSheet(f"font-family: {t.mono_font}; font-size: 8.5pt;")
        self.txt_summary.setPlaceholderText(
            bi(
                "ACPL, Accuracy %, Blunders, Mistakes, and Inaccuracies will appear here.",
                "ค่า ACPL, ความแม่นยำ %, Blunders, Mistakes และ Inaccuracies จะแสดงที่นี่",
            )
        )
        sum_lay.addWidget(self.txt_summary)
        root.addWidget(sum_box, 1)

        # Buttons
        btn_row = QHBoxLayout()
        self.btn_start = QPushButton(bi("Start Auto-Analysis", "เริ่มวิเคราะห์เกม"), self)
        self.btn_start.setProperty("accent", True)
        self.btn_start.clicked.connect(self._on_start)
        self.btn_close = QPushButton(tr("btn_close"), self)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_start)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.controller.auto_analysis_progress.connect(self._on_progress)

    def _on_start(self) -> None:
        eid = str(self.cb_engine.currentData() or "")
        if not eid:
            QMessageBox.warning(
                self,
                tr("dlg_auto_analyze"),
                bi("No engine registered. Add or discover an engine (F11) first.", "ยังไม่มีเอนจิน กรุณาเพิ่มหรือค้นหาเอนจินก่อน (F11)"),
            )
            return
        if self.controller.session.total_plies <= 0:
            QMessageBox.information(
                self,
                tr("dlg_auto_analyze"),
                bi("Current game has no moves to analyze.", "เกมปัจจุบันยังไม่มีตาเดินให้วิเคราะห์"),
            )
            return
        self._running = True
        self.btn_start.setEnabled(False)
        self.progress_bar.setValue(0)
        self.txt_summary.clear()
        self.lbl_status.setText(bi("Analyzing game plies...", "กำลังวิเคราะห์ตาเดิน..."))
        self.controller.auto_annotate_current_game(eid, int(self.sp_movetime.value()))

    @Slot(dict)
    def _on_progress(self, payload: dict[str, Any]) -> None:
        err = payload.get("error")
        if err:
            self._running = False
            self.btn_start.setEnabled(True)
            self.lbl_status.setText(bi(f"Failed: {err}", f"วิเคราะห์ไม่สำเร็จ: {err}"))
            return
        ply = int(payload.get("ply") or 0)
        total = max(1, int(payload.get("total") or 1))
        done = bool(payload.get("done"))
        pct = min(100, int(round(100.0 * ply / total)))
        self.progress_bar.setValue(100 if done else pct)
        self.lbl_status.setText(
            bi(f"Completed {ply}/{total} plies.", f"วิเคราะห์เสร็จสิ้น {ply}/{total} ตาเดิน")
            if done
            else bi(f"Analyzing ply {ply} / {total}...", f"กำลังวิเคราะห์ตาที่ {ply} / {total}...")
        )
        if done:
            self._running = False
            self.btn_start.setEnabled(True)
            review = payload.get("review") or {}
            if review:
                self._render_summary(review)

    def _render_summary(self, review: dict[str, Any]) -> None:
        b = review.get("black_summary") or {}
        r = review.get("red_summary") or {}
        bc = b.get("counts") or {}
        rc = r.get("counts") or {}
        lines = [
            f"Game: {review.get('black', 'Black')} vs {review.get('white', 'Red')} ({review.get('result', '*')})",
            f"Analyzed Plies: {review.get('analyzed_plies', 0)} / {review.get('total_plies', 0)}",
            "",
            f"{'Side':<8} {'ACPL':>6} {'Acc%':>7} {'Best':>5} {'Good':>5} {'Inacc':>6} {'Mist':>5} {'Blund':>6}",
            "-" * 56,
            (
                f"{'Black':<8} {b.get('acpl', 0.0):>6.1f} {b.get('accuracy_pct', 0.0):>6.1f}% "
                f"{bc.get('best', 0):>5} {bc.get('good', 0):>5} "
                f"{bc.get('inaccuracy', 0):>6} {bc.get('mistake', 0):>5} {bc.get('blunder', 0):>6}"
            ),
            (
                f"{'Red':<8} {r.get('acpl', 0.0):>6.1f} {r.get('accuracy_pct', 0.0):>6.1f}% "
                f"{rc.get('best', 0):>5} {rc.get('good', 0):>5} "
                f"{rc.get('inaccuracy', 0):>6} {rc.get('mistake', 0):>5} {rc.get('blunder', 0):>6}"
            ),
        ]
        tp = review.get("turning_points") or []
        if tp:
            lines.append("")
            lines.append("Turning points (plies): " + ", ".join(str(x) for x in tp))
        self.txt_summary.setPlainText("\n".join(lines))

    def _cancel_if_running(self) -> None:
        if self._running:
            self._running = False
            if hasattr(self.controller, "cancel_auto_annotate"):
                self.controller.cancel_auto_annotate()

    def closeEvent(self, event: Any) -> None:
        self._cancel_if_running()
        self._disconnect_signals()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._cancel_if_running()
        self._disconnect_signals()
        super().done(result)

    def _disconnect_signals(self) -> None:
        if self._signals_disconnected:
            return
        self._signals_disconnected = True
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            try:
                self.controller.auto_analysis_progress.disconnect(self._on_progress)
            except (RuntimeError, TypeError):
                pass
