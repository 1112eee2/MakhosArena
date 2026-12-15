/**
 * MakhosArena Vector SVG 8x8 Board + Multi-Capture Diamond Chooser + Web Audio SFX.
 *
 * Coordinate convention matches makhos_arena.core (100% parity with Freed makhos.core):
 * - 32 playable dark squares indexed 0..31 (1..32 in notation):
 *     row = Math.floor(sq / 4), col = (sq % 4) * 2 + (row % 2 === 0 ? 1 : 0)
 * - BLACK (2) = first mover (starts rows 6..7 / squares 25..32, drawn crimson/red by Thai convention)
 * - RED (1)   = second mover (starts rows 0..1 / squares 1..8, drawn obsidian/dark)
 */
(function (global) {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const EMPTY = 0;
  const RED_MAN = 1;
  const BLACK_MAN = 2;
  const RED_KING = 3;
  const BLACK_KING = 4;

  const BOARD_THEMES = {
    wood: { light: '#eadcc3', dark: '#6d4c2f', border: '#3a2514', coord: 'rgba(255,248,230,0.62)' },
    slate: { light: '#cbd5e1', dark: '#334155', border: '#1e293b', coord: 'rgba(241,245,249,0.58)' },
    emerald: { light: '#ebecd0', dark: '#4d7c4f', border: '#274429', coord: 'rgba(255,255,255,0.62)' },
  };

  function indexToCoord(sq) {
    const row = Math.floor(sq / 4);
    const col = (sq % 4) * 2 + (row % 2 === 0 ? 1 : 0);
    return { row, col };
  }

  function coordToIndex(row, col) {
    if (row < 0 || row > 7 || col < 0 || col > 7) return null;
    if ((row + col) % 2 !== 1) return null;
    return row * 4 + Math.floor(col / 2);
  }

  class SoundEngine {
    constructor() {
      this.enabled = true;
      this._ctx = null;
    }

    _context() {
      if (!this.enabled) return null;
      if (!this._ctx) {
        const AudioCtx = global.AudioContext || global.webkitAudioContext;
        if (!AudioCtx) return null;
        this._ctx = new AudioCtx();
      }
      if (this._ctx.state === 'suspended') {
        this._ctx.resume().catch(() => {});
      }
      return this._ctx;
    }

    play(kind) {
      const ctx = this._context();
      if (!ctx) return;
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);

      if (kind === 'capture') {
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(240, now);
        osc.frequency.exponentialRampToValueAtTime(95, now + 0.11);
        gain.gain.setValueAtTime(0.22, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.12);
        osc.start(now);
        osc.stop(now + 0.13);
      } else if (kind === 'promote') {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(523.25, now);
        osc.frequency.setValueAtTime(659.25, now + 0.07);
        osc.frequency.setValueAtTime(783.99, now + 0.14);
        gain.gain.setValueAtTime(0.16, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);
        osc.start(now);
        osc.stop(now + 0.29);
      } else if (kind === 'gameover') {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(392, now);
        osc.frequency.setValueAtTime(523.25, now + 0.11);
        gain.gain.setValueAtTime(0.16, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.35);
        osc.start(now);
        osc.stop(now + 0.36);
      } else {
        // Crisp wood knock for quiet move
        osc.type = 'sine';
        osc.frequency.setValueAtTime(190, now);
        osc.frequency.exponentialRampToValueAtTime(72, now + 0.065);
        gain.gain.setValueAtTime(0.18, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.07);
        osc.start(now);
        osc.stop(now + 0.08);
      }
    }
  }

  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  class MakhosBoard {
    constructor(container, options = {}) {
      this.container = container;
      this.mode = options.mode || 'play'; // 'play' | 'editor'
      this.theme = options.theme || 'wood';
      this.flipped = Boolean(options.flipped);
      this.showCoords = options.showCoords !== false;
      this.showArrows = options.showArrows !== false;
      this.interactive = options.interactive !== false;
      this.onMove = options.onMove || null;
      this.onEditorClick = options.onEditorClick || null;

      this.board = new Array(32).fill(EMPTY);
      this.turn = 'black';
      this.legalMoves = [];
      this.selectedSq = null;
      this.lastMove = null; // { path: [...] } or { start, end }
      this.pvArrows = [];   // [{ path: [...], color: '#38bdf8' }]
      this.pendingChoices = null; // diamond multi-capture disambiguation

      this._dragSq = null;
      this._dragGhost = null;
      this._buildShell();
    }

    _buildShell() {
      this.container.innerHTML = '';
      this.container.classList.add('makhos-board-host');

      this.svg = svgEl('svg', {
        viewBox: '0 0 800 800',
        class: 'makhos-board-svg',
        role: 'img',
        'aria-label': 'Thai Makhos 8x8 Board',
      });

      // Shared piece gradients & arrow markers
      const defs = svgEl('defs');
      defs.innerHTML = `
        <radialGradient id="grad-red-piece" cx="35%" cy="30%" r="68%">
          <stop offset="0%" stop-color="#ff8686"/>
          <stop offset="48%" stop-color="#dc2626"/>
          <stop offset="100%" stop-color="#7f1d1d"/>
        </radialGradient>
        <radialGradient id="grad-dark-piece" cx="35%" cy="30%" r="68%">
          <stop offset="0%" stop-color="#64748b"/>
          <stop offset="48%" stop-color="#1e293b"/>
          <stop offset="100%" stop-color="#020617"/>
        </radialGradient>
        <filter id="piece-shadow" x="-15%" y="-15%" width="130%" height="135%">
          <feDropShadow dx="0" dy="4" stdDeviation="4" flood-color="#000" flood-opacity="0.45"/>
        </filter>
        <marker id="arrow-cyan" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8"/>
        </marker>
        <marker id="arrow-amber" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#f59e0b"/>
        </marker>
        <marker id="arrow-green" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#22c55e"/>
        </marker>
      `;
      this.svg.appendChild(defs);

      this.layerSquares = svgEl('g', { class: 'layer-squares' });
      this.layerHighlights = svgEl('g', { class: 'layer-highlights' });
      this.layerPieces = svgEl('g', { class: 'layer-pieces' });
      this.layerArrows = svgEl('g', { class: 'layer-arrows' });
      this.layerDrag = svgEl('g', { class: 'layer-drag' });
      this.svg.append(
        this.layerSquares,
        this.layerHighlights,
        this.layerPieces,
        this.layerArrows,
        this.layerDrag
      );

      this.chooserEl = document.createElement('div');
      this.chooserEl.className = 'diamond-chooser';
      this.chooserEl.hidden = true;

      this.container.appendChild(this.svg);
      this.container.appendChild(this.chooserEl);

      this.svg.addEventListener('pointerdown', (e) => this._onPointerDown(e));
      this.svg.addEventListener('contextmenu', (e) => {
        if (this.mode === 'editor') {
          e.preventDefault();
          const sq = this._clientToSquare(e.clientX, e.clientY);
          if (sq !== null && this.onEditorClick) this.onEditorClick(sq, true);
        }
      });
      global.addEventListener('pointermove', (e) => this._onPointerMove(e));
      global.addEventListener('pointerup', (e) => this._onPointerUp(e));
    }

    _sqCenter(sq) {
      const { row, col } = indexToCoord(sq);
      const vr = this.flipped ? 7 - row : row;
      const vc = this.flipped ? 7 - col : col;
      return { x: vc * 100 + 50, y: vr * 100 + 50, vr, vc };
    }

    _clientToSquare(clientX, clientY) {
      const rect = this.svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      const x = ((clientX - rect.left) / rect.width) * 800;
      const y = ((clientY - rect.top) / rect.height) * 800;
      const vc = Math.floor(x / 100);
      const vr = Math.floor(y / 100);
      if (vr < 0 || vr > 7 || vc < 0 || vc > 7) return null;
      const row = this.flipped ? 7 - vr : vr;
      const col = this.flipped ? 7 - vc : vc;
      return coordToIndex(row, col);
    }

    setState({ board, turn, legalMoves, lastMove, pvArrows }) {
      if (board) this.board = board.slice();
      if (turn) this.turn = turn;
      if (legalMoves !== undefined) this.legalMoves = legalMoves || [];
      if (lastMove !== undefined) this.lastMove = lastMove;
      if (pvArrows !== undefined) this.pvArrows = pvArrows || [];
      this.selectedSq = null;
      this.hideDiamondChooser();
      this.render();
    }

    setPvArrows(arrows) {
      this.pvArrows = arrows || [];
      this._renderArrows();
    }

    setTheme(theme) {
      if (BOARD_THEMES[theme]) {
        this.theme = theme;
        this.render();
      }
    }

    setFlipped(flipped) {
      this.flipped = Boolean(flipped);
      this.render();
    }

    setShowCoords(show) {
      this.showCoords = Boolean(show);
      this.render();
    }

    setShowArrows(show) {
      this.showArrows = Boolean(show);
      this._renderArrows();
    }

    setInteractive(flag) {
      this.interactive = Boolean(flag);
      if (!flag) {
        this.selectedSq = null;
        this.hideDiamondChooser();
        this.render();
      }
    }

    hideDiamondChooser() {
      this.pendingChoices = null;
      this.chooserEl.hidden = true;
      this.chooserEl.innerHTML = '';
    }

    _showDiamondChooser(moves) {
      this.pendingChoices = moves;
      this.chooserEl.innerHTML = '';
      const title = document.createElement('div');
      title.className = 'diamond-title';
      title.textContent = global.MakhosI18n ? global.MakhosI18n.t('diamond_choose') : 'Choose capture chain:';
      this.chooserEl.appendChild(title);

      moves.forEach((mv) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'diamond-btn';
        btn.textContent = mv.notation;
        btn.addEventListener('click', () => {
          this.hideDiamondChooser();
          this.selectedSq = null;
          this.render();
          if (this.onMove) this.onMove(mv);
        });
        this.chooserEl.appendChild(btn);
      });
      this.chooserEl.hidden = false;
    }

    _isOwnMovable(sq) {
      return this.legalMoves.some((m) => m.start === sq);
    }

    _attemptMove(startSq, endSq) {
      const matches = this.legalMoves.filter((m) => m.start === startSq && m.end === endSq);
      if (matches.length === 1) {
        this.selectedSq = null;
        this.hideDiamondChooser();
        this.render();
        if (this.onMove) this.onMove(matches[0]);
        return true;
      }
      if (matches.length > 1) {
        // Diamond multi-capture disambiguation!
        this._showDiamondChooser(matches);
        this.render();
        return true;
      }
      return false;
    }

    _onPointerDown(e) {
      if (e.button === 2) return;
      const sq = this._clientToSquare(e.clientX, e.clientY);
      if (sq === null) return;

      if (this.mode === 'editor') {
        if (this.onEditorClick) this.onEditorClick(sq, false);
        return;
      }
      if (!this.interactive) return;

      if (this.selectedSq !== null && sq !== this.selectedSq) {
        if (this._attemptMove(this.selectedSq, sq)) return;
      }

      if (this._isOwnMovable(sq)) {
        this.hideDiamondChooser();
        this.selectedSq = sq;
        this._dragSq = sq;
        this.render();
        this._startDragGhost(sq, e.clientX, e.clientY);
      } else {
        this.selectedSq = null;
        this.hideDiamondChooser();
        this.render();
      }
    }

    _startDragGhost(sq, clientX, clientY) {
      this.layerDrag.innerHTML = '';
      const piece = this.board[sq];
      if (!piece) return;
      const rect = this.svg.getBoundingClientRect();
      const x = ((clientX - rect.left) / rect.width) * 800;
      const y = ((clientY - rect.top) / rect.height) * 800;
      this._dragGhost = this._createPieceGroup(piece, x, y, 1.08);
      this._dragGhost.style.pointerEvents = 'none';
      this.layerDrag.appendChild(this._dragGhost);
    }

    _onPointerMove(e) {
      if (this._dragSq === null || !this._dragGhost) return;
      const rect = this.svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const x = ((e.clientX - rect.left) / rect.width) * 800;
      const y = ((e.clientY - rect.top) / rect.height) * 800;
      this._dragGhost.setAttribute('transform', `translate(${x}, ${y}) scale(1.08)`);
    }

    _onPointerUp(e) {
      if (this._dragSq === null) return;
      const fromSq = this._dragSq;
      this._dragSq = null;
      this._dragGhost = null;
      this.layerDrag.innerHTML = '';

      const targetSq = this._clientToSquare(e.clientX, e.clientY);
      if (targetSq !== null && targetSq !== fromSq) {
        this._attemptMove(fromSq, targetSq);
      }
    }

    _createPieceGroup(piece, cx, cy, scale = 1.0) {
      const g = svgEl('g', {
        transform: `translate(${cx}, ${cy}) scale(${scale})`,
        filter: 'url(#piece-shadow)',
      });
      const isBlackSide = piece === BLACK_MAN || piece === BLACK_KING;
      const isKing = piece === BLACK_KING || piece === RED_KING;
      const fill = isBlackSide ? 'url(#grad-red-piece)' : 'url(#grad-dark-piece)';
      const stroke = isBlackSide ? '#fca5a5' : '#94a3b8';

      g.appendChild(svgEl('circle', { r: 39, fill, stroke, 'stroke-width': 2.5 }));
      g.appendChild(svgEl('circle', {
        r: 30, fill: 'none', stroke: 'rgba(255,255,255,0.28)', 'stroke-width': 2,
      }));
      if (isKing) {
        g.appendChild(svgEl('path', {
          d: 'M -18 11 L -22 -10 L -8 -1 L 0 -16 L 8 -1 L 22 -10 L 18 11 Z',
          fill: '#fbbf24',
          stroke: '#78350f',
          'stroke-width': 2,
          'stroke-linejoin': 'round',
        }));
        g.appendChild(svgEl('rect', {
          x: -18, y: 12, width: 36, height: 5, rx: 2,
          fill: '#fbbf24', stroke: '#78350f', 'stroke-width': 1.4,
        }));
      }
      return g;
    }

    _drawPathArrows(path, color, markerId, dashed = false, width = 7) {
      if (!path || path.length < 2) return;
      for (let i = 0; i < path.length - 1; i++) {
        const a = this._sqCenter(path[i]);
        const b = this._sqCenter(path[i + 1]);
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.hypot(dx, dy) || 1;
        const padStart = i === 0 ? 18 : 10;
        const padEnd = i === path.length - 2 ? 22 : 10;
        const x1 = a.x + (dx / dist) * padStart;
        const y1 = a.y + (dy / dist) * padStart;
        const x2 = b.x - (dx / dist) * padEnd;
        const y2 = b.y - (dy / dist) * padEnd;
        const attrs = {
          x1, y1, x2, y2,
          stroke: color,
          'stroke-width': width,
          'stroke-linecap': 'round',
          opacity: 0.84,
        };
        if (dashed) attrs['stroke-dasharray'] = '10 8';
        if (i === path.length - 2) attrs['marker-end'] = `url(#${markerId})`;
        this.layerArrows.appendChild(svgEl('line', attrs));
        if (i > 0) {
          this.layerArrows.appendChild(svgEl('circle', {
            cx: a.x, cy: a.y, r: 9, fill: color, opacity: 0.85,
          }));
        }
      }
    }

    _renderArrows() {
      this.layerArrows.innerHTML = '';
      if (!this.showArrows) return;

      // 1. Selected piece multi-capture step arrows
      if (this.selectedSq !== null) {
        const selectedMoves = this.legalMoves.filter((m) => m.start === this.selectedSq);
        for (const mv of selectedMoves) {
          if (mv.path && mv.path.length > 2) {
            this._drawPathArrows(mv.path, '#22c55e', 'arrow-green', true, 5);
          }
        }
      }

      // 2. Engine PV / Hint arrows
      for (const arrow of this.pvArrows) {
        const marker = arrow.color === '#f59e0b' ? 'arrow-amber' : 'arrow-cyan';
        this._drawPathArrows(arrow.path, arrow.color || '#38bdf8', marker, false, 7);
      }
    }

    render() {
      const palette = BOARD_THEMES[this.theme] || BOARD_THEMES.wood;
      this.svg.style.borderColor = palette.border;

      // 1. Squares & 1..32 coordinates
      this.layerSquares.innerHTML = '';
      for (let vr = 0; vr < 8; vr++) {
        for (let vc = 0; vc < 8; vc++) {
          const row = this.flipped ? 7 - vr : vr;
          const col = this.flipped ? 7 - vc : vc;
          const isDark = (row + col) % 2 === 1;
          this.layerSquares.appendChild(svgEl('rect', {
            x: vc * 100,
            y: vr * 100,
            width: 100,
            height: 100,
            fill: isDark ? palette.dark : palette.light,
          }));
          if (isDark && this.showCoords) {
            const sq = coordToIndex(row, col);
            const label = svgEl('text', {
              x: vc * 100 + 8,
              y: vr * 100 + 21,
              fill: palette.coord,
              'font-size': '16',
              'font-family': 'ui-monospace, Consolas, monospace',
              'font-weight': '600',
            });
            label.textContent = String(sq + 1);
            this.layerSquares.appendChild(label);
          }
        }
      }

      // 2. Highlights (last move, selected, legal targets, forced capture ring)
      this.layerHighlights.innerHTML = '';
      if (this.lastMove) {
        const lmSquares = this.lastMove.path
          ? [this.lastMove.path[0], this.lastMove.path[this.lastMove.path.length - 1]]
          : [this.lastMove.start, this.lastMove.end];
        for (const sq of lmSquares) {
          if (sq === undefined || sq === null) continue;
          const { vr, vc } = this._sqCenter(sq);
          this.layerHighlights.appendChild(svgEl('rect', {
            x: vc * 100, y: vr * 100, width: 100, height: 100,
            fill: 'rgba(251, 191, 36, 0.36)',
          }));
        }
      }

      if (this.selectedSq !== null) {
        const { vr, vc } = this._sqCenter(this.selectedSq);
        this.layerHighlights.appendChild(svgEl('rect', {
          x: vc * 100, y: vr * 100, width: 100, height: 100,
          fill: 'rgba(56, 189, 248, 0.42)',
        }));

        const targets = new Set();
        const waypoints = new Set();
        for (const mv of this.legalMoves) {
          if (mv.start === this.selectedSq) {
            targets.add(mv.end);
            if (mv.path && mv.path.length > 2) {
              for (let i = 1; i < mv.path.length - 1; i++) waypoints.add(mv.path[i]);
            }
          }
        }
        for (const wp of waypoints) {
          const { x, y } = this._sqCenter(wp);
          this.layerHighlights.appendChild(svgEl('circle', {
            cx: x, cy: y, r: 14, fill: 'none',
            stroke: '#22c55e', 'stroke-width': 4, 'stroke-dasharray': '5 4',
          }));
        }
        for (const tgt of targets) {
          const { x, y } = this._sqCenter(tgt);
          this.layerHighlights.appendChild(svgEl('circle', {
            cx: x, cy: y, r: 17, fill: 'rgba(34, 197, 94, 0.82)',
            stroke: '#dcfce7', 'stroke-width': 3,
          }));
        }
      }

      // 3. Pieces
      this.layerPieces.innerHTML = '';
      for (let sq = 0; sq < 32; sq++) {
        const piece = this.board[sq];
        if (!piece) continue;
        const { x, y } = this._sqCenter(sq);
        const pg = this._createPieceGroup(piece, x, y, 1.0);
        if (this.interactive && this.mode === 'play' && this._isOwnMovable(sq)) {
          pg.style.cursor = 'grab';
        } else if (this.mode === 'editor') {
          pg.style.cursor = 'pointer';
        }
        this.layerPieces.appendChild(pg);
      }

      // 4. Arrows
      this._renderArrows();
    }
  }

  global.MakhosBoard = {
    MakhosBoard,
    SoundEngine,
    BOARD_THEMES,
    EMPTY,
    RED_MAN,
    BLACK_MAN,
    RED_KING,
    BLACK_KING,
    indexToCoord,
    coordToIndex,
  };
})(window);
