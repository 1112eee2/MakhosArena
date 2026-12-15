/**
 * MakhosArena Desktop GUI Controller (Pure ES2022, Zero External Dependencies).
 * Connects all 5 workspaces to ArenaServer REST + WebSocket `/ws`.
 */
(function (global) {
  'use strict';

  const { MakhosBoard, SoundEngine, EMPTY, RED_MAN, BLACK_MAN, RED_KING, BLACK_KING } = global.MakhosBoard;
  const { renderEvalChart, renderTimeChart } = global.MakhosCharts;
  const I18n = global.MakhosI18n;

  const $ = (id) => document.getElementById(id);

  const state = {
    ws: null,
    wsReconnectTimer: null,
    activeWorkspace: 'play',
    engines: [],
    overrides: { hash_mb: 64, threads: 1, own_book: false, tb_dir: '', isa_tier: 'auto' },
    settings: {
      ui_theme: 'dark',
      board_theme: 'wood',
      language: 'th',
      sounds: true,
      show_coords: true,
      show_arrows: true,
    },

    // Active game & replay timeline
    game: {
      rules_profile: 'project',
      start_fen: '',
      fen: '',
      board: new Array(32).fill(EMPTY),
      turn: 'black',
      reversible_plies: 0,
      ply: 0,
      legal_moves: [],
      terminal: false,
      winner: null,
      reason: '',
      result: '*',
      moves: [],        // [{ ply, player, notation, path, captures, promotes, comment, nag, eval_cp, time_ms, fen_after, board_after, turn_after, reversible_plies }]
      states: [],       // snapshot at ply 0..N
      viewPly: 0,
      black_name: 'Human',
      white_name: 'Human',
      tags: {},
    },

    // Match loop / clock state
    match: {
      active: false,
      mode: 'human_engine',
      black_player: 'human',
      white_player: 'human',
      tc_mode: 'movetime',
      movetime_ms: 300,
      base_sec: 60,
      inc_ms: 500,
      depth: 10,
      black_ms: 60000,
      white_ms: 60000,
      thinking: false,
      autoplayTimer: null,
      clockTimer: null,
      lastTickAt: null,
    },

    // Dual-engine analysis state
    analysis: {
      1: { running: false, engine_id: '', lines: {}, meta: 'Idle' },
      2: { running: false, engine_id: '', lines: {}, meta: 'Idle' },
    },

    // Console logs per engine
    consoleLogs: [],

    // Database workspace
    db: {
      rawPgn: '',
      games: [],
      filtered: [],
      selectedIndex: -1,
      summary: null,
    },

    // Tournament workspace
    tournaments: [],
    activeTournamentId: null,
    activeTournament: null,

    // Board Editor state
    editor: {
      board: new Array(32).fill(EMPTY),
      turn: 'black',
      reversible_plies: 0,
      brush: BLACK_MAN,
    },

    // Modal state
    editingEngineId: null,
  };

  let mainBoard = null;
  let editorBoard = null;
  const sfx = new SoundEngine();

  // ---------------------------------------------------------------------------
  // Utilities & HTTP
  // ---------------------------------------------------------------------------
  function setStatus(msg) {
    const el = $('status-message');
    if (el) el.textContent = msg;
  }

  async function api(method, path, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    const text = await resp.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch (_) {
      data = { raw: text };
    }
    if (!resp.ok) {
      throw new Error(data.error || data.detail || `HTTP ${resp.status}`);
    }
    return data;
  }

  function formatClock(ms) {
    const clamped = Math.max(0, Math.round(ms));
    const totalSec = clamped / 1000;
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    const whole = Math.floor(secs);
    const tenths = Math.floor((secs - whole) * 10);
    return `${String(mins).padStart(2, '0')}:${String(whole).padStart(2, '0')}.${tenths}`;
  }

  function countPieces(board) {
    let bm = 0, bk = 0, rm = 0, rk = 0;
    for (const p of board) {
      if (p === BLACK_MAN) bm++;
      else if (p === BLACK_KING) bk++;
      else if (p === RED_MAN) rm++;
      else if (p === RED_KING) rk++;
    }
    return { bm, bk, rm, rk };
  }

  function escapeHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function downloadBlob(filename, content, mime = 'text/plain;charset=utf-8') {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // ---------------------------------------------------------------------------
  // Theme, Language & Workspace Switching
  // ---------------------------------------------------------------------------
  function applySettings() {
    document.documentElement.setAttribute('data-theme', state.settings.ui_theme || 'dark');
    if (I18n && state.settings.language) {
      I18n.setLang(state.settings.language);
    }
    sfx.enabled = state.settings.sounds !== false;
    if (mainBoard) {
      mainBoard.setTheme(state.settings.board_theme || 'wood');
      mainBoard.setShowCoords(state.settings.show_coords !== false);
      mainBoard.setShowArrows(state.settings.show_arrows !== false);
    }
    if (editorBoard) {
      editorBoard.setTheme(state.settings.board_theme || 'wood');
      editorBoard.setShowCoords(state.settings.show_coords !== false);
    }
    // Sync form controls
    if ($('set-ui-theme')) $('set-ui-theme').value = state.settings.ui_theme || 'dark';
    if ($('set-board-theme')) $('set-board-theme').value = state.settings.board_theme || 'wood';
    if ($('set-language')) $('set-language').value = state.settings.language || 'th';
    if ($('set-sounds')) $('set-sounds').checked = state.settings.sounds !== false;
    if ($('set-coords')) $('set-coords').checked = state.settings.show_coords !== false;
    if ($('set-arrows')) $('set-arrows').checked = state.settings.show_arrows !== false;
  }

  function switchWorkspace(ws) {
    state.activeWorkspace = ws;
    document.querySelectorAll('.ws-tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.ws === ws);
    });
    document.querySelectorAll('.workspace').forEach((sec) => {
      sec.classList.toggle('active', sec.id === `ws-${ws}`);
    });
    if (ws === 'editor') renderEditorBoard();
    if (ws === 'database') refreshLocalPgnList();
    if (ws === 'tournament') refreshTournaments();
  }

  function switchRightTab(tab) {
    document.querySelectorAll('.rtab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.rtab === tab);
    });
    document.querySelectorAll('.rtab-pane').forEach((pane) => {
      pane.classList.toggle('active', pane.id === `rtab-${tab}`);
    });
    if (tab === 'charts') renderCharts();
  }

  // ---------------------------------------------------------------------------
  // WebSocket Live Stream
  // ---------------------------------------------------------------------------
  function connectWebSocket() {
    if (state.wsReconnectTimer) {
      clearTimeout(state.wsReconnectTimer);
      state.wsReconnectTimer = null;
    }
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    state.ws = ws;

    ws.onopen = () => {
      const pill = $('ws-status-pill');
      const txt = $('ws-status-text');
      if (pill) pill.classList.add('ok');
      if (txt) txt.textContent = I18n.t('ws_connected');
    };

    ws.onclose = () => {
      const pill = $('ws-status-pill');
      const txt = $('ws-status-text');
      if (pill) pill.classList.remove('ok');
      if (txt) txt.textContent = I18n.t('ws_disconnected');
      state.wsReconnectTimer = setTimeout(connectWebSocket, 1800);
    };

    ws.onerror = () => {};

    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch (_) {
        return;
      }
      handleWsEvent(msg);
    };
  }

  function handleWsEvent(msg) {
    const type = msg.type;
    if (type === 'analysis_info') {
      handleAnalysisInfo(msg);
    } else if (type === 'debug_log') {
      appendConsoleLog(msg);
    } else if (type === 'tournament_update') {
      handleTournamentUpdate(msg);
    } else if (type === 'annotate_progress') {
      setStatus(`Annotating ply ${msg.ply}/${msg.total}...`);
    } else if (type === 'game_update' && msg.state) {
      applyServerGameState(msg.state);
    }
  }

  // ---------------------------------------------------------------------------
  // Play & Analyze State Rendering
  // ---------------------------------------------------------------------------
  function getViewedSnapshot() {
    const idx = Math.max(0, Math.min(state.game.viewPly, state.game.states.length - 1));
    return state.game.states[idx] || {
      board: state.game.board,
      turn: state.game.turn,
      fen: state.game.fen,
      reversible_plies: state.game.reversible_plies,
      legal_moves: state.game.legal_moves,
      last_move: null,
    };
  }

  function isViewingLatest() {
    return state.game.viewPly >= state.game.states.length - 1;
  }

  function currentSideController(turn) {
    if (state.match.mode === 'analysis') return 'human';
    return turn === 'black' ? state.match.black_player : state.match.white_player;
  }

  function renderMainGame() {
    const snap = getViewedSnapshot();
    const atLatest = isViewingLatest();
    const canHumanMove = atLatest && !state.game.terminal && !state.match.thinking
      && (state.match.mode === 'analysis' || currentSideController(snap.turn) === 'human');

    mainBoard.setInteractive(canHumanMove);
    mainBoard.setState({
      board: snap.board,
      turn: snap.turn,
      legalMoves: atLatest ? (snap.legal_moves || state.game.legal_moves || []) : [],
      lastMove: snap.last_move || null,
    });

    // Player bars & piece counts
    const counts = countPieces(snap.board);
    const flipped = mainBoard.flipped;
    const blackName = state.game.black_name || playerLabel(state.match.black_player);
    const whiteName = state.game.white_name || playerLabel(state.match.white_player);

    const topIsBlack = flipped;
    $('top-color-dot').textContent = topIsBlack ? '🔴' : '⚫';
    $('bottom-color-dot').textContent = topIsBlack ? '⚫' : '🔴';
    $('top-player-name').textContent = topIsBlack ? blackName : whiteName;
    $('bottom-player-name').textContent = topIsBlack ? whiteName : blackName;
    $('top-piece-count').textContent = topIsBlack ? `${counts.bm}M ${counts.bk}K` : `${counts.rm}M ${counts.rk}K`;
    $('bottom-piece-count').textContent = topIsBlack ? `${counts.rm}M ${counts.rk}K` : `${counts.bm}M ${counts.bk}K`;

    $('player-bar-top').classList.toggle('active-turn', !state.game.terminal && ((topIsBlack && snap.turn === 'black') || (!topIsBlack && snap.turn === 'red')));
    $('player-bar-bottom').classList.toggle('active-turn', !state.game.terminal && ((!topIsBlack && snap.turn === 'black') || (topIsBlack && snap.turn === 'red')));

    renderClocks();

    // Status badge & game info
    const badge = $('game-status-badge');
    if (state.game.terminal) {
      badge.textContent = `${state.game.result} (${state.game.reason || 'over'})`;
      badge.className = 'badge warn';
    } else if (state.match.thinking) {
      badge.textContent = 'Thinking…';
      badge.className = 'badge';
    } else {
      badge.textContent = atLatest ? 'Live' : `Replay ${state.game.viewPly}/${state.game.moves.length}`;
      badge.className = 'badge pass';
    }

    $('play-ply-counter').textContent = `Ply ${state.game.viewPly} / ${state.game.moves.length}`;
    $('play-info-summary').textContent =
      `Turn: ${snap.turn === 'black' ? 'Black (1st)' : 'Red (2nd)'} · ` +
      `B:${counts.bm + counts.bk} R:${counts.rm + counts.rk} · ` +
      `Rev: ${snap.reversible_plies ?? 0} · Rules: ${state.game.rules_profile}`;

    // Legal & FEN tab
    $('play-fen-input').value = snap.fen || state.game.fen || '';
    $('position-metrics').textContent =
      `Legal moves: ${(snap.legal_moves || []).length} | Reversible plies: ${snap.reversible_plies ?? 0} | Result: ${state.game.result}`;

    const chipsEl = $('legal-moves-chips');
    chipsEl.innerHTML = '';
    for (const mv of (snap.legal_moves || [])) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-sm';
      btn.style.fontFamily = 'var(--font-mono)';
      btn.textContent = mv.notation;
      btn.disabled = !canHumanMove;
      btn.addEventListener('click', () => submitHumanMove(mv));
      chipsEl.appendChild(btn);
    }

    // Move list & active comment input
    renderMoveList();
    renderCharts();
    syncCommentInputs();
    updateEvalBarFromCurrentPly();
  }

  function renderClocks() {
    const topIsBlack = mainBoard && mainBoard.flipped;
    const topMs = topIsBlack ? state.match.black_ms : state.match.white_ms;
    const botMs = topIsBlack ? state.match.white_ms : state.match.black_ms;
    $('clock-top').textContent = formatClock(topMs);
    $('clock-bottom').textContent = formatClock(botMs);
  }

  function renderMoveList() {
    const host = $('move-list');
    host.innerHTML = '';
    const moves = state.game.moves;
    for (let i = 0; i < moves.length; i += 2) {
      const row = document.createElement('div');
      row.className = 'move-row';
      const num = document.createElement('span');
      num.style.color = 'var(--text-dim)';
      num.textContent = `${Math.floor(i / 2) + 1}.`;
      row.appendChild(num);

      for (let j = 0; j < 2; j++) {
        const mv = moves[i + j];
        const cell = document.createElement('div');
        if (mv) {
          const ply = i + j + 1;
          cell.className = 'move-ply' + (state.game.viewPly === ply ? ' active' : '');
          const nag = mv.nag ? ` ${mv.nag}` : '';
          const ev = (mv.eval_cp !== null && mv.eval_cp !== undefined)
            ? ` (${(mv.eval_cp / 100).toFixed(2)})`
            : '';
          cell.innerHTML = `<span>${escapeHtml(mv.notation)}${escapeHtml(nag)}</span>` +
            (mv.comment || ev ? `<span class="move-note">${escapeHtml((ev + ' ' + (mv.comment || '')).trim())}</span>` : '');
          cell.addEventListener('click', () => jumpToPly(ply));
        }
        row.appendChild(cell);
      }
      host.appendChild(row);
    }
    const active = host.querySelector('.move-ply.active');
    if (active) active.scrollIntoView({ block: 'nearest' });
  }

  function syncCommentInputs() {
    const mv = state.game.moves[state.game.viewPly - 1];
    $('move-comment-input').value = mv ? (mv.comment || '') : '';
    $('move-nag-select').value = mv ? (mv.nag || '') : '';
  }

  function renderCharts() {
    const pts = state.game.moves.map((m, idx) => ({
      ply: idx + 1,
      notation: m.notation,
      player: m.player,
      cp: m.eval_cp !== undefined ? m.eval_cp : null,
      time_ms: m.time_ms !== undefined ? m.time_ms : null,
      classification: m.nag || '',
    }));
    renderEvalChart($('eval-chart'), pts, state.game.viewPly, jumpToPly);
    renderTimeChart($('time-chart'), pts, state.game.viewPly, jumpToPly);
  }

  function setEvalBar(cpFirstMover, scoreText) {
    const clamped = Math.max(-1000, Math.min(1000, Number(cpFirstMover) || 0));
    const pct = 50 + (clamped / 1000) * 46;
    $('eval-bar-fill').style.height = `${pct.toFixed(1)}%`;
    $('eval-bar-label').textContent = scoreText || `${cpFirstMover >= 0 ? '+' : ''}${(cpFirstMover / 100).toFixed(2)}`;
  }

  function updateEvalBarFromCurrentPly() {
    const mv = state.game.moves[state.game.viewPly - 1];
    if (mv && mv.eval_cp !== null && mv.eval_cp !== undefined) {
      setEvalBar(mv.eval_cp);
    }
  }

  function playerLabel(id) {
    if (!id || id === 'human') return I18n.t('human');
    const eng = state.engines.find((e) => e.id === id);
    return eng ? eng.name : id;
  }

  function applyServerGameState(data, opts = {}) {
    state.game.rules_profile = data.rules_profile || state.game.rules_profile;
    state.game.start_fen = data.start_fen || state.game.start_fen || data.fen;
    state.game.fen = data.fen;
    state.game.board = data.board;
    state.game.turn = data.turn;
    state.game.reversible_plies = data.reversible_plies ?? 0;
    state.game.ply = data.ply ?? 0;
    state.game.legal_moves = data.legal_moves || [];
    state.game.terminal = Boolean(data.terminal);
    state.game.winner = data.winner ?? null;
    state.game.reason = data.reason || '';
    state.game.result = data.result || '*';
    if (data.moves) state.game.moves = data.moves;
    if (data.states) {
      state.game.states = data.states;
    } else if (opts.resetTimeline) {
      state.game.states = [{
        board: data.board.slice(),
        turn: data.turn,
        fen: data.fen,
        reversible_plies: data.reversible_plies ?? 0,
        legal_moves: data.legal_moves || [],
        last_move: null,
      }];
      state.game.moves = [];
    }
    if (data.black_name) state.game.black_name = data.black_name;
    if (data.white_name) state.game.white_name = data.white_name;
    if (data.tags) state.game.tags = data.tags;

    state.game.viewPly = Math.max(0, state.game.states.length - 1);
    renderMainGame();

    if (opts.restartAnalysis) {
      restartActiveAnalysisSlots();
    }
  }

  function jumpToPly(ply) {
    stopAutoplay();
    const clamped = Math.max(0, Math.min(ply, state.game.states.length - 1));
    state.game.viewPly = clamped;
    renderMainGame();
    restartActiveAnalysisSlots();
  }

  function stopAutoplay() {
    if (state.match.autoplayTimer) {
      clearInterval(state.match.autoplayTimer);
      state.match.autoplayTimer = null;
      $('btn-nav-autoplay').textContent = '▶';
    }
  }

  function toggleAutoplay() {
    if (state.match.autoplayTimer) {
      stopAutoplay();
      return;
    }
    if (state.game.viewPly >= state.game.states.length - 1) {
      state.game.viewPly = 0;
      renderMainGame();
    }
    $('btn-nav-autoplay').textContent = '⏸';
    state.match.autoplayTimer = setInterval(() => {
      if (state.game.viewPly < state.game.states.length - 1) {
        state.game.viewPly++;
        renderMainGame();
      } else {
        stopAutoplay();
      }
    }, 650);
  }

  // ---------------------------------------------------------------------------
  // Game Actions & Engine Move Loop
  // ---------------------------------------------------------------------------
  async function startNewGame(customFen) {
    stopMatchLoop();
    stopAutoplay();
    const rules_profile = $('play-rules').value || 'project';
    const baseMs = Math.max(5, Number($('play-base-sec').value) || 60) * 1000;
    state.match.black_ms = baseMs;
    state.match.white_ms = baseMs;
    state.game.black_name = playerLabel($('play-black-player').value);
    state.game.white_name = playerLabel($('play-white-player').value);
    try {
      const data = await api('POST', '/api/game/new', {
        rules_profile,
        fen: customFen || undefined,
        black_name: state.game.black_name,
        white_name: state.game.white_name,
      });
      applyServerGameState(data, { resetTimeline: !data.states, restartAnalysis: true });
      mainBoard.setPvArrows([]);
      setStatus(`New game ready (${rules_profile})`);
    } catch (err) {
      setStatus(`New game error: ${err.message}`);
    }
  }

  async function submitHumanMove(mv) {
    if (!isViewingLatest() || state.game.terminal || state.match.thinking) return;
    try {
      const data = await api('POST', '/api/game/move', {
        notation: mv.notation,
        path: mv.path,
      });
      playSoundForMove(mv, data.terminal);
      mainBoard.setPvArrows([]);
      applyServerGameState(data, { restartAnalysis: true });
      if (state.match.active && !data.terminal) {
        maybeTriggerEngineTurn();
      }
    } catch (err) {
      setStatus(`Illegal move: ${err.message}`);
    }
  }

  function playSoundForMove(mv, terminal) {
    if (terminal) {
      sfx.play('gameover');
    } else if (mv && mv.promotes) {
      sfx.play('promote');
    } else if (mv && (mv.is_capture || (mv.captures && mv.captures.length > 0))) {
      sfx.play('capture');
    } else {
      sfx.play('move');
    }
  }

  function readMatchSettingsFromUI() {
    state.match.mode = $('play-mode').value;
    state.match.black_player = $('play-black-player').value;
    state.match.white_player = $('play-white-player').value;
    state.match.tc_mode = $('play-tc-mode').value;
    state.match.movetime_ms = Math.max(20, Number($('play-movetime-ms').value) || 300);
    state.match.base_sec = Math.max(5, Number($('play-base-sec').value) || 60);
    state.match.inc_ms = Math.max(0, Number($('play-inc-ms').value) || 500);
    state.match.depth = Math.max(1, Number($('play-depth').value) || 10);
    state.game.black_name = playerLabel(state.match.black_player);
    state.game.white_name = playerLabel(state.match.white_player);
  }

  function startClockTimer() {
    if (state.match.clockTimer) clearInterval(state.match.clockTimer);
    state.match.lastTickAt = performance.now();
    state.match.clockTimer = setInterval(() => {
      if (!state.match.active || state.game.terminal || state.match.mode === 'analysis') return;
      const now = performance.now();
      const dt = now - (state.match.lastTickAt || now);
      state.match.lastTickAt = now;
      if (state.match.tc_mode === 'fischer') {
        if (state.game.turn === 'black') state.match.black_ms = Math.max(0, state.match.black_ms - dt);
        else state.match.white_ms = Math.max(0, state.match.white_ms - dt);
        renderClocks();
      }
    }, 100);
  }

  function stopMatchLoop() {
    state.match.active = false;
    state.match.thinking = false;
    if (state.match.clockTimer) {
      clearInterval(state.match.clockTimer);
      state.match.clockTimer = null;
    }
    renderMainGame();
  }

  async function startMatchLoop() {
    readMatchSettingsFromUI();
    state.match.active = state.match.mode !== 'analysis';
    if (state.match.tc_mode === 'fischer' && state.game.moves.length === 0) {
      state.match.black_ms = state.match.base_sec * 1000;
      state.match.white_ms = state.match.base_sec * 1000;
    }
    startClockTimer();
    renderMainGame();
    if (state.match.active && !state.game.terminal) {
      await maybeTriggerEngineTurn();
    }
  }

  async function maybeTriggerEngineTurn() {
    if (!state.match.active || state.game.terminal || state.match.thinking) return;
    if (!isViewingLatest()) return;
    const ctrl = currentSideController(state.game.turn);
    if (!ctrl || ctrl === 'human') return;

    state.match.thinking = true;
    renderMainGame();
    setStatus(`Engine ${playerLabel(ctrl)} thinking...`);

    const payload = {
      engine_id: ctrl,
      rules_profile: state.game.rules_profile,
    };
    if (state.match.tc_mode === 'movetime') {
      payload.movetime_ms = state.match.movetime_ms;
    } else if (state.match.tc_mode === 'depth') {
      payload.depth = state.match.depth;
    } else {
      payload.btime_ms = Math.round(state.match.black_ms);
      payload.wtime_ms = Math.round(state.match.white_ms);
      payload.binc_ms = state.match.inc_ms;
      payload.winc_ms = state.match.inc_ms;
    }

    const t0 = performance.now();
    try {
      const res = await api('POST', '/api/game/engine-move', payload);
      const elapsed = Math.round(performance.now() - t0);
      if (state.match.tc_mode === 'fischer') {
        if (state.game.turn === 'black') state.match.black_ms = Math.max(0, state.match.black_ms - elapsed + state.match.inc_ms);
        else state.match.white_ms = Math.max(0, state.match.white_ms - elapsed + state.match.inc_ms);
      }
      state.match.thinking = false;
      playSoundForMove(res.played_move, res.terminal);
      if (res.eval_cp !== null && res.eval_cp !== undefined) setEvalBar(res.eval_cp);
      applyServerGameState(res, { restartAnalysis: true });
      setStatus(`${playerLabel(ctrl)} played ${res.played_move ? res.played_move.notation : ''}`);
      if (state.match.active && !res.terminal) {
        setTimeout(() => maybeTriggerEngineTurn(), 60);
      } else if (res.terminal) {
        stopMatchLoop();
      }
    } catch (err) {
      state.match.thinking = false;
      state.match.active = false;
      renderMainGame();
      setStatus(`Engine move failed: ${err.message}`);
    }
  }

  async function requestHint() {
    const engId = $('slot1-engine').value
      || (state.engines[0] && state.engines[0].id);
    if (!engId) {
      setStatus('No engine registered for hint. Open Engines tab to discover.');
      return;
    }
    setStatus('Computing hint...');
    try {
      const snap = getViewedSnapshot();
      const res = await api('POST', '/api/game/hint', {
        engine_id: engId,
        fen: snap.fen,
        movetime_ms: Math.min(500, state.match.movetime_ms || 300),
      });
      if (res.path && res.path.length >= 2) {
        mainBoard.setPvArrows([{ path: res.path, color: '#22c55e' }]);
      }
      setStatus(`Hint (${playerLabel(engId)}): ${res.notation || res.bestmove} (eval ${res.score_text || '—'})`);
    } catch (err) {
      setStatus(`Hint error: ${err.message}`);
    }
  }

  async function undoMove() {
    stopMatchLoop();
    try {
      const data = await api('POST', '/api/game/undo', { steps: 1 });
      applyServerGameState(data, { restartAnalysis: true });
      setStatus('Undid last move');
    } catch (err) {
      setStatus(`Undo error: ${err.message}`);
    }
  }

  async function resignGame() {
    stopMatchLoop();
    try {
      const data = await api('POST', '/api/game/resign', { side: state.game.turn });
      applyServerGameState(data);
      sfx.play('gameover');
      setStatus(`Resigned: ${data.result}`);
    } catch (err) {
      setStatus(`Resign error: ${err.message}`);
    }
  }

  async function adjudicateDraw() {
    stopMatchLoop();
    try {
      const data = await api('POST', '/api/game/adjudicate', { result: '1/2-1/2', reason: 'agreed draw' });
      applyServerGameState(data);
      sfx.play('gameover');
      setStatus('Adjudicated 1/2-1/2');
    } catch (err) {
      setStatus(`Adjudicate error: ${err.message}`);
    }
  }

  async function exportCurrentPgn(download) {
    try {
      const res = await api('POST', '/api/game/export-pgn', {
        black_name: state.game.black_name,
        white_name: state.game.white_name,
        comments: state.game.moves.map((m) => m.comment || ''),
        nags: state.game.moves.map((m) => m.nag || ''),
      });
      if (download) {
        downloadBlob(`makhos_game_${Date.now()}.pgn`, res.pgn);
        setStatus('Downloaded .pgn');
      } else {
        await navigator.clipboard.writeText(res.pgn);
        setStatus('Copied PGN to clipboard');
      }
    } catch (err) {
      setStatus(`PGN export error: ${err.message}`);
    }
  }

  async function saveCurrentGame() {
    try {
      const res = await api('POST', '/api/game/save', {
        black_name: state.game.black_name,
        white_name: state.game.white_name,
        comments: state.game.moves.map((m) => m.comment || ''),
        nags: state.game.moves.map((m) => m.nag || ''),
      });
      setStatus(`Saved game to ${res.path}`);
    } catch (err) {
      setStatus(`Save error: ${err.message}`);
    }
  }

  function saveCurrentComment() {
    const idx = state.game.viewPly - 1;
    if (idx < 0 || !state.game.moves[idx]) {
      setStatus('Select a played move first to attach a comment.');
      return;
    }
    state.game.moves[idx].comment = $('move-comment-input').value.trim();
    state.game.moves[idx].nag = $('move-nag-select').value;
    renderMoveList();
    renderCharts();
    setStatus(`Updated annotation for ply ${idx + 1}`);
  }

  // ---------------------------------------------------------------------------
  // Dual-Engine Live Analysis Dock
  // ---------------------------------------------------------------------------
  async function startAnalysisSlot(slot) {
    const engId = $(`slot${slot}-engine`).value;
    if (!engId) {
      setStatus(`Select an engine for Slot ${slot} first.`);
      return;
    }
    const multipv = Number($(`slot${slot}-multipv`).value) || 1;
    const snap = getViewedSnapshot();
    state.analysis[slot] = { running: true, engine_id: engId, lines: {}, meta: 'Starting…' };
    renderAnalysisSlot(slot);
    try {
      await api('POST', '/api/analysis/start', {
        slot,
        engine_id: engId,
        fen: snap.fen,
        multipv,
        rules_profile: state.game.rules_profile,
      });
    } catch (err) {
      state.analysis[slot].running = false;
      state.analysis[slot].meta = `Error: ${err.message}`;
      renderAnalysisSlot(slot);
    }
  }

  async function stopAnalysisSlot(slot) {
    state.analysis[slot].running = false;
    state.analysis[slot].meta = 'Stopped';
    renderAnalysisSlot(slot);
    try {
      await api('POST', '/api/analysis/stop', { slot });
    } catch (_) {}
  }

  async function clearHashSlot(slot) {
    const engId = $(`slot${slot}-engine`).value;
    if (!engId) return;
    try {
      await api('POST', '/api/analysis/clear-hash', { slot, engine_id: engId });
      setStatus(`Cleared hash for ${playerLabel(engId)}`);
    } catch (err) {
      setStatus(`Clear hash error: ${err.message}`);
    }
  }

  function restartActiveAnalysisSlots() {
    for (const slot of [1, 2]) {
      if (state.analysis[slot].running) {
        startAnalysisSlot(slot);
      }
    }
  }

  function handleAnalysisInfo(msg) {
    const slot = Number(msg.slot) || 1;
    const s = state.analysis[slot];
    if (!s) return;
    const mpv = Number(msg.multipv) || 1;
    s.lines[mpv] = msg;
    const nps = msg.nps ? `${(msg.nps / 1000).toFixed(1)} kNPS` : '—';
    const nodes = msg.nodes ? `${msg.nodes.toLocaleString()} nodes` : '';
    s.meta = `Depth ${msg.depth ?? '?'} · ${nps} ${nodes ? '· ' + nodes : ''}`;
    renderAnalysisSlot(slot);

    // Slot 1 MultiPV=1 updates Eval Bar + Board PV arrow
    if (slot === 1 && mpv === 1) {
      if (msg.eval_first_mover_cp !== null && msg.eval_first_mover_cp !== undefined) {
        setEvalBar(msg.eval_first_mover_cp, msg.score_text);
      }
      if (msg.pv_first_path && msg.pv_first_path.length >= 2) {
        mainBoard.setPvArrows([{ path: msg.pv_first_path, color: '#38bdf8' }]);
      }
    }
  }

  function renderAnalysisSlot(slot) {
    const s = state.analysis[slot];
    $(`slot${slot}-meta`).textContent = s.meta;
    const box = $(`slot${slot}-lines`);
    box.innerHTML = '';
    const keys = Object.keys(s.lines).map(Number).sort((a, b) => a - b);
    for (const k of keys) {
      const info = s.lines[k];
      const div = document.createElement('div');
      div.className = 'pv-line';
      const pvText = Array.isArray(info.pv) ? info.pv.join(' ') : (info.pv || '');
      div.innerHTML =
        `<span>d${info.depth ?? '?'}</span>` +
        `<span class="pv-score">${escapeHtml(info.score_text || '0.00')}</span>` +
        `<span style="color:var(--text-dim);">${info.nps ? Math.round(info.nps / 1000) + 'k' : '—'}</span>` +
        `<span class="pv-moves" title="${escapeHtml(pvText)}">${escapeHtml(pvText)}</span>`;
      box.appendChild(div);
    }
  }

  // ---------------------------------------------------------------------------
  // Protocol Debug Console
  // ---------------------------------------------------------------------------
  function appendConsoleLog(entry) {
    state.consoleLogs.push(entry);
    if (state.consoleLogs.length > 600) state.consoleLogs.shift();
    renderConsoleLogs();
  }

  function renderConsoleLogs() {
    const box = $('console-output');
    if (!box) return;
    const selectedEng = $('console-engine-select').value;
    const filter = ($('console-filter').value || '').trim().toLowerCase();
    const lines = state.consoleLogs.filter((l) => {
      if (selectedEng && l.engine_id && l.engine_id !== selectedEng) return false;
      if (filter && !`${l.line || ''} ${l.engine_id || ''}`.toLowerCase().includes(filter)) return false;
      return true;
    });
    box.innerHTML = lines.map((l) => {
      const cls = l.direction === 'tx' ? 'console-in' : 'console-out';
      const arrow = l.direction === 'tx' ? '>>' : '<<';
      return `<div class="${cls}">[${escapeHtml(l.engine_id || 'sys')}] ${arrow} ${escapeHtml(l.line || '')}</div>`;
    }).join('');
    box.scrollTop = box.scrollHeight;
  }

  async function sendConsoleCommand() {
    const engId = $('console-engine-select').value;
    const cmd = $('console-raw-input').value.trim();
    if (!engId || !cmd) return;
    $('console-raw-input').value = '';
    try {
      const res = await api('POST', `/api/engines/${encodeURIComponent(engId)}/raw`, { command: cmd });
      if (res.lines) {
        for (const line of res.lines) {
          appendConsoleLog({ engine_id: engId, direction: 'rx', line });
        }
      }
    } catch (err) {
      appendConsoleLog({ engine_id: engId, direction: 'rx', line: `ERROR: ${err.message}` });
    }
  }

  // ---------------------------------------------------------------------------
  // Workspace 4: Universal Engine Manager
  // ---------------------------------------------------------------------------
  async function loadEnginesAndOverrides() {
    try {
      const [engRes, ovRes] = await Promise.all([
        api('GET', '/api/engines'),
        api('GET', '/api/overrides'),
      ]);
      state.engines = engRes.engines || [];
      state.overrides = ovRes.overrides || state.overrides;
      renderEngineDropdowns();
      renderEnginesTable();
      renderOverridesForm();
    } catch (err) {
      setStatus(`Failed to load engines: ${err.message}`);
    }
  }

  function renderOverridesForm() {
    const ov = state.overrides;
    $('ov-hash').value = ov.hash_mb ?? 64;
    $('ov-threads').value = ov.threads ?? 1;
    $('ov-isa').value = ov.isa_tier || 'auto';
    $('ov-tb-dir').value = ov.tb_dir || '';
    $('ov-own-book').checked = Boolean(ov.own_book);
  }

  function renderEngineDropdowns() {
    const humanOpt = `<option value="human">${escapeHtml(I18n.t('human'))}</option>`;
    const engOpts = state.engines.map((e) =>
      `<option value="${escapeHtml(e.id)}">${escapeHtml(e.name)} (${escapeHtml(e.protocol)})</option>`
    ).join('');

    for (const id of ['play-black-player', 'play-white-player']) {
      const sel = $(id);
      const prev = sel.value;
      sel.innerHTML = humanOpt + engOpts;
      if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
    }
    if ($('play-white-player').value === 'human' && state.engines.length > 0 && state.match.mode === 'human_engine') {
      $('play-white-player').value = state.engines[0].id;
    }

    for (const id of ['slot1-engine', 'slot2-engine', 't-hero-engine', 'db-annotate-engine']) {
      const sel = $(id);
      if (!sel) continue;
      const prev = sel.value;
      sel.innerHTML = engOpts || '<option value="">— No engines —</option>';
      if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
      else if (id === 'slot2-engine' && state.engines.length > 1) sel.value = state.engines[1].id;
    }

    const consSel = $('console-engine-select');
    if (consSel) {
      const prev = consSel.value;
      consSel.innerHTML = '<option value="">All Engines</option>' + engOpts;
      if (prev) consSel.value = prev;
    }

    // Tournament participants checklist
    const cl = $('t-engine-checklist');
    if (cl) {
      cl.innerHTML = '';
      state.engines.forEach((e, idx) => {
        const lbl = document.createElement('label');
        lbl.className = 'row';
        lbl.style.cursor = 'pointer';
        lbl.innerHTML = `<input type="checkbox" class="t-eng-check" value="${escapeHtml(e.id)}" ${idx < 2 ? 'checked' : ''} style="width:auto;">` +
          `<span>${escapeHtml(e.name)} <span class="badge">${escapeHtml(e.protocol)}</span></span>`;
        cl.appendChild(lbl);
      });
    }
  }

  function renderEnginesTable() {
    $('eng-count-badge').textContent = `${state.engines.length} engines`;
    const tbody = $('eng-table-body');
    tbody.innerHTML = '';
    for (const eng of state.engines) {
      const tr = document.createElement('tr');
      const cmdStr = [eng.command, ...(eng.args || [])].join(' ');
      const verifiedBadge = eng.verified
        ? '<span class="badge pass">Verified</span>'
        : '<span class="badge">Ready</span>';
      tr.innerHTML = `
        <td><strong>${escapeHtml(eng.name)}</strong><div style="font-size:10.5px;color:var(--text-dim);">${escapeHtml(eng.id)}</div></td>
        <td><span class="badge">${escapeHtml(eng.protocol)}</span></td>
        <td style="font-family:var(--font-mono);font-size:11px;max-width:260px;overflow:hidden;text-overflow:ellipsis;" title="${escapeHtml(cmdStr)}">${escapeHtml(cmdStr)}</td>
        <td>${verifiedBadge}</td>
        <td>
          <div class="row">
            <button type="button" class="btn btn-sm" data-act="verify" data-id="${escapeHtml(eng.id)}">${escapeHtml(I18n.t('eng_verify'))}</button>
            <button type="button" class="btn btn-sm" data-act="speedtest" data-id="${escapeHtml(eng.id)}">SpeedTest</button>
            <button type="button" class="btn btn-sm" data-act="options" data-id="${escapeHtml(eng.id)}">${escapeHtml(I18n.t('eng_options'))}</button>
            <button type="button" class="btn btn-sm btn-danger" data-act="delete" data-id="${escapeHtml(eng.id)}">${escapeHtml(I18n.t('eng_delete'))}</button>
          </div>
        </td>`;
      tbody.appendChild(tr);
    }

    tbody.querySelectorAll('button[data-act]').forEach((btn) => {
      btn.addEventListener('click', () => handleEngineAction(btn.dataset.act, btn.dataset.id));
    });
  }

  function logEngineAction(text) {
    const box = $('eng-action-output');
    if (!box) return;
    box.textContent += (box.textContent ? '\n' : '') + text;
    box.scrollTop = box.scrollHeight;
  }

  async function handleEngineAction(act, id) {
    if (act === 'verify') {
      logEngineAction(`Verifying ${id}...`);
      try {
        const res = await api('POST', `/api/engines/${encodeURIComponent(id)}/verify`, {});
        logEngineAction(`VERIFY ${id}: ${res.ok ? 'PASS' : 'FAIL'} — ${res.summary || JSON.stringify(res)}`);
        await loadEnginesAndOverrides();
      } catch (err) {
        logEngineAction(`VERIFY ${id} ERROR: ${err.message}`);
      }
    } else if (act === 'speedtest') {
      logEngineAction(`Running FreedMark SpeedTest on ${id}...`);
      try {
        const res = await api('POST', `/api/engines/${encodeURIComponent(id)}/speedtest`, { movetime_ms: 250 });
        logEngineAction(`SPEEDTEST ${id}: ${res.nps ?? 0} NPS, depth ${res.depth ?? '?'}, nodes ${res.nodes ?? '?'} (${res.elapsed_ms ?? '?'} ms)`);
      } catch (err) {
        logEngineAction(`SPEEDTEST ${id} ERROR: ${err.message}`);
      }
    } else if (act === 'options') {
      openEngineOptionsModal(id);
    } else if (act === 'delete') {
      try {
        await api('DELETE', `/api/engines/${encodeURIComponent(id)}`);
        logEngineAction(`Deleted engine ${id}`);
        await loadEnginesAndOverrides();
      } catch (err) {
        logEngineAction(`Delete error: ${err.message}`);
      }
    }
  }

  function openEngineOptionsModal(id) {
    const eng = state.engines.find((e) => e.id === id);
    if (!eng) return;
    state.editingEngineId = id;
    $('eng-opts-title').textContent = `Options — ${eng.name}`;
    const body = $('eng-opts-body');
    body.innerHTML = '';
    const opts = eng.options || {};
    const keys = Object.keys(opts);
    if (keys.length === 0) {
      opts.Hash = 64;
      opts.Threads = 1;
    }
    for (const [k, v] of Object.entries(opts)) {
      const row = document.createElement('div');
      row.className = 'grid-2';
      row.innerHTML = `
        <input type="text" class="opt-key" value="${escapeHtml(k)}">
        <input type="text" class="opt-val" value="${escapeHtml(String(v))}">`;
      body.appendChild(row);
    }
    $('eng-opts-backdrop').hidden = false;
  }

  async function saveEngineOptionsModal() {
    const id = state.editingEngineId;
    if (!id) return;
    const eng = state.engines.find((e) => e.id === id);
    if (!eng) return;
    const newOpts = {};
    const rows = $('eng-opts-body').querySelectorAll('.grid-2');
    rows.forEach((row) => {
      const k = row.querySelector('.opt-key').value.trim();
      const rawV = row.querySelector('.opt-val').value.trim();
      if (!k) return;
      if (rawV === 'true') newOpts[k] = true;
      else if (rawV === 'false') newOpts[k] = false;
      else if (/^-?\d+$/.test(rawV)) newOpts[k] = Number(rawV);
      else newOpts[k] = rawV;
    });
    try {
      await api('PUT', `/api/engines/${encodeURIComponent(id)}`, { options: newOpts });
      $('eng-opts-backdrop').hidden = true;
      await loadEnginesAndOverrides();
      setStatus(`Saved options for ${eng.name}`);
    } catch (err) {
      setStatus(`Save options error: ${err.message}`);
    }
  }

  async function discoverLocalEngines() {
    logEngineAction('Scanning local workspace for Freed / MakHosFish / LiMakhos engines...');
    try {
      const res = await api('POST', '/api/engines/discover', {});
      logEngineAction(`Discovered ${(res.discovered || []).length} engine(s): ${(res.discovered || []).map((e) => e.name).join(', ') || 'none'}`);
      await loadEnginesAndOverrides();
    } catch (err) {
      logEngineAction(`Discover error: ${err.message}`);
    }
  }

  async function addEngineFromForm() {
    const name = $('eng-add-name').value.trim();
    const protocol = $('eng-add-protocol').value;
    const command = $('eng-add-cmd').value.trim();
    const argsRaw = $('eng-add-args').value.trim();
    const cwd = $('eng-add-cwd').value.trim();
    if (!name || !command) {
      logEngineAction('Engine Name and Executable/Command are required.');
      return;
    }
    const args = argsRaw ? argsRaw.split(/\s+/) : [];
    try {
      const res = await api('POST', '/api/engines', { name, protocol, command, args, cwd });
      logEngineAction(`Added engine: ${res.engine.name} (${res.engine.id})`);
      $('eng-add-name').value = '';
      $('eng-add-cmd').value = '';
      $('eng-add-args').value = '';
      $('eng-add-cwd').value = '';
      await loadEnginesAndOverrides();
    } catch (err) {
      logEngineAction(`Add engine error: ${err.message}`);
    }
  }

  async function saveOverrides() {
    const payload = {
      hash_mb: Number($('ov-hash').value) || 64,
      threads: Number($('ov-threads').value) || 1,
      isa_tier: $('ov-isa').value || 'auto',
      tb_dir: $('ov-tb-dir').value.trim(),
      own_book: $('ov-own-book').checked,
    };
    try {
      const res = await api('PUT', '/api/overrides', payload);
      state.overrides = res.overrides;
      setStatus('Saved Global Tournament Overrides');
    } catch (err) {
      setStatus(`Overrides error: ${err.message}`);
    }
  }

  // ---------------------------------------------------------------------------
  // Workspace 2: Concurrent Tournament / Gauntlet / SPRT Studio
  // ---------------------------------------------------------------------------
  async function refreshTournaments() {
    try {
      const res = await api('GET', '/api/tournaments');
      state.tournaments = res.tournaments || [];
      const sel = $('t-history-select');
      sel.innerHTML = state.tournaments.length
        ? state.tournaments.map((t) =>
            `<option value="${escapeHtml(t.id)}">${escapeHtml(t.name)} [${escapeHtml(t.status)}] (${t.completed_games ?? 0}/${t.total_games ?? 0})</option>`
          ).join('')
        : '<option value="">— No tournaments yet —</option>';
      if (state.activeTournamentId) {
        sel.value = state.activeTournamentId;
        await loadTournamentDetail(state.activeTournamentId);
      } else if (state.tournaments.length > 0) {
        state.activeTournamentId = state.tournaments[0].id;
        sel.value = state.activeTournamentId;
        await loadTournamentDetail(state.activeTournamentId);
      }
    } catch (err) {
      setStatus(`Load tournaments error: ${err.message}`);
    }
  }

  async function loadTournamentDetail(tid) {
    if (!tid) return;
    try {
      const res = await api('GET', `/api/tournaments/${encodeURIComponent(tid)}`);
      state.activeTournamentId = tid;
      state.activeTournament = res;
      renderTournamentView(res);
    } catch (err) {
      setStatus(`Tournament detail error: ${err.message}`);
    }
  }

  async function launchTournament() {
    const format = $('t-format').value;
    const heroId = $('t-hero-engine').value;
    const checked = [...document.querySelectorAll('.t-eng-check:checked')].map((el) => el.value);
    const engineIds = [...new Set([heroId, ...checked].filter(Boolean))];
    if (engineIds.length < 2) {
      setStatus('Select at least 2 engines to launch a tournament.');
      return;
    }
    const payload = {
      name: $('t-name').value.trim() || 'MakhosArena Tournament',
      format,
      hero_engine_id: heroId || engineIds[0],
      engine_ids: engineIds,
      rules_profile: $('t-rules').value || 'project',
      pairs: Math.max(1, Number($('t-pairs').value) || 2),
      workers: Math.max(1, Number($('t-workers').value) || 2),
      movetime_ms: Math.max(20, Number($('t-movetime').value) || 100),
      opening_mode: $('t-openings').value,
      opening_seed: Number($('t-seed').value) || 20261215,
      use_global_overrides: $('t-use-overrides').checked,
      adjudicate: $('t-use-adjudicate').checked,
      sprt: {
        elo0: Number($('t-elo0').value) || 0,
        elo1: Number($('t-elo1').value) || 10,
        alpha: Number($('t-alpha').value) || 0.05,
        beta: Number($('t-beta').value) || 0.05,
      },
    };
    try {
      const res = await api('POST', '/api/tournaments', payload);
      state.activeTournamentId = res.id;
      state.activeTournament = res;
      renderTournamentView(res);
      await refreshTournaments();
      setStatus(`Launched tournament ${res.name} (${res.id})`);
    } catch (err) {
      setStatus(`Launch error: ${err.message}`);
    }
  }

  async function stopTournament() {
    if (!state.activeTournamentId) return;
    try {
      const res = await api('POST', `/api/tournaments/${encodeURIComponent(state.activeTournamentId)}/stop`, {});
      renderTournamentView(res);
      setStatus('Tournament stop requested');
    } catch (err) {
      setStatus(`Stop error: ${err.message}`);
    }
  }

  async function resumeTournament() {
    if (!state.activeTournamentId) return;
    try {
      const res = await api('POST', `/api/tournaments/${encodeURIComponent(state.activeTournamentId)}/resume`, {});
      renderTournamentView(res);
      setStatus('Resumed tournament');
    } catch (err) {
      setStatus(`Resume error: ${err.message}`);
    }
  }

  async function exportTournament(fmt) {
    if (!state.activeTournamentId) return;
    try {
      const resp = await fetch(`/api/tournaments/${encodeURIComponent(state.activeTournamentId)}/export?fmt=${encodeURIComponent(fmt)}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const content = await resp.text();
      downloadBlob(`${state.activeTournamentId}.${fmt}`, content);
      setStatus(`Exported tournament .${fmt}`);
    } catch (err) {
      setStatus(`Export error: ${err.message}`);
    }
  }

  function handleTournamentUpdate(msg) {
    const t = msg.tournament || msg;
    if (!t || !t.id) return;
    if (!state.activeTournamentId || state.activeTournamentId === t.id) {
      state.activeTournamentId = t.id;
      state.activeTournament = t;
      renderTournamentView(t);
    }
  }

  function renderTournamentView(t) {
    if (!t) return;
    const badge = $('t-status-badge');
    badge.textContent = t.status || 'idle';
    badge.className = 'badge ' + (t.status === 'completed' ? 'pass' : t.status === 'running' ? 'warn' : '');

    const total = t.total_games ?? 0;
    const done = t.completed_games ?? (t.games ? t.games.length : 0);
    $('t-progress-text').textContent = `${done} / ${total} games`;

    // Standings table
    const sb = $('t-standings-body');
    sb.innerHTML = '';
    const rows = (t.crosstable && t.crosstable.standings) || t.standings || [];
    rows.forEach((r, idx) => {
      const tr = document.createElement('tr');
      const pct = r.score_pct !== undefined ? `${Number(r.score_pct).toFixed(2)}%` : '—';
      const elo = r.elo !== undefined && r.elo !== null ? Number(r.elo).toFixed(1) : '—';
      tr.innerHTML = `
        <td>${idx + 1}</td>
        <td><strong>${escapeHtml(r.name || r.player)}</strong></td>
        <td>${r.games ?? 0}</td>
        <td>${r.wins ?? 0}</td>
        <td>${r.draws ?? 0}</td>
        <td>${r.losses ?? 0}</td>
        <td>${pct}</td>
        <td>${elo}</td>`;
      sb.appendChild(tr);
    });

    // Pentanomial & SPRT monitor
    const stats = t.match_stats || {};
    const sprt = t.sprt || {};
    const penta = stats.penta || sprt.penta || [0, 0, 0, 0, 0];
    const eloVal = stats.elo !== undefined && stats.elo !== null ? `${Number(stats.elo).toFixed(1)} ± ${Number(stats.elo_error || 0).toFixed(1)}` : '—';
    const llr = sprt.llr !== undefined ? Number(sprt.llr).toFixed(3) : '—';
    const lb = sprt.lower_bound !== undefined ? Number(sprt.lower_bound).toFixed(2) : '-2.94';
    const ub = sprt.upper_bound !== undefined ? Number(sprt.upper_bound).toFixed(2) : '+2.94';
    $('t-penta-summary').textContent = `Penta [LL,LD,DD/WL,WD,WW]: [${penta.join(', ')}] | Elo: ${eloVal} | LLR: ${llr} (${lb} .. ${ub})`;
    const sprtBadge = $('t-sprt-status');
    sprtBadge.textContent = sprt.status || '—';
    sprtBadge.className = 'badge ' + (sprt.status === 'H1' ? 'pass' : sprt.status === 'H0' ? 'fail' : '');

    if (sprt.llr !== undefined && sprt.lower_bound !== undefined && sprt.upper_bound !== undefined) {
      const span = Math.max(0.001, sprt.upper_bound - sprt.lower_bound);
      const frac = Math.max(0, Math.min(1, (sprt.llr - sprt.lower_bound) / span));
      $('t-llr-fill').style.width = `${(frac * 100).toFixed(1)}%`;
    }

    // Recent games
    const gb = $('t-games-body');
    gb.innerHTML = '';
    const games = (t.games || []).slice(-100).reverse();
    games.forEach((g, idx) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${g.index ?? (games.length - idx)}</td>
        <td>${g.pair_index ?? 0}</td>
        <td>${escapeHtml(g.black)}</td>
        <td>${escapeHtml(g.white)}</td>
        <td><strong>${escapeHtml(g.result)}</strong></td>
        <td>${g.plies ?? 0}</td>
        <td>${escapeHtml(g.termination || g.reason || '')}</td>`;
      gb.appendChild(tr);
    });
  }

  // ---------------------------------------------------------------------------
  // Workspace 3: PGN / PDN Multi-Game Database
  // ---------------------------------------------------------------------------
  async function refreshLocalPgnList() {
    try {
      const res = await api('GET', '/api/pgn/local-files');
      const sel = $('db-local-select');
      const files = res.files || [];
      sel.innerHTML = files.length
        ? files.map((f) => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.label)} (${f.size_kb} KB)</option>`).join('')
        : '<option value="">— No local .pgn files found —</option>';
    } catch (_) {}
  }

  async function parseDatabasePgn(pgnText, sourceLabel) {
    if (!pgnText || !pgnText.trim()) {
      setStatus('PGN text is empty.');
      return;
    }
    setStatus(`Parsing PGN (${sourceLabel || 'input'})...`);
    try {
      const res = await api('POST', '/api/pgn/parse', { pgn: pgnText });
      state.db.rawPgn = pgnText;
      state.db.games = res.games || [];
      state.db.summary = res.summary || null;
      state.db.selectedIndex = state.db.games.length > 0 ? 0 : -1;
      applyDatabaseFilter();
      setStatus(`Loaded ${state.db.games.length} game(s) from ${sourceLabel || 'PGN'}`);
    } catch (err) {
      setStatus(`PGN parse failed: ${err.message}`);
    }
  }

  async function loadSelectedLocalPgn() {
    const path = $('db-local-select').value;
    if (!path) return;
    setStatus(`Loading ${path}...`);
    try {
      const res = await api('POST', '/api/pgn/load-local', { path });
      state.db.rawPgn = res.pgn || '';
      state.db.games = res.games || [];
      state.db.summary = res.summary || null;
      state.db.selectedIndex = state.db.games.length > 0 ? 0 : -1;
      applyDatabaseFilter();
      setStatus(`Loaded ${state.db.games.length} game(s) from ${path}`);
    } catch (err) {
      setStatus(`Load local PGN error: ${err.message}`);
    }
  }

  function applyDatabaseFilter() {
    const q = ($('db-search-input').value || '').trim().toLowerCase();
    const resFilter = $('db-result-filter').value;
    state.db.filtered = state.db.games.filter((g) => {
      if (resFilter && g.result !== resFilter) return false;
      if (q) {
        const hay = `${g.black} ${g.white} ${g.event} ${g.round} ${g.result} ${g.termination || ''} ${g.opening || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    renderDatabaseTable();
  }

  function renderDatabaseTable() {
    const summary = state.db.summary;
    const banner = $('db-scoreboard-banner');
    if (summary && summary.standings && summary.standings.length > 0) {
      const top = summary.standings.map((s) =>
        `${s.player}: ${s.wins}W-${s.draws}D-${s.losses}L (${Number(s.score_pct).toFixed(2)}%)`
      ).join('  |  ');
      banner.textContent = `Games: ${state.db.filtered.length}/${state.db.games.length}  ·  ${top}`;
    } else {
      banner.textContent = `Loaded ${state.db.filtered.length}/${state.db.games.length} games`;
    }

    const tbody = $('db-games-body');
    tbody.innerHTML = '';
    const slice = state.db.filtered.slice(0, 500);
    for (const g of slice) {
      const tr = document.createElement('tr');
      if (g.index === state.db.selectedIndex) tr.classList.add('selected');
      tr.innerHTML = `
        <td>${g.index + 1}</td>
        <td>${escapeHtml(g.round || '')}</td>
        <td>${escapeHtml(g.black || '')}</td>
        <td>${escapeHtml(g.white || '')}</td>
        <td><strong>${escapeHtml(g.result || '*')}</strong></td>
        <td>${g.plies ?? 0}</td>
        <td>${escapeHtml(g.event || '')}</td>
        <td>${escapeHtml(g.termination || '')}</td>`;
      tr.addEventListener('click', () => {
        state.db.selectedIndex = g.index;
        renderDatabaseTable();
      });
      tr.addEventListener('dblclick', () => openDatabaseGameInPlay(g.index));
      tbody.appendChild(tr);
    }
  }

  async function openDatabaseGameInPlay(gameIndex) {
    const idx = gameIndex !== undefined ? gameIndex : state.db.selectedIndex;
    if (idx < 0 || !state.db.rawPgn) {
      setStatus('Select a game in the table first.');
      return;
    }
    try {
      const res = await api('POST', '/api/pgn/open', { pgn: state.db.rawPgn, index: idx });
      stopMatchLoop();
      $('play-mode').value = 'analysis';
      state.match.mode = 'analysis';
      applyServerGameState(res, { restartAnalysis: true });
      switchWorkspace('play');
      setStatus(`Opened Game #${idx + 1}: ${res.black_name} vs ${res.white_name} (${res.result})`);
    } catch (err) {
      setStatus(`Open game error: ${err.message}`);
    }
  }

  async function autoAnnotateSelectedGame() {
    const idx = state.db.selectedIndex;
    const engId = $('db-annotate-engine').value;
    if (idx < 0 || !state.db.rawPgn) {
      setStatus('Select a game to annotate first.');
      return;
    }
    if (!engId) {
      setStatus('No engine selected for auto-annotation.');
      return;
    }
    const movetime_ms = Math.max(20, Number($('db-annotate-ms').value) || 80);
    setStatus(`Auto-annotating Game #${idx + 1} with ${playerLabel(engId)}...`);
    try {
      const res = await api('POST', '/api/pgn/annotate', {
        pgn: state.db.rawPgn,
        index: idx,
        engine_id: engId,
        movetime_ms,
      });
      stopMatchLoop();
      $('play-mode').value = 'analysis';
      state.match.mode = 'analysis';
      applyServerGameState(res, { restartAnalysis: false });
      if (res.accuracy_summary) {
        $('accuracy-summary').textContent = res.accuracy_summary;
      }
      switchWorkspace('play');
      switchRightTab('charts');
      setStatus(`Annotated Game #${idx + 1}: ${res.accuracy_summary || 'Done'}`);
    } catch (err) {
      setStatus(`Auto-annotate error: ${err.message}`);
    }
  }

  function exportFilteredDatabasePgn() {
    if (!state.db.filtered.length) return;
    const texts = state.db.filtered.map((g) => g.pgn).filter(Boolean);
    if (texts.length) {
      downloadBlob(`makhos_filtered_${texts.length}g.pgn`, texts.join('\n\n') + '\n');
      setStatus(`Exported ${texts.length} filtered games`);
    } else if (state.db.rawPgn) {
      downloadBlob('makhos_database.pgn', state.db.rawPgn);
      setStatus('Exported PGN database');
    }
  }

  // ---------------------------------------------------------------------------
  // Workspace 5: Board Editor & Preferences
  // ---------------------------------------------------------------------------
  function initEditorBoard() {
    editorBoard = new MakhosBoard($('editor-board'), {
      mode: 'editor',
      theme: state.settings.board_theme,
      showCoords: state.settings.show_coords,
      onEditorClick: (sq, isRightClick) => {
        state.editor.board[sq] = isRightClick ? EMPTY : state.editor.brush;
        renderEditorBoard();
        validateEditorPosition();
      },
    });
    resetEditorInitial();
  }

  function resetEditorInitial() {
    state.editor.board = new Array(32).fill(EMPTY);
    for (let i = 0; i < 8; i++) state.editor.board[i] = RED_MAN;
    for (let i = 24; i < 32; i++) state.editor.board[i] = BLACK_MAN;
    state.editor.turn = 'black';
    state.editor.reversible_plies = 0;
    $('ed-turn').value = 'black';
    $('ed-rev-plies').value = '0';
    renderEditorBoard();
    validateEditorPosition();
  }

  function clearEditorBoard() {
    state.editor.board = new Array(32).fill(EMPTY);
    renderEditorBoard();
    validateEditorPosition();
  }

  function renderEditorBoard() {
    if (!editorBoard) return;
    editorBoard.setState({ board: state.editor.board, turn: state.editor.turn, legalMoves: [] });
  }

  async function validateEditorPosition() {
    try {
      const res = await api('POST', '/api/editor/validate', {
        board: state.editor.board,
        turn: $('ed-turn').value,
        reversible_plies: Number($('ed-rev-plies').value) || 0,
      });
      $('ed-fen-output').value = res.fen || '';
      const b = $('ed-validity-badge');
      b.textContent = res.valid ? `Valid (${res.legal_count} moves)` : (res.error || 'Invalid');
      b.className = 'badge ' + (res.valid ? 'pass' : 'fail');
    } catch (err) {
      $('ed-validity-badge').textContent = err.message;
      $('ed-validity-badge').className = 'badge fail';
    }
  }

  async function applyEditorPositionToPlay() {
    const fen = $('ed-fen-output').value.trim();
    if (!fen) return;
    await startNewGame(fen);
    switchWorkspace('play');
  }

  async function loadSettingsFromServer() {
    try {
      const res = await api('GET', '/api/settings');
      if (res.settings) Object.assign(state.settings, res.settings);
      applySettings();
    } catch (_) {
      applySettings();
    }
  }

  async function saveSettingsToServer() {
    state.settings = {
      ui_theme: $('set-ui-theme').value,
      board_theme: $('set-board-theme').value,
      language: $('set-language').value,
      sounds: $('set-sounds').checked,
      show_coords: $('set-coords').checked,
      show_arrows: $('set-arrows').checked,
    };
    applySettings();
    try {
      await api('PUT', '/api/settings', state.settings);
      setStatus('Saved Arena preferences');
    } catch (err) {
      setStatus(`Save settings error: ${err.message}`);
    }
  }

  // ---------------------------------------------------------------------------
  // Command Palette (Ctrl+K)
  // ---------------------------------------------------------------------------
  const COMMANDS = [
    { label: 'New Game', kbd: '', run: () => { switchWorkspace('play'); startNewGame(); } },
    { label: 'Flip Board', kbd: 'F', run: () => { mainBoard.setFlipped(!mainBoard.flipped); renderMainGame(); } },
    { label: 'Request Engine Hint', kbd: 'H', run: () => requestHint() },
    { label: 'Start Dual Analysis (Engine 1)', kbd: '', run: () => startAnalysisSlot(1) },
    { label: 'Stop All Analysis', kbd: '', run: () => { stopAnalysisSlot(1); stopAnalysisSlot(2); } },
    { label: 'Workspace: Play & Analyze', kbd: '1', run: () => switchWorkspace('play') },
    { label: 'Workspace: Tournament / SPRT', kbd: '2', run: () => switchWorkspace('tournament') },
    { label: 'Workspace: PGN Database', kbd: '3', run: () => switchWorkspace('database') },
    { label: 'Workspace: Engine Manager', kbd: '4', run: () => switchWorkspace('engines') },
    { label: 'Workspace: Board Editor & Settings', kbd: '5', run: () => switchWorkspace('editor') },
    { label: 'Auto-Discover Local Engines', kbd: '', run: () => { switchWorkspace('engines'); discoverLocalEngines(); } },
    { label: 'Toggle Dark / Light Theme', kbd: '', run: () => toggleTheme() },
    { label: 'Toggle Language (TH / EN)', kbd: '', run: () => toggleLanguage() },
    { label: 'Download Current Game (.pgn)', kbd: '', run: () => exportCurrentPgn(true) },
  ];

  function openCommandPalette() {
    $('cmd-palette-backdrop').hidden = false;
    const inp = $('cmd-palette-input');
    inp.value = '';
    renderCommandList('');
    inp.focus();
  }

  function closeCommandPalette() {
    $('cmd-palette-backdrop').hidden = true;
  }

  function renderCommandList(query) {
    const q = (query || '').trim().toLowerCase();
    const list = $('cmd-palette-list');
    list.innerHTML = '';
    const items = COMMANDS.filter((c) => !q || c.label.toLowerCase().includes(q));
    items.forEach((cmd, idx) => {
      const div = document.createElement('div');
      div.className = 'cmd-item' + (idx === 0 ? ' active' : '');
      div.innerHTML = `<span>${escapeHtml(cmd.label)}</span><span class="cmd-kbd">${escapeHtml(cmd.kbd)}</span>`;
      div.addEventListener('click', () => {
        closeCommandPalette();
        cmd.run();
      });
      list.appendChild(div);
    });
  }

  function toggleTheme() {
    state.settings.ui_theme = state.settings.ui_theme === 'dark' ? 'light' : 'dark';
    applySettings();
  }

  function toggleLanguage() {
    state.settings.language = state.settings.language === 'th' ? 'en' : 'th';
    applySettings();
    renderEngineDropdowns();
  }

  // ---------------------------------------------------------------------------
  // Event Binding & Bootstrap
  // ---------------------------------------------------------------------------
  function bindEvents() {
    document.querySelectorAll('.ws-tab').forEach((btn) => {
      btn.addEventListener('click', () => switchWorkspace(btn.dataset.ws));
    });
    document.querySelectorAll('.rtab').forEach((btn) => {
      btn.addEventListener('click', () => switchRightTab(btn.dataset.rtab));
    });

    $('btn-lang-toggle').addEventListener('click', toggleLanguage);
    $('btn-theme-toggle').addEventListener('click', toggleTheme);
    $('btn-cmd-palette').addEventListener('click', openCommandPalette);

    // Match setup & controls
    $('play-tc-mode').addEventListener('change', () => {
      const m = $('play-tc-mode').value;
      $('tc-movetime-row').hidden = m !== 'movetime';
      $('tc-fischer-row').hidden = m !== 'fischer';
      $('tc-depth-row').hidden = m !== 'depth';
    });
    $('btn-start-match').addEventListener('click', startMatchLoop);
    $('btn-stop-match').addEventListener('click', stopMatchLoop);
    $('btn-new-game').addEventListener('click', () => startNewGame());
    $('btn-save-game').addEventListener('click', saveCurrentGame);
    $('btn-copy-pgn').addEventListener('click', () => exportCurrentPgn(false));
    $('btn-download-pgn').addEventListener('click', () => exportCurrentPgn(true));

    // Transport bar
    $('btn-nav-start').addEventListener('click', () => jumpToPly(0));
    $('btn-nav-prev').addEventListener('click', () => jumpToPly(state.game.viewPly - 1));
    $('btn-nav-autoplay').addEventListener('click', toggleAutoplay);
    $('btn-nav-next').addEventListener('click', () => jumpToPly(state.game.viewPly + 1));
    $('btn-nav-end').addEventListener('click', () => jumpToPly(state.game.states.length - 1));
    $('btn-flip-board').addEventListener('click', () => {
      mainBoard.setFlipped(!mainBoard.flipped);
      renderMainGame();
    });
    $('btn-hint').addEventListener('click', requestHint);
    $('btn-undo').addEventListener('click', undoMove);
    $('btn-resign').addEventListener('click', resignGame);
    $('btn-adjudicate').addEventListener('click', adjudicateDraw);

    // Right tabs
    $('btn-save-comment').addEventListener('click', saveCurrentComment);
    $('btn-copy-fen').addEventListener('click', async () => {
      await navigator.clipboard.writeText($('play-fen-input').value);
      setStatus('Copied FEN');
    });
    $('btn-load-fen').addEventListener('click', () => startNewGame($('play-fen-input').value.trim()));
    $('console-engine-select').addEventListener('change', renderConsoleLogs);
    $('console-filter').addEventListener('input', renderConsoleLogs);
    $('btn-console-clear').addEventListener('click', () => { state.consoleLogs = []; renderConsoleLogs(); });
    $('btn-console-send').addEventListener('click', sendConsoleCommand);
    $('console-raw-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') sendConsoleCommand();
    });

    // Dual-Engine Analysis
    $('btn-slot1-start').addEventListener('click', () => startAnalysisSlot(1));
    $('btn-slot1-stop').addEventListener('click', () => stopAnalysisSlot(1));
    $('btn-slot1-clear').addEventListener('click', () => clearHashSlot(1));
    $('btn-slot2-start').addEventListener('click', () => startAnalysisSlot(2));
    $('btn-slot2-stop').addEventListener('click', () => stopAnalysisSlot(2));
    $('btn-slot2-clear').addEventListener('click', () => clearHashSlot(2));

    // Tournament Studio
    $('t-format').addEventListener('change', () => {
      $('t-sprt-params').hidden = $('t-format').value !== 'sprt';
    });
    $('btn-t-start').addEventListener('click', launchTournament);
    $('btn-t-stop').addEventListener('click', stopTournament);
    $('btn-t-resume').addEventListener('click', resumeTournament);
    $('t-history-select').addEventListener('change', () => loadTournamentDetail($('t-history-select').value));
    $('btn-t-export-pgn').addEventListener('click', () => exportTournament('pgn'));
    $('btn-t-export-html').addEventListener('click', () => exportTournament('html'));
    $('btn-t-export-md').addEventListener('click', () => exportTournament('md'));
    $('btn-t-export-csv').addEventListener('click', () => exportTournament('csv'));

    // PGN Database
    $('btn-db-upload').addEventListener('click', () => $('db-file-input').click());
    $('db-file-input').addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const text = await file.text();
      $('db-paste-input').value = text.slice(0, 4000);
      await parseDatabasePgn(text, file.name);
      e.target.value = '';
    });
    $('btn-db-parse-paste').addEventListener('click', () => parseDatabasePgn($('db-paste-input').value, 'pasted'));
    $('btn-db-load-local').addEventListener('click', loadSelectedLocalPgn);
    $('db-search-input').addEventListener('input', applyDatabaseFilter);
    $('db-result-filter').addEventListener('change', applyDatabaseFilter);
    $('btn-db-open-play').addEventListener('click', () => openDatabaseGameInPlay());
    $('btn-db-annotate').addEventListener('click', autoAnnotateSelectedGame);
    $('btn-db-export').addEventListener('click', exportFilteredDatabasePgn);

    // Engine Manager
    $('btn-eng-discover').addEventListener('click', discoverLocalEngines);
    $('btn-eng-add').addEventListener('click', addEngineFromForm);
    $('btn-eng-save-overrides').addEventListener('click', saveOverrides);
    $('btn-eng-opts-close').addEventListener('click', () => { $('eng-opts-backdrop').hidden = true; });
    $('btn-eng-opts-save').addEventListener('click', saveEngineOptionsModal);

    // Board Editor & Settings
    $('ed-palette').querySelectorAll('.pal-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        $('ed-palette').querySelectorAll('.pal-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.editor.brush = Number(btn.dataset.piece);
      });
    });
    $('ed-turn').addEventListener('change', () => {
      state.editor.turn = $('ed-turn').value;
      validateEditorPosition();
    });
    $('ed-rev-plies').addEventListener('change', () => {
      state.editor.reversible_plies = Number($('ed-rev-plies').value) || 0;
      validateEditorPosition();
    });
    $('btn-ed-initial').addEventListener('click', resetEditorInitial);
    $('btn-ed-clear').addEventListener('click', clearEditorBoard);
    $('btn-ed-apply').addEventListener('click', applyEditorPositionToPlay);
    $('btn-save-settings').addEventListener('click', saveSettingsToServer);

    // Command Palette Modal
    $('cmd-palette-backdrop').addEventListener('click', (e) => {
      if (e.target === $('cmd-palette-backdrop')) closeCommandPalette();
    });
    $('cmd-palette-input').addEventListener('input', (e) => renderCommandList(e.target.value));
    $('cmd-palette-input').addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeCommandPalette();
      if (e.key === 'Enter') {
        const first = $('cmd-palette-list').querySelector('.cmd-item');
        if (first) first.click();
      }
    });

    // Global Keyboard Shortcuts
    global.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        openCommandPalette();
        return;
      }
      const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;

      if (e.key === 'ArrowLeft') jumpToPly(state.game.viewPly - 1);
      else if (e.key === 'ArrowRight') jumpToPly(state.game.viewPly + 1);
      else if (e.key === 'Home') jumpToPly(0);
      else if (e.key === 'End') jumpToPly(state.game.states.length - 1);
      else if (e.key.toLowerCase() === 'f') {
        mainBoard.setFlipped(!mainBoard.flipped);
        renderMainGame();
      } else if (e.key.toLowerCase() === 'h') {
        requestHint();
      }
    });
  }

  async function init() {
    mainBoard = new MakhosBoard($('main-board'), {
      mode: 'play',
      onMove: (mv) => submitHumanMove(mv),
    });
    initEditorBoard();
    bindEvents();
    await loadSettingsFromServer();
    await loadEnginesAndOverrides();
    await startNewGame();
    connectWebSocket();
    refreshLocalPgnList();
  }

  document.addEventListener('DOMContentLoaded', init);
})(window);
