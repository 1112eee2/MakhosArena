# MakhosArena

**MakhosArena** is a modern, HiDPI, offline-capable desktop GUI, Engine Manager, PDN/PGN Database, and Concurrent Tournament / Gauntlet / SPRT Studio built specifically for **Thai Makhos (หมากฮอสไทย)**.

Inspired by classic **Arena Chess GUI 3.5.1** and engineered to surpass its 32-bit limitations, MakhosArena runs natively on Python 3.11+ (`aiohttp`) and a zero-dependency ES2022 desktop shell with **100% authoritative Thai Makhos rules** (`perft(1..8) = 14,533,014`, mandatory multi-captures, immediate capture removal, flying king-halt, end-of-turn promotion, and `project` / `invincible2` / `tca2025` rulesets).

## Key Features

- **5 Integrated Workspaces (TH / EN Bilingual + Dark / Light Themes + `Ctrl+K` Command Palette):**
  1. **Play & Analyze:** 4-quadrant upgraded Arena layout — crisp SVG 8×8 Thai Makhos board (1–32 numbering, Wood/Slate/Emerald themes, click & drag, multi-capture step arrows & diamond-branch chooser, PV arrows, Web Audio wood/capture/king sounds), vertical live eval bar, dual digital clocks, clickable Moves & Comments tab, interactive SVG Eval/Time chart, Legal Moves & FEN inspector, live Raw Protocol Debug Console, and bottom **Dual-Engine Live Analysis Dock**.
  2. **Tournament / Gauntlet / SPRT:** Visual wizard for Match, Gauntlet, Round-Robin, and Generalized Pentanomial SPRT (`H0/H1`, live LLR auto-stop), multi-worker concurrency, color-swapped balanced opening suites, Global Engine Override toggle, live crosstable + Pentanomial `[LL, DL, DD/WL, WD, WW]` + Elo ± 95% CI, crash/timeout isolation, and 1-click `.pgn` / `.html` / `.md` / `.csv` export.
  3. **PGN / PDN Database:** Load single or 200+ game `.pgn` / `.pdn` files (drag-and-drop, file picker, or paste), instant search/filter by player/event/result, aggregate head-to-head scoreboard, 1-click open in Play & Analyze, and 1-click Batch Auto-Annotate with blunder (`!!`/`!`/`?!`/`?`/`??`) & ACPL game review.
  4. **Universal Engine Manager:** Supports **Makhos-UCI** (Freed V2 and any future Thai Makhos UCI engine), native **TCI v1** (`MakHosFish`), and **Python Adapter Plugins** (`Limakhos`, `makhos-thai-next-move`, `CU_Makhos AlphaZero`). Includes 1-click local auto-discovery, automatic rules verification, per-engine option editor, Global Tournament Overrides, and built-in **SpeedTest (`FreedMark`)**.
  5. **Board Editor & Settings:** Interactive piece placement, side-to-move/clock editor, FEN import/export, direct "Play / Analyze this position", plus Theme / Sound / Language / Shortcut preferences backed by crash-safe atomic JSON (`data/engines.json`, `data/settings.json`).

## Quick Start

### Portable Windows Executable (Zero Python Required)

Download `MakhosArena-v0.1.0-win-x64.zip` from **Releases**, extract anywhere, and double-click **`MakhosArena.exe`** (launches directly with zero terminal window and stores portable `data/` alongside the executable).

### Run from Source

```powershell
# Launch as standalone desktop app (WebView2 via pywebview, or Edge/Chrome --app)
.\run_arena.ps1

# Or via Python CLI
python -B -m makhos_arena                # Desktop window
python -B -m makhos_arena --browser      # Open in default browser
python -B -m makhos_arena --no-window --port 8765
```

### Build Portable Windows EXE

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\build_release.ps1 -Version 0.1.0
```

## Running Tests

```powershell
python -B -m unittest discover -s tests -v
node --check ui/i18n.js ui/board.js ui/charts.js ui/app.js
```

## License

GNU General Public License v3.0 (`GPL-3.0-only`).
