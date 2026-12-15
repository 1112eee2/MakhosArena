"""Arena 3.5.1 Desktop Theme System for MakhosArena (PySide6 Qt6).

Provides three high-craft native Windows desktop themes:
- ``arena_warm``: Classic Arena 3.5.1 BirchTauari warm workspace (#FDE7BE),
  warm teak/walnut wood squares (#F4CA94 / #A45E1E), crisp black LCD clocks
  with high-contrast lime (#39FF14) digital digits.
- ``arena_blue``: Classic Arena 3.5.1 Blue workspace (#C6D7E3), slate-grey
  tournament squares (#CCCCCC / #666666), crisp dark LCD clocks.
- ``obsidian``: Modern dark studio workstation (#181A1F), warm walnut board,
  burnished-brass (#C89B3C) accents.

Also exports the Arena 3.5.1 Engine 1..8 arrow & header tint color palette.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile

ENGINE_COLORS: tuple[str, ...] = (
    "#00FFFF",  # Engine 1 — Cyan
    "#8997F3",  # Engine 2 — Periwinkle
    "#5353A8",  # Engine 3 — Indigo
    "#FF8080",  # Engine 4 — Coral
    "#B0B0FF",  # Engine 5 — Soft Lavender
    "#B5FBC1",  # Engine 6 — Mint
    "#919100",  # Engine 7 — Olive
    "#C0C0C0",  # Engine 8 — Silver
)

THEME_ALIASES: dict[str, str] = {
    "arena_warm": "arena_warm",
    "birch": "arena_warm",
    "warm": "arena_warm",
    "light": "arena_warm",
    "arena_blue": "arena_blue",
    "blue": "arena_blue",
    "classic_blue": "arena_blue",
    "obsidian": "obsidian",
    "dark": "obsidian",
}


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Color and geometry tokens for one native desktop theme."""

    name: str
    display_name: str
    is_dark: bool

    # Workspace chrome & surfaces
    workspace_bg: str
    panel_bg: str
    panel_alt_bg: str
    input_bg: str
    menubar_bg: str
    toolbar_bg: str
    statusbar_bg: str
    header_bg: str
    tab_bg: str
    tab_active_bg: str

    # Borders & classic desktop bevels
    border: str
    border_strong: str
    bevel_light: str
    bevel_dark: str
    splitter_bg: str
    splitter_hover: str

    # Typography & semantic ink
    ink: str
    ink_muted: str
    ink_disabled: str
    accent: str
    accent_hover: str
    accent_ink: str
    selection_bg: str
    selection_ink: str
    move_highlight_bg: str
    move_highlight_ink: str
    pv_alt_row_bg: str

    # Semantic eval / WDL
    eval_good: str
    eval_bad: str
    eval_won: str
    eval_draw: str

    # Board & pieces
    board_light: str
    board_dark: str
    board_frame_outer: str
    board_frame_inner: str
    board_coord: str
    board_last_move: str
    board_selected: str
    board_legal_dot: str
    board_capture_ring: str
    attack_red: str
    attack_yellow: str
    attack_green: str

    # LCD Digital Clocks (Arena 3.5.1 authentic style)
    clock_bg: str
    clock_border: str
    clock_active_fg: str
    clock_inactive_fg: str
    clock_low_fg: str
    clock_active_banner_bg: str
    clock_inactive_banner_bg: str
    clock_banner_fg: str

    # Eval bar & Permanent Eval Graph
    eval_bar_black: str
    eval_bar_red: str
    eval_graph_bg: str
    eval_graph_zero: str
    eval_graph_black: str
    eval_graph_red: str

    # Typography families
    ui_font: str = "Segoe UI, Leelawadee UI, Noto Sans Thai, Tahoma, sans-serif"
    mono_font: str = "Consolas, Cascadia Mono, Courier New, monospace"


THEMES: dict[str, ThemeTokens] = {
    "arena_warm": ThemeTokens(
        name="arena_warm",
        display_name="Arena Classic Warm (BirchTauari)",
        is_dark=False,
        workspace_bg="#FDE7BE",
        panel_bg="#F7DFB0",
        panel_alt_bg="#FFF6E2",
        input_bg="#FFFFFF",
        menubar_bg="#F3D8A4",
        toolbar_bg="#F6DDA9",
        statusbar_bg="#EED097",
        header_bg="#E8C688",
        tab_bg="#EDD09B",
        tab_active_bg="#FFF6E2",
        border="#9E7E4E",
        border_strong="#5C4422",
        bevel_light="#FFF8E8",
        bevel_dark="#8A6A3B",
        splitter_bg="#DFC086",
        splitter_hover="#C69C53",
        ink="#1C140A",
        ink_muted="#5C4830",
        ink_disabled="#9C876A",
        accent="#8B4F14",
        accent_hover="#A6611C",
        accent_ink="#FFFFFF",
        selection_bg="#D28E2D",
        selection_ink="#FFFFFF",
        move_highlight_bg="#FFFF99",
        move_highlight_ink="#141008",
        pv_alt_row_bg="#F5E9CE",
        eval_good="#1B7A2F",
        eval_bad="#C02626",
        eval_won="#1557B0",
        eval_draw="#7A6238",
        board_light="#F4CA94",
        board_dark="#A45E1E",
        board_frame_outer="#4A2B11",
        board_frame_inner="#7B491E",
        board_coord="#3C220B",
        board_last_move="#F6D54A",
        board_selected="#38B6FF",
        board_legal_dot="#1D7F3C",
        board_capture_ring="#E03131",
        attack_red="#E03131",
        attack_yellow="#F5C400",
        attack_green="#2B9348",
        clock_bg="#0A0C0A",
        clock_border="#3E3222",
        clock_active_fg="#39FF14",
        clock_inactive_fg="#6C8C68",
        clock_low_fg="#FF3B30",
        clock_active_banner_bg="#D8A756",
        clock_inactive_banner_bg="#E7C991",
        clock_banner_fg="#1C140A",
        eval_bar_black="#23201D",
        eval_bar_red="#B83227",
        eval_graph_bg="#FFFDF5",
        eval_graph_zero="#8A6A3B",
        eval_graph_black="#2B2520",
        eval_graph_red="#C0392B",
    ),
    "arena_blue": ThemeTokens(
        name="arena_blue",
        display_name="Arena Classic Blue",
        is_dark=False,
        workspace_bg="#C6D7E3",
        panel_bg="#D4E2EC",
        panel_alt_bg="#F2F6FA",
        input_bg="#FFFFFF",
        menubar_bg="#BBD0DF",
        toolbar_bg="#C3D6E4",
        statusbar_bg="#B5CAD9",
        header_bg="#AEC6D8",
        tab_bg="#BDD1DF",
        tab_active_bg="#F2F6FA",
        border="#7A92A6",
        border_strong="#3D5266",
        bevel_light="#F4F9FC",
        bevel_dark="#637C91",
        splitter_bg="#A6BECF",
        splitter_hover="#7B9EB8",
        ink="#101A24",
        ink_muted="#43586B",
        ink_disabled="#8296A8",
        accent="#20578A",
        accent_hover="#2A6CA8",
        accent_ink="#FFFFFF",
        selection_bg="#2B6CA3",
        selection_ink="#FFFFFF",
        move_highlight_bg="#FFFFB0",
        move_highlight_ink="#101A24",
        pv_alt_row_bg="#E5EEF4",
        eval_good="#1A7A3A",
        eval_bad="#C02828",
        eval_won="#1450A3",
        eval_draw="#4F6578",
        board_light="#CCCCCC",
        board_dark="#666666",
        board_frame_outer="#2B3945",
        board_frame_inner="#4A6073",
        board_coord="#1F2B36",
        board_last_move="#F2D04B",
        board_selected="#1E90FF",
        board_legal_dot="#1D7F3C",
        board_capture_ring="#DC2626",
        attack_red="#DC2626",
        attack_yellow="#EAB308",
        attack_green="#16A34A",
        clock_bg="#0B0E11",
        clock_border="#3B4D5E",
        clock_active_fg="#39FF14",
        clock_inactive_fg="#678273",
        clock_low_fg="#FF453A",
        clock_active_banner_bg="#8FB3CE",
        clock_inactive_banner_bg="#B8CDDC",
        clock_banner_fg="#101A24",
        eval_bar_black="#20262E",
        eval_bar_red="#B83227",
        eval_graph_bg="#F8FBFD",
        eval_graph_zero="#6B8296",
        eval_graph_black="#1E293B",
        eval_graph_red="#C0392B",
    ),
    "obsidian": ThemeTokens(
        name="obsidian",
        display_name="Obsidian Dark Studio",
        is_dark=True,
        workspace_bg="#181A1F",
        panel_bg="#20232A",
        panel_alt_bg="#1B1D23",
        input_bg="#13151A",
        menubar_bg="#1D2026",
        toolbar_bg="#22252D",
        statusbar_bg="#15171C",
        header_bg="#282C35",
        tab_bg="#1F2229",
        tab_active_bg="#2A2E38",
        border="#353A46",
        border_strong="#4E5566",
        bevel_light="#3B404D",
        bevel_dark="#0E1014",
        splitter_bg="#2B2F3A",
        splitter_hover="#C89B3C",
        ink="#ECE8E1",
        ink_muted="#9BA1AE",
        ink_disabled="#616775",
        accent="#C89B3C",
        accent_hover="#D9AD4E",
        accent_ink="#141310",
        selection_bg="#3A475C",
        selection_ink="#F4F6FA",
        move_highlight_bg="#4E4223",
        move_highlight_ink="#FFEAA0",
        pv_alt_row_bg="#232730",
        eval_good="#4CC37A",
        eval_bad="#E06055",
        eval_won="#5CA8FF",
        eval_draw="#9BA1AE",
        board_light="#DECAA9",
        board_dark="#7A5230",
        board_frame_outer="#110E0B",
        board_frame_inner="#4E341D",
        board_coord="#EBDAC0",
        board_last_move="#D9A83E",
        board_selected="#4DA8FF",
        board_legal_dot="#4CC37A",
        board_capture_ring="#F05252",
        attack_red="#EF4444",
        attack_yellow="#FACC15",
        attack_green="#22C55E",
        clock_bg="#0A0B0E",
        clock_border="#3E4352",
        clock_active_fg="#39FF14",
        clock_inactive_fg="#5D725B",
        clock_low_fg="#FF4D4F",
        clock_active_banner_bg="#333946",
        clock_inactive_banner_bg="#232730",
        clock_banner_fg="#ECE8E1",
        eval_bar_black="#262930",
        eval_bar_red="#B83B32",
        eval_graph_bg="#14161B",
        eval_graph_zero="#4D5466",
        eval_graph_black="#D4CFC4",
        eval_graph_red="#D9534F",
    ),
}


def resolve_theme_name(name: str | None) -> str:
    """Resolve theme name or legacy alias ('dark'/'light') to canonical Arena theme key."""
    key = str(name or "arena_warm").strip().lower()
    return THEME_ALIASES.get(key, "arena_warm")


def get_theme(name: str | None = None) -> ThemeTokens:
    """Return ``ThemeTokens`` for the requested theme."""
    return THEMES[resolve_theme_name(name)]


def engine_color(slot_index: int) -> str:
    """Return the Arena 3.5.1 arrow/header tint hex color for Engine 1..8 (1-based or 0-based safe)."""
    idx = max(0, int(slot_index) - 1) if slot_index >= 1 else 0
    return ENGINE_COLORS[idx % len(ENGINE_COLORS)]


def _ensure_theme_icons(t: ThemeTokens) -> tuple[str, str, str]:
    """Generate crisp cached vector SVGs for combo/spinbox arrows and checkbox ticks."""
    icon_dir = Path(tempfile.gettempdir()) / "makhos_arena_qss_icons" / t.name
    icon_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "arrow_down.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10">'
            f'<path d="M2 3.2 L5 6.8 L8 3.2 Z" fill="{t.ink}"/></svg>'
        ),
        "arrow_up.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10">'
            f'<path d="M2 6.8 L5 3.2 L8 6.8 Z" fill="{t.ink}"/></svg>'
        ),
        "check.svg": (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
            f'<path d="M2.2 6.2 L4.8 8.9 L9.8 3.1" fill="none" stroke="{t.accent_ink}" '
            f'stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
    }
    paths: list[str] = []
    for fname, svg in specs.items():
        p = icon_dir / fname
        if not p.is_file() or p.read_text(encoding="utf-8") != svg:
            p.write_text(svg, encoding="utf-8")
        paths.append(p.as_posix())
    return paths[0], paths[1], paths[2]


def build_stylesheet(theme_name: str | None = None) -> str:
    """Build a crisp native Windows desktop Qt6 QSS stylesheet matching Arena 3.5.1 density."""
    t = get_theme(theme_name)
    arrow_down_url, arrow_up_url, check_url = _ensure_theme_icons(t)
    return f"""
/* === MakhosArena Native Desktop QSS ({t.name}) === */
QWidget {{
    background-color: {t.workspace_bg};
    color: {t.ink};
    font-family: {t.ui_font};
    font-size: 9pt;
}}

QMainWindow {{
    background-color: {t.workspace_bg};
}}

QDialog {{
    background-color: {t.panel_bg};
}}

/* Native Menu Bar */
QMenuBar {{
    background-color: {t.menubar_bg};
    color: {t.ink};
    border-bottom: 1px solid {t.border};
    padding: 1px 2px;
    spacing: 2px;
}}
QMenuBar::item {{
    background: transparent;
    padding: 3px 8px;
}}
QMenuBar::item:selected {{
    background-color: {t.selection_bg};
    color: {t.selection_ink};
}}
QMenuBar::item:pressed {{
    background-color: {t.accent};
    color: {t.accent_ink};
}}

/* Native Right-Click & Dropdown Menus */
QMenu {{
    background-color: {t.panel_alt_bg};
    color: {t.ink};
    border: 1px solid {t.border_strong};
    padding: 3px 0px;
}}
QMenu::item {{
    padding: 4px 26px 4px 24px;
    background: transparent;
}}
QMenu::item:selected {{
    background-color: {t.selection_bg};
    color: {t.selection_ink};
}}
QMenu::item:disabled {{
    color: {t.ink_disabled};
}}
QMenu::separator {{
    height: 1px;
    background: {t.border};
    margin: 3px 6px;
}}
QMenu::indicator {{
    width: 14px;
    height: 14px;
    left: 5px;
}}

/* Compact 27px Arena Toolbar */
QToolBar {{
    background-color: {t.toolbar_bg};
    border-bottom: 1px solid {t.border};
    border-top: 1px solid {t.bevel_light};
    spacing: 2px;
    padding: 1px 3px;
}}
QToolBar::separator {{
    width: 1px;
    height: 18px;
    background-color: {t.border};
    margin: 2px 4px;
}}
QToolButton {{
    background: transparent;
    color: {t.ink};
    border: 1px solid transparent;
    padding: 2px 5px;
    min-height: 20px;
}}
QToolButton:hover {{
    background-color: {t.panel_alt_bg};
    border: 1px solid {t.border};
}}
QToolButton:pressed, QToolButton:checked {{
    background-color: {t.header_bg};
    border-top: 1px solid {t.bevel_dark};
    border-left: 1px solid {t.bevel_dark};
    border-right: 1px solid {t.bevel_light};
    border-bottom: 1px solid {t.bevel_light};
}}

/* Compact 20px Status Bar */
QStatusBar {{
    background-color: {t.statusbar_bg};
    color: {t.ink};
    border-top: 1px solid {t.border};
    min-height: 20px;
    max-height: 22px;
    font-size: 8.5pt;
}}
QStatusBar::item {{
    border: 1px solid {t.border};
    border-top-color: {t.bevel_dark};
    border-left-color: {t.bevel_dark};
    border-right-color: {t.bevel_light};
    border-bottom-color: {t.bevel_light};
}}

/* Draggable Splitters */
QSplitter::handle {{
    background-color: {t.splitter_bg};
    border: 1px solid {t.border};
}}
QSplitter::handle:horizontal {{
    width: 6px;
}}
QSplitter::handle:vertical {{
    height: 6px;
}}
QSplitter::handle:hover {{
    background-color: {t.splitter_hover};
}}

/* Panels, GroupBoxes & Classic Bevel Frames */
QFrame#arenaBevelPanel {{
    background-color: {t.panel_bg};
    border-top: 1px solid {t.bevel_dark};
    border-left: 1px solid {t.bevel_dark};
    border-right: 1px solid {t.bevel_light};
    border-bottom: 1px solid {t.bevel_light};
}}
QFrame#engineHeaderBar {{
    background-color: {t.header_bg};
    border-bottom: 1px solid {t.border};
    min-height: 22px;
    max-height: 24px;
}}
QGroupBox {{
    background-color: {t.panel_bg};
    border: 1px solid {t.border};
    margin-top: 10px;
    padding-top: 6px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 8px;
    padding: 0 4px;
    color: {t.ink};
}}

/* Tabs (Move List / Book / Tournament / Table / Results / HTML / Temp) */
QTabWidget::pane {{
    border: 1px solid {t.border};
    background-color: {t.panel_alt_bg};
    top: -1px;
}}
QTabBar::tab {{
    background-color: {t.tab_bg};
    color: {t.ink_muted};
    border: 1px solid {t.border};
    padding: 3px 9px;
    margin-right: 1px;
    font-size: 8.5pt;
}}
QTabBar::tab:selected {{
    background-color: {t.tab_active_bg};
    color: {t.ink};
    font-weight: 600;
    border-bottom-color: {t.tab_active_bg};
}}
QTabBar::tab:hover:!selected {{
    background-color: {t.header_bg};
    color: {t.ink};
}}

/* Buttons */
QPushButton {{
    background-color: {t.header_bg};
    color: {t.ink};
    border-top: 1px solid {t.bevel_light};
    border-left: 1px solid {t.bevel_light};
    border-right: 1px solid {t.bevel_dark};
    border-bottom: 1px solid {t.bevel_dark};
    padding: 3px 10px;
    min-height: 20px;
}}
QPushButton:hover {{
    background-color: {t.panel_alt_bg};
}}
QPushButton:pressed, QPushButton:checked {{
    background-color: {t.panel_bg};
    border-top: 1px solid {t.bevel_dark};
    border-left: 1px solid {t.bevel_dark};
    border-right: 1px solid {t.bevel_light};
    border-bottom: 1px solid {t.bevel_light};
}}
QPushButton:disabled {{
    color: {t.ink_disabled};
}}
QPushButton[accent="true"] {{
    background-color: {t.accent};
    color: {t.accent_ink};
    font-weight: 600;
}}
QPushButton[accent="true"]:hover {{
    background-color: {t.accent_hover};
}}

/* Inputs, Combos, SpinBoxes */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {t.input_bg};
    color: {t.ink};
    border: 1px solid {t.border};
    padding: 2px 5px;
    selection-background-color: {t.selection_bg};
    selection-color: {t.selection_ink};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: 1px solid {t.accent};
}}
QComboBox {{
    padding-right: 20px;
}}
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 18px;
    background-color: {t.header_bg};
    border-left: 1px solid {t.border};
}}
QComboBox::drop-down:hover {{
    background-color: {t.panel_alt_bg};
}}
QComboBox::down-arrow {{
    image: url("{arrow_down_url}");
    width: 10px;
    height: 10px;
}}
QComboBox QAbstractItemView {{
    background-color: {t.input_bg};
    color: {t.ink};
    selection-background-color: {t.selection_bg};
    selection-color: {t.selection_ink};
    border: 1px solid {t.border_strong};
}}

/* SpinBox Up/Down Controls */
QSpinBox, QDoubleSpinBox {{
    padding-right: 18px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 16px;
    background-color: {t.header_bg};
    border-left: 1px solid {t.border};
    border-bottom: 1px solid {t.border};
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 16px;
    background-color: {t.header_bg};
    border-left: 1px solid {t.border};
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {t.panel_alt_bg};
}}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
    background-color: {t.panel_bg};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{arrow_up_url}");
    width: 9px;
    height: 9px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{arrow_down_url}");
    width: 9px;
    height: 9px;
}}

/* Tables, Lists & Tree Views (Dense Desktop Rows) */
QTableView, QTableWidget, QListView, QListWidget, QTreeView, QTreeWidget {{
    background-color: {t.input_bg};
    alternate-background-color: {t.pv_alt_row_bg};
    color: {t.ink};
    gridline-color: {t.border};
    border: 1px solid {t.border};
    selection-background-color: {t.selection_bg};
    selection-color: {t.selection_ink};
}}
QHeaderView::section {{
    background-color: {t.header_bg};
    color: {t.ink};
    border: none;
    border-right: 1px solid {t.border};
    border-bottom: 1px solid {t.border};
    padding: 2px 6px;
    font-size: 8.5pt;
    font-weight: 600;
}}

/* Checkboxes & Radios (Explicit High-Contrast Indicators) */
QCheckBox, QRadioButton {{
    background: transparent;
    spacing: 6px;
}}
QRadioButton::indicator {{
    width: 13px;
    height: 13px;
    border-radius: 7px;
    border: 1px solid {t.border_strong};
    background-color: {t.input_bg};
}}
QRadioButton::indicator:hover {{
    border: 1px solid {t.accent};
}}
QRadioButton::indicator:checked {{
    border: 1px solid {t.accent};
    background-color: qradialgradient(
        cx: 0.5, cy: 0.5, radius: 0.48, fx: 0.5, fy: 0.5,
        stop: 0.0 {t.accent},
        stop: 0.52 {t.accent},
        stop: 0.62 {t.input_bg},
        stop: 1.0 {t.input_bg}
    );
}}
QCheckBox::indicator {{
    width: 13px;
    height: 13px;
    border: 1px solid {t.border_strong};
    border-radius: 2px;
    background-color: {t.input_bg};
}}
QCheckBox::indicator:hover {{
    border: 1px solid {t.accent};
}}
QCheckBox::indicator:checked {{
    border: 1px solid {t.accent};
    background-color: {t.accent};
    image: url("{check_url}");
}}

/* Scrollbars */
QScrollBar:vertical {{
    background: {t.panel_bg};
    width: 12px;
    margin: 0px;
}}
QScrollBar::handle:vertical {{
    background: {t.border};
    min-height: 20px;
    margin: 1px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t.border_strong};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: {t.panel_bg};
    height: 12px;
    margin: 0px;
}}
QScrollBar::handle:horizontal {{
    background: {t.border};
    min-width: 20px;
    margin: 1px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {t.border_strong};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

/* Tooltips */
QToolTip {{
    background-color: {t.panel_alt_bg};
    color: {t.ink};
    border: 1px solid {t.border_strong};
    padding: 3px 6px;
}}
"""
