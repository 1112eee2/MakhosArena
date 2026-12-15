"""Package module entrypoint (`python -m makhos_arena` and PyInstaller entry)."""

from __future__ import annotations

from makhos_arena.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
