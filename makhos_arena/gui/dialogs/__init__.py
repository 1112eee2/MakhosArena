"""Native Qt6 / PySide6 Arena 3.5.1 Dialogs for MakhosArena."""

from .appearance_dialog import (
    AboutDialog,
    AppearanceDialog,
    GameDataDialog,
    VariationBoardDialog,
)
from .debug_log import DebugLogDialog
from .engine_manager import EngineManagerDialog, EngineOptionsDialog
from .levels_dialog import LevelsDialog
from .pdn_browser import AutoAnalysisDialog, PdnBrowserDialog
from .setup_position import SetupPositionDialog
from .tournament_dialog import TournamentDialog

__all__ = [
    "AboutDialog",
    "AppearanceDialog",
    "AutoAnalysisDialog",
    "DebugLogDialog",
    "EngineManagerDialog",
    "EngineOptionsDialog",
    "GameDataDialog",
    "LevelsDialog",
    "PdnBrowserDialog",
    "SetupPositionDialog",
    "TournamentDialog",
    "VariationBoardDialog",
]
