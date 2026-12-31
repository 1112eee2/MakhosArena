# MakhosArena

> 🌐 **Language:** **🇺🇸 English** | **[🇹🇭 คู่มือภาษาไทยแบบจับมือสอน — วิธีโหลดไปเล่นกับบอททันที (README_TH.md)](README_TH.md)**

**MakhosArena v0.2.2** is a true **native Qt6 (`PySide6`)** desktop GUI, Universal Engine Manager, PDN/PGN Database, and Concurrent Tournament / Gauntlet / SPRT Studio built specifically for **Thai Makhos (หมากฮอสไทย)** — modeled authentically after classic **Arena Chess GUI 3.5.1**.

## What's New in v0.2.2

- **Freed V3.1.0 Single-File Embedded NNUE Ready (+ Full Freed V2 Compatibility):** Portable builds and auto-discovery support single-file `freed.exe` with embedded NNUE (`NnueFile: "<embedded>"`, no separate `.mknnue` model required) while remaining 100% compatible with multi-file Freed V2, native TCI v1 (`MakHosFish`), and Python `GauntletAdapter` engines.
- **Engine & Desktop Stability Hardening:** Persistent stdout readers, real `stop_search` cancellation, generation-guarded game transitions, thread-safe GUI controller & modeless dialog lifecycle fixes, structured logging, and hardened local server routing.
- **Slimmer Portable Packaging & Cross-Platform CI:** Automatic submodule collection (`collect_submodules`), pruned unused Qt6 binaries/translations (`opengl32sw.dll`, `Qt6Network.dll`, `.qm` files), clean portable config generation, version-parity checks, and multi-version CI testing (Python 3.11–3.13 + headless Qt + JS syntax checks).

## Key Features (v0.2.2 Native Qt6 Workstation)

- **Authentic Arena 3.5.1 Architecture:**
  - Native OS menu bar with all Arena top-level menus (`File`, `PDN/PGN`, `EPD`, `Game`, `Position`, `Levels`, `Engines`, `Book`, `Options`, `Extras`, `Help`), customizable `27px` toolbar, `20px` 5-panel status bar, and draggable persisted splitters (Board Left/Right, Clocks Top/Bottom, Analysis Top/Bottom, 1- or 2-column analysis, Toolbar Top/Left).
  - **100% Native Right-Click Context Menus** on every pane: Board (`BrettPopupMenu`), Clocks (`UhrenPopupMenu`), Move List (`ZuglistePopupMenu`), Permanent Eval Graph (`StatistiPopupMenu`), Opening/FEN strip (`EroeffPopupMenu`), Engine Output boxes (`EnginePopupMenu`), Temp scratchpad (`AblagePopupMenu`), Toolbar (`ToolbarPopupMenu`), and Status Bar (`ModusPopupMenu`), plus Arena right-click power actions on navigation buttons (`±10` / `±5` moves, Stop, Demo).
  - **3 Built-in Desktop Themes + Bilingual TH / EN (Instant Switch):**
    - `Arena Classic Warm` (BirchTauari `#FDE7BE` workspace, warm wood board, crisp black LCD clocks with bright lime digits)
    - `Arena Classic Blue` (`#C6D7E3` workspace, classic tournament slate board)
    - `Obsidian Dark Studio` (`#181A1F` dark workstation, walnut wood board, burnished-brass accents)
- **HiDPI `QPainter` Board, Dual LCD Clocks & Live Analysis Dock:**
  - Click-to-move & drag-and-drop, 1–32 dark-square coordinates, sliding piece animation, mandatory capture & diamond-branch multi-capture chooser, translucent Multi-Engine PV arrows (Engine 1–8 Arena color palette), attacked/defended overlay, permanent clickable Eval Graph, material strip, and direct keyboard move input.
  - Up to **4 concurrent engine slots** (`UCI`, native `TCI v1`, and Python `GauntletAdapter` plugins) with Multi-PV, Lock to Position, Pause, Clear Hash, and Variation Board (`Ctrl+F12`).
- **12 Native Arena Dialogs:**
  - Engine Management (`F11`) + Dynamic UCI/TCI Options (`Ctrl+1..4`) + Auto-Discover + Rule Verification + FreedMark SpeedTest
  - Concurrent Tournament / Gauntlet / Round-Robin / Paired-SPRT (`F9`) with JSONL crash-resume & `.pgn` / `.html` / `.md` / `.csv` exports
  - Levels / Time Control (`Ctrl+L`, 8 Preferred Levels + Infinite `Ctrl+U`)
  - Board Editor / Set-up Position (`Ctrl+B`), PDN/PGN Database Browser (`Ctrl+P`), Auto-Annotator (`Shift+Ctrl+A`), Protocol Debug Console (`F4`), Appearance (`F7`), Game Data (`F8`), Variation Board (`Ctrl+F12`), and About (`Shift+F1`).

## Core Keyboard Shortcuts

| Shortcut | Action | Shortcut | Action |
|---|---|---|---|
| `Ctrl+N` | New Game | `F11` | Engine Management |
| `F3` / `F2` | Open / Save PDN | `Ctrl+1..4` | Configure Engine Slot 1..4 |
| `Ctrl+P` | PDN/PGN Database | `F9` | Tournament / Gauntlet / SPRT |
| `Ctrl+B` | Set-up Position (Editor) | `F4` | Engine Debug Console |
| `Ctrl+L` / `Ctrl+U` | Levels / Infinite | `Shift+Ctrl+A` | Auto-Annotate Game |
| `Ctrl+Z` / `Ctrl+D` | Move Now / Demo | `F7` / `F8` | Appearance / Game Data |
| `F12` / `Ctrl+F12` | Flip Board / Variation Board | `F5` / `F6` | Copy PDN / Paste FEN |
| `Ctrl+0` | Boss Key (Minimize) | `←` / `→` / `Home` / `End` | Step / Jump Ply |

## Quick Start

### Portable Windows Executable (Zero Python Required — Freed V3.1.0 Included)

- Download **`MakhosArena-v0.2.2-win-x64.zip`** from [MakhosArena Releases](https://github.com/1112eee2/MakhosArena/releases/tag/v0.2.2) (also compatible with standalone **Freed V3.1.0** and legacy **Freed V2** builds from [Freed Releases](https://github.com/1112eee2/Freed/releases)).
- Extract the full folder and double-click **`MakhosArena.exe`** — **Freed V3.1.0** (`freed.exe` C17 single-file embedded NNUE, zero Python) is bundled and pre-loaded automatically as your opponent!
- Switch sides or switch to 2-player manual mode anytime from **Game → Play Mode** or the toolbar bot icon, or add **Freed V2** / other UCI & TCI engines via **`F11`**.

### Run from Source

```powershell
# Install runtime dependencies (Python 3.11+)
pip install -e .
# Or with dev & release tooling:
pip install -e ".[dev,release]"

# Launch native Qt6 desktop workstation
.\run_arena.ps1
# Or:
python -B -m makhos_arena                # Native Qt6 desktop window
python -B -m makhos_arena --browser      # Optional web UI in browser
python -B -m makhos_arena --headless --port 8765
```

### Build Portable Windows EXE & Run Tests

```powershell
# Run full test suite headlessly
$env:QT_QPA_PLATFORM = "offscreen"
python -B -m pytest -v

# Build standalone portable EXE + ZIP (without bundled engine)
powershell -ExecutionPolicy Bypass -File .\tools\build_release.ps1 -Version 0.2.2

# Build portable PlayNow ZIP bundling single-file Freed V3.1.0 (embedded NNUE)
powershell -ExecutionPolicy Bypass -File .\tools\build_release.ps1 -Version 0.2.2 -BundleFreedDir .\engines\freed-v3.1

# Optional: bundle both Freed V3.1.0 and Freed V2 compatibility engine
powershell -ExecutionPolicy Bypass -File .\tools\build_release.ps1 -Version 0.2.2 -BundleFreedDir .\engines\freed-v3.1 -BundleFreedV2Dir <path-to-freed-v2>
```

## License

GNU General Public License v3.0 (`GPL-3.0-only`).
