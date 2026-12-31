"""Authentic Arena 3.5.1 Dual Digital LCD Clocks & Player Banner (`Uhren2xPanel`).

Features:
- ~104px tall beveled desktop panel (`QFrame#arenaBevelPanel`)
- Side-to-move color indicator strips on outer edges
- Black (1st mover) and Red (2nd mover) mirrored dual black-background LCD digital
  clock boxes displaying bold bright lime/green stacked `[Total Time]` over
  `[Current Move Time]`, with active highlight border & low-time warning color
- Painted piece emblem badge + Player/Engine name banner underneath
- Exact Arena 3.5.1 native right-click context menu (`UhrenPopupMenu`) with inline
  `Adjust Clock...` spinner dialog.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import (
    QActionGroup,
    QColor,
    QContextMenuEvent,
    QPainter,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .i18n import tr
from .theme import ThemeTokens, get_theme


def format_clock_ms(ms: int, *, show_tenths_under_sec: int = 10) -> str:
    """Format milliseconds into crisp Arena digital clock text `MM:SS` or `H:MM:SS`."""
    clamped = max(0, int(ms))
    total_sec = clamped // 1000
    hrs, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    if total_sec < show_tenths_under_sec and clamped > 0:
        tenths = (clamped % 1000) // 100
        return f"{mins:02d}:{secs:02d}.{tenths}"
    return f"{mins:02d}:{secs:02d}"


class _PieceBadgeWidget(QWidget):
    """Crisp painted Black or Red Makhos piece emblem for the clock banner."""

    def __init__(self, side: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._side = side  # "black" | "red"
        self._active = False
        self.setFixedSize(46, 46)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_active(self, active: bool) -> None:
        if self._active != active:
            self._active = active
            self.update()

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        ctr = QPointF(w / 2.0, h / 2.0)
        rad = min(w, h) * 0.39

        # Subtle active glow halo
        if self._active:
            halo = QColor("#39FF14" if self._side == "black" else "#FF6B5B")
            halo.setAlpha(68)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(ctr, rad * 1.18, rad * 1.18)

        # Drop shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawEllipse(QPointF(ctr.x() + 1.5, ctr.y() + 2.0), rad, rad)

        grad = QRadialGradient(QPointF(ctr.x() - rad * 0.3, ctr.y() - rad * 0.3), rad * 1.35)
        if self._side == "black":
            grad.setColorAt(0.0, QColor("#5A5E68"))
            grad.setColorAt(0.4, QColor("#26282E"))
            grad.setColorAt(1.0, QColor("#0B0C0E"))
            rim = QColor("#7C818E")
        else:
            grad.setColorAt(0.0, QColor("#FF8070"))
            grad.setColorAt(0.4, QColor("#D42A22"))
            grad.setColorAt(1.0, QColor("#730E0A"))
            rim = QColor("#FFAAA0")

        p.setBrush(grad)
        p.setPen(QPen(rim, 1.4))
        p.drawEllipse(ctr, rad, rad)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 55), 1.0))
        p.drawEllipse(ctr, rad * 0.68, rad * 0.68)


class LcdClockBox(QFrame):
    """Arena 3.5.1 black-background LCD digital clock panel (`[Total Time]` over `[Move Time]`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = get_theme("arena_warm")
        self._active = False
        self._low = False
        self._paused = False
        self.setMinimumSize(94, 60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(1)

        self.total_lbl = QLabel("01:00")
        self.total_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.move_lbl = QLabel("00:00")
        self.move_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lay.addWidget(self.total_lbl, 2)
        lay.addWidget(self.move_lbl, 1)
        self._apply_style()

    def set_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self._apply_style()

    def set_times(
        self,
        total_ms: int,
        move_ms: int,
        *,
        active: bool,
        paused: bool = False,
        low: bool = False,
    ) -> None:
        self._active = active
        self._paused = paused
        self._low = low
        self.total_lbl.setText(format_clock_ms(total_ms))
        self.move_lbl.setText(format_clock_ms(move_ms, show_tenths_under_sec=0))
        self._apply_style()

    def _apply_style(self) -> None:
        t = self._theme
        if self._low and self._active:
            fg = t.clock_low_fg
        elif self._active and not self._paused:
            fg = t.clock_active_fg
        else:
            fg = t.clock_inactive_fg
        border_col = t.clock_active_fg if (self._active and not self._paused) else t.clock_border
        border_w = 2 if (self._active and not self._paused) else 1

        self.setStyleSheet(
            f"LcdClockBox {{ background-color: {t.clock_bg}; "
            f"border: {border_w}px solid {border_col}; }}"
        )
        self.total_lbl.setStyleSheet(
            f"background: transparent; color: {fg}; "
            f"font-family: {t.mono_font}; font-size: 16pt; font-weight: 700;"
        )
        sub_fg = fg if (self._active and not self._paused) else t.clock_inactive_fg
        self.move_lbl.setStyleSheet(
            f"background: transparent; color: {sub_fg}; "
            f"font-family: {t.mono_font}; font-size: 9.5pt; font-weight: 600;"
        )


class AdjustClockDialog(QDialog):
    """Inline Arena 3.5.1 clock adjustment dialog (Black & Red MM:SS spinners)."""

    def __init__(
        self,
        black_ms: int,
        red_ms: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("ctx_adjust_clock"))
        self.setModal(True)
        self.setMinimumWidth(290)

        b_sec_total = max(0, int(black_ms) // 1000)
        r_sec_total = max(0, int(red_ms) // 1000)
        b_m, b_s = divmod(b_sec_total, 60)
        r_m, r_s = divmod(r_sec_total, 60)

        root = QVBoxLayout(self)
        form = QFormLayout()

        b_row = QHBoxLayout()
        self.b_min = QSpinBox()
        self.b_min.setRange(0, 999)
        self.b_min.setValue(b_m)
        self.b_min.setSuffix(" m")
        self.b_sec = QSpinBox()
        self.b_sec.setRange(0, 59)
        self.b_sec.setValue(b_s)
        self.b_sec.setSuffix(" s")
        b_row.addWidget(self.b_min)
        b_row.addWidget(self.b_sec)
        form.addRow(tr("black_side") + ":", b_row)

        r_row = QHBoxLayout()
        self.r_min = QSpinBox()
        self.r_min.setRange(0, 999)
        self.r_min.setValue(r_m)
        self.r_min.setSuffix(" m")
        self.r_sec = QSpinBox()
        self.r_sec.setRange(0, 59)
        self.r_sec.setValue(r_s)
        self.r_sec.setSuffix(" s")
        r_row.addWidget(self.r_min)
        r_row.addWidget(self.r_sec)
        form.addRow(tr("red_side") + ":", r_row)

        root.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def values_ms(self) -> tuple[int, int]:
        b_ms = (self.b_min.value() * 60 + self.b_sec.value()) * 1000
        r_ms = (self.r_min.value() * 60 + self.r_sec.value()) * 1000
        return b_ms, r_ms


class ClocksBannerWidget(QFrame):
    """Authentic Arena 3.5.1 `Uhren2xPanel` (~104px tall dual LCD clocks + player banners)."""

    action_triggered = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("arenaBevelPanel")
        self.setMinimumHeight(104)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)

        self._theme = get_theme("arena_warm")
        self._settings_snapshot: dict[str, Any] = {}
        self._clock_state: dict[str, Any] = {
            "mode": "movetime",
            "black_ms": 60_000,
            "red_ms": 60_000,
            "black_move_ms": 0,
            "red_move_ms": 0,
            "active_side": "black",
            "paused": True,
            "level_summary": "",
        }
        self._black_name = "Human"
        self._red_name = "Human"
        self._black_sub = tr("black_side")
        self._red_sub = tr("red_side")

        outer = QHBoxLayout(self)
        outer.setContentsMargins(3, 3, 3, 3)
        outer.setSpacing(4)

        # Left side-to-move color indicator strip (Black)
        self.black_indicator = QFrame(self)
        self.black_indicator.setFixedWidth(8)

        # Black half (left): Badge + LCD Clock on top, Name Banner underneath
        black_col = QVBoxLayout()
        black_col.setContentsMargins(0, 0, 0, 0)
        black_col.setSpacing(3)

        black_top = QHBoxLayout()
        black_top.setContentsMargins(0, 0, 0, 0)
        black_top.setSpacing(4)
        self.black_badge = _PieceBadgeWidget("black", self)
        self.black_clock = LcdClockBox(self)
        black_top.addWidget(self.black_badge)
        black_top.addWidget(self.black_clock, 1)

        self.black_banner = QFrame(self)
        self.black_banner.setMinimumHeight(26)
        b_ban_lay = QHBoxLayout(self.black_banner)
        b_ban_lay.setContentsMargins(6, 1, 6, 1)
        b_ban_lay.setSpacing(4)
        self.black_side_tag = QLabel(tr("black_side"))
        self.black_side_tag.setStyleSheet("font-size: 7.5pt; font-weight: 700; background: transparent;")
        self.black_name_lbl = QLabel("Human")
        self.black_name_lbl.setStyleSheet("font-size: 9pt; font-weight: 700; background: transparent;")
        self.black_name_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.black_name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        b_ban_lay.addWidget(self.black_side_tag)
        b_ban_lay.addWidget(self.black_name_lbl, 1)

        black_col.addLayout(black_top)
        black_col.addWidget(self.black_banner)

        # Center 2px classic vertical divider
        self.mid_divider = QFrame(self)
        self.mid_divider.setFrameShape(QFrame.Shape.VLine)
        self.mid_divider.setFrameShadow(QFrame.Shadow.Sunken)

        # Red half (right, mirrored): LCD Clock + Badge on top, Name Banner underneath
        red_col = QVBoxLayout()
        red_col.setContentsMargins(0, 0, 0, 0)
        red_col.setSpacing(3)

        red_top = QHBoxLayout()
        red_top.setContentsMargins(0, 0, 0, 0)
        red_top.setSpacing(4)
        self.red_clock = LcdClockBox(self)
        self.red_badge = _PieceBadgeWidget("red", self)
        red_top.addWidget(self.red_clock, 1)
        red_top.addWidget(self.red_badge)

        self.red_banner = QFrame(self)
        self.red_banner.setMinimumHeight(26)
        r_ban_lay = QHBoxLayout(self.red_banner)
        r_ban_lay.setContentsMargins(6, 1, 6, 1)
        r_ban_lay.setSpacing(4)
        self.red_name_lbl = QLabel("Human")
        self.red_name_lbl.setStyleSheet("font-size: 9pt; font-weight: 700; background: transparent;")
        self.red_name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.red_side_tag = QLabel(tr("red_side"))
        self.red_side_tag.setStyleSheet("font-size: 7.5pt; font-weight: 700; background: transparent;")
        self.red_side_tag.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        r_ban_lay.addWidget(self.red_name_lbl, 1)
        r_ban_lay.addWidget(self.red_side_tag)

        red_col.addLayout(red_top)
        red_col.addWidget(self.red_banner)

        # Right side-to-move color indicator strip (Red)
        self.red_indicator = QFrame(self)
        self.red_indicator.setFixedWidth(8)

        outer.addWidget(self.black_indicator)
        outer.addLayout(black_col, 1)
        outer.addWidget(self.mid_divider)
        outer.addLayout(red_col, 1)
        outer.addWidget(self.red_indicator)

        self._refresh_visuals()

    def apply_settings(self, settings: dict[str, Any], theme: ThemeTokens) -> None:
        self._settings_snapshot = dict(settings)
        self._theme = theme
        self.black_clock.set_theme(theme)
        self.red_clock.set_theme(theme)
        self.retranslate()
        self._refresh_visuals()

    def retranslate(self) -> None:
        self.black_side_tag.setText(tr("black_side"))
        self.red_side_tag.setText(tr("red_side"))

    def update_players(self, black_name: str, red_name: str) -> None:
        self._black_name = str(black_name or tr("human"))
        self._red_name = str(red_name or tr("human"))
        self.black_name_lbl.setText(self._black_name)
        self.red_name_lbl.setText(self._red_name)

    def update_clocks(self, state: dict[str, Any]) -> None:
        self._clock_state = dict(state)
        self._refresh_visuals()

    def _refresh_visuals(self) -> None:
        t = self._theme
        st = self._clock_state
        b_ms = int(st.get("black_ms", 0))
        r_ms = int(st.get("red_ms", 0))
        b_mv = int(st.get("black_move_ms", 0))
        r_mv = int(st.get("red_move_ms", 0))
        active = st.get("active_side")
        paused = bool(st.get("paused", False))

        b_active = active == "black"
        r_active = active == "red"
        is_fischer = str(st.get("mode") or "movetime").lower() == "fischer"

        self.black_clock.set_times(
            b_ms, b_mv, active=b_active, paused=paused, low=(is_fischer and 0 < b_ms < 15_000)
        )
        self.red_clock.set_times(
            r_ms, r_mv, active=r_active, paused=paused, low=(is_fischer and 0 < r_ms < 15_000)
        )
        self.black_badge.set_active(b_active and not paused)
        self.red_badge.set_active(r_active and not paused)

        # Outer side-to-move color indicator strips
        self.black_indicator.setStyleSheet(
            f"background-color: {'#222428' if b_active else t.panel_bg}; "
            f"border: 1px solid {t.accent if b_active else t.border};"
        )
        self.red_indicator.setStyleSheet(
            f"background-color: {'#C82820' if r_active else t.panel_bg}; "
            f"border: 1px solid {t.accent if r_active else t.border};"
        )

        # Player name banner tint
        b_bg = t.clock_active_banner_bg if b_active else t.clock_inactive_banner_bg
        r_bg = t.clock_active_banner_bg if r_active else t.clock_inactive_banner_bg
        self.black_banner.setStyleSheet(
            f"background-color: {b_bg}; color: {t.clock_banner_fg}; border: 1px solid {t.border};"
        )
        self.red_banner.setStyleSheet(
            f"background-color: {r_bg}; color: {t.clock_banner_fg}; border: 1px solid {t.border};"
        )

    def _open_adjust_dialog(self) -> None:
        dlg = AdjustClockDialog(
            int(self._clock_state.get("black_ms", 60_000)),
            int(self._clock_state.get("red_ms", 60_000)),
            self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            b_ms, r_ms = dlg.values_ms()
            self.action_triggered.emit("adjust_clocks", (b_ms, r_ms))

    # ------------------------------------------------------------------
    # Native Right-Click Context Menu (`UhrenPopupMenu` — exact Arena 3.5.1)
    # ------------------------------------------------------------------
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        s = self._settings_snapshot
        menu = QMenu(self)

        act_pause = menu.addAction(tr("act_clock_paused"))
        act_pause.setCheckable(True)
        act_pause.setChecked(bool(s.get("clock_paused", False)))
        act_pause.triggered.connect(
            lambda checked: self.action_triggered.emit("set_clock_paused", checked)
        )

        menu.addAction(tr("ctx_adjust_clock"), self._open_adjust_dialog)
        menu.addAction(tr("ctx_reset_clock"), lambda: self.action_triggered.emit("reset_clocks", None))

        pos_menu = menu.addMenu(tr("ctx_clocks_pos"))
        pos_grp = QActionGroup(pos_menu)
        pos_grp.setExclusive(True)
        cur_pos = str(s.get("clocks_position", "top")).lower()
        act_top = pos_menu.addAction(tr("ctx_clocks_top"))
        act_top.setCheckable(True)
        act_top.setChecked(cur_pos == "top")
        pos_grp.addAction(act_top)
        act_top.triggered.connect(
            lambda: self.action_triggered.emit("toggle_setting", ("clocks_position", "top"))
        )

        act_bot = pos_menu.addAction(tr("ctx_clocks_bottom"))
        act_bot.setCheckable(True)
        act_bot.setChecked(cur_pos == "bottom")
        pos_grp.addAction(act_bot)
        act_bot.triggered.connect(
            lambda: self.action_triggered.emit("toggle_setting", ("clocks_position", "bottom"))
        )

        menu.addSeparator()
        menu.addAction(tr("act_levels_adjust"), lambda: self.action_triggered.emit("open_levels", None))
        menu.addAction(tr("act_eng_manage"), lambda: self.action_triggered.emit("open_engine_manager", 0))
        menu.addAction(tr("act_game_data"), lambda: self.action_triggered.emit("open_game_data", None))

        menu.addSeparator()
        for label_key, setting_key, default_val in (
            ("act_show_toolbar", "show_toolbar", True),
            ("act_show_clocks", "show_clocks", True),
            ("act_show_movelist", "show_movelist", True),
        ):
            act = menu.addAction(tr(label_key))
            act.setCheckable(True)
            act.setChecked(bool(s.get(setting_key, default_val)))
            act.triggered.connect(
                lambda checked, k=setting_key: self.action_triggered.emit("toggle_setting", (k, checked))
            )

        menu.exec(event.globalPos())
        event.accept()
