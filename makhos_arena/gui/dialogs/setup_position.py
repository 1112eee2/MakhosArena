"""Arena 3.5.1 Set-up a Position / Interactive Thai Makhos Board Editor (Ctrl+B)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QMouseEvent, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    EMPTY,
    RED,
    RED_KING,
    RED_MAN,
    State,
    coord_to_index,
    format_position,
    index_to_coord,
    initial_state,
    legal_moves,
)
from ...pdn import parse_pdn_fen
from ..board_widget import BOARD_PALETTES
from ..i18n import bi, tr
from ..theme import get_theme


def _opposite_piece(piece: int) -> int:
    return {
        BLACK_MAN: RED_MAN,
        RED_MAN: BLACK_MAN,
        BLACK_KING: RED_KING,
        RED_KING: BLACK_KING,
        EMPTY: EMPTY,
    }.get(piece, EMPTY)


def paint_makhos_piece(painter: QPainter, rect: QRectF, piece: int) -> None:
    """Draw a crisp Thai Makhos disc (Man) or crowned disc (King) inside ``rect``."""
    if piece == EMPTY:
        return
    is_black = piece in (BLACK_MAN, BLACK_KING)
    is_k = piece in (BLACK_KING, RED_KING)
    pad = rect.width() * 0.16
    disc = rect.adjusted(pad, pad, -pad, -pad).translated(rect.width() * 0.02, rect.height() * 0.03)

    # Subtle drop shadow
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 75))
    painter.drawEllipse(disc.translated(1.5, 2.0))

    fill = QColor("#1F2329") if is_black else QColor("#B92B27")
    rim = QColor("#545B66") if is_black else QColor("#F07167")
    inner_ring = QColor("#3A404A") if is_black else QColor("#8F1D19")

    painter.setBrush(QBrush(fill))
    painter.setPen(QPen(rim, max(1.5, rect.width() * 0.045)))
    painter.drawEllipse(disc)

    inset = disc.width() * 0.17
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(inner_ring, max(1.0, rect.width() * 0.03)))
    painter.drawEllipse(disc.adjusted(inset, inset, -inset, -inset))

    if is_k:
        # Gold Thai crown emblem
        cx = disc.center().x()
        cy = disc.center().y()
        w = disc.width() * 0.44
        h = disc.height() * 0.34
        pts = QPolygonF(
            [
                QPointF(cx - w * 0.5, cy + h * 0.45),
                QPointF(cx - w * 0.55, cy - h * 0.25),
                QPointF(cx - w * 0.20, cy + h * 0.05),
                QPointF(cx, cy - h * 0.52),
                QPointF(cx + w * 0.20, cy + h * 0.05),
                QPointF(cx + w * 0.55, cy - h * 0.25),
                QPointF(cx + w * 0.5, cy + h * 0.45),
            ]
        )
        painter.setBrush(QColor("#F4C430"))
        painter.setPen(QPen(QColor("#5C3D00"), 1.0))
        painter.drawPolygon(pts)


class _BoardEditorCanvas(QWidget):
    """Interactive QPainter 8x8 Thai Makhos board editor widget."""

    board_changed = Signal()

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
        self.board: list[int] = [EMPTY] * 32
        self.selected_tool: int = BLACK_MAN
        self.setMinimumSize(304, 304)
        self.setMouseTracking(True)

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

    def _board_rect(self) -> QRectF:
        side = min(self.width(), self.height()) - 8
        side = max(160, side)
        x = (self.width() - side) / 2.0
        y = (self.height() - side) / 2.0
        return QRectF(x, y, side, side)

    def _square_at(self, pos: QPointF) -> int | None:
        rect = self._board_rect()
        if not rect.contains(pos):
            return None
        sq_sz = rect.width() / 8.0
        col = int((pos.x() - rect.left()) // sq_sz)
        row = int((pos.y() - rect.top()) // sq_sz)
        return coord_to_index(row, col)

    def _apply_at_event(self, event: QMouseEvent) -> None:
        sq = self._square_at(event.position())
        if sq is None:
            return
        mods = event.modifiers()
        btn = event.button()
        buttons = event.buttons()
        if mods & Qt.KeyboardModifier.ShiftModifier:
            new_piece = EMPTY
        elif btn == Qt.MouseButton.RightButton or (buttons & Qt.MouseButton.RightButton):
            new_piece = _opposite_piece(self.selected_tool) if self.selected_tool != EMPTY else EMPTY
        else:
            new_piece = self.selected_tool

        if self.board[sq] != new_piece:
            self.board[sq] = new_piece
            self.update()
            self.board_changed.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._apply_at_event(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & (Qt.MouseButton.LeftButton | Qt.MouseButton.RightButton):
            self._apply_at_event(event)
        super().mouseMoveEvent(event)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self._board_rect()

        light_c, dark_c, frame_outer, frame_inner = self._active_colors()

        # Frame
        painter.fillRect(rect.adjusted(-3, -3, 3, 3), frame_outer)
        painter.fillRect(rect.adjusted(-1, -1, 1, 1), frame_inner)

        sq_sz = rect.width() / 8.0
        coord_font = QFont("Consolas", max(6, int(sq_sz * 0.18)))
        painter.setFont(coord_font)

        coord_c = QColor("#FFF6E2")

        for r in range(8):
            for c in range(8):
                cell = QRectF(rect.left() + c * sq_sz, rect.top() + r * sq_sz, sq_sz, sq_sz)
                sq = coord_to_index(r, c)
                painter.fillRect(cell, light_c if sq is None else dark_c)
                if sq is not None:
                    painter.setPen(coord_c)
                    painter.drawText(
                        cell.adjusted(2, 1, -2, -1),
                        Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                        str(sq + 1),
                    )
                    piece = self.board[sq]
                    if piece != EMPTY:
                        paint_makhos_piece(painter, cell, piece)
        painter.end()


class SetupPositionDialog(QDialog):
    """Arena 3.5.1 Set-up a Position interactive Thai Makhos board editor (Ctrl+B)."""

    def __init__(self, controller: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        settings = self.controller.get_settings()

        self.setWindowTitle(tr("dlg_setup_pos"))
        self.resize(560, 460)
        self.setMinimumSize(510, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        main_row = QHBoxLayout()
        main_row.setSpacing(8)

        # Left: Interactive 8x8 Board Editor
        self.canvas = _BoardEditorCanvas(settings.theme, self, board_theme=settings.board_theme)
        self.canvas.board_changed.connect(self._on_board_changed)
        main_row.addWidget(self.canvas, 1)

        # Right: Palette + State Controls + Board Transforms
        side_col = QVBoxLayout()
        side_col.setSpacing(6)

        pal_box = QGroupBox(bi("Piece Palette", "เลือกตัวหมาก"), self)
        pal_lay = QVBoxLayout(pal_box)
        pal_lay.setSpacing(4)
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        tools = [
            (bi("Black Man (1st)", "เบี้ยดำ (เดินก่อน)"), BLACK_MAN),
            (bi("Black King", "ฮอสดำ"), BLACK_KING),
            (bi("Red Man (2nd)", "เบี้ยแดง (เดินหลัง)"), RED_MAN),
            (bi("Red King", "ฮอสแดง"), RED_KING),
            (bi("Eraser (Clear)", "ยางลบ (ลบหมาก)"), EMPTY),
        ]
        for label, piece_val in tools:
            btn = QPushButton(label, pal_box)
            btn.setCheckable(True)
            self._tool_group.addButton(btn, piece_val)
            pal_lay.addWidget(btn)
        self._tool_group.button(BLACK_MAN).setChecked(True)
        self._tool_group.idClicked.connect(self._on_tool_selected)

        hint = QLabel(
            bi("L-Click: place | R-Click: opposite | Shift+Click: clear", "คลิกซ้าย: วาง | คลิกขวา: สีตรงข้าม | Shift+คลิก: ลบ"),
            pal_box,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 8pt;")
        pal_lay.addWidget(hint)
        side_col.addWidget(pal_box)

        # Live counter & Side to Move
        state_box = QGroupBox(bi("Position Info", "สถานะตำแหน่ง"), self)
        state_lay = QVBoxLayout(state_box)
        state_lay.setSpacing(4)

        self.lbl_counts = QLabel("", state_box)
        state_lay.addWidget(self.lbl_counts)

        turn_row = QHBoxLayout()
        turn_row.addWidget(QLabel(bi("To Move:", "ตาเดิน:"), state_box))
        self.rb_black = QRadioButton(bi("Black", "ดำ"), state_box)
        self.rb_red = QRadioButton(bi("Red", "แดง"), state_box)
        self.rb_black.setChecked(True)
        self.rb_black.toggled.connect(self._sync_fen_and_validation)
        turn_row.addWidget(self.rb_black)
        turn_row.addWidget(self.rb_red)
        state_lay.addLayout(turn_row)

        rev_row = QHBoxLayout()
        rev_row.addWidget(QLabel(bi("Reversible plies:", "ตาเดินไม่กิน/เข้าฮอส:"), state_box))
        self.sp_rev = QSpinBox(state_box)
        self.sp_rev.setRange(0, 200)
        self.sp_rev.valueChanged.connect(self._sync_fen_and_validation)
        rev_row.addWidget(self.sp_rev)
        state_lay.addLayout(rev_row)
        side_col.addWidget(state_box)

        # Board quick transforms
        edit_box = QGroupBox(bi("Transform", "จัดกระดาน"), self)
        edit_lay = QVBoxLayout(edit_box)
        edit_lay.setSpacing(3)

        r1 = QHBoxLayout()
        b_clear = QPushButton(bi("Clear Board", "ล้างกระดาน"), edit_box)
        b_clear.clicked.connect(self._clear_board)
        b_init = QPushButton(bi("Initial Position", "ตำแหน่งเริ่มต้น"), edit_box)
        b_init.clicked.connect(self._reset_initial)
        r1.addWidget(b_clear)
        r1.addWidget(b_init)
        edit_lay.addLayout(r1)

        r2 = QHBoxLayout()
        b_mh = QPushButton(bi("Mirror H", "พลิกแนวนอน"), edit_box)
        b_mh.clicked.connect(self._mirror_horizontal)
        b_mv = QPushButton(bi("Mirror V", "พลิกแนวตั้ง"), edit_box)
        b_mv.clicked.connect(self._mirror_vertical)
        r2.addWidget(b_mh)
        r2.addWidget(b_mv)
        edit_lay.addLayout(r2)

        b_sw = QPushButton(bi("Switch Colors", "สลับสีหมาก"), edit_box)
        b_sw.clicked.connect(self._switch_colors)
        edit_lay.addWidget(b_sw)

        side_col.addWidget(edit_box)
        side_col.addStretch(1)
        main_row.addLayout(side_col)
        root.addLayout(main_row, 1)

        # FEN row
        fen_row = QHBoxLayout()
        fen_row.addWidget(QLabel("FEN:", self))
        self.ed_fen = QLineEdit(self)
        self.btn_load_fen = QPushButton(bi("Load FEN", "โหลด FEN"), self)
        self.btn_load_fen.clicked.connect(self._load_fen_text)
        self.btn_copy_fen = QPushButton(bi("Copy FEN", "คัดลอก FEN"), self)
        self.btn_copy_fen.clicked.connect(self._copy_fen)
        fen_row.addWidget(self.ed_fen, 1)
        fen_row.addWidget(self.btn_load_fen)
        fen_row.addWidget(self.btn_copy_fen)
        root.addLayout(fen_row)

        # Validation + OK/Cancel
        bottom_row = QHBoxLayout()
        self.lbl_valid = QLabel("", self)
        bottom_row.addWidget(self.lbl_valid, 1)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        self._btn_ok = btns.button(QDialogButtonBox.StandardButton.Ok)
        self._btn_ok.setText(tr("btn_ok"))
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("btn_cancel"))
        btns.accepted.connect(self._on_ok)
        btns.rejected.connect(self.reject)
        bottom_row.addWidget(btns)
        root.addLayout(bottom_row)

        # Load current session viewed state
        st = self.controller.session.viewed_state
        self.canvas.board = list(st.board)
        self.rb_black.setChecked(st.turn == BLACK)
        self.rb_red.setChecked(st.turn == RED)
        self.sp_rev.setValue(int(st.reversible_plies))
        self.canvas.update()
        self._sync_fen_and_validation()

    # ------------------------------------------------------------------
    # Handlers & Transforms
    # ------------------------------------------------------------------
    def _on_tool_selected(self, piece_id: int) -> None:
        self.canvas.selected_tool = int(piece_id)

    def _on_board_changed(self) -> None:
        self._sync_fen_and_validation()

    def _current_turn(self) -> int:
        return BLACK if self.rb_black.isChecked() else RED

    def _validate_state(self) -> tuple[State | None, str]:
        has_black = any(p in (BLACK_MAN, BLACK_KING) for p in self.canvas.board)
        has_red = any(p in (RED_MAN, RED_KING) for p in self.canvas.board)
        if not has_black or not has_red:
            return None, bi(
                "Both Black and Red must have at least 1 piece.",
                "ทั้งฝ่ายดำและฝ่ายแดงต้องมีหมากอย่างน้อยฝั่งละ 1 ตัว",
            )
        try:
            st = State(
                board=tuple(self.canvas.board),
                turn=self._current_turn(),
                reversible_plies=int(self.sp_rev.value()),
                ply=0,
            )
        except ValueError as exc:
            return None, str(exc)
        if not legal_moves(st):
            return None, bi(
                "Side to move has no legal moves.",
                "ฝ่ายที่ต้องเดินไม่มีตาเดินที่ถูกกติกา",
            )
        return st, ""

    def _sync_fen_and_validation(self) -> None:
        bm = sum(1 for p in self.canvas.board if p == BLACK_MAN)
        bk = sum(1 for p in self.canvas.board if p == BLACK_KING)
        rm = sum(1 for p in self.canvas.board if p == RED_MAN)
        rk = sum(1 for p in self.canvas.board if p == RED_KING)
        self.lbl_counts.setText(
            bi(
                f"Black: {bm}M / {bk}K   |   Red: {rm}M / {rk}K",
                f"ดำ: เบี้ย {bm} / ฮอส {bk}   |   แดง: เบี้ย {rm} / ฮอส {rk}",
            )
        )
        st, err = self._validate_state()
        if st is not None:
            self.ed_fen.setText(format_position(st))
            self.lbl_valid.setText(bi("Valid Thai Makhos position", "ตำแหน่งถูกต้องตามกติกา"))
            self.lbl_valid.setStyleSheet("color: #1B7A2F; font-weight: 600;")
            self._btn_ok.setEnabled(True)
        else:
            self.lbl_valid.setText(f"Invalid: {err}")
            self.lbl_valid.setStyleSheet("color: #C02626; font-weight: 600;")
            self._btn_ok.setEnabled(False)

    def _clear_board(self) -> None:
        self.canvas.board = [EMPTY] * 32
        self.canvas.update()
        self._sync_fen_and_validation()

    def _reset_initial(self) -> None:
        st = initial_state()
        self.canvas.board = list(st.board)
        self.rb_black.setChecked(True)
        self.sp_rev.setValue(0)
        self.canvas.update()
        self._sync_fen_and_validation()

    def _mirror_horizontal(self) -> None:
        # Reverse left-right within each row (note: row parity shifts dark squares by 1;
        # mirror across vertical axis on playable dark squares by reversing row offsets 0..3)
        new_b = [EMPTY] * 32
        for r in range(8):
            for offset in range(4):
                src = r * 4 + offset
                dst = r * 4 + (3 - offset)
                new_b[dst] = self.canvas.board[src]
        self.canvas.board = new_b
        self.canvas.update()
        self._sync_fen_and_validation()

    def _mirror_vertical(self) -> None:
        # Rotate / mirror rows top <-> bottom while keeping dark square parity
        new_b = [EMPTY] * 32
        for sq, piece in enumerate(self.canvas.board):
            if piece == EMPTY:
                continue
            r, c = index_to_coord(sq)
            nr = 7 - r
            nc = 7 - c
            dst = coord_to_index(nr, nc)
            if dst is not None:
                if piece == BLACK_MAN and nr == 0:
                    piece = BLACK_KING
                elif piece == RED_MAN and nr == 7:
                    piece = RED_KING
                new_b[dst] = piece
        self.canvas.board = new_b
        self.canvas.update()
        self._sync_fen_and_validation()

    def _switch_colors(self) -> None:
        # Rotate 180 degrees AND swap Black <-> Red so promotion rows remain legal
        new_b = [EMPTY] * 32
        for sq, piece in enumerate(self.canvas.board):
            if piece == EMPTY:
                continue
            r, c = index_to_coord(sq)
            dst = coord_to_index(7 - r, 7 - c)
            if dst is not None:
                new_b[dst] = _opposite_piece(piece)
        self.canvas.board = new_b
        if self.rb_black.isChecked():
            self.rb_red.setChecked(True)
        else:
            self.rb_black.setChecked(True)
        self.canvas.update()
        self._sync_fen_and_validation()

    def _load_fen_text(self) -> None:
        text = self.ed_fen.text().strip()
        if not text:
            return
        try:
            st = parse_pdn_fen(text, reversible_plies=int(self.sp_rev.value()))
            self.canvas.board = list(st.board)
            self.rb_black.setChecked(st.turn == BLACK)
            self.rb_red.setChecked(st.turn == RED)
            self.sp_rev.setValue(int(st.reversible_plies))
            self.canvas.update()
            self._sync_fen_and_validation()
        except Exception as exc:
            QMessageBox.warning(self, bi("Invalid FEN", "FEN ไม่ถูกต้อง"), str(exc))

    def _copy_fen(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.ed_fen.text().strip())

    def _on_ok(self) -> None:
        st, err = self._validate_state()
        if st is None:
            QMessageBox.warning(
                self,
                bi("Invalid Position", "ตำแหน่งไม่ถูกต้อง"),
                err,
            )
            return
        turn_str = "black" if st.turn == BLACK else "red"
        self.controller.set_position_board(
            list(st.board),
            turn=turn_str,
            reversible_plies=st.reversible_plies,
        )
        self.accept()
