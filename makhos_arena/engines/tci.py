"""Native TCI v1 engine driver (first-class support for MakHosFish and TCI engines).

Coordinate & color mapping vs MakhosArena core (exact bitboard parity):
- Square numbering 1..32 is 100% identical.
- Freed/Arena BLACK (sq 24..31, moves UP, first mover) <-> TCI WHITE ('W')
- Freed/Arena RED   (sq 0..7,   moves DOWN, second)    <-> TCI BLACK ('B')
- Move notation ('25-22', '11x18x25') is 100% identical.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Sequence

from ..config import EngineConfig, GlobalOverrides
from ..core import (
    BLACK,
    BLACK_KING,
    BLACK_MAN,
    RED_KING,
    RED_MAN,
    Move,
    State,
    initial_state,
    legal_moves,
)
from .base import (
    EngineDriver,
    EngineInfo,
    EngineProcessError,
    EngineProtocolError,
    EngineTimeoutError,
    SearchResult,
    StdoutLineReader,
    TimeControl,
    history_reaches_state,
    parse_info_line,
    parse_uci_option_line,
    resolve_engine_move,
)


def state_to_tci_fen(state: State) -> str:
    """Convert a ``core.State`` to MakHosFish TCI FEN (W=Arena BLACK, B=Arena RED)."""
    stm = "W" if state.turn == BLACK else "B"
    w_items: list[str] = []
    b_items: list[str] = []
    for sq, piece in enumerate(state.board):
        num = sq + 1
        if piece == BLACK_MAN:
            w_items.append(str(num))
        elif piece == BLACK_KING:
            w_items.append(f"K{num}")
        elif piece == RED_MAN:
            b_items.append(str(num))
        elif piece == RED_KING:
            b_items.append(f"K{num}")
    fen = f"{stm}:W{','.join(w_items)}:B{','.join(b_items)}"
    if state.reversible_plies > 0:
        fen += f":{state.reversible_plies}"
    return fen


class TciDriver(EngineDriver):
    """Persistent native TCI v1 subprocess driver (e.g. MakHosFish)."""

    def __init__(
        self,
        config: EngineConfig,
        *,
        slot: str = "",
        startup_timeout_sec: float = 30.0,
        overrides: GlobalOverrides | None = None,
    ) -> None:
        super().__init__(config, slot=slot)
        self._startup_timeout_sec = float(startup_timeout_sec)
        self._overrides = overrides
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_reader: StdoutLineReader | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stdin_lock = threading.Lock()
        self._searching = threading.Event()

    def _drain_stderr(self, stream: Any) -> None:
        try:
            for line in iter(stream.readline, ""):
                text = line.rstrip("\r\n")
                if text:
                    self._record_debug("err", text)
        except Exception:
            pass

    def _send(self, cmd: str) -> None:
        with self._stdin_lock:
            proc = self._proc
            if proc is None or proc.stdin is None:
                raise EngineProcessError(f"TCI engine {self.engine_id!r} is not running")
            if proc.poll() is not None:
                raise EngineProcessError(
                    f"TCI engine {self.engine_id!r} exited with code {proc.returncode}"
                )
            self._record_debug("out", cmd)
            proc.stdin.write(cmd + "\n")
            proc.stdin.flush()

    def _send_stop_best_effort(self) -> None:
        try:
            if self.is_running():
                self._send("stop")
        except Exception:
            pass

    def _readline(self, timeout_sec: float) -> str:
        proc = self._proc
        reader = self._stdout_reader
        if proc is None or reader is None:
            raise EngineProcessError(f"TCI engine {self.engine_id!r} stdout unavailable")
        raw = reader.readline(timeout_sec)
        if raw is None or raw == "":
            rc = proc.poll()
            raise EngineProcessError(
                f"TCI engine {self.engine_id!r} closed stdout (rc={rc})"
            )
        line = raw.rstrip("\r\n")
        if line:
            self._record_debug("in", line)
        return line

    def _wait_ready(self, timeout_sec: float | None = None) -> None:
        tmo = timeout_sec or self._startup_timeout_sec
        self._send("isready")
        deadline = time.perf_counter() + tmo
        while True:
            rem = deadline - time.perf_counter()
            if rem <= 0.0:
                raise EngineTimeoutError(
                    f"TCI engine {self.engine_id!r} timed out waiting for readyok"
                )
            if self._readline(rem) == "readyok":
                return

    def start(self) -> None:
        with self._io_lock:
            if self.is_running():
                return
            cmd = self.config.resolved_command()
            if not cmd:
                raise EngineProcessError(f"TCI engine {self.engine_id!r} has empty command")
            cwd = self.config.resolved_working_dir() or None
            if cwd and not Path(cwd).is_dir():
                cwd = None
            env = os.environ.copy()
            env.update(self.config.env)

            self._record_debug("sys", f"spawn: {cmd} (cwd={cwd or '.'})")
            popen_kwargs: dict[str, Any] = {}
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **popen_kwargs,
            )
            if self._proc.stdout is not None:
                self._stdout_reader = StdoutLineReader(
                    self._proc.stdout,
                    name=f"tci-stdout-{self.engine_id}",
                )
            if self._proc.stderr is not None:
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr,
                    args=(self._proc.stderr,),
                    name=f"tci-stderr-{self.engine_id}",
                    daemon=True,
                )
                self._stderr_thread.start()

            self.options = []
            self._send("tci")
            deadline = time.perf_counter() + self._startup_timeout_sec
            while True:
                rem = deadline - time.perf_counter()
                if rem <= 0.0:
                    self.close()
                    raise EngineTimeoutError(
                        f"TCI engine {self.engine_id!r} timed out waiting for tciok"
                    )
                line = self._readline(rem)
                if line.startswith("id name "):
                    self.name = line[len("id name ") :].strip() or self.name
                elif line.startswith("id author "):
                    self.author = line[len("id author ") :].strip() or self.author
                elif line.startswith("option "):
                    opt = parse_uci_option_line(line)
                    if opt is not None:
                        self.options.append(opt)
                elif line == "tciok":
                    break

            # Always enforce Thai ruleset first, then configured options & overrides
            known = {o.name.lower(): o.name for o in self.options}
            if "ruleset" in known:
                self._send(f"setoption name {known['ruleset']} value thai")
            for opt_name, opt_val in self.config.options.items():
                val_str = "true" if isinstance(opt_val, bool) and opt_val else (
                    "false" if isinstance(opt_val, bool) else str(opt_val)
                )
                self._send(f"setoption name {opt_name} value {val_str}")
            self.apply_overrides(self._overrides)
            self._wait_ready(self._startup_timeout_sec)

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def set_option(self, name: str, value: Any) -> None:
        with self._io_lock:
            if not self.is_running():
                return
            val_str = (
                "true"
                if isinstance(value, bool) and value
                else ("false" if isinstance(value, bool) else str(value))
            )
            self._send(f"setoption name {name} value {val_str}")
            self._wait_ready(15.0)

    def new_game(self, rules_profile: str = "project") -> None:
        del rules_profile
        self.stop_search()
        with self._io_lock:
            if not self.is_running():
                self.start()
            self._send("tcinewgame")
            self._wait_ready(self._startup_timeout_sec)

    def _send_position_unlocked(self, state: State, history: Sequence[Move]) -> None:
        if history and history_reaches_state(state, history):
            moves_text = " ".join(m.notation for m in history)
            self._send(f"position startpos moves {moves_text}")
        elif not history and state == initial_state():
            self._send("position startpos")
        else:
            self._send(f"position fen {state_to_tci_fen(state)}")

    def _build_go_command(self, tc: TimeControl, state: State) -> str:
        mode = tc.mode.lower()
        if mode == "depth":
            return f"go depth {max(1, int(tc.depth or 8))}"
        if mode == "nodes":
            return f"go nodes {max(1, int(tc.nodes or 100_000))}"
        if mode == "infinite":
            return "go infinite"
        # Map Fischer clocks cleanly to movetime (TCI wtime/btime uses swapped colors!)
        mt = max(1, int(tc.effective_movetime_ms(state.turn)))
        return f"go movetime {mt}"

    def go(
        self,
        state: State,
        history: Sequence[Move],
        tc: TimeControl | dict[str, Any],
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
    ) -> SearchResult:
        del rules_profile
        tc = TimeControl.coerce(tc)
        self.stop_search()
        legal = legal_moves(state)
        if not legal:
            raise EngineProtocolError("go() called on terminal state with no legal moves")

        with self._io_lock:
            if not self.is_running():
                self.start()
            t0 = time.perf_counter()
            self._send_position_unlocked(state, history)
            go_cmd = self._build_go_command(tc, state)
            self._searching.set()
            try:
                self._send(go_cmd)

                timeout_sec = tc.compute_hard_timeout_sec(state.turn)
                deadline = time.perf_counter() + timeout_sec
                infos: list[EngineInfo] = []
                raw_move = ""

                while True:
                    rem = deadline - time.perf_counter()
                    if rem <= 0.0:
                        self._send_stop_best_effort()
                        raise EngineTimeoutError(
                            f"TCI engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s)"
                        )
                    line = self._readline(rem)
                    if not line:
                        continue
                    if line.startswith("info "):
                        parsed = parse_info_line(line, engine_id=self.engine_id, slot=self.slot)
                        if parsed is not None:
                            infos.append(parsed)
                            if on_info is not None:
                                on_info(parsed)
                    elif line.startswith("bestmove "):
                        parts = line.split()
                        raw_move = parts[1] if len(parts) >= 2 else ""
                        break
            finally:
                self._searching.clear()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if not raw_move or raw_move == "(none)":
            raise EngineProtocolError(
                f"TCI engine {self.engine_id!r} returned no move ({raw_move!r})",
                raw_move=raw_move,
            )

        move = resolve_engine_move(state, raw_move)
        best_info = (
            infos[-1]
            if infos
            else EngineInfo(
                time_ms=int(elapsed_ms),
                pv_moves=[move.notation],
                engine_id=self.engine_id,
                slot=self.slot,
            )
        )
        return SearchResult(
            move=move,
            info=best_info,
            elapsed_ms=elapsed_ms,
            raw_move=raw_move,
            info_lines=infos,
        )

    def analyze_infinite(
        self,
        state: State,
        history: Sequence[Move],
        multipv: int = 1,
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
    ) -> None:
        del rules_profile
        self.stop_search()
        if not legal_moves(state):
            return
        if not self.is_running():
            self.start()

        self._analysis_stop.clear()

        def _worker() -> None:
            try:
                with self._io_lock:
                    known = {o.name.lower(): o.name for o in self.options}
                    if "multipv" in known:
                        self._send(f"setoption name {known['multipv']} value {max(1, int(multipv))}")
                        self._wait_ready(10.0)
                    self._send_position_unlocked(state, history)
                    self._send("go infinite")

                    while not self._analysis_stop.is_set():
                        try:
                            line = self._readline(0.25)
                        except EngineTimeoutError:
                            continue
                        if not line:
                            continue
                        if line.startswith("info "):
                            parsed = parse_info_line(
                                line, engine_id=self.engine_id, slot=self.slot
                            )
                            if parsed is not None and on_info is not None:
                                on_info(parsed)
                        elif line.startswith("bestmove "):
                            return

                    if self.is_running():
                        try:
                            self._send("stop")
                            deadline = time.perf_counter() + 3.0
                            while time.perf_counter() < deadline:
                                ln = self._readline(0.5)
                                if ln.startswith("bestmove "):
                                    break
                        except Exception:
                            pass
            except Exception as exc:
                self._record_debug("sys", f"TCI analyze_infinite ended: {exc}")

        self._analysis_thread = threading.Thread(
            target=_worker,
            name=f"tci-analyze-{self.engine_id}",
            daemon=True,
        )
        self._analysis_thread.start()

    def stop_search(self) -> None:
        self._analysis_stop.set()
        th = self._analysis_thread
        if self._searching.is_set():
            self._send_stop_best_effort()
        if th is not None and th.is_alive():
            self._send_stop_best_effort()
            th.join(timeout=5.0)
        self._analysis_thread = None

    def send_raw(self, cmd: str) -> None:
        with self._io_lock:
            if not self.is_running():
                self.start()
            self._send(cmd.strip())

    def close(self) -> None:
        self.stop_search()
        self._searching.clear()
        reader = self._stdout_reader
        self._stdout_reader = None
        if reader is not None:
            reader.close()
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    self._record_debug("out", "quit")
                    proc.stdin.write("quit\n")
                    proc.stdin.flush()
                except Exception:
                    pass
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
        finally:
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
