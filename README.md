# MakhosArena

> 🌐 **Language:** **🇺🇸 English** | **[🇹🇭 คู่มือภาษาไทยแบบจับมือสอน — วิธีโหลดไปเล่นกับบอททันที (README_TH.md)](README_TH.md)**

**MakhosArena v0.2.1** is a true **native Qt6 (`PySide6`)** desktop GUI, Universal Engine Manager, PDN/PGN Database, and Concurrent Tournament / Gauntlet / SPRT Studio built specifically for **Thai Makhos (หมากฮอสไทย)** — modeled authentically after classic **Arena Chess GUI 3.5.1**.


## Key Features (v0.2.0 Native Qt6 Workstation)

- ** Architecture:**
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

### Portable Windows Executable (Zero Python Required — Freed V3 Included)

- Download **`Freed-v3.0.0-PlayNow-win-x64.zip`** from [Freed v3.0.0](https://github.com/1112eee2/Freed/releases/tag/v3.0.0). Choose **PlayNow** for the GUI and engine together.
- Extract the entire ZIP to a new folder and double-click **`MakhosArena.exe`**. You play Black and **Freed V3** replies automatically.
- Switch sides or switch to 2-player manual mode anytime from **Game → Play Mode** or the toolbar bot icon, or add additional UCI/TCI engines via **`F11`**.

### Run from Source

```powershell
# Install dependencies (Python 3.11+)
pip install PySide6-Essentials aiohttp

# Launch native Qt6 desktop workstation
.\run_arena.ps1
# Or:
python -B -m makhos_arena                # Native Qt6 desktop window
python -B -m makhos_arena --browser      # Optional web UI in browser
python -B -m makhos_arena --headless --port 8765
```

### Build Portable Windows EXE & Run Tests

```powershell
python -m pip install -e ".[dev]" pyinstaller
python -B -m pytest -v
# GUI only
powershell -ExecutionPolicy Bypass -File .\tools\build_release.ps1
```

For a PlayNow build, use the **standalone** Windows x64 archive from [Freed v3.0.0](https://github.com/1112eee2/Freed/releases/tag/v3.0.0). Run these commands from the repository root instead of the GUI-only build above.

```powershell
$zip = "Freed-v3.0.0-win-x64.zip"
Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/1112eee2/Freed/releases/download/v3.0.0/$zip" -OutFile $zip
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne "6a66404e7ce7c57999bb36cbb250cd9a4fb7dccbdce9e0e270530866c1721571") {
    throw "Unexpected Freed v3.0.0 archive checksum"
}
Expand-Archive -LiteralPath $zip -DestinationPath .\build\freed -Force
powershell -ExecutionPolicy Bypass -File .\tools\build_release.ps1 -BundleFreedDir .\build\freed\Freed-v3.0.0-win-x64
```

Pass the directory containing `freed.exe` and its matching `model.mknnue`. Both files are copied to `engines/freed-v3/` beside the app, with relocatable paths in `data/engines.json`. No tune file is needed. Discovery prefers a complete V3 bundle and still supports `engines/freed-v2/` and `engines/freed/`.

Both build commands write the same output filename for a given Arena version. Copy the ZIP elsewhere before building another variant.

## License

GNU General Public License v3.0 (`GPL-3.0-only`).
