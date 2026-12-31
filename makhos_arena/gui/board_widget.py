"""Native Qt6 Thai Makhos 8x8 Board, Evaluation Bar, Player Bars & Navigation Bar.

Replicates Arena 3.5.1's `BrettPanel` hierarchy:
- Optional `SpielerObenPanel` (23px top player bar)
- Centered crisp HiDPI QPainter 8x8 Thai Makhos board with 3D classic bevel frame,
  dark playable squares numbered 1..32, tactile radial-shaded Men & crowned Kings,
  smooth piece sliding animation, click-to-move + drag-and-drop, multi-capture
  step arrows & disambiguation popup, translucent Engine 1..4 PV arrows,
  Attacked/Defended overlay, and optional thin side Eval Bar
- Optional `NavigationsPanel` (37px navigation bar with Arena right-click power actions)
- Optional `SpielerUntenPanel` (23px bottom player bar)
- Authentic native right-click context menu (`BrettPopupMenu`).
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QContextMenuEvent,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    EMPTY,
    RED,
    RED_KING,
    RED_MAN,
    coord_to_index,
    index_to_coord,
    is_king,
    piece_player,
)
from .i18n import tr
from .theme import ThemeTokens, engine_color, get_theme

BOARD_PALETTES: dict[str, tuple[str, str, str, str]] = {
    # (light_sq, dark_sq, frame_outer, frame_inner)
    "slate": ("#CCCCCC", "#666666", "#2B3945", "#4A6073"),
    "emerald": ("#C8C365", "#77A26D", "#233622", "#3E5E3B"),
}


def _compute_attack_defense_map(board: list[int]) -> dict[int, tuple[bool, bool]]:
    """Compute (is_attacked, is_defended) for every occupied dark square (0..31)."""
    if len(board) != 32:
        return {}
    result: dict[int, tuple[bool, bool]] = {}

    def _can_enemy_capture(target_sq: int, owner: int) -> bool:
        tr_row, tr_col = index_to_coord(target_sq)
        enemy = RED if owner == BLACK else BLACK
        # Check man capture onto target_sq
        for dr, dc in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            att_sq = coord_to_index(tr_row - dr, tr_col - dc)
            land_sq = coord_to_index(tr_row + dr, tr_col + dc)
            if att_sq is None or land_sq is None:
                continue
            if board[land_sq] != EMPTY:
                continue
            att_piece = board[att_sq]
            if piece_player(att_piece) != enemy:
                continue
            if is_king(att_piece):
                return True
            man_dir = 1 if enemy == RED else -1
            if dr == man_dir:
                return True
        # Check flying king capture from further back along diagonal
        for dr, dc in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            land_sq = coord_to_index(tr_row + dr, tr_col + dc)
            if land_sq is None or board[land_sq] != EMPTY:
                continue
            sr, sc = tr_row - dr, tr_col - dc
            while True:
                scan_sq = coord_to_index(sr, sc)
                if scan_sq is None:
                    break
                p = board[scan_sq]
                if p == EMPTY:
                    sr -= dr
                    sc -= dc
                    continue
                if piece_player(p) == enemy and is_king(p):
                    return True
                break
        return False

    def _is_defended(target_sq: int, owner: int) -> bool:
        tr_row, tr_col = index_to_coord(target_sq)
        back_dir = 1 if owner == BLACK else -1  # behind piece relative to forward motion
        # Backed by friendly piece or board edge on diagonal behind it
        for dc in (-1, 1):
            back_sq = coord_to_index(tr_row + back_dir, tr_col + dc)
            if back_sq is not None and piece_player(board[back_sq]) == owner:
                return True
            fwd_sq = coord_to_index(tr_row - back_dir, tr_col + dc)
            if fwd_sq is not None and piece_player(board[fwd_sq]) == owner and is_king(board[fwd_sq]):
                return True
        # Edge squares cannot be jumped over
        if tr_row in (0, 7) or tr_col in (0, 7):
            return True
        return False

    for sq, piece in enumerate(board):
        owner = piece_player(piece)
        if owner is None:
            continue
        result[sq] = (_can_enemy_capture(sq, owner), _is_defended(sq, owner))
    return result


class EvalBarWidget(QWidget):
    """Thin vertical evaluation gauge beside the Makhos board."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(28)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._theme: ThemeTokens = get_theme("arena_warm")
        self._eval_cp: int | None = 0  # From Black (1st mover) perspective
        self._score_text: str = "0.0"
        self._full_score_text: str = "0.00"
        self._flipped: bool = False
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

    def set_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self.update()

    def set_flipped(self, flipped: bool) -> None:
        if self._flipped != flipped:
            self._flipped = flipped
            self.update()

    @staticmethod
    def _compact_eval_label(eval_black_cp: int | None, score_text: str = "") -> str:
        raw = str(score_text or "").strip()
        if raw and (raw.startswith(("M", "-M", "+M", "TB", "-TB", "+TB"))):
            return raw.replace("+", "")[:4]
        val_pawns: float | None = None
        if raw:
            try:
                val_pawns = float(raw)
            except ValueError:
                pass
        if val_pawns is None and eval_black_cp is not None:
            if abs(eval_black_cp) >= 9000:
                return "M" if eval_black_cp > 0 else "-M"
            val_pawns = eval_black_cp / 100.0
        if val_pawns is None:
            return "="
        if abs(val_pawns) >= 99.5:
            return "+99" if val_pawns > 0 else "-99"
        if abs(val_pawns) >= 10.0:
            return f"{val_pawns:+.0f}"
        if abs(val_pawns) < 0.05:
            return "0.0"
        return f"{val_pawns:+.1f}"

    def set_eval(self, eval_black_cp: int | None, score_text: str = "") -> None:
        self._eval_cp = eval_black_cp
        self._full_score_text = score_text or (
            f"{eval_black_cp / 100.0:+.2f}" if eval_black_cp is not None else "="
        )
        self._score_text = self._compact_eval_label(eval_black_cp, score_text)
        self.setToolTip(f"Eval (Black): {self._full_score_text}")
        self.update()

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w = self.width()
        h = self.height()
        if w <= 2 or h <= 4:
            return

        margin_y = 6
        bar_rect = QRectF(2, margin_y, w - 4, max(10, h - 2 * margin_y))

        # Black share in [0.04, 0.96]
        cp = 0 if self._eval_cp is None else self._eval_cp
        black_frac = 0.5 + 0.46 * math.tanh(cp / 350.0)
        black_frac = max(0.04, min(0.96, black_frac))

        black_col = QColor(self._theme.eval_bar_black)
        red_col = QColor(self._theme.eval_bar_red)

        # Normal orientation: Red at top, Black at bottom. Flipped: Black at top, Red at bottom.
        if not self._flipped:
            red_h = bar_rect.height() * (1.0 - black_frac)
            red_rect = QRectF(bar_rect.left(), bar_rect.top(), bar_rect.width(), red_h)
            black_rect = QRectF(
                bar_rect.left(), bar_rect.top() + red_h, bar_rect.width(), bar_rect.height() - red_h
            )
            p.fillRect(red_rect, red_col)
            p.fillRect(black_rect, black_col)
        else:
            black_h = bar_rect.height() * black_frac
            black_rect = QRectF(bar_rect.left(), bar_rect.top(), bar_rect.width(), black_h)
            red_rect = QRectF(
                bar_rect.left(), bar_rect.top() + black_h, bar_rect.width(), bar_rect.height() - black_h
            )
            p.fillRect(black_rect, black_col)
            p.fillRect(red_rect, red_col)

        # Center zero tick
        mid_y = bar_rect.center().y()
        p.setPen(QPen(QColor(self._theme.accent), 1))
        p.drawLine(int(bar_rect.left()), int(mid_y), int(bar_rect.right()), int(mid_y))

        # Crisp border
        p.setPen(QPen(QColor(self._theme.border_strong), 1))
        p.drawRect(bar_rect.adjusted(0, 0, -1, -1))

        # Compact score text at top or bottom depending on advantage
        font = QFont("Consolas", 7)
        font.setBold(True)
        p.setFont(font)
        black_winning = cp >= 0
        draw_at_bottom = (black_winning and not self._flipped) or ((not black_winning) and self._flipped)
        text_rect = QRectF(
            bar_rect.left(),
            bar_rect.bottom() - 16 if draw_at_bottom else bar_rect.top() + 2,
            bar_rect.width(),
            14,
        )
        p.setPen(QColor("#FFFFFF"))
        p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, self._score_text)


class PlayerBarWidget(QFrame):
    """Arena 3.5.1 23px thin player info strip (`SpielerObenPanel` / `SpielerUntenPanel`)."""

    context_menu_requested = Signal(QPoint)

    def __init__(self, side: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("arenaBevelPanel")
        self.setMinimumHeight(24)
        self._side = side  # "black" or "red"
        self._theme = get_theme("arena_warm")
        self._active = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 1, 6, 1)
        layout.setSpacing(6)

        self.badge_lbl = QLabel("●")
        self.badge_lbl.setFixedWidth(16)
        self.badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.name_lbl = QLabel("Human")
        self.name_lbl.setStyleSheet("font-weight: 600; background: transparent;")

        self.pieces_lbl = QLabel("8M")
        self.pieces_lbl.setStyleSheet("font-family: Consolas; font-size: 8.5pt; background: transparent;")

        self.eval_lbl = QLabel("")
        self.eval_lbl.setFixedWidth(56)
        self.eval_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.eval_lbl.setStyleSheet("font-family: Consolas; font-size: 8.5pt; background: transparent;")

        self.clock_lbl = QLabel("00:00")
        self.clock_lbl.setFixedWidth(64)
        self.clock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(self.badge_lbl)
        layout.addWidget(self.name_lbl, 1)
        layout.addWidget(self.pieces_lbl)
        layout.addWidget(self.eval_lbl)
        layout.addWidget(self.clock_lbl)

        self.set_side(side)

    def set_side(self, side: str) -> None:
        self._side = side
        color = "#1B1B1B" if side == "black" else "#C02828"
        self.badge_lbl.setStyleSheet(
            f"color: {color}; font-size: 13pt; font-weight: bold; background: transparent;"
        )

    def set_theme(self, theme: ThemeTokens) -> None:
        self._theme = theme
        self._refresh_clock_style()

    def set_info(
        self,
        *,
        name: str,
        men: int,
        kings: int,
        clock_text: str,
        active: bool,
        eval_text: str = "",
    ) -> None:
        self._active = active
        self.name_lbl.setText(name)
        piece_str = f"{men}M" + (f" {kings}K" if kings else "")
        self.pieces_lbl.setText(piece_str)
        self.eval_lbl.setText(eval_text)
        self.clock_lbl.setText(clock_text)
        self._refresh_clock_style()

    def _refresh_clock_style(self) -> None:
        fg = self._theme.clock_active_fg if self._active else self._theme.clock_inactive_fg
        border = self._theme.accent if self._active else self._theme.clock_border
        self.clock_lbl.setStyleSheet(
            f"background-color: {self._theme.clock_bg}; color: {fg}; "
            f"border: 1px solid {border}; font-family: Consolas; font-weight: bold; font-size: 9pt;"
        )

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_requested.emit(event.globalPos())
        event.accept()


class _PowerNavButton(QPushButton):
    """Arena navigation button that emits `right_clicked` for power actions."""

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


class BoardNavBarWidget(QFrame):
    """Optional Arena 3.5.1 37px Navigation Bar centered beneath the board."""

    nav_action = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("arenaBevelPanel")
        self.setMinimumHeight(37)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(3)
        layout.addStretch(1)

        self.btn_first = _PowerNavButton("|<", "Start of game (Right-click: -10 plies)")
        self.btn_prev = _PowerNavButton("<", "Previous move (Right-click: -5 plies)")
        self.btn_next = _PowerNavButton(">", "Next move (Right-click: +5 plies)")
        self.btn_last = _PowerNavButton(">|", "End of game (Right-click: +10 plies)")
        self.btn_play = _PowerNavButton(tr("btn_start"), "Play / Move Now (Right-click: Stop calc)")
        self.btn_demo = _PowerNavButton(tr("btn_demo"), "Demo Engine vs Engine (Right-click: Demo options)")
        self.btn_analyze = _PowerNavButton(tr("btn_analyze"), "Toggle Engine 1 Analysis")
        self.btn_edit = _PowerNavButton(tr("btn_edit"), "Set-up a Position (Ctrl+B)")

        for b in (self.btn_first, self.btn_prev, self.btn_next, self.btn_last):
            b.setMinimumSize(30, 29)
        self.btn_play.setMinimumSize(52, 29)
        self.btn_demo.setMinimumSize(50, 29)
        self.btn_demo.setCheckable(True)
        self.btn_analyze.setMinimumSize(60, 29)
        self.btn_analyze.setCheckable(True)
        self.btn_edit.setMinimumSize(60, 29)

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
            layout.addWidget(b)
        layout.addStretch(1)

        # Left-click connections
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
        self.btn_demo.right_clicked.connect(self._show_demo_popup)

    def _show_demo_popup(self, gpos: QPoint) -> None:
        menu = QMenu(self)
        a_start = menu.addAction(tr("act_demo"))
        a_stop = menu.addAction(tr("btn_stop") + " " + tr("btn_demo"))
        menu.addSeparator()
        a_fwd = menu.addAction(tr("act_replay_fwd"))
        a_back = menu.addAction(tr("act_replay_back"))
        chosen = menu.exec(gpos)
        if chosen == a_start:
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


class MakhosBoardWidget(QWidget):
    """Crisp HiDPI QPainter 8x8 Thai Makhos board with full Arena 3.5.1 UX."""

    move_requested = Signal(list)  # list[int] 0-based square path
    context_menu_requested = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(260, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

        self._theme: ThemeTokens = get_theme("arena_warm")
        self._board_theme: str = "wood"
        self._board: list[int] = [EMPTY] * 32
        self._turn: str = "black"
        self._legal_moves: list[dict[str, Any]] = []
        self._last_move: dict[str, Any] | None = None
        self._terminal: bool = False
        self._view_ply: int = 0
        self._interactive: bool = True

        # Display flags
        self._flipped: bool = False
        self._show_coords: bool = True
        self._show_pv_arrows: bool = True
        self._show_attacked: bool = False

        # Selection & drag state
        self._selected_sq: int | None = None
        self._hover_sq: int | None = None
        self._dragging: bool = False
        self._drag_origin_sq: int | None = None
        self._drag_press_pos: QPointF | None = None
        self._drag_cursor_pos: QPointF | None = None

        # Engine PV & Hint arrows: {slot_num: path_list}
        self._pv_arrows: dict[int, list[int]] = {}
        self._hint_arrow: list[int] | None = None

        # Attacked/Defended cache
        self._attack_map: dict[int, tuple[bool, bool]] = {}

        # Smooth sliding animation
        self._anim_piece: int = EMPTY
        self._anim_path: list[int] = []
        self._anim_progress: float = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(155)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_tick)
        self._anim.finished.connect(self._on_anim_done)

    # ------------------------------------------------------------------
    # State & Configuration Setters
    # ------------------------------------------------------------------
    def set_theme(self, theme: ThemeTokens, board_theme: str | None = None) -> None:
        self._theme = theme
        if board_theme is not None:
            self._board_theme = str(board_theme).lower()
        self.update()

    def set_board_theme(self, board_theme: str) -> None:
        self._board_theme = str(board_theme or "wood").lower()
        self.update()

    def set_flipped(self, flipped: bool) -> None:
        self._flipped = bool(flipped)
        self.update()

    def is_flipped(self) -> bool:
        return self._flipped

    def set_show_coords(self, enabled: bool) -> None:
        self._show_coords = bool(enabled)
        self.update()

    def set_show_pv_arrows(self, enabled: bool) -> None:
        self._show_pv_arrows = bool(enabled)
        self.update()

    def set_show_attacked(self, enabled: bool) -> None:
        self._show_attacked = bool(enabled)
        if self._show_attacked:
            self._attack_map = _compute_attack_defense_map(self._board)
        self.update()

    def set_pv_arrow(self, slot_num: int, path: list[int] | None) -> None:
        if path and len(path) >= 2:
            self._pv_arrows[int(slot_num)] = list(path)
        else:
            self._pv_arrows.pop(int(slot_num), None)
        self.update()

    def set_hint_arrow(self, path: list[int] | None) -> None:
        self._hint_arrow = list(path) if (path and len(path) >= 2) else None
        self.update()

    def clear_all_arrows(self) -> None:
        self._pv_arrows.clear()
        self._hint_arrow = None
        self.update()

    def has_arrows(self) -> bool:
        return bool(self._pv_arrows or self._hint_arrow)

    def set_game_state(
        self,
        *,
        board: list[int],
        turn: str,
        legal_moves: list[dict[str, Any]],
        last_move: dict[str, Any] | None,
        terminal: bool = False,
        view_ply: int = 0,
        animate: bool = True,
    ) -> None:
        prev_ply = self._view_ply
        prev_board = list(self._board)

        self._board = list(board) if len(board) == 32 else [EMPTY] * 32
        self._turn = turn
        self._legal_moves = list(legal_moves or [])
        self._last_move = dict(last_move) if last_move else None
        self._terminal = bool(terminal)
        self._view_ply = int(view_ply)
        self._selected_sq = None
        self._dragging = False
        self._drag_origin_sq = None
        self._hint_arrow = None

        if self._show_attacked:
            self._attack_map = _compute_attack_defense_map(self._board)
        else:
            self._attack_map = {}

        # Trigger smooth slide animation on single-ply forward move
        self._anim.stop()
        self._anim_piece = EMPTY
        self._anim_path = []
        self._anim_progress = 1.0
        if (
            animate
            and last_move
            and view_ply == prev_ply + 1
            and len(last_move.get("path") or []) >= 2
            and any(prev_board)
        ):
            path = [int(x) for x in last_move["path"]]
            dest_sq = path[-1]
            moved_piece = self._board[dest_sq]
            if moved_piece != EMPTY:
                self._anim_piece = moved_piece
                self._anim_path = path
                self._anim_progress = 0.0
                self._anim.start()

        self.update()

    def _on_anim_tick(self, value: Any) -> None:
        self._anim_progress = float(value)
        self.update()

    def _on_anim_done(self) -> None:
        self._anim_piece = EMPTY
        self._anim_path = []
        self._anim_progress = 1.0
        self.update()

    # ------------------------------------------------------------------
    # Geometry Helpers
    # ------------------------------------------------------------------
    def _board_geometry(self) -> tuple[QRectF, QRectF, float]:
        """Return (outer_frame_rect, inner_8x8_rect, square_size)."""
        w = self.width()
        h = self.height()
        side = max(120, min(w, h) - 8)
        frame_pad = max(8, int(side * 0.028))
        grid_side = ((side - 2 * frame_pad) // 8) * 8
        total_side = grid_side + 2 * frame_pad
        ox = (w - total_side) / 2.0
        oy = (h - total_side) / 2.0
        outer = QRectF(ox, oy, total_side, total_side)
        inner = QRectF(ox + frame_pad, oy + frame_pad, grid_side, grid_side)
        sq_size = grid_side / 8.0
        return outer, inner, sq_size

    def _square_rect(self, sq: int, inner: QRectF, sq_size: float) -> QRectF:
        r, c = index_to_coord(sq)
        if self._flipped:
            r, c = 7 - r, 7 - c
        return QRectF(inner.left() + c * sq_size, inner.top() + r * sq_size, sq_size, sq_size)

    def _square_center(self, sq: int, inner: QRectF, sq_size: float) -> QPointF:
        return self._square_rect(sq, inner, sq_size).center()

    def _pos_to_square(self, pos: QPointF) -> int | None:
        _, inner, sq_size = self._board_geometry()
        if not inner.contains(pos) or sq_size <= 0:
            return None
        vc = int((pos.x() - inner.left()) // sq_size)
        vr = int((pos.y() - inner.top()) // sq_size)
        if not (0 <= vr < 8 and 0 <= vc < 8):
            return None
        r, c = (7 - vr, 7 - vc) if self._flipped else (vr, vc)
        return coord_to_index(r, c)

    def _moves_from(self, start_sq: int) -> list[dict[str, Any]]:
        return [m for m in self._legal_moves if int(m["start"]) == start_sq]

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

    # ------------------------------------------------------------------
    # Painting (HiDPI QPainter)
    # ------------------------------------------------------------------
    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        outer, inner, sq_size = self._board_geometry()
        light_col, dark_col, frame_outer, frame_inner = self._active_colors()

        # 1. Classic 3D beveled frame (Arena 3.5.1 style)
        p.fillRect(outer, frame_outer)
        grad = QLinearGradient(outer.topLeft(), outer.bottomRight())
        grad.setColorAt(0.0, frame_inner.lighter(118))
        grad.setColorAt(0.5, frame_inner)
        grad.setColorAt(1.0, frame_outer)
        p.fillRect(outer.adjusted(2, 2, -2, -2), grad)

        # Outer raised bevel highlight / shadow
        p.setPen(QPen(frame_inner.lighter(145), 1.5))
        p.drawLine(outer.topLeft(), outer.topRight())
        p.drawLine(outer.topLeft(), outer.bottomLeft())
        p.setPen(QPen(frame_outer.darker(140), 1.5))
        p.drawLine(outer.bottomLeft(), outer.bottomRight())
        p.drawLine(outer.topRight(), outer.bottomRight())

        # Inner lowered bevel around 8x8 playing grid
        p.setPen(QPen(frame_outer.darker(135), 1.5))
        p.drawRect(inner.adjusted(-1, -1, 1, 1))

        # 2. Draw 8x8 checkerboard squares
        for vr in range(8):
            for vc in range(8):
                r, c = (7 - vr, 7 - vc) if self._flipped else (vr, vc)
                is_dark = (r + c) % 2 == 1
                rect = QRectF(inner.left() + vc * sq_size, inner.top() + vr * sq_size, sq_size, sq_size)
                p.fillRect(rect, dark_col if is_dark else light_col)

        # 3. Last-move highlight
        if self._last_move and len(self._last_move.get("path") or []) >= 2:
            lm_col = QColor(self._theme.board_last_move)
            lm_col.setAlpha(115)
            path = self._last_move["path"]
            for sq in (int(path[0]), int(path[-1])):
                p.fillRect(self._square_rect(sq, inner, sq_size), lm_col)

        # 4. Attacked / Defended overlay
        if self._show_attacked and self._attack_map:
            for sq, (att, dfd) in self._attack_map.items():
                if not att and not dfd:
                    continue
                if att and dfd:
                    c_ov = QColor(self._theme.attack_yellow)
                elif att:
                    c_ov = QColor(self._theme.attack_red)
                else:
                    c_ov = QColor(self._theme.attack_green)
                c_ov.setAlpha(95)
                rect = self._square_rect(sq, inner, sq_size)
                p.fillRect(rect, c_ov)
                c_ov.setAlpha(210)
                p.setPen(QPen(c_ov, 2.0))
                p.drawRect(rect.adjusted(1.5, 1.5, -1.5, -1.5))

        # 5. Selected square & mandatory-capture hints
        selected_moves: list[dict[str, Any]] = []
        if self._selected_sq is not None:
            sel_col = QColor(self._theme.board_selected)
            sel_col.setAlpha(115)
            sel_rect = self._square_rect(self._selected_sq, inner, sq_size)
            p.fillRect(sel_rect, sel_col)
            p.setPen(QPen(QColor(self._theme.board_selected), 2.2))
            p.drawRect(sel_rect.adjusted(1.5, 1.5, -1.5, -1.5))
            selected_moves = self._moves_from(self._selected_sq)

        # Subtle ring around pieces that have mandatory captures
        if self._legal_moves and any(m.get("is_capture") for m in self._legal_moves):
            cap_starts = {int(m["start"]) for m in self._legal_moves if m.get("is_capture")}
            cap_pen = QPen(QColor(self._theme.board_capture_ring), 2.2)
            cap_pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(cap_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for csq in cap_starts:
                p.drawRect(self._square_rect(csq, inner, sq_size).adjusted(2, 2, -2, -2))

        # 6. Square coordinate numbers (1..32) inside playable dark squares
        if self._show_coords:
            coord_font = QFont("Consolas", max(7, int(sq_size * 0.16)))
            coord_font.setBold(True)
            p.setFont(coord_font)
            coord_col = QColor("#FFF6E0") if dark_col.lightness() < 150 else QColor(self._theme.board_coord)
            coord_col.setAlpha(205)
            p.setPen(coord_col)
            for sq in range(32):
                rect = self._square_rect(sq, inner, sq_size)
                txt_rect = QRectF(rect.left() + 3, rect.top() + 2, sq_size * 0.48, sq_size * 0.30)
                p.drawText(txt_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, str(sq + 1))

        # 7. Legal target dots / capture rings + multi-capture step arrows
        if selected_moves:
            dot_col = QColor(self._theme.board_legal_dot)
            cap_col = QColor(self._theme.board_capture_ring)
            drawn_ends: set[int] = set()
            for mv in selected_moves:
                path = [int(x) for x in mv["path"]]
                end_sq = path[-1]
                is_cap = bool(mv.get("is_capture"))
                if is_cap and len(path) >= 2:
                    self._draw_path_arrow(p, path, cap_col, inner, sq_size, width_scale=0.07, alpha=175)
                if end_sq not in drawn_ends:
                    drawn_ends.add(end_sq)
                    ctr = self._square_center(end_sq, inner, sq_size)
                    if is_cap:
                        p.setPen(QPen(cap_col, max(2.5, sq_size * 0.06)))
                        c_fill = QColor(cap_col)
                        c_fill.setAlpha(55)
                        p.setBrush(c_fill)
                        rad = sq_size * 0.32
                        p.drawEllipse(ctr, rad, rad)
                    else:
                        p.setPen(Qt.PenStyle.NoPen)
                        c_dot = QColor(dot_col)
                        c_dot.setAlpha(185)
                        p.setBrush(c_dot)
                        rad = sq_size * 0.15
                        p.drawEllipse(ctr, rad, rad)

        # Hover highlight while dragging
        if self._dragging and self._hover_sq is not None and selected_moves:
            if any(int(m["end"]) == self._hover_sq for m in selected_moves):
                h_col = QColor(self._theme.board_selected)
                h_col.setAlpha(90)
                p.fillRect(self._square_rect(self._hover_sq, inner, sq_size), h_col)

        # 8. Last-move subtle path arrow
        if self._last_move and len(self._last_move.get("path") or []) >= 2:
            self._draw_path_arrow(
                p,
                [int(x) for x in self._last_move["path"]],
                QColor(self._theme.board_last_move),
                inner,
                sq_size,
                width_scale=0.065,
                alpha=135,
            )

        # 9. Draw pieces (skipping animated destination & actively dragged origin)
        anim_dest = self._anim_path[-1] if (self._anim_piece != EMPTY and self._anim_path) else -1
        for sq, piece in enumerate(self._board):
            if piece == EMPTY:
                continue
            if sq == anim_dest:
                continue
            if self._dragging and sq == self._drag_origin_sq:
                continue
            self._draw_piece(p, piece, self._square_center(sq, inner, sq_size), sq_size)

        # 10. Animated sliding piece
        if self._anim_piece != EMPTY and len(self._anim_path) >= 2:
            pos = self._interpolate_path(self._anim_path, self._anim_progress, inner, sq_size)
            self._draw_piece(p, self._anim_piece, pos, sq_size, lifted=True)

        # 11. Engine 1..4 translucent PV arrows & Hint arrow (drawn above pieces for clarity)
        if self._show_pv_arrows:
            for slot_num in sorted(self._pv_arrows.keys(), reverse=True):
                path = self._pv_arrows[slot_num]
                col = QColor(engine_color(slot_num))
                self._draw_path_arrow(p, path, col, inner, sq_size, width_scale=0.10, alpha=165)
        if self._hint_arrow:
            self._draw_path_arrow(
                p, self._hint_arrow, QColor("#FFD43B"), inner, sq_size, width_scale=0.11, alpha=205
            )

        # 12. Floating dragged piece under cursor
        if self._dragging and self._drag_origin_sq is not None and self._drag_cursor_pos is not None:
            piece = self._board[self._drag_origin_sq]
            if piece != EMPTY:
                self._draw_piece(p, piece, self._drag_cursor_pos, sq_size * 1.07, lifted=True)

    def _interpolate_path(
        self, path: list[int], t: float, inner: QRectF, sq_size: float
    ) -> QPointF:
        segs = len(path) - 1
        if segs <= 0:
            return self._square_center(path[0], inner, sq_size)
        scaled = max(0.0, min(1.0, t)) * segs
        idx = min(segs - 1, int(scaled))
        frac = scaled - idx
        p0 = self._square_center(path[idx], inner, sq_size)
        p1 = self._square_center(path[idx + 1], inner, sq_size)
        return QPointF(p0.x() + (p1.x() - p0.x()) * frac, p0.y() + (p1.y() - p0.y()) * frac)

    def _draw_piece(
        self,
        p: QPainter,
        piece: int,
        center: QPointF,
        sq_size: float,
        *,
        lifted: bool = False,
    ) -> None:
        radius = sq_size * 0.40
        is_black = piece in (BLACK_MAN, BLACK_KING)
        crowned = piece in (BLACK_KING, RED_KING)

        # Soft drop shadow
        shadow_off = sq_size * (0.075 if lifted else 0.045)
        shadow_col = QColor(0, 0, 0, 125 if lifted else 95)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow_col)
        p.drawEllipse(QPointF(center.x() + shadow_off, center.y() + shadow_off), radius * 1.02, radius * 1.02)

        # Base outer rim thickness (3D wooden/lacquer disc edge)
        edge_col = QColor("#0B0B0D") if is_black else QColor("#6B0F0F")
        p.setBrush(edge_col)
        p.drawEllipse(QPointF(center.x(), center.y() + sq_size * 0.025), radius, radius)

        # Radial shaded top surface
        grad = QRadialGradient(
            QPointF(center.x() - radius * 0.30, center.y() - radius * 0.32),
            radius * 1.35,
        )
        if is_black:
            grad.setColorAt(0.0, QColor("#575A63"))
            grad.setColorAt(0.35, QColor("#292B30"))
            grad.setColorAt(0.85, QColor("#141518"))
            grad.setColorAt(1.0, QColor("#090A0C"))
            rim_pen = QPen(QColor("#6E7380"), max(1.1, sq_size * 0.022))
            groove_col = QColor(255, 255, 255, 42)
        else:
            grad.setColorAt(0.0, QColor("#FF7A6B"))
            grad.setColorAt(0.32, QColor("#D92E26"))
            grad.setColorAt(0.82, QColor("#9C1814"))
            grad.setColorAt(1.0, QColor("#6E0D0A"))
            rim_pen = QPen(QColor("#FF9E92"), max(1.1, sq_size * 0.022))
            groove_col = QColor(255, 235, 210, 58)

        p.setBrush(grad)
        p.setPen(rim_pen)
        p.drawEllipse(center, radius, radius)

        # Tactile turned concentric grooves
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(groove_col, max(1.0, sq_size * 0.02)))
        p.drawEllipse(center, radius * 0.74, radius * 0.74)
        p.drawEllipse(center, radius * 0.50, radius * 0.50)

        # Crown emblem for Thai Makhos Kings (ฮอส)
        if crowned:
            gold_main = QColor("#FFD84D")
            gold_edge = QColor("#8F6200")
            # Double golden ring
            p.setPen(QPen(gold_main, max(1.6, sq_size * 0.036)))
            p.drawEllipse(center, radius * 0.84, radius * 0.84)

            # Drawn 5-point royal crown glyph centered on piece
            cw = radius * 0.92
            ch = radius * 0.62
            x0 = center.x() - cw / 2.0
            y0 = center.y() + ch * 0.36
            crown = QPolygonF(
                [
                    QPointF(x0 + cw * 0.10, y0),
                    QPointF(x0 + cw * 0.02, y0 - ch * 0.72),
                    QPointF(x0 + cw * 0.30, y0 - ch * 0.38),
                    QPointF(x0 + cw * 0.50, y0 - ch * 0.92),
                    QPointF(x0 + cw * 0.70, y0 - ch * 0.38),
                    QPointF(x0 + cw * 0.98, y0 - ch * 0.72),
                    QPointF(x0 + cw * 0.90, y0),
                ]
            )
            p.setPen(QPen(gold_edge, max(1.1, sq_size * 0.024)))
            p.setBrush(gold_main)
            p.drawPolygon(crown)

    def _draw_path_arrow(
        self,
        p: QPainter,
        path: list[int],
        color: QColor,
        inner: QRectF,
        sq_size: float,
        *,
        width_scale: float = 0.09,
        alpha: int = 170,
    ) -> None:
        if len(path) < 2:
            return
        col = QColor(color)
        col.setAlpha(alpha)
        stroke_w = max(2.5, sq_size * width_scale)
        pen = QPen(col, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        pts = [self._square_center(sq, inner, sq_size) for sq in path]
        # Draw intermediate segments fully; shorten final segment slightly for arrowhead
        for i in range(len(pts) - 2):
            p.drawLine(pts[i], pts[i + 1])
            # Small waypoint dot on multi-capture bounce squares
            p.setBrush(col)
            p.drawEllipse(pts[i + 1], stroke_w * 0.65, stroke_w * 0.65)
            p.setBrush(Qt.BrushStyle.NoBrush)

        p1, p2 = pts[-2], pts[-1]
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        dist = math.hypot(dx, dy)
        if dist < 2.0:
            return
        ux, uy = dx / dist, dy / dist
        head_len = max(10.0, sq_size * 0.28)
        head_w = max(7.0, sq_size * 0.20)
        shaft_end = QPointF(p2.x() - ux * head_len * 0.65, p2.y() - uy * head_len * 0.65)
        p.drawLine(p1, shaft_end)

        # Arrowhead triangle
        left = QPointF(p2.x() - ux * head_len - uy * head_w * 0.5, p2.y() - uy * head_len + ux * head_w * 0.5)
        right = QPointF(p2.x() - ux * head_len + uy * head_w * 0.5, p2.y() - uy * head_len - ux * head_w * 0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawPolygon(QPolygonF([p2, left, right]))

    # ------------------------------------------------------------------
    # Mouse Interaction (Click-to-Move + Drag-and-Drop + Disambiguation)
    # ------------------------------------------------------------------
    def _try_play_between(self, start_sq: int, end_sq: int, global_pos: QPoint) -> bool:
        matches = [
            m
            for m in self._legal_moves
            if int(m["start"]) == start_sq and int(m["end"]) == end_sq
        ]
        if not matches:
            return False
        if len(matches) == 1:
            self._selected_sq = None
            self.update()
            self.move_requested.emit([int(x) for x in matches[0]["path"]])
            return True

        # Multiple distinct capture paths share start and end square -> native disambiguation popup
        menu = QMenu(self)
        title_act = menu.addAction("Select capture path:")
        title_act.setEnabled(False)
        menu.addSeparator()
        act_map: dict[QAction, list[int]] = {}
        for mv in matches:
            act = menu.addAction(str(mv["notation"]))
            act_map[act] = [int(x) for x in mv["path"]]
        chosen = menu.exec(global_pos)
        if chosen in act_map:
            self._selected_sq = None
            self.update()
            self.move_requested.emit(act_map[chosen])
            return True
        return False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._interactive or self._terminal:
            super().mousePressEvent(event)
            return

        pos = event.position()
        sq = self._pos_to_square(pos)
        if sq is None:
            self._selected_sq = None
            self.update()
            return

        # If a piece is already selected and clicked square is a legal destination -> move!
        if self._selected_sq is not None and sq != self._selected_sq:
            if self._try_play_between(self._selected_sq, sq, event.globalPosition().toPoint()):
                return

        # Select piece if it has legal moves
        moves_here = self._moves_from(sq)
        if moves_here:
            self._selected_sq = sq
            self._drag_origin_sq = sq
            self._drag_press_pos = pos
            self._drag_cursor_pos = pos
            self._dragging = False
            self.update()
        else:
            self._selected_sq = None
            self._drag_origin_sq = None
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        self._hover_sq = self._pos_to_square(pos)
        if (
            self._drag_origin_sq is not None
            and self._drag_press_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
        ):
            if not self._dragging:
                if (pos - self._drag_press_pos).manhattanLength() >= 5:
                    self._dragging = True
            if self._dragging:
                self._drag_cursor_pos = pos
                self.update()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_origin_sq is not None:
            was_dragging = self._dragging
            origin = self._drag_origin_sq
            self._dragging = False
            self._drag_origin_sq = None
            self._drag_press_pos = None
            self._drag_cursor_pos = None
            if was_dragging:
                target = self._pos_to_square(event.position())
                if target is not None and target != origin:
                    self._try_play_between(origin, target, event.globalPosition().toPoint())
            self.update()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.context_menu_requested.emit(event.globalPos())
        event.accept()


class BoardContainerWidget(QWidget):
    """Complete Arena 3.5.1 `BrettPanel` container with Player Bars, Eval Bar, Nav Bar & `BrettPopupMenu`."""

    move_requested = Signal(list)
    action_triggered = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = get_theme("arena_warm")
        self._settings_snapshot: dict[str, Any] = {}
        self._last_game_payload: dict[str, Any] = {}
        self._last_clock_state: dict[str, Any] = {}
        self._last_eval_cp: int | None = None
        self._last_eval_text: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(2)

        self.top_player_bar = PlayerBarWidget("red", self)
        self.bottom_player_bar = PlayerBarWidget("black", self)
        self.top_player_bar.setVisible(False)
        self.bottom_player_bar.setVisible(False)

        center_row = QHBoxLayout()
        center_row.setContentsMargins(0, 0, 0, 0)
        center_row.setSpacing(3)

        self.eval_bar = EvalBarWidget(self)
        self.board = MakhosBoardWidget(self)

        center_row.addWidget(self.eval_bar)
        center_row.addWidget(self.board, 1)

        self.nav_bar = BoardNavBarWidget(self)
        self.nav_bar.setVisible(False)

        root.addWidget(self.top_player_bar)
        root.addLayout(center_row, 1)
        root.addWidget(self.nav_bar)
        root.addWidget(self.bottom_player_bar)

        # Forward signals
        self.board.move_requested.connect(self.move_requested)
        self.board.context_menu_requested.connect(self._show_board_context_menu)
        self.top_player_bar.context_menu_requested.connect(self._show_board_context_menu)
        self.bottom_player_bar.context_menu_requested.connect(self._show_board_context_menu)
        self.nav_bar.nav_action.connect(self.action_triggered)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self._show_board_context_menu(event.globalPos())
        event.accept()

    def apply_settings(self, settings: dict[str, Any], theme: ThemeTokens) -> None:
        self._settings_snapshot = dict(settings)
        self._theme = theme
        self.board.set_theme(theme, settings.get("board_theme", "wood"))
        self.board.set_show_coords(bool(settings.get("show_coords", True)))
        self.board.set_show_pv_arrows(bool(settings.get("show_pv_arrows", True)))
        self.board.set_show_attacked(bool(settings.get("show_attacked_pieces", False)))
        self.eval_bar.set_theme(theme)
        self.eval_bar.setVisible(bool(settings.get("show_eval_bar", True)))
        self.top_player_bar.set_theme(theme)
        self.bottom_player_bar.set_theme(theme)
        show_bars = bool(settings.get("show_player_bars", False))
        self.top_player_bar.setVisible(show_bars)
        self.bottom_player_bar.setVisible(show_bars)
        self.nav_bar.setVisible(bool(settings.get("show_board_nav", False)))
        self.nav_bar.retranslate()

    def set_flipped(self, flipped: bool) -> None:
        self.board.set_flipped(flipped)
        self.eval_bar.set_flipped(flipped)
        self._refresh_player_bars()

    def is_flipped(self) -> bool:
        return self.board.is_flipped()

    def update_from_game(self, payload: dict[str, Any]) -> None:
        self._last_game_payload = payload
        states = payload.get("states") or []
        view_ply = int(payload.get("view_ply", payload.get("ply", 0)))
        if 0 <= view_ply < len(states):
            snap = states[view_ply]
        else:
            snap = payload
        at_tip = view_ply >= int(payload.get("ply", 0))
        terminal = bool(payload.get("terminal", False)) and at_tip
        legal = [] if terminal else list(snap.get("legal_moves") or [])
        self.board.set_game_state(
            board=list(snap.get("board") or []),
            turn=str(snap.get("turn", "black")),
            legal_moves=legal,
            last_move=snap.get("last_move"),
            terminal=terminal,
            view_ply=view_ply,
            animate=True,
        )
        # Update eval bar from recorded move eval if available
        moves = payload.get("moves") or []
        if 1 <= view_ply <= len(moves):
            ev = moves[view_ply - 1].get("eval_cp")
            if ev is not None:
                self.set_eval(int(ev))
        elif view_ply == 0:
            self.set_eval(0, "0.0")
        self._refresh_player_bars()

    def update_clocks(self, clock_state: dict[str, Any]) -> None:
        self._last_clock_state = dict(clock_state)
        self._refresh_player_bars()

    def set_eval(self, eval_black_cp: int | None, score_text: str = "") -> None:
        self._last_eval_cp = eval_black_cp
        self._last_eval_text = score_text
        self.eval_bar.set_eval(eval_black_cp, score_text)
        self._refresh_player_bars()

    def set_pv_arrow(self, slot_num: int, path: list[int] | None) -> None:
        self.board.set_pv_arrow(slot_num, path)

    def set_hint_arrow(self, path: list[int] | None) -> None:
        self.board.set_hint_arrow(path)

    def clear_all_arrows(self) -> None:
        self.board.clear_all_arrows()

    def set_analyzing(self, active: bool) -> None:
        self.nav_bar.set_analyzing(active)

    def set_demo_running(self, active: bool) -> None:
        self.nav_bar.set_demo_running(active)

    def _fmt_ms(self, ms: int) -> str:
        total_sec = max(0, int(ms) // 1000)
        mins, secs = divmod(total_sec, 60)
        hrs, mins = divmod(mins, 60)
        if hrs:
            return f"{hrs}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    def _refresh_player_bars(self) -> None:
        payload = self._last_game_payload
        if not payload:
            return
        states = payload.get("states") or []
        view_ply = int(payload.get("view_ply", payload.get("ply", 0)))
        board = (
            states[view_ply]["board"]
            if 0 <= view_ply < len(states)
            else payload.get("board") or []
        )
        bm = sum(1 for x in board if x == BLACK_MAN)
        bk = sum(1 for x in board if x == BLACK_KING)
        rm = sum(1 for x in board if x == RED_MAN)
        rk = sum(1 for x in board if x == RED_KING)

        b_name = str(payload.get("black_name") or tr("black_side"))
        r_name = str(payload.get("white_name") or tr("red_side"))
        b_clock = self._fmt_ms(int(self._last_clock_state.get("black_ms", 0)))
        r_clock = self._fmt_ms(int(self._last_clock_state.get("red_ms", 0)))
        active = self._last_clock_state.get("active_side")
        ev_txt = (
            self._last_eval_text
            if self._last_eval_text
            else (f"{self._last_eval_cp / 100.0:+.2f}" if self._last_eval_cp is not None else "")
        )

        flipped = self.board.is_flipped()
        top_side = "black" if flipped else "red"
        bot_side = "red" if flipped else "black"
        self.top_player_bar.set_side(top_side)
        self.bottom_player_bar.set_side(bot_side)

        if top_side == "black":
            self.top_player_bar.set_info(
                name=b_name, men=bm, kings=bk, clock_text=b_clock, active=(active == "black"), eval_text=ev_txt
            )
            self.bottom_player_bar.set_info(
                name=r_name, men=rm, kings=rk, clock_text=r_clock, active=(active == "red"), eval_text=""
            )
        else:
            self.top_player_bar.set_info(
                name=r_name, men=rm, kings=rk, clock_text=r_clock, active=(active == "red"), eval_text=""
            )
            self.bottom_player_bar.set_info(
                name=b_name, men=bm, kings=bk, clock_text=b_clock, active=(active == "black"), eval_text=ev_txt
            )

    # ------------------------------------------------------------------
    # Native Right-Click Context Menu (BrettPopupMenu — exact Arena 3.5.1)
    # ------------------------------------------------------------------
    def _show_board_context_menu(self, global_pos: QPoint) -> None:
        s = self._settings_snapshot
        menu = QMenu(self)

        act_attacked = menu.addAction(tr("act_show_attacked"))
        act_attacked.setCheckable(True)
        act_attacked.setChecked(bool(s.get("show_attacked_pieces", False)))
        act_attacked.triggered.connect(
            lambda checked: self.action_triggered.emit("toggle_setting", ("show_attacked_pieces", checked))
        )

        act_del_arrows = menu.addAction(tr("ctx_delete_arrows"))
        act_del_arrows.setEnabled(self.board.has_arrows())
        act_del_arrows.triggered.connect(self.clear_all_arrows)

        menu.addAction(tr("act_appearance"), lambda: self.action_triggered.emit("open_appearance", 0))
        menu.addAction(tr("act_setup_pos"), lambda: self.action_triggered.emit("setup_position", None))
        menu.addAction(tr("act_game_data"), lambda: self.action_triggered.emit("open_game_data", None))
        menu.addAction(tr("act_eng_manage"), lambda: self.action_triggered.emit("open_engine_manager", 0))
        menu.addAction(tr("act_new_game"), lambda: self.action_triggered.emit("new_game", None))
        menu.addAction(tr("act_copy_temp"), lambda: self.action_triggered.emit("copy_to_temp", None))
        menu.addAction(tr("act_levels_adjust"), lambda: self.action_triggered.emit("open_levels", None))

        menu.addSeparator()
        menu.addAction(tr("act_replay_fwd"), lambda: self.action_triggered.emit("replay_forward", None))
        menu.addAction(tr("act_replay_back"), lambda: self.action_triggered.emit("replay_backward", None))

        menu.addSeparator()
        pos_group = QActionGroup(menu)
        pos_group.setExclusive(True)
        cur_side = str(s.get("board_side", "left")).lower()
        act_left = menu.addAction(tr("ctx_pos_left"))
        act_left.setCheckable(True)
        act_left.setChecked(cur_side == "left")
        pos_group.addAction(act_left)
        act_left.triggered.connect(
            lambda: self.action_triggered.emit("toggle_setting", ("board_side", "left"))
        )

        act_right = menu.addAction(tr("ctx_pos_right"))
        act_right.setCheckable(True)
        act_right.setChecked(cur_side == "right")
        pos_group.addAction(act_right)
        act_right.triggered.connect(
            lambda: self.action_triggered.emit("toggle_setting", ("board_side", "right"))
        )

        menu.addSeparator()
        toggles = [
            ("act_show_toolbar", "show_toolbar", True),
            ("act_show_clocks", "show_clocks", True),
            ("act_show_movelist", "show_movelist", True),
            ("act_show_player_bars", "show_player_bars", False),
            ("act_show_board_nav", "show_board_nav", False),
            ("act_show_analysis", "show_analysis", True),
        ]
        for label_key, setting_key, default_val in toggles:
            act = menu.addAction(tr(label_key))
            act.setCheckable(True)
            act.setChecked(bool(s.get(setting_key, default_val)))
            act.triggered.connect(
                lambda checked, k=setting_key: self.action_triggered.emit("toggle_setting", (k, checked))
            )

        menu.exec(global_pos)
