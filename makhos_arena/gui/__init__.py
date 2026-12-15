"""Native Qt6 (PySide6) Arena 3.5.1-inspired desktop GUI for MakhosArena."""

from __future__ import annotations

from .i18n import LANG_EN, LANG_TH, get_language, set_language, tr
from .theme import (
    ENGINE_COLORS,
    THEMES,
    ThemeTokens,
    build_stylesheet,
    engine_color,
    get_theme,
    resolve_theme_name,
)

__all__ = [
    "ENGINE_COLORS",
    "LANG_EN",
    "LANG_TH",
    "THEMES",
    "ThemeTokens",
    "build_stylesheet",
    "engine_color",
    "get_language",
    "get_theme",
    "resolve_theme_name",
    "set_language",
    "tr",
]
