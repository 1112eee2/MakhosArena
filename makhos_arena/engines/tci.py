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
    sanitize_protocol_command,
    select_best_search_info,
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
        self._infinite_active = threading.Event()
        self._stop_send_lock = threading.Lock()
        self._stop_sent_for_search: bool = False
        self._applied_options: dict[str, Any] = {}
        self._current_multipv: int = 1

    def _drain_stderr(self, stream: Any) -> None:
        try:
            for line in iter(stream.readline, ""):
                text = line.rstrip("\r\n")
                if text:
                    self._record_debug("err", text)
        except Exception:
            pass

    def _send(self, cmd: str) -> None:
        cleaned = sanitize_protocol_command(cmd)
        if not cleaned:
            return
        with self._stdin_lock:
            proc = self._proc
            if proc is None or proc.stdin is None:
                raise EngineProcessError(f"TCI engine {self.engine_id!r} is not running")
            if proc.poll() is not None:
                raise EngineProcessError(
                    f"TCI engine {self.engine_id!r} exited with code {proc.returncode}"
                )
            self._record_debug("out", cleaned)
            proc.stdin.write(cleaned + "\n")
            proc.stdin.flush()

    def _send_stop_best_effort(self) -> None:
        try:
            if self.is_running():
                self._send("stop")
        except Exception:
            pass

    def _send_stop_once(self) -> None:
        with self._stop_send_lock:
            if self._stop_sent_for_search:
                return
            self._stop_sent_for_search = True
        self._send_stop_best_effort()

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
            try:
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

                self._current_multipv = 1
                for opt in self.options:
                    if opt.name.lower() == "multipv" and opt.default is not None:
                        try:
                            self._current_multipv = max(1, int(opt.default))
                        except (TypeError, ValueError):
                            pass
                        break

                # Always enforce Thai ruleset first, then configured options & overrides
                known = {o.name.lower(): o.name for o in self.options}
                if "ruleset" in known:
                    self._set_option_unlocked(known["ruleset"], "thai")
                for opt_name, opt_val in self.config.options.items():
                    self._set_option_unlocked(opt_name, opt_val)
                self.apply_overrides(self._overrides)
                self._wait_ready(self._startup_timeout_sec)
            except BaseException:
                self.close()
                raise

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _canonical_option_name(self, name: str) -> str:
        known = {o.name.lower(): o.name for o in self.options}
        return known.get(name.strip().lower(), name.strip())

    def _set_option_unlocked(self, name: str, value: Any) -> None:
        if not self.is_running():
            return
        canon = sanitize_protocol_command(self._canonical_option_name(name))
        if not canon:
            return
        if value is None:
            self._send(f"setoption name {canon}")
            return
        raw_val = (
            "true"
            if isinstance(value, bool) and value
            else ("false" if isinstance(value, bool) else str(value))
        )
        val_str = sanitize_protocol_command(raw_val)
        self._applied_options[canon] = value
        if canon.lower() == "multipv":
            try:
                self._current_multipv = max(1, int(value))
            except (TypeError, ValueError):
                pass
        if val_str:
            self._send(f"setoption name {canon} value {val_str}")
        else:
            self._send(f"setoption name {canon} value")

    def set_option(self, name: str, value: Any) -> None:
        if self._analysis_thread is not None and self._analysis_thread.is_alive():
            self.stop_search()
        with self._io_lock:
            if not self.is_running():
                return
            self._set_option_unlocked(name, value)
            self._wait_ready(15.0)

    def new_game(self, rules_profile: str = "project") -> None:
        del rules_profile
        self.stop_search()
        with self._io_lock:
            if not self.is_running():
                self.start()
            self._send("tcinewgame")
            self._wait_ready(self._startup_timeout_sec)

    def _send_position_unlocked(
        self,
        state: State,
        history: Sequence[Move],
        start_state: State | None = None,
    ) -> None:
        default_start = initial_state()
        if start_state is not None and (
            start_state.board != default_start.board
            or start_state.turn != default_start.turn
            or start_state.reversible_plies != 0
        ):
            if history and history_reaches_state(state, history, start_state=start_state):
                moves_text = " ".join(m.notation for m in history)
                self._send(f"position fen {state_to_tci_fen(start_state)} moves {moves_text}")
                return
            if not history and state.board == start_state.board and state.turn == start_state.turn:
                self._send(f"position fen {state_to_tci_fen(start_state)}")
                return
        if history and history_reaches_state(state, history):
            moves_text = " ".join(m.notation for m in history)
            self._send(f"position startpos moves {moves_text}")
        elif not history and state == default_start:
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

    def _recover_from_go_timeout(self, grace_sec: float = 2.0) -> None:
        self._send_stop_best_effort()
        got_bestmove = False
        deadline = time.perf_counter() + grace_sec
        while time.perf_counter() < deadline and self.is_running():
            rem = min(0.25, max(0.01, deadline - time.perf_counter()))
            try:
                ln = self._readline(rem)
            except EngineTimeoutError:
                continue
            except EngineProcessError:
                break
            if ln.startswith("bestmove "):
                got_bestmove = True
                break
        if not got_bestmove:
            self.close()

    def go(
        self,
        state: State,
        history: Sequence[Move],
        tc: TimeControl | dict[str, Any],
        on_info: Callable[[EngineInfo], None] | None = None,
        rules_profile: str = "project",
        start_state: State | None = None,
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
            known = {o.name.lower(): o.name for o in self.options}
            if "multipv" in known and self._current_multipv > 1:
                self._set_option_unlocked(known["multipv"], 1)
                self._wait_ready(15.0)
            t0 = time.perf_counter()
            self._send_position_unlocked(state, history, start_state=start_state)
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
                        self._recover_from_go_timeout(2.0)
                        raise EngineTimeoutError(
                            f"TCI engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s)"
                        )
                    try:
                        line = self._readline(rem)
                    except EngineTimeoutError as exc:
                        self._recover_from_go_timeout(2.0)
                        raise EngineTimeoutError(
                            f"TCI engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s)"
                        ) from exc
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
        best_info = select_best_search_info(infos) or EngineInfo(
            time_ms=int(elapsed_ms),
            pv_moves=[move.notation],
            engine_id=self.engine_id,
            slot=self.slot,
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
        start_state: State | None = None,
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
                    if self._analysis_stop.is_set() or not self.is_running():
                        return
                    known = {o.name.lower(): o.name for o in self.options}
                    if "multipv" in known:
                        req_mpv = max(1, int(multipv))
                        if self._current_multipv != req_mpv:
                            self._set_option_unlocked(known["multipv"], req_mpv)
                            self._wait_ready(10.0)
                    if self._analysis_stop.is_set() or not self.is_running():
                        return
                    self._send_position_unlocked(state, history, start_state=start_state)
                    with self._stop_send_lock:
                        self._stop_sent_for_search = False
                    self._send("go infinite")
                    self._infinite_active.set()
                    got_bestmove = False
                    last_emitted: EngineInfo | None = None
                    last_wdl: str | None = None
                    try:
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
                                if parsed is not None:
                                    if parsed.wdl and parsed.depth == 0 and not parsed.pv_moves:
                                        last_wdl = parsed.wdl
                                        if last_emitted is not None:
                                            last_emitted.wdl = last_wdl
                                            if on_info is not None:
                                                on_info(last_emitted)
                                    else:
                                        if last_wdl and not parsed.wdl:
                                            parsed.wdl = last_wdl
                                        last_emitted = parsed
                                        if on_info is not None:
                                            on_info(parsed)
                            elif line.startswith("bestmove "):
                                got_bestmove = True
                                break

                        if not got_bestmove and self.is_running():
                            try:
                                self._send_stop_once()
                                deadline = time.perf_counter() + 3.0
                                while time.perf_counter() < deadline:
                                    rem = min(0.25, max(0.01, deadline - time.perf_counter()))
                                    try:
                                        ln = self._readline(rem)
                                    except EngineTimeoutError:
                                        continue
                                    if ln.startswith("bestmove "):
                                        got_bestmove = True
                                        break
                            except Exception:
                                pass
                    finally:
                        self._infinite_active.clear()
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
        if th is not None and th is not threading.current_thread() and th.is_alive():
            if self._infinite_active.is_set():
                self._send_stop_once()
            th.join(timeout=5.0)
        if th is not threading.current_thread():
            self._analysis_thread = None

    def send_raw(self, cmd: str) -> None:
        cleaned = sanitize_protocol_command(cmd)
        if not cleaned:
            return
        low = cleaned.lower()
        if low == "stop":
            self._analysis_stop.set()
            self._send_stop_best_effort()
            return
        if self._analysis_thread is not None and self._analysis_thread.is_alive():
            self.stop_search()
        with self._io_lock:
            if not self.is_running():
                self.start()
            self._send(cleaned)
            if low == "isready":
                stop_tokens: tuple[str, ...] = ("readyok",)
                first_wait, idle_wait, max_wait = 2.0, 0.15, 2.5
            elif low == "tci":
                stop_tokens = ("tciok",)
                first_wait, idle_wait, max_wait = 2.0, 0.15, 3.0
            elif low.startswith("go "):
                stop_tokens = ("bestmove ",)
                first_wait, idle_wait, max_wait = 0.5, 0.15, 2.0
            else:
                stop_tokens = ()
                first_wait, idle_wait, max_wait = 0.15, 0.08, 1.0
            deadline = time.perf_counter() + max_wait
            got_any = False
            while time.perf_counter() < deadline and self.is_running():
                rem = max(0.01, deadline - time.perf_counter())
                wait_s = min(rem, idle_wait if got_any else first_wait)
                try:
                    ln = self._readline(wait_s)
                except (EngineTimeoutError, EngineProcessError):
                    break
                got_any = True
                if any(
                    (ln == tok if not tok.endswith(" ") else ln.startswith(tok))
                    for tok in stop_tokens
                ):
                    break

    def close(self) -> None:
        self.stop_search()
        self._searching.clear()
        self._infinite_active.clear()
        with self._stdin_lock:
            proc = self._proc
            self._proc = None
            if proc is not None and proc.poll() is None and proc.stdin is not None:
                try:
                    self._record_debug("out", "quit")
                    proc.stdin.write("quit\n")
                    proc.stdin.flush()
                except Exception:
                    pass
        reader = self._stdout_reader
        self._stdout_reader = None
        if reader is not None:
            reader.close()
        if proc is None:
            return
        try:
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
