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
    sanitize_protocol_command,
    select_best_search_info,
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
        self._infinite_active = threading.Event()
        self._stop_send_lock = threading.Lock()
        self._stop_sent_for_search: bool = False
        self._supports_infinite: bool = True
        self._applied_options: dict[str, Any] = {}
        self._current_rules_profile: str = "project"
        self._current_multipv: int = 1
        self._active_threads: int = 1
        self._leader_only_live_info: bool = False
        self._smp_scale_factor: float = 1.0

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
        cleaned = sanitize_protocol_command(cmd)
        if not cleaned:
            return
        with self._stdin_lock:
            proc = self._proc
            if proc is None or proc.stdin is None:
                raise EngineProcessError(f"UCI engine {self.engine_id!r} is not running")
            if proc.poll() is not None:
                raise EngineProcessError(
                    f"UCI engine {self.engine_id!r} exited with code {proc.returncode}"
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
            try:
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

                # Initialize runtime defaults from discovered UCI options.
                self._active_threads = 1
                self._smp_scale_factor = 1.0
                self._current_multipv = 1
                for opt in self.options:
                    low_opt = opt.name.lower()
                    if low_opt == "threads" and opt.default is not None:
                        try:
                            self._active_threads = max(1, int(opt.default))
                            self._smp_scale_factor = float(self._active_threads)
                        except (TypeError, ValueError):
                            pass
                    elif low_opt == "multipv" and opt.default is not None:
                        try:
                            self._current_multipv = max(1, int(opt.default))
                        except (TypeError, ValueError):
                            pass

                # Freed's Python UCI wrapper reports already-aggregated SMP nodes and does not
                # support interruptible `go infinite`. Native standalone `freed.exe`/`freed`
                # binaries support true `go infinite` and emit Thread-0 (leader) nodes on live
                # `info depth` lines (with Freed V3.1 also emitting `info string smp_stats`).
                exe_name = Path(cmd[0]).name.lower() if cmd else ""
                is_python_wrapper = (
                    "python" in exe_name
                    or exe_name in ("py", "py.exe")
                    or any("makhos.cli" in tok for tok in cmd)
                )
                self._leader_only_live_info = False
                self._supports_infinite = True
                if "freed" in self.name.lower():
                    if is_python_wrapper:
                        self._supports_infinite = False
                        self._leader_only_live_info = False
                    else:
                        self._leader_only_live_info = True

                # Apply per-engine configured options first, then global overrides.
                for opt_name, opt_val in self.config.options.items():
                    self._set_option_unlocked(opt_name, opt_val)
                self.apply_overrides(self._overrides)
                self._wait_ready(self._startup_timeout_sec)
            except BaseException:
                self.close()
                raise

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _format_option_value(self, value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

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
        val_str = sanitize_protocol_command(self._format_option_value(value))
        self._applied_options[canon] = value
        low = canon.lower()
        if low == "rules":
            self._current_rules_profile = val_str.lower()
        elif low == "threads":
            try:
                self._active_threads = max(1, int(value))
                self._smp_scale_factor = float(self._active_threads)
            except (TypeError, ValueError):
                pass
        elif low == "multipv":
            try:
                self._current_multipv = max(1, int(value))
            except (TypeError, ValueError):
                pass
        if val_str:
            self._send(f"setoption name {canon} value {val_str}")
        else:
            self._send(f"setoption name {canon} value")

    def _scale_live_info(self, parsed: EngineInfo) -> None:
        """Scale Freed's Thread-0-only live `info depth` counters to full-SMP aggregate."""
        if not self._leader_only_live_info or self._active_threads <= 1:
            return
        scale = max(1.0, float(self._smp_scale_factor))
        if parsed.nodes > 0:
            parsed.nodes = int(round(parsed.nodes * scale))
        if parsed.nps > 0:
            parsed.nps = int(round(parsed.nps * scale))
        elif parsed.nodes > 0 and parsed.time_ms > 0:
            parsed.nps = int(parsed.nodes * 1000 // max(1, parsed.time_ms))

    def _merge_smp_stats(self, raw_line: str, target: EngineInfo) -> bool:
        """Apply exact hardware `agg_nodes` from `info string smp_stats` & calibrate ratio."""
        toks = raw_line.strip().split()
        agg_nodes = 0
        leader_nodes = 0
        smp_time = 0
        i = 3
        n = len(toks)
        while i + 1 < n:
            k = toks[i].lower()
            v = toks[i + 1]
            try:
                if k == "agg_nodes":
                    agg_nodes = int(v)
                elif k == "leader_nodes":
                    leader_nodes = int(v)
                elif k == "time":
                    smp_time = int(v)
            except ValueError:
                pass
            i += 2
        if agg_nodes <= 0:
            return False
        if leader_nodes > 0 and agg_nodes > leader_nodes * 1.25 and self._active_threads > 1:
            self._leader_only_live_info = True
            ratio = agg_nodes / float(leader_nodes)
            self._smp_scale_factor = max(1.0, min(float(self._active_threads) * 1.5, ratio))
        target.nodes = agg_nodes
        if smp_time > 0:
            target.time_ms = max(target.time_ms, smp_time)
        if target.time_ms > 0:
            target.nps = int(agg_nodes * 1000 // max(1, target.time_ms))
        return True

    def set_option(self, name: str, value: Any) -> None:
        # Stop active infinite analysis before acquiring _io_lock so setoption never deadlocks
        if self._analysis_thread is not None and self._analysis_thread.is_alive():
            self.stop_search()
        with self._io_lock:
            self._set_option_unlocked(name, value)
            if self.is_running():
                self._wait_ready(30.0)

    def clear_hash(self) -> None:
        self.stop_search()
        with self._io_lock:
            if not self.is_running():
                return
            known = {o.name.lower(): o.name for o in self.options}
            if "clear hash" in known:
                self._send(f"setoption name {known['clear hash']}")
                self._wait_ready(30.0)
            else:
                self.new_game(self._current_rules_profile)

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
                self._send(f"position fen {format_position(start_state)} moves {moves_text}")
                return
            if not history and state.board == start_state.board and state.turn == start_state.turn:
                self._send(f"position fen {format_position(start_state)}")
                return
        if history and history_reaches_state(state, history):
            moves_text = " ".join(m.notation for m in history)
            self._send(f"position startpos moves {moves_text}")
        elif not history and state == default_start:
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

    def _recover_from_go_timeout(self, grace_sec: float = 2.0) -> None:
        """Stop a timed-out search, drain bestmove briefly, or close the hung subprocess."""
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

    def _run_go_unlocked(
        self,
        state: State,
        history: Sequence[Move],
        go_cmd: str,
        timeout_sec: float,
        on_info: Callable[[EngineInfo], None] | None = None,
        start_state: State | None = None,
    ) -> tuple[str, list[EngineInfo], str]:
        self._send_position_unlocked(state, history, start_state=start_state)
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
                    self._recover_from_go_timeout(2.0)
                    raise EngineTimeoutError(
                        f"UCI engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s) on '{go_cmd}'"
                    )
                try:
                    line = self._readline(rem)
                except EngineTimeoutError as exc:
                    self._recover_from_go_timeout(2.0)
                    raise EngineTimeoutError(
                        f"UCI engine {self.engine_id!r} exceeded hard timeout ({timeout_sec:.1f}s) on '{go_cmd}'"
                    ) from exc
                if not line:
                    continue
                if line.startswith("info string error:"):
                    last_error = line[len("info string error:") :].strip()
                    continue
                if line.startswith("info "):
                    parsed = parse_info_line(line, engine_id=self.engine_id, slot=self.slot)
                    if parsed is not None:
                        if parsed.raw_line.startswith("info string smp_stats "):
                            target = select_best_search_info(infos)
                            if target is not None:
                                if self._merge_smp_stats(parsed.raw_line, target) and on_info is not None:
                                    on_info(target)
                            elif parsed.nodes > 0:
                                infos.append(parsed)
                                if on_info is not None:
                                    on_info(parsed)
                        elif parsed.wdl and parsed.depth == 0 and not parsed.pv_moves:
                            last_wdl = parsed.wdl
                            target = select_best_search_info(infos)
                            if target is not None:
                                target.wdl = last_wdl
                                if on_info is not None:
                                    on_info(target)
                        else:
                            self._scale_live_info(parsed)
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
        start_state: State | None = None,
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
            options_changed = False
            if "multipv" in known and self._current_multipv > 1:
                self._set_option_unlocked(known["multipv"], 1)
                options_changed = True
            if (
                rules_profile in ("project", "invincible2")
                and "rules" in known
                and self._current_rules_profile != rules_profile
            ):
                self._set_option_unlocked(known["rules"], rules_profile)
                options_changed = True
            if options_changed:
                self._wait_ready(self._startup_timeout_sec)

            t0 = time.perf_counter()
            go_cmd = self._build_go_command(tc, state)
            timeout_sec = tc.compute_hard_timeout_sec(state.turn)
            raw_move, infos, last_error = self._run_go_unlocked(
                state,
                history,
                go_cmd,
                timeout_sec,
                on_info=on_info,
                start_state=start_state,
            )
            # Graceful fallback if engine rejected `go nodes` (e.g. Freed UCI)
            if (
                (not raw_move or raw_move == "(none)")
                and tc.mode == "nodes"
                and "unsupported go parameter" in last_error.lower()
            ):
                fallback_cmd = f"go movetime {max(50, int(tc.effective_movetime_ms(state.turn)))}"
                raw_move, infos, last_error = self._run_go_unlocked(
                    state,
                    history,
                    fallback_cmd,
                    timeout_sec,
                    on_info=on_info,
                    start_state=start_state,
                )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

        if not raw_move or raw_move == "(none)":
            raise EngineProtocolError(
                f"UCI engine {self.engine_id!r} returned no move ({raw_move!r}): {last_error}",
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
                    options_changed = False
                    if "multipv" in known:
                        req_mpv = max(1, int(multipv))
                        if self._current_multipv != req_mpv:
                            self._set_option_unlocked(known["multipv"], req_mpv)
                            options_changed = True
                    if (
                        rules_profile in ("project", "invincible2")
                        and "rules" in known
                        and self._current_rules_profile != rules_profile
                    ):
                        self._set_option_unlocked(known["rules"], rules_profile)
                        options_changed = True
                    if options_changed:
                        self._wait_ready(self._startup_timeout_sec)

                    if self._analysis_stop.is_set() or not self.is_running():
                        return

                    if self._supports_infinite:
                        self._send_position_unlocked(state, history, start_state=start_state)
                        with self._stop_send_lock:
                            self._stop_sent_for_search = False
                        self._send("go infinite")
                        self._infinite_active.set()
                        unsupported = False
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
                                if "unsupported go parameter: infinite" in line.lower():
                                    unsupported = True
                                elif line.startswith("info "):
                                    parsed = parse_info_line(
                                        line, engine_id=self.engine_id, slot=self.slot
                                    )
                                    if parsed is not None:
                                        if parsed.raw_line.startswith("info string smp_stats "):
                                            if last_emitted is not None and self._merge_smp_stats(
                                                parsed.raw_line, last_emitted
                                            ):
                                                if on_info is not None:
                                                    on_info(last_emitted)
                                        elif parsed.wdl and parsed.depth == 0 and not parsed.pv_moves:
                                            last_wdl = parsed.wdl
                                            if last_emitted is not None:
                                                last_emitted.wdl = last_wdl
                                                if on_info is not None:
                                                    on_info(last_emitted)
                                        else:
                                            self._scale_live_info(parsed)
                                            if last_wdl and not parsed.wdl:
                                                parsed.wdl = last_wdl
                                            last_emitted = parsed
                                            if on_info is not None:
                                                on_info(parsed)
                                elif line.startswith("bestmove "):
                                    got_bestmove = True
                                    if unsupported:
                                        self._supports_infinite = False
                                    break
                            if not unsupported:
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
                                            if not ln:
                                                continue
                                            if ln.startswith("info string smp_stats "):
                                                if last_emitted is not None and self._merge_smp_stats(
                                                    ln, last_emitted
                                                ):
                                                    if on_info is not None:
                                                        on_info(last_emitted)
                                            elif ln.startswith("bestmove "):
                                                got_bestmove = True
                                                break
                                    except Exception:
                                        pass
                                return
                        finally:
                            self._infinite_active.clear()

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
                            state,
                            history,
                            go_cmd,
                            timeout_sec=15.0,
                            on_info=on_info,
                            start_state=start_state,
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
        if th is not None and th is not threading.current_thread() and th.is_alive():
            if self._supports_infinite and self._infinite_active.is_set():
                self._send_stop_once()
            th.join(timeout=8.0)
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
            # Drain immediate response lines so replies reach debug_log and don't poison stdout.
            if low == "isready":
                stop_tokens: tuple[str, ...] = ("readyok",)
                first_wait, idle_wait, max_wait = 2.0, 0.15, 2.5
            elif low == "uci":
                stop_tokens = ("uciok",)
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

    def metadata(self) -> dict[str, Any]:
        meta = super().metadata()
        meta["threads"] = self._active_threads
        meta["applied_options"] = dict(self._applied_options)
        return meta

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
