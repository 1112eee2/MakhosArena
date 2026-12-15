"""Unified 3-protocol Thai Makhos engine package (UCI, TCI v1, GauntletAdapter)."""

from .adapter_driver import AdapterDriver
from .base import (
    DebugEntry,
    EngineDriver,
    EngineError,
    EngineInfo,
    EngineOption,
    EngineProcessError,
    EngineProtocolError,
    EngineTimeoutError,
    SearchResult,
    TimeControl,
    parse_info_line,
    parse_uci_option_line,
    resolve_engine_move,
)
from .manager import EngineManager, MAX_CONCURRENT_SLOTS, create_driver
from .tci import TciDriver, state_to_tci_fen
from .uci import UciDriver

__all__ = [
    "AdapterDriver",
    "DebugEntry",
    "EngineDriver",
    "EngineError",
    "EngineInfo",
    "EngineManager",
    "EngineOption",
    "EngineProcessError",
    "EngineProtocolError",
    "EngineTimeoutError",
    "MAX_CONCURRENT_SLOTS",
    "SearchResult",
    "TciDriver",
    "TimeControl",
    "UciDriver",
    "create_driver",
    "parse_info_line",
    "parse_uci_option_line",
    "resolve_engine_move",
    "state_to_tci_fen",
]
