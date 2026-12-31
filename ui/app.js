/**
 * MakhosArena Desktop GUI Controller (Pure ES2022, Zero External Dependencies).
 * Connects all 5 docked workspaces to ArenaServer REST + WebSocket `/ws`.
 */
(function (global) {
  'use strict';

  const { MakhosBoard, SoundEngine, EMPTY, RED_MAN, BLACK_MAN, RED_KING, BLACK_KING } = global.MakhosBoard;
  const { renderEvalChart, renderTimeChart } = global.MakhosCharts;
  const I18n = global.MakhosI18n;

  const $ = (id) => document.getElementById(id);

  const ICON_PLAY = '<svg class="ico" viewBox="0 0 16 16"><path d="M5 3.2L12.5 8 5 12.8z" fill="currentColor" stroke="none"/></svg>';
  const ICON_PAUSE = '<svg class="ico" viewBox="0 0 16 16"><path d="M4.5 3.2h2.6v9.6H4.5zM8.9 3.2h2.6v9.6H8.9z" fill="currentColor" stroke="none"/></svg>';

  const state = {
    ws: null,
    wsReconnectTimer: null,
    activeWorkspace: 'play',
    engines: [],
    overrides: { enabled: false, hash_mb: 64, threads: 1, own_book: false, tb_dir: '', isa_tier: 'auto' },
    loadedUiTheme: 'dark',
    settings: {
      ui_theme: 'dark',
      board_theme: 'wood',
      language: 'th',
      sounds: true,
      show_coords: true,
      show_arrows: true,
    },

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
      moves: [],
      states: [],
      viewPly: 0,
      black_name: 'Human',
      white_name: 'Human',
      tags: {},
    },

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
      matchReqGen: 0,
      engineMoveAbort: null,
      autoplayTimer: null,
      clockTimer: null,
      lastTickAt: null,
    },

    analysis: {
      1: { running: false, engine_id: '', lines: {}, meta: 'Idle' },
      2: { running: false, engine_id: '', lines: {}, meta: 'Idle' },
    },

    consoleLogs: [],

    db: {
      rawPgn: '',
      games: [],
      filtered: [],
      selectedIndex: -1,
      summary: null,
    },

    tournaments: [],
    activeTournamentId: null,
    activeTournament: null,

    editor: {
      board: new Array(32).fill(EMPTY),
      turn: 'black',
      reversible_plies: 0,
      brush: BLACK_MAN,
      valid: true,
    },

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

  async function api(method, path, body, extraOpts) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    if (extraOpts && extraOpts.signal) {
      opts.signal = extraOpts.signal;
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
      const err = new Error(data.error || data.detail || `HTTP ${resp.status}`);
      err.status = resp.status;
      err.data = data;
      throw err;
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

  function formatCompactInt(n) {
    const v = Number(n) || 0;
    if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
    if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`;
    return String(v);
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
    const theme = state.settings.ui_theme || 'dark';
    document.documentElement.setAttribute('data-theme', theme);
    if ($('theme-ico-dark')) $('theme-ico-dark').hidden = theme === 'light';
    if ($('theme-ico-light')) $('theme-ico-light').hidden = theme !== 'light';

    if (I18n && state.settings.language) {
      I18n.setLang(state.settings.language);
      if ($('lang-label')) $('lang-label').textContent = state.settings.language.toUpperCase();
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
    if ($('set-ui-theme')) $('set-ui-theme').value = theme;
    if ($('set-board-theme')) $('set-board-theme').value = state.settings.board_theme || 'wood';
    if ($('set-language')) $('set-language').value = state.settings.language || 'th';
    if ($('set-sounds')) $('set-sounds').checked = state.settings.sounds !== false;
    if ($('set-coords')) $('set-coords').checked = state.settings.show_coords !== false;
    if ($('set-arrows')) $('set-arrows').checked = state.settings.show_arrows !== false;
    renderCharts();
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
      setStatus(`Annotating ply ${msg.ply} of ${msg.total}`);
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

    const counts = countPieces(snap.board);
    const flipped = mainBoard.flipped;
    const blackName = state.game.black_name || playerLabel(state.match.black_player);
    const whiteName = state.game.white_name || playerLabel(state.match.white_player);

    const topIsBlack = flipped;
    $('top-color-dot').className = `disc-swatch ${topIsBlack ? 'black' : 'red'}`;
    $('bottom-color-dot').className = `disc-swatch ${topIsBlack ? 'red' : 'black'}`;
    $('top-player-name').textContent = topIsBlack ? blackName : whiteName;
    $('bottom-player-name').textContent = topIsBlack ? whiteName : blackName;
    $('top-piece-count').textContent = topIsBlack ? `${counts.bm}M ${counts.bk}K` : `${counts.rm}M ${counts.rk}K`;
    $('bottom-piece-count').textContent = topIsBlack ? `${counts.rm}M ${counts.rk}K` : `${counts.bm}M ${counts.bk}K`;

    $('player-bar-top').classList.toggle('active-turn', !state.game.terminal && ((topIsBlack && snap.turn === 'black') || (!topIsBlack && snap.turn === 'red')));
    $('player-bar-bottom').classList.toggle('active-turn', !state.game.terminal && ((!topIsBlack && snap.turn === 'black') || (topIsBlack && snap.turn === 'red')));

    renderClocks();

    const badge = $('game-status-badge');
    if (state.game.terminal) {
      badge.textContent = `${state.game.result}`;
      badge.className = 'tag accent';
    } else if (state.match.thinking) {
      badge.textContent = 'Thinking';
      badge.className = 'tag accent';
    } else {
      badge.textContent = atLatest ? 'Live' : `Ply ${state.game.viewPly}`;
      badge.className = 'tag pass';
    }

    $('play-ply-counter').textContent = `Ply ${state.game.viewPly} / ${state.game.moves.length}`;
    $('play-info-summary').textContent =
      `${snap.turn === 'black' ? 'Black' : 'Red'} to move, ` +
      `${counts.bm + counts.bk} vs ${counts.rm + counts.rk} pieces, ` +
      `rev ${snap.reversible_plies ?? 0}, ${state.game.rules_profile}`;

    $('play-fen-input').value = snap.fen || state.game.fen || '';
    $('position-metrics').textContent =
      `Legal: ${(snap.legal_moves || []).length} | Reversible: ${snap.reversible_plies ?? 0} | Result: ${state.game.result}`;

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
      num.className = 'move-num';
      num.textContent = `${Math.floor(i / 2) + 1}.`;
      row.appendChild(num);

      for (let j = 0; j < 2; j++) {
        const mv = moves[i + j];
        const cell = document.createElement('div');
        cell.className = 'move-ply';
        if (mv) {
          const ply = i + j + 1;
          if (state.game.viewPly === ply) cell.classList.add('active');
          const nag = mv.nag ? ` ${mv.nag}` : '';
          const evText = (mv.eval_cp !== null && mv.eval_cp !== undefined)
            ? `${mv.eval_cp >= 0 ? '+' : ''}${(mv.eval_cp / 100).toFixed(2)}`
            : '';
          cell.innerHTML =
            `<div class="move-ply-top"><span>${escapeHtml(mv.notation)}${escapeHtml(nag)}</span>` +
            (evText ? `<span class="move-eval-col">${escapeHtml(evText)}</span>` : '') +
            `</div>` +
            (mv.comment ? `<span class="move-note">${escapeHtml(mv.comment)}</span>` : '');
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
    if (!$('eval-chart') || !$('time-chart')) return;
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
    const num = Number(cpFirstMover) || 0;
    const clamped = Math.max(-1000, Math.min(1000, num));
    const pct = 50 + (clamped / 1000) * 46;
    $('eval-bar-fill').style.height = `${pct.toFixed(1)}%`;
    const lbl = $('eval-bar-label');
    if (lbl) {
      let compact = scoreText;
      if (!compact || /^[+-]?\d+\.\d\d$/.test(compact)) {
        compact = `${num > 0 ? '+' : ''}${(num / 100).toFixed(1)}`;
      } else if (/^[+-]?M\d+$/i.test(compact)) {
        const absM = compact.replace(/^[+-]/, '');
        compact = num < 0 ? `-${absM}` : absM;
      } else if (/^TB[+-]?\d+$/i.test(compact)) {
        const val = parseInt(compact.slice(2), 10);
        if (!Number.isNaN(val) && val !== 0) {
          const signed = num < 0 ? -Math.abs(val) : Math.abs(val);
          compact = `TB${signed > 0 ? '+' : ''}${signed}`;
        }
      }
      lbl.textContent = compact;
      lbl.classList.toggle('top-cap', num < 0);
    }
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
    if (mainBoard) mainBoard.setPvArrows([]);
    renderMainGame();
    restartActiveAnalysisSlots();
  }

  function stopAutoplay() {
    if (state.match.autoplayTimer) {
      clearInterval(state.match.autoplayTimer);
      state.match.autoplayTimer = null;
      $('btn-nav-autoplay').innerHTML = ICON_PLAY;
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
    $('btn-nav-autoplay').innerHTML = ICON_PAUSE;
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
  async function startNewGame(customFen, reversiblePlies) {
    stopMatchLoop();
    stopAutoplay();
    readMatchSettingsFromUI();
    const rules_profile = $('play-rules').value || 'project';
    const baseMs = Math.max(5, Number($('play-base-sec').value) || 60) * 1000;
    state.match.black_ms = baseMs;
    state.match.white_ms = baseMs;
    state.game.black_name = playerLabel($('play-black-player').value);
    state.game.white_name = playerLabel($('play-white-player').value);
    const payload = {
      rules_profile,
      fen: customFen || undefined,
      black_name: state.game.black_name,
      white_name: state.game.white_name,
    };
    if (reversiblePlies !== undefined && reversiblePlies !== null) {
      payload.reversible_plies = Math.max(0, Number(reversiblePlies) || 0);
    }
    try {
      const data = await api('POST', '/api/game/new', payload);
      applyServerGameState(data, { resetTimeline: !data.states, restartAnalysis: true });
      mainBoard.setPvArrows([]);
      // In Human vs Engine mode with human playing the current side, stay armed so first move gets an engine reply
      if (
        state.match.mode === 'human_engine'
        && (state.match.black_player !== 'human' || state.match.white_player !== 'human')
        && currentSideController(state.game.turn) === 'human'
      ) {
        state.match.active = true;
        startClockTimer();
      }
      setStatus(`New game started (${rules_profile})`);
    } catch (err) {
      setStatus(`Failed to start new game: ${err.message}`);
    }
  }

  async function submitHumanMove(mv) {
    if (!isViewingLatest() || state.game.terminal || state.match.thinking) return;
    const movedTurn = state.game.turn;
    try {
      const data = await api('POST', '/api/game/move', {
        notation: mv.notation,
        path: mv.path,
      });
      if (state.match.active && state.match.tc_mode === 'fischer') {
        if (movedTurn === 'black') state.match.black_ms += state.match.inc_ms;
        else state.match.white_ms += state.match.inc_ms;
        state.match.lastTickAt = performance.now();
      }
      playSoundForMove(mv, data.terminal);
      mainBoard.setPvArrows([]);
      applyServerGameState(data, { restartAnalysis: true });
      if (state.match.active && !data.terminal) {
        maybeTriggerEngineTurn();
      }
    } catch (err) {
      setStatus(`Move rejected: ${err.message}`);
    }
  }

  function playSoundForMove(mv, terminal) {
    if (terminal) sfx.play('gameover');
    else if (mv && mv.promotes) sfx.play('promote');
    else if (mv && (mv.is_capture || (mv.captures && mv.captures.length > 0))) sfx.play('capture');
    else sfx.play('move');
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

  function onPlaySetupChanged() {
    readMatchSettingsFromUI();
    if (state.match.mode === 'analysis') {
      stopMatchLoop();
      return;
    }
    if (state.match.mode === 'human_engine') {
      const hasEngine = state.match.black_player !== 'human' || state.match.white_player !== 'human';
      state.match.active = hasEngine;
      if (hasEngine && !state.match.clockTimer) {
        startClockTimer();
      }
      renderMainGame();
      if (hasEngine && !state.game.terminal && currentSideController(state.game.turn) !== 'human') {
        maybeTriggerEngineTurn();
      }
      return;
    }
    if (state.match.active) {
      stopMatchLoop();
      return;
    }
    renderMainGame();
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
    state.match.matchReqGen += 1;
    if (state.match.engineMoveAbort) {
      try {
        state.match.engineMoveAbort.abort();
      } catch (_) {}
      state.match.engineMoveAbort = null;
    }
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

    const reqGen = ++state.match.matchReqGen;
    const movedTurn = state.game.turn;
    const abortCtrl = new AbortController();
    state.match.engineMoveAbort = abortCtrl;
    state.match.thinking = true;
    renderMainGame();
    setStatus(`${playerLabel(ctrl)} calculating`);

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
    const timerWasRunning = Boolean(state.match.clockTimer);
    try {
      const res = await api('POST', '/api/game/engine-move', payload, { signal: abortCtrl.signal });
      if (state.match.engineMoveAbort === abortCtrl) state.match.engineMoveAbort = null;
      if (reqGen !== state.match.matchReqGen || res.stale) {
        return;
      }
      if (state.match.tc_mode === 'fischer') {
        const now = performance.now();
        const remDt = timerWasRunning
          ? Math.max(0, now - (state.match.lastTickAt || now))
          : Math.round(now - t0);
        state.match.lastTickAt = now;
        if (movedTurn === 'black') {
          state.match.black_ms = Math.max(0, state.match.black_ms - remDt) + state.match.inc_ms;
        } else {
          state.match.white_ms = Math.max(0, state.match.white_ms - remDt) + state.match.inc_ms;
        }
      }
      state.match.thinking = false;
      playSoundForMove(res.played_move, res.terminal);
      if (res.eval_cp !== null && res.eval_cp !== undefined) {
        setEvalBar(res.eval_cp, res.score_text_first_mover || res.score_text);
      }
      applyServerGameState(res, { restartAnalysis: true });
      setStatus(`${playerLabel(ctrl)} played ${res.played_move ? res.played_move.notation : ''}`);
      if (state.match.active && !res.terminal) {
        setTimeout(() => maybeTriggerEngineTurn(), 60);
      } else if (res.terminal) {
        stopMatchLoop();
      }
    } catch (err) {
      if (state.match.engineMoveAbort === abortCtrl) state.match.engineMoveAbort = null;
      if ((err && err.name === 'AbortError') || reqGen !== state.match.matchReqGen || (err && err.status === 409)) {
        return;
      }
      state.match.thinking = false;
      state.match.active = false;
      renderMainGame();
      setStatus(`Engine search failed: ${err.message}`);
    }
  }

  async function requestHint() {
    const engId = $('slot1-engine').value
      || (state.engines[0] && state.engines[0].id);
    if (!engId) {
      setStatus('Register or discover an engine in the Engines workspace first.');
      return;
    }
    setStatus('Calculating hint');
    try {
      const snap = getViewedSnapshot();
      const res = await api('POST', '/api/game/hint', {
        engine_id: engId,
        fen: snap.fen,
        movetime_ms: Math.min(500, state.match.movetime_ms || 300),
      });
      if (res.path && res.path.length >= 2) {
        mainBoard.setPvArrows([{ path: res.path, color: '#5b9a6f' }]);
      }
      setStatus(`Hint (${playerLabel(engId)}): ${res.notation || res.bestmove} (${res.score_text || '0.00'})`);
    } catch (err) {
      setStatus(`Hint failed: ${err.message}`);
    }
  }

  async function undoMove() {
    stopMatchLoop();
    try {
      const data = await api('POST', '/api/game/undo', { steps: 1 });
      applyServerGameState(data, { restartAnalysis: true });
      setStatus('Reverted last move');
    } catch (err) {
      setStatus(`Undo failed: ${err.message}`);
    }
  }

  async function resignGame() {
    stopMatchLoop();
    try {
      const data = await api('POST', '/api/game/resign', { side: state.game.turn });
      applyServerGameState(data);
      sfx.play('gameover');
      setStatus(`Game resigned (${data.result})`);
    } catch (err) {
      setStatus(`Resign failed: ${err.message}`);
    }
  }

  async function adjudicateDraw() {
    stopMatchLoop();
    try {
      const data = await api('POST', '/api/game/adjudicate', { result: '1/2-1/2', reason: 'agreed draw' });
      applyServerGameState(data);
      sfx.play('gameover');
      setStatus('Game adjudicated 1/2-1/2');
    } catch (err) {
      setStatus(`Adjudication failed: ${err.message}`);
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
        setStatus('PGN downloaded');
      } else {
        await navigator.clipboard.writeText(res.pgn);
        setStatus('PGN copied to clipboard');
      }
    } catch (err) {
      setStatus(`PGN export failed: ${err.message}`);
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
      setStatus(`Saved to ${res.path}`);
    } catch (err) {
      setStatus(`Save failed: ${err.message}`);
    }
  }

  async function saveCurrentComment() {
    const idx = state.game.viewPly - 1;
    if (idx < 0 || !state.game.moves[idx]) {
      setStatus('Select a played move in Notation first.');
      return;
    }
    const comment = $('move-comment-input').value.trim();
    const nag = $('move-nag-select').value;
    const prevViewPly = state.game.viewPly;
    try {
      const res = await api('POST', '/api/game/annotate-move', {
        ply: idx + 1,
        comment,
        nag,
      });
      if (res.moves) {
        state.game.moves = res.moves;
      } else {
        state.game.moves[idx].comment = comment;
        state.game.moves[idx].nag = nag;
      }
      state.game.viewPly = prevViewPly;
      renderMoveList();
      renderCharts();
      setStatus(`Saved note on ply ${idx + 1}`);
    } catch (err) {
      setStatus(`Failed to save note: ${err.message}`);
    }
  }

  // ---------------------------------------------------------------------------
  // Dual-Engine Live Analysis Dock (Tabular Readout)
  // ---------------------------------------------------------------------------
  async function startAnalysisSlot(slot) {
    const engId = $(`slot${slot}-engine`).value;
    if (!engId) {
      setStatus(`Choose an engine for Slot ${slot} first.`);
      return;
    }
    const multipv = Number($(`slot${slot}-multipv`).value) || 1;
    const snap = getViewedSnapshot();
    state.analysis[slot] = { running: true, engine_id: engId, lines: {}, meta: 'Starting analysis' };
    renderAnalysisSlot(slot);
    try {
      await api('POST', '/api/analysis/start', {
        slot,
        engine_id: engId,
        fen: snap.fen,
        ply: state.game.viewPly,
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
    if (slot === 1 && mainBoard) {
      mainBoard.setPvArrows([]);
    }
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
      setStatus(`Clear hash failed: ${err.message}`);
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
    if (!s || !s.running) return;
    const mpv = Number(msg.multipv) || 1;
    s.lines[mpv] = msg;
    const nps = msg.nps ? `${formatCompactInt(msg.nps)} nps` : '0 nps';
    const nodes = msg.nodes ? `${formatCompactInt(msg.nodes)} nodes` : '';
    s.meta = `Depth ${msg.depth ?? 0}  |  ${nps}${nodes ? '  |  ' + nodes : ''}`;
    renderAnalysisSlot(slot);

    if (slot === 1 && mpv === 1) {
      if (msg.eval_first_mover_cp !== null && msg.eval_first_mover_cp !== undefined) {
        setEvalBar(msg.eval_first_mover_cp, msg.score_text_first_mover || msg.score_text);
      }
      if (msg.pv_first_path && msg.pv_first_path.length >= 2) {
        mainBoard.setPvArrows([{ path: msg.pv_first_path, color: '#c89b3c' }]);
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
        `<span class="pv-depth">d${info.depth ?? 0}</span>` +
        `<span class="pv-score">${escapeHtml(info.score_text || '0.00')}</span>` +
        `<span class="pv-nps">${info.nps ? formatCompactInt(info.nps) : '—'}</span>` +
        `<span class="pv-nodes">${info.nodes ? formatCompactInt(info.nodes) : '—'}</span>` +
        `<span class="pv-moves" title="${escapeHtml(pvText)}">${escapeHtml(pvText)}</span>`;
      box.appendChild(div);
    }
  }

  // ---------------------------------------------------------------------------
  // Protocol Debug Console
  // ---------------------------------------------------------------------------
  function appendConsoleLog(entry) {
    if (entry && entry.seq !== undefined) {
      const dup = state.consoleLogs.some(
        (l) => l.seq === entry.seq && l.engine_id === entry.engine_id && l.slot === entry.slot
      );
      if (dup) return;
    }
    state.consoleLogs.push(entry);
    if (state.consoleLogs.length > 600) state.consoleLogs.shift();
    renderConsoleLogs();
  }

  async function loadConsoleHistoryForSelected() {
    const engId = $('console-engine-select').value;
    if (!engId) {
      renderConsoleLogs();
      return;
    }
    try {
      const res = await api('GET', `/api/engines/${encodeURIComponent(engId)}/console?limit=200`);
      if (Array.isArray(res.logs)) {
        for (const entry of res.logs) {
          appendConsoleLog(entry);
        }
      }
    } catch (_) {}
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
      const isOut = l.direction === 'tx' || l.direction === 'out';
      const cls = isOut ? 'console-in' : 'console-out';
      const arrow = isOut ? '>>' : '<<';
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
      const wsConnected = state.ws && state.ws.readyState === WebSocket.OPEN;
      if (!wsConnected && res.lines) {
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
      setStatus(`Could not load engines: ${err.message}`);
    }
  }

  function renderOverridesForm() {
    const ov = state.overrides;
    if ($('ov-enabled')) $('ov-enabled').checked = Boolean(ov.enabled);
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
      sel.innerHTML = engOpts || '<option value="">No engines registered</option>';
      if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
      else if (id === 'slot2-engine' && state.engines.length > 1) sel.value = state.engines[1].id;
    }

    const consSel = $('console-engine-select');
    if (consSel) {
      const prev = consSel.value;
      consSel.innerHTML = '<option value="">All engines</option>' + engOpts;
      if (prev) consSel.value = prev;
    }

    const cl = $('t-engine-checklist');
    if (cl) {
      cl.innerHTML = '';
      state.engines.forEach((e, idx) => {
        const lbl = document.createElement('label');
        lbl.className = 'check-row';
        lbl.innerHTML = `<input type="checkbox" class="t-eng-check" value="${escapeHtml(e.id)}" ${idx < 2 ? 'checked' : ''}>` +
          `<span>${escapeHtml(e.name)} <span class="tag">${escapeHtml(e.protocol)}</span></span>`;
        cl.appendChild(lbl);
      });
    }
  }

  function renderEnginesTable() {
    $('eng-count-badge').textContent = String(state.engines.length);
    const tbody = $('eng-table-body');
    tbody.innerHTML = '';
    for (const eng of state.engines) {
      const tr = document.createElement('tr');
      const cmdStr = [eng.command, ...(eng.args || [])].join(' ');
      const verifiedTag = eng.verified
        ? '<span class="tag pass">Verified</span>'
        : '<span class="tag">Unverified</span>';
      tr.innerHTML = `
        <td><strong>${escapeHtml(eng.name)}</strong><div style="font-size:10.5px;color:var(--ink-faint);font-family:var(--font-mono);">${escapeHtml(eng.id)}</div></td>
        <td><span class="tag">${escapeHtml(eng.protocol)}</span></td>
        <td style="font-family:var(--font-mono);font-size:11px;max-width:280px;overflow:hidden;text-overflow:ellipsis;" title="${escapeHtml(cmdStr)}">${escapeHtml(cmdStr)}</td>
        <td>${verifiedTag}</td>
        <td>
          <div class="row">
            <button type="button" class="btn btn-sm" data-act="verify" data-id="${escapeHtml(eng.id)}">${escapeHtml(I18n.t('eng_verify'))}</button>
            <button type="button" class="btn btn-sm" data-act="speedtest" data-id="${escapeHtml(eng.id)}">${escapeHtml(I18n.t('eng_speedtest'))}</button>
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
      logEngineAction(`Verifying ${id}`);
      try {
        const res = await api('POST', `/api/engines/${encodeURIComponent(id)}/verify`, {});
        logEngineAction(`VERIFY ${id}: ${res.ok ? 'PASS' : 'FAIL'} — ${res.summary || JSON.stringify(res)}`);
        await loadEnginesAndOverrides();
      } catch (err) {
        logEngineAction(`VERIFY ${id} ERROR: ${err.message}`);
      }
    } else if (act === 'speedtest') {
      logEngineAction(`Running FreedMark on ${id}`);
      try {
        const res = await api('POST', `/api/engines/${encodeURIComponent(id)}/speedtest`, { movetime_ms: 250 });
        logEngineAction(`SPEEDTEST ${id}: ${res.nps ?? 0} NPS, depth ${res.depth ?? 0}, nodes ${res.nodes ?? 0} (${res.elapsed_ms ?? 0} ms)`);
      } catch (err) {
        logEngineAction(`SPEEDTEST ${id} ERROR: ${err.message}`);
      }
    } else if (act === 'options') {
      openEngineOptionsModal(id);
    } else if (act === 'delete') {
      try {
        await api('DELETE', `/api/engines/${encodeURIComponent(id)}`);
        logEngineAction(`Removed engine ${id}`);
        await loadEnginesAndOverrides();
      } catch (err) {
        logEngineAction(`Remove failed: ${err.message}`);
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
    const opts = { ...(eng.options || {}) };
    if (Object.keys(opts).length === 0) {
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
    $('eng-opts-body').querySelectorAll('.grid-2').forEach((row) => {
      const k = row.querySelector('.opt-key').value.trim();
      const rawV = row.querySelector('.opt-val').value.trim();
      if (!k) return;
      if (rawV === 'true') newOpts[k] = true;
      else if (rawV === 'false') newOpts[k] = false;
      else if (/^-?\d+$/.test(rawV)) newOpts[k] = Number(rawV);
      else newOpts[k] = rawV;
    });
    try {
      await api('PUT', `/api/engines/${encodeURIComponent(id)}`, {
        options: newOpts,
        replace_options: true,
      });
      $('eng-opts-backdrop').hidden = true;
      await loadEnginesAndOverrides();
      setStatus(`Saved options for ${eng.name}`);
    } catch (err) {
      setStatus(`Could not save options: ${err.message}`);
    }
  }

  async function discoverLocalEngines() {
    logEngineAction('Scanning workspace for local engines');
    try {
      const res = await api('POST', '/api/engines/discover', {});
      const names = (res.discovered || []).map((e) => e.name).join(', ') || 'none new';
      logEngineAction(`Discovered ${(res.discovered || []).length} engine(s): ${names}`);
      await loadEnginesAndOverrides();
    } catch (err) {
      logEngineAction(`Discovery failed: ${err.message}`);
    }
  }

  async function addEngineFromForm() {
    const name = $('eng-add-name').value.trim();
    const protocol = $('eng-add-protocol').value;
    const command = $('eng-add-cmd').value.trim();
    const argsRaw = $('eng-add-args').value.trim();
    const cwd = $('eng-add-cwd').value.trim();
    if (!name || !command) {
      logEngineAction('Name and executable command are required.');
      return;
    }
    const args = argsRaw ? argsRaw.split(/\s+/) : [];
    try {
      const res = await api('POST', '/api/engines', { name, protocol, command, args, cwd });
      logEngineAction(`Registered ${res.engine.name} (${res.engine.id})`);
      $('eng-add-name').value = '';
      $('eng-add-cmd').value = '';
      $('eng-add-args').value = '';
      $('eng-add-cwd').value = '';
      await loadEnginesAndOverrides();
    } catch (err) {
      logEngineAction(`Registration failed: ${err.message}`);
    }
  }

  async function saveOverrides() {
    const payload = {
      enabled: $('ov-enabled') ? $('ov-enabled').checked : false,
      hash_mb: Number($('ov-hash').value) || 64,
      threads: Number($('ov-threads').value) || 1,
      isa_tier: $('ov-isa').value || 'auto',
      tb_dir: $('ov-tb-dir').value.trim(),
      own_book: $('ov-own-book').checked,
    };
    try {
      const res = await api('PUT', '/api/overrides', payload);
      state.overrides = res.overrides;
      renderOverridesForm();
      setStatus('Saved global tournament overrides');
    } catch (err) {
      setStatus(`Could not save overrides: ${err.message}`);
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
        : '<option value="">No saved tournaments</option>';
      if (state.activeTournamentId) {
        sel.value = state.activeTournamentId;
        await loadTournamentDetail(state.activeTournamentId);
      } else if (state.tournaments.length > 0) {
        state.activeTournamentId = state.tournaments[0].id;
        sel.value = state.activeTournamentId;
        await loadTournamentDetail(state.activeTournamentId);
      }
    } catch (err) {
      setStatus(`Could not load tournaments: ${err.message}`);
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
      setStatus(`Could not load tournament detail: ${err.message}`);
    }
  }

  async function launchTournament() {
    const format = $('t-format').value;
    const heroId = $('t-hero-engine').value;
    const checked = [...document.querySelectorAll('.t-eng-check:checked')].map((el) => el.value);
    const engineIds = [...new Set([heroId, ...checked].filter(Boolean))];
    if (engineIds.length < 2) {
      setStatus('Select at least two engines to run a tournament.');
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
      setStatus(`Started tournament ${res.name}`);
    } catch (err) {
      setStatus(`Tournament launch failed: ${err.message}`);
    }
  }

  async function stopTournament() {
    if (!state.activeTournamentId) return;
    try {
      const res = await api('POST', `/api/tournaments/${encodeURIComponent(state.activeTournamentId)}/stop`, {});
      renderTournamentView(res);
      setStatus('Stopped tournament');
    } catch (err) {
      setStatus(`Stop failed: ${err.message}`);
    }
  }

  async function resumeTournament() {
    if (!state.activeTournamentId) return;
    try {
      const res = await api('POST', `/api/tournaments/${encodeURIComponent(state.activeTournamentId)}/resume`, {});
      renderTournamentView(res);
      setStatus('Resumed tournament');
    } catch (err) {
      setStatus(`Resume failed: ${err.message}`);
    }
  }

  async function exportTournament(fmt) {
    if (!state.activeTournamentId) return;
    try {
      const resp = await fetch(`/api/tournaments/${encodeURIComponent(state.activeTournamentId)}/export?fmt=${encodeURIComponent(fmt)}`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const content = await resp.text();
      downloadBlob(`${state.activeTournamentId}.${fmt}`, content);
      setStatus(`Exported ${fmt.toUpperCase()} report`);
    } catch (err) {
      setStatus(`Export failed: ${err.message}`);
    }
  }

  function handleTournamentUpdate(msg) {
    if (msg.event === 'tournament_live_move') {
      if (state.activeTournament && (!state.activeTournamentId || state.activeTournamentId === msg.tid) && msg.live_game) {
        const live = Array.isArray(state.activeTournament.live_games)
          ? [...state.activeTournament.live_games]
          : [];
        const key = msg.live_game.game_key;
        const existingIdx = key ? live.findIndex((g) => g.game_key === key) : -1;
        if (existingIdx >= 0) live[existingIdx] = msg.live_game;
        else live.push(msg.live_game);
        state.activeTournament.live_games = live;
      }
      return;
    }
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
    badge.className = 'tag ' + (t.status === 'completed' ? 'pass' : t.status === 'running' ? 'accent' : '');

    const total = t.total_games ?? 0;
    const done = t.completed_games ?? (t.games ? t.games.length : 0);
    $('t-progress-text').textContent = `${done} / ${total}`;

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

    const stats = t.match_stats || {};
    const sprt = t.sprt || {};
    const penta = stats.penta || sprt.penta || [0, 0, 0, 0, 0];
    const eloVal = stats.elo !== undefined && stats.elo !== null
      ? `${Number(stats.elo).toFixed(1)} +/- ${Number(stats.elo_error || 0).toFixed(1)}`
      : '—';
    const llr = sprt.llr !== undefined ? Number(sprt.llr).toFixed(3) : '—';
    const lb = sprt.lower_bound !== undefined ? Number(sprt.lower_bound).toFixed(2) : '-2.94';
    const ub = sprt.upper_bound !== undefined ? Number(sprt.upper_bound).toFixed(2) : '+2.94';
    $('t-penta-summary').textContent = `Pentanomial [LL, LD, DD/WL, WD, WW]: [${penta.join(', ')}]  |  Elo: ${eloVal}  |  LLR: ${llr} (${lb} .. ${ub})`;
    const sprtBadge = $('t-sprt-status');
    sprtBadge.textContent = sprt.status || '—';
    sprtBadge.className = 'tag ' + (sprt.status === 'H1' ? 'pass' : sprt.status === 'H0' ? 'fail' : '');

    if (sprt.llr !== undefined && sprt.lower_bound !== undefined && sprt.upper_bound !== undefined) {
      const span = Math.max(0.001, sprt.upper_bound - sprt.lower_bound);
      const frac = Math.max(0, Math.min(1, (sprt.llr - sprt.lower_bound) / span));
      $('t-llr-fill').style.width = `${(frac * 100).toFixed(1)}%`;
    } else {
      $('t-llr-fill').style.width = '50%';
    }

    const gb = $('t-games-body');
    gb.innerHTML = '';
    const games = (t.games || []).slice(-100).reverse();
    games.forEach((g, idx) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${g.round ?? g.index ?? (games.length - idx)}</td>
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
        : '<option value="">No local PGN files found</option>';
    } catch (_) {}
  }

  async function parseDatabasePgn(pgnText, sourceLabel) {
    if (!pgnText || !pgnText.trim()) {
      setStatus('Paste or open a PGN file first.');
      return;
    }
    setStatus(`Parsing ${sourceLabel || 'PGN'}`);
    try {
      const res = await api('POST', '/api/pgn/parse', { pgn: pgnText });
      state.db.rawPgn = pgnText;
      state.db.games = res.games || [];
      state.db.summary = res.summary || null;
      state.db.selectedIndex = state.db.games.length > 0 ? 0 : -1;
      applyDatabaseFilter();
      setStatus(`Loaded ${state.db.games.length} game(s)`);
    } catch (err) {
      setStatus(`PGN parse failed: ${err.message}`);
    }
  }

  async function loadSelectedLocalPgn() {
    const path = $('db-local-select').value;
    if (!path) return;
    setStatus(`Loading ${path}`);
    try {
      const res = await api('POST', '/api/pgn/load-local', { path });
      state.db.rawPgn = res.pgn || '';
      state.db.games = res.games || [];
      state.db.summary = res.summary || null;
      state.db.selectedIndex = state.db.games.length > 0 ? 0 : -1;
      applyDatabaseFilter();
      setStatus(`Loaded ${state.db.games.length} game(s)`);
    } catch (err) {
      setStatus(`Could not load local PGN: ${err.message}`);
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
      ).join('   |   ');
      banner.textContent = `Showing ${state.db.filtered.length} / ${state.db.games.length} games   |   ${top}`;
    } else {
      banner.textContent = `Showing ${state.db.filtered.length} / ${state.db.games.length} games`;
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
      setStatus('Select a game row first.');
      return;
    }
    try {
      const res = await api('POST', '/api/pgn/open', { pgn: state.db.rawPgn, index: idx });
      stopMatchLoop();
      if (mainBoard) mainBoard.setPvArrows([]);
      $('play-mode').value = 'analysis';
      state.match.mode = 'analysis';
      applyServerGameState(res, { restartAnalysis: true });
      switchWorkspace('play');
      setStatus(`Opened Game #${idx + 1}: ${res.black_name} vs ${res.white_name} (${res.result})`);
    } catch (err) {
      setStatus(`Could not open game: ${err.message}`);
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
      setStatus('Select an engine for annotation first.');
      return;
    }
    const movetime_ms = Math.max(20, Number($('db-annotate-ms').value) || 80);
    setStatus(`Annotating Game #${idx + 1} with ${playerLabel(engId)}`);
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
      setStatus(`Annotated Game #${idx + 1}`);
    } catch (err) {
      setStatus(`Auto-annotation failed: ${err.message}`);
    }
  }

  function exportFilteredDatabasePgn() {
    if (!state.db.filtered.length) return;
    const texts = state.db.filtered.map((g) => g.pgn).filter(Boolean);
    if (texts.length) {
      downloadBlob(`makhos_filtered_${texts.length}g.pgn`, texts.join('\n\n') + '\n');
      setStatus(`Exported ${texts.length} games`);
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
      state.editor.valid = Boolean(res.valid);
      $('ed-fen-output').value = res.fen || '';
      const b = $('ed-validity-badge');
      b.textContent = res.valid ? `Valid (${res.legal_count} legal)` : (res.error || 'Invalid');
      b.className = 'tag ' + (res.valid ? 'pass' : 'fail');
    } catch (err) {
      state.editor.valid = false;
      $('ed-validity-badge').textContent = err.message;
      $('ed-validity-badge').className = 'tag fail';
    }
  }

  async function applyEditorPositionToPlay() {
    await validateEditorPosition();
    if (!state.editor.valid) {
      setStatus('Cannot send an invalid position to the board.');
      return;
    }
    const fen = $('ed-fen-output').value.trim();
    if (!fen) return;
    const revPlies = Math.max(0, Number($('ed-rev-plies').value) || 0);
    await startNewGame(fen, revPlies);
    switchWorkspace('play');
  }

  async function loadSettingsFromServer() {
    try {
      const res = await api('GET', '/api/settings');
      if (res.settings) {
        Object.assign(state.settings, res.settings);
        if (res.settings.ui_theme === 'light' || res.settings.ui_theme === 'dark') {
          state.loadedUiTheme = res.settings.ui_theme;
        }
      }
    } catch (_) {}
    // Allow URL query overrides (e.g. ?theme=light&lang=en&ws=database)
    const params = new URLSearchParams(location.search);
    if (params.get('theme') === 'light' || params.get('theme') === 'dark') {
      state.settings.ui_theme = params.get('theme');
    }
    if (params.get('lang') === 'en' || params.get('lang') === 'th') {
      state.settings.language = params.get('lang');
    }
    applySettings();
  }

  async function saveSettingsToServer() {
    const selectedUiTheme = $('set-ui-theme').value;
    state.settings = {
      ui_theme: selectedUiTheme,
      board_theme: $('set-board-theme').value,
      language: $('set-language').value,
      sounds: $('set-sounds').checked,
      show_coords: $('set-coords').checked,
      show_arrows: $('set-arrows').checked,
    };
    applySettings();
    const patch = {
      board_theme: state.settings.board_theme,
      language: state.settings.language,
      sounds: state.settings.sounds,
      show_coords: state.settings.show_coords,
      show_arrows: state.settings.show_arrows,
    };
    if (selectedUiTheme !== state.loadedUiTheme) {
      patch.ui_theme = selectedUiTheme;
    }
    try {
      await api('PUT', '/api/settings', patch);
      if (patch.ui_theme) state.loadedUiTheme = selectedUiTheme;
      setStatus('Saved preferences');
    } catch (err) {
      setStatus(`Could not save preferences: ${err.message}`);
    }
  }

  // ---------------------------------------------------------------------------
  // Command Palette (Ctrl+K)
  // ---------------------------------------------------------------------------
  const COMMANDS = [
    { label: 'New game', kbd: '', run: () => { switchWorkspace('play'); startNewGame(); } },
    { label: 'Flip board', kbd: 'F', run: () => { mainBoard.setFlipped(!mainBoard.flipped); renderMainGame(); } },
    { label: 'Request engine hint', kbd: 'H', run: () => requestHint() },
    { label: 'Start analysis (Slot 1)', kbd: '', run: () => startAnalysisSlot(1) },
    { label: 'Stop all analysis', kbd: '', run: () => { stopAnalysisSlot(1); stopAnalysisSlot(2); } },
    { label: 'Open Play & Analyze', kbd: '1', run: () => switchWorkspace('play') },
    { label: 'Open Tournament', kbd: '2', run: () => switchWorkspace('tournament') },
    { label: 'Open PGN Database', kbd: '3', run: () => switchWorkspace('database') },
    { label: 'Open Engines', kbd: '4', run: () => switchWorkspace('engines') },
    { label: 'Open Board Editor', kbd: '5', run: () => switchWorkspace('editor') },
    { label: 'Discover local engines', kbd: '', run: () => { switchWorkspace('engines'); discoverLocalEngines(); } },
    { label: 'Toggle dark or light appearance', kbd: '', run: () => toggleTheme() },
    { label: 'Switch language (TH / EN)', kbd: '', run: () => toggleLanguage() },
    { label: 'Download current game PGN', kbd: '', run: () => exportCurrentPgn(true) },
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

  async function toggleTheme() {
    state.settings.ui_theme = state.settings.ui_theme === 'dark' ? 'light' : 'dark';
    state.loadedUiTheme = state.settings.ui_theme;
    applySettings();
    try {
      await api('PUT', '/api/settings', { ui_theme: state.settings.ui_theme });
    } catch (_) {}
  }

  async function toggleLanguage() {
    state.settings.language = state.settings.language === 'th' ? 'en' : 'th';
    applySettings();
    renderEngineDropdowns();
    try {
      await api('PUT', '/api/settings', { language: state.settings.language });
    } catch (_) {}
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

    $('play-mode').addEventListener('change', onPlaySetupChanged);
    $('play-black-player').addEventListener('change', onPlaySetupChanged);
    $('play-white-player').addEventListener('change', onPlaySetupChanged);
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

    $('btn-save-comment').addEventListener('click', saveCurrentComment);
    $('btn-copy-fen').addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText($('play-fen-input').value);
        setStatus('FEN copied to clipboard');
      } catch (err) {
        setStatus(`Could not copy FEN: ${err.message}`);
      }
    });
    $('btn-load-fen').addEventListener('click', () => startNewGame($('play-fen-input').value.trim()));
    $('console-engine-select').addEventListener('change', loadConsoleHistoryForSelected);
    $('console-filter').addEventListener('input', renderConsoleLogs);
    $('btn-console-clear').addEventListener('click', () => { state.consoleLogs = []; renderConsoleLogs(); });
    $('btn-console-send').addEventListener('click', sendConsoleCommand);
    $('console-raw-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') sendConsoleCommand();
    });

    $('btn-slot1-start').addEventListener('click', () => startAnalysisSlot(1));
    $('btn-slot1-stop').addEventListener('click', () => stopAnalysisSlot(1));
    $('btn-slot1-clear').addEventListener('click', () => clearHashSlot(1));
    $('btn-slot2-start').addEventListener('click', () => startAnalysisSlot(2));
    $('btn-slot2-stop').addEventListener('click', () => stopAnalysisSlot(2));
    $('btn-slot2-clear').addEventListener('click', () => clearHashSlot(2));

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

    $('btn-db-upload').addEventListener('click', () => $('db-file-input').click());
    $('db-file-input').addEventListener('change', async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const text = await file.text();
      $('db-paste-input').value = text.slice(0, 4000);
      await parseDatabasePgn(text, file.name);
      e.target.value = '';
    });
    $('btn-db-parse-paste').addEventListener('click', () => parseDatabasePgn($('db-paste-input').value, 'pasted PGN'));
    $('btn-db-load-local').addEventListener('click', loadSelectedLocalPgn);
    $('db-search-input').addEventListener('input', applyDatabaseFilter);
    $('db-result-filter').addEventListener('change', applyDatabaseFilter);
    $('btn-db-open-play').addEventListener('click', () => openDatabaseGameInPlay());
    $('btn-db-annotate').addEventListener('click', autoAnnotateSelectedGame);
    $('btn-db-export').addEventListener('click', exportFilteredDatabasePgn);

    $('btn-eng-discover').addEventListener('click', discoverLocalEngines);
    $('btn-eng-add').addEventListener('click', addEngineFromForm);
    $('btn-eng-save-overrides').addEventListener('click', saveOverrides);
    $('btn-eng-opts-close').addEventListener('click', () => { $('eng-opts-backdrop').hidden = true; });
    $('btn-eng-opts-save').addEventListener('click', saveEngineOptionsModal);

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

    global.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        openCommandPalette();
        return;
      }
      const modalOpen = !$('cmd-palette-backdrop').hidden || !$('eng-opts-backdrop').hidden;
      if (modalOpen) {
        if (e.key === 'Escape') {
          closeCommandPalette();
          $('eng-opts-backdrop').hidden = true;
        }
        return;
      }
      if (state.activeWorkspace !== 'play') return;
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
    await refreshLocalPgnList();

    const params = new URLSearchParams(location.search);
    const reqWs = params.get('ws');
    if (reqWs && ['play', 'tournament', 'database', 'engines', 'editor'].includes(reqWs)) {
      switchWorkspace(reqWs);
      if (reqWs === 'database' && params.get('autoload') === '1') {
        await loadSelectedLocalPgn();
      }
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})(window);
