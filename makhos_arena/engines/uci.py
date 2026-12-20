"""Makhos-UCI engine driver (Freed V2 native and any UCI Thai Makhos engine).

Features:
- Full ``uci`` handshake with ``id name`` / ``id author`` / ``option name ...`` discovery.
- Streams live ``info`` telemetry (depth, score cp/mate/tb, wdl, nodes, nps, time, pv).
- Supports ``movetime``, Fischer ``btime/wtime/binc/winc/movestogo``, ``depth``, and ``nodes``.
- Smooth continuous ``analyze_infinite()``: uses native ``go infinite`` + ``stop`` when
  supported, and automatically falls back to progressive iterative deepening slices
  (for engines like Freed UCI whose search is non-interruptible) while reusing the
  engine's transposition table across slices.
- Captures all stdin/stdout/stderr lines into a thread-safe live debug ring buffer.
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
from ..core import Move, State, format_position, initial_state, legal_moves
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


class UciDriver(EngineDriver):
    """Persistent subprocess driver for Makhos-UCI engines."""

    def __init__(
        self,
        config: EngineConfig,
        *,
        slot: str = "",
        startup_timeout_sec: float = 120.0,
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
        self._supports_infinite: bool = True
        self._applied_options: dict[str, Any] = {}
        self._current_rules_profile: str = "project"

    def _build_command(self) -> list[str]:
        cmd = self.config.resolved_command()
        if not cmd:
            raise EngineProcessError(f"Engine {self.engine_id!r} has an empty command")
        if (
            self._overrides
            and self._overrides.enabled
            and self._overrides.isa_tier
            and "--isa" not in cmd
            and any("makhos.cli" in tok for tok in cmd)
        ):
            cmd = list(cmd) + ["--isa", self._overrides.isa_tier]
        return cmd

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
                raise EngineProcessError(f"UCI engine {self.engine_id!r} is not running")
            if proc.poll() is not None:
                raise EngineProcessError(
                    f"UCI engine {self.engine_id!r} exited with code {proc.returncode}"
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
            raise EngineProcessError(f"UCI engine {self.engine_id!r} stdout unavailable")
        raw = reader.readline(timeout_sec)
        if raw is None or raw == "":
            rc = proc.poll()
            raise EngineProcessError(
                f"UCI engine {self.engine_id!r} closed stdout (rc={rc})"
            )
        line = raw.rstrip("\r\n")
        if line:
            self._record_debug("in", line)
        return line

    def _wait_ready(self, timeout_sec: float | None = None) -> list[str]:
        tmo = timeout_sec or self._startup_timeout_sec
        self._send("isready")
        deadline = time.perf_counter() + tmo
        seen: list[str] = []
        while True:
            rem = deadline - time.perf_counter()
            if rem <= 0.0:
                raise EngineTimeoutError(
                    f"UCI engine {self.engine_id!r} timed out waiting for readyok"
                )
            line = self._readline(rem)
            if line:
                seen.append(line)
            if line == "readyok":
                return seen

    def start(self) -> None:
        with self._io_lock:
            if self.is_running():
                return
            cmd = self._build_command()
            cwd = self.config.resolved_working_dir() or None
            if cwd and not Path(cwd).is_dir():
                cwd = None
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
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
                    name=f"uci-stdout-{self.engine_id}",
                )
            if self._proc.stderr is not None:
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr,
                    args=(self._proc.stderr,),
                    name=f"uci-stderr-{self.engine_id}",
                    daemon=True,
                )
                self._stderr_thread.start()

            self.options = []
            self._send("uci")
            deadline = time.perf_counter() + self._startup_timeout_sec
            while True:
                rem = deadline - time.perf_counter()
                if rem <= 0.0:
                    self.close()
                    raise EngineTimeoutError(
                        f"UCI engine {self.engine_id!r} timed out waiting for uciok"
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
                elif line == "uciok":
                    break

            # Freed's Python UCI wrapper documents non-interruptible search (no go infinite),
            # whereas native standalone `freed.exe` / `freed` binaries support true `go infinite`.
            exe_name = Path(cmd[0]).name.lower() if cmd else ""
            if "freed" in self.name.lower() and "python" in exe_name:
                self._supports_infinite = False

            # Apply per-engine configured options first, then global overrides.
            for opt_name, opt_val in self.config.options.items():
                self._set_option_unlocked(opt_name, opt_val)
            self.apply_overrides(self._overrides)
            self._wait_ready(self._startup_timeout_sec)

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _format_option_value(self, value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    def _set_option_unlocked(self, name: str, value: Any) -> None:
        if not self.is_running():
            return
        val_str = self._format_option_value(value)
        self._applied_options[name] = value
        if name.lower() == "rules":
            self._current_rules_profile = val_str.lower()
        self._send(f"setoption name {name} value {val_str}")

    def set_option(self, name: str, value: Any) -> None:
        with self._io_lock:
            self._set_option_unlocked(name, value)
            if self.is_running():
                self._wait_ready(30.0)

    def new_game(self, rules_profile: str = "project") -> None:
        self.stop_search()
        with self._io_lock:
            if not self.is_running():
                self.start()
            known = {o.name.lower(): o.name for o in self.options}
            if rules_profile in ("project", "invincible2") and "rules" in known:
                if self._current_rules_profile != rules_profile:
                    self._set_option_unlocked(known["rules"], rules_profile)
            self._send("ucinewgame")
            # Re-apply OwnBook/BookFile if explicitly enabled (Freed ucinewgame resets OwnBook)
            for k, v in list(self._applied_options.items()):
                if k.lower() in ("ownbook", "bookfile", "bookpath", "bookmode", "bookseed"):
                    self._set_option_unlocked(k, v)
            self._wait_ready(self._startup_timeout_sec)

    def _send_position_unlocked(self, state: State, history: Sequence[Move]) -> None:
        if history and history_reaches_state(state, history):
            moves_text = " ".join(m.notation for m in history)
            self._send(f"position startpos moves {moves_text}")
        elif not history and state == initial_state():
            self._send("position startpos")
        else:
            self._send(f"position fen {format_position(state)}")

    def _build_go_command(self, tc: TimeControl, state: State) -> str:
        mode = tc.mode.lower()
        if mode == "depth":
            d = max(1, int(tc.depth or 8))
            return f"go depth {d}"
        if mode == "nodes":
            n = max(1, int(tc.nodes or 100_000))
            return f"go nodes {n}"
        if mode == "fischer":
            parts = [
                "go",
                f"btime {max(1, int(tc.btime_ms))}",
                f"wtime {max(1, int(tc.wtime_ms))}",
                f"binc {max(0, int(tc.binc_ms))}",
                f"winc {max(0, int(tc.winc_ms))}",
            ]
            if tc.movestogo is not None and tc.movestogo > 0:
                parts.append(f"movestogo {int(tc.movestogo)}")
            return " ".join(parts)
        if mode == "infinite":
            return "go infinite"
        mt = max(1, int(tc.effective_movetime_ms(state.turn)))
        return f"go movetime {mt}"

    def _run_go_unlocked(
        self,
        state: State,
        history: Sequence[Move],
        go_cmd: str,
        timeout_sec: float,
        on_info: Callable[[EngineInfo], None] | None = None,
    ) -> tuple[str, list[EngineInfo], str]:
        self._send_position_unlocked(state, history)
        self._searching.set()
        try:
            self._send(go_cmd)

            deadline = time.perf_counter() + timeout_sec
            infos: list[EngineInfo] = []
            last_wdl: str | None = None
            last_error: str = ""
            raw_move = ""

            while True:
                rem = deadline - time.perf_counter()
                if rem <= 0.0:
                    self._send_stop_best_effort()
                    raise EngineTimeoutError(
                        f"UCI engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s) on '{go_cmd}'"
                    )
                line = self._readline(rem)
                if not line:
                    continue
                if line.startswith("info string error:"):
                    last_error = line[len("info string error:") :].strip()
                    continue
                if line.startswith("info "):
                    parsed = parse_info_line(line, engine_id=self.engine_id, slot=self.slot)
                    if parsed is not None:
                        if parsed.wdl and parsed.depth == 0 and not parsed.pv_moves:
                            last_wdl = parsed.wdl
                            if infos:
                                infos[-1].wdl = last_wdl
                                if on_info is not None:
                                    on_info(infos[-1])
                        else:
                            if last_wdl and not parsed.wdl:
                                parsed.wdl = last_wdl
                            infos.append(parsed)
                            if on_info is not None:
                                on_info(parsed)
                elif line.startswith("bestmove "):
                    parts = line.split()
                    raw_move = parts[1] if len(parts) >= 2 else ""
                    break

            return raw_move, infos, last_error
        finally:
            self._searching.clear()

    def go(
        self,
        state: State,
        history: Sequence[Move],
        tc: TimeControl | dict[str, Any],
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
    ) -> SearchResult:
        tc = TimeControl.coerce(tc)
        self.stop_search()
        legal = legal_moves(state)
        if not legal:
            raise EngineProtocolError("go() called on terminal state with no legal moves")

        with self._io_lock:
            if not self.is_running():
                self.start()
            known = {o.name.lower(): o.name for o in self.options}
            if (
                rules_profile in ("project", "invincible2")
                and "rules" in known
                and self._current_rules_profile != rules_profile
            ):
                self._set_option_unlocked(known["rules"], rules_profile)
                self._wait_ready(self._startup_timeout_sec)

            t0 = time.perf_counter()
            go_cmd = self._build_go_command(tc, state)
            timeout_sec = tc.compute_hard_timeout_sec(state.turn)
            raw_move, infos, last_error = self._run_go_unlocked(
                state, history, go_cmd, timeout_sec, on_info=on_info
            )
            # Graceful fallback if engine rejected `go nodes` (e.g. Freed UCI)
            if (
                (not raw_move or raw_move == "(none)")
                and tc.mode == "nodes"
                and "unsupported go parameter" in last_error.lower()
            ):
                fallback_cmd = f"go movetime {max(50, int(tc.effective_movetime_ms(state.turn)))}"
                raw_move, infos, last_error = self._run_go_unlocked(
                    state, history, fallback_cmd, timeout_sec, on_info=on_info
                )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if not raw_move or raw_move == "(none)":
            raise EngineProtocolError(
                f"UCI engine {self.engine_id!r} returned no move ({raw_move!r}): {last_error}",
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
                        self._set_option_unlocked(known["multipv"], max(1, int(multipv)))
                    if (
                        rules_profile in ("project", "invincible2")
                        and "rules" in known
                        and self._current_rules_profile != rules_profile
                    ):
                        self._set_option_unlocked(known["rules"], rules_profile)
                        self._wait_ready(self._startup_timeout_sec)

                    if self._supports_infinite:
                        self._send_position_unlocked(state, history)
                        self._send("go infinite")
                        unsupported = False
                        while not self._analysis_stop.is_set():
                            try:
                                line = self._readline(0.25)
                            except EngineTimeoutError:
                                continue
                            if not line:
                                continue
                            if "unsupported go parameter: infinite" in line.lower():
                                unsupported = True
                            elif line.startswith("info "):
                                parsed = parse_info_line(
                                    line, engine_id=self.engine_id, slot=self.slot
                                )
                                if parsed is not None and on_info is not None:
                                    on_info(parsed)
                            elif line.startswith("bestmove "):
                                if unsupported:
                                    self._supports_infinite = False
                                break
                        if not unsupported:
                            if self._analysis_stop.is_set() and self.is_running():
                                try:
                                    self._send("stop")
                                    deadline = time.perf_counter() + 3.0
                                    while time.perf_counter() < deadline:
                                        ln = self._readline(0.5)
                                        if ln.startswith("bestmove "):
                                            break
                                except Exception:
                                    pass
                            return

                # Progressive deepening slices (TT reused across slices; stops cleanly between slices)
                slices = [
                    "go movetime 80",
                    "go movetime 200",
                    "go movetime 450",
                    "go movetime 900",
                    "go movetime 1800",
                    "go movetime 3500",
                    "go movetime 6000",
                ]
                for go_cmd in slices:
                    if self._analysis_stop.is_set() or not self.is_running():
                        break
                    with self._io_lock:
                        if self._analysis_stop.is_set() or not self.is_running():
                            break
                        self._run_go_unlocked(
                            state, history, go_cmd, timeout_sec=15.0, on_info=on_info
                        )
            except Exception as exc:
                self._record_debug("sys", f"analyze_infinite ended: {exc}")

        self._analysis_thread = threading.Thread(
            target=_worker,
            name=f"uci-analyze-{self.engine_id}",
            daemon=True,
        )
        self._analysis_thread.start()

    def stop_search(self) -> None:
        self._analysis_stop.set()
        th = self._analysis_thread
        if self._searching.is_set() and self._supports_infinite:
            self._send_stop_best_effort()
        if th is not None and th.is_alive():
            if self._supports_infinite:
                self._send_stop_best_effort()
            th.join(timeout=8.0)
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
            proc.wait(timeout=3.0)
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
