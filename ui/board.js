/**
 * MakhosArena Handcrafted Vector SVG 8x8 Thai Makhos Board.
 *
 * Tactile Teak/Walnut board with lathe-turned concentric hardwood discs:
 * - BLACK (2) = First mover (rows 6..7 / squares 25..32), Ebony Black discs
 * - RED   (1) = Second mover (rows 0..1 / squares 1..8), Cinnabar Red discs
 * - Kings (ฮอส) carry a finely engraved burnished-brass double ring & center emblem.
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
    wood: {
      light: '#e2d0b3',
      dark: '#7c5534',
      border: '#342316',
      innerFrame: '#543922',
      coord: 'rgba(246, 236, 218, 0.56)',
    },
    slate: {
      light: '#c9c6be',
      dark: '#52565c',
      border: '#25272a',
      innerFrame: '#3c3f44',
      coord: 'rgba(236, 232, 225, 0.52)',
    },
    emerald: {
      light: '#dfdfd0',
      dark: '#4a6b52',
      border: '#223326',
      innerFrame: '#36503c',
      coord: 'rgba(242, 240, 230, 0.55)',
    },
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
        osc.frequency.setValueAtTime(220, now);
        osc.frequency.exponentialRampToValueAtTime(86, now + 0.11);
        gain.gain.setValueAtTime(0.2, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.12);
        osc.start(now);
        osc.stop(now + 0.13);
      } else if (kind === 'promote') {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(440, now);
        osc.frequency.setValueAtTime(554.37, now + 0.07);
        osc.frequency.setValueAtTime(659.25, now + 0.14);
        gain.gain.setValueAtTime(0.14, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);
        osc.start(now);
        osc.stop(now + 0.29);
      } else if (kind === 'gameover') {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(349.23, now);
        osc.frequency.setValueAtTime(440, now + 0.11);
        gain.gain.setValueAtTime(0.14, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.34);
        osc.start(now);
        osc.stop(now + 0.35);
      } else {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(175, now);
        osc.frequency.exponentialRampToValueAtTime(68, now + 0.06);
        gain.gain.setValueAtTime(0.17, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.068);
        osc.start(now);
        osc.stop(now + 0.075);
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
      this.lastMove = null;
      this.pvArrows = [];
      this.pendingChoices = null;

      this._dragSq = null;
      this._dragGhost = null;
      this._uid = `mb-${Math.random().toString(36).slice(2, 8)}`;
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

      const u = this._uid;
      const defs = svgEl('defs');
      defs.innerHTML = `
        <radialGradient id="${u}-ebony-body" cx="36%" cy="28%" r="72%">
          <stop offset="0%" stop-color="#4b453e"/>
          <stop offset="38%" stop-color="#262320"/>
          <stop offset="82%" stop-color="#141210"/>
          <stop offset="100%" stop-color="#0b0a09"/>
        </radialGradient>
        <radialGradient id="${u}-ebony-well" cx="55%" cy="62%" r="65%">
          <stop offset="0%" stop-color="#2f2b27"/>
          <stop offset="100%" stop-color="#131110"/>
        </radialGradient>
        <radialGradient id="${u}-cinnabar-body" cx="36%" cy="28%" r="72%">
          <stop offset="0%" stop-color="#de6856"/>
          <stop offset="40%" stop-color="#b43b2f"/>
          <stop offset="84%" stop-color="#7c2219"/>
          <stop offset="100%" stop-color="#53140e"/>
        </radialGradient>
        <radialGradient id="${u}-cinnabar-well" cx="55%" cy="62%" r="65%">
          <stop offset="0%" stop-color="#c3493a"/>
          <stop offset="100%" stop-color="#7c2017"/>
        </radialGradient>
        <linearGradient id="${u}-brass" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#ebd08f"/>
          <stop offset="50%" stop-color="#c89b3c"/>
          <stop offset="100%" stop-color="#8b651c"/>
        </linearGradient>
        <filter id="${u}-piece-shadow" x="-14%" y="-12%" width="128%" height="132%">
          <feDropShadow dx="0" dy="3.5" stdDeviation="3.2" flood-color="#0a0806" flood-opacity="0.52"/>
        </filter>
        <marker id="${u}-arrow-brass" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.2" markerHeight="5.2" orient="auto-start-reverse">
          <path d="M 0 1.2 L 10 5 L 0 8.8 z" fill="#c89b3c"/>
        </marker>
        <marker id="${u}-arrow-sage" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.2" markerHeight="5.2" orient="auto-start-reverse">
          <path d="M 0 1.2 L 10 5 L 0 8.8 z" fill="#5b9a6f"/>
        </marker>
        <marker id="${u}-arrow-rust" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.2" markerHeight="5.2" orient="auto-start-reverse">
          <path d="M 0 1.2 L 10 5 L 0 8.8 z" fill="#c2544a"/>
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
      title.textContent = global.MakhosI18n ? global.MakhosI18n.t('diamond_choose') : 'Select capture path:';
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
      this._dragGhost = this._createPieceGroup(piece, x, y, 1.07);
      this._dragGhost.style.pointerEvents = 'none';
      this.layerDrag.appendChild(this._dragGhost);
    }

    _onPointerMove(e) {
      if (this._dragSq === null || !this._dragGhost) return;
      const rect = this.svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const x = ((e.clientX - rect.left) / rect.width) * 800;
      const y = ((e.clientY - rect.top) / rect.height) * 800;
      this._dragGhost.setAttribute('transform', `translate(${x}, ${y}) scale(1.07)`);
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
      const u = this._uid;
      const g = svgEl('g', {
        transform: `translate(${cx}, ${cy}) scale(${scale})`,
        filter: `url(#${u}-piece-shadow)`,
      });
      const isBlackSide = piece === BLACK_MAN || piece === BLACK_KING;
      const isKing = piece === BLACK_KING || piece === RED_KING;

      const bodyFill = isBlackSide ? `url(#${u}-ebony-body)` : `url(#${u}-cinnabar-body)`;
      const wellFill = isBlackSide ? `url(#${u}-ebony-well)` : `url(#${u}-cinnabar-well)`;
      const outerStroke = isBlackSide ? '#5c554c' : '#e4a28f';
      const ridgeLight = isBlackSide ? 'rgba(236, 228, 214, 0.16)' : 'rgba(255, 232, 218, 0.28)';
      const ridgeDark = 'rgba(10, 8, 6, 0.42)';

      // Lathe-turned bevel base & raised outer rim
      g.appendChild(svgEl('circle', { r: 39, fill: bodyFill, stroke: outerStroke, 'stroke-width': 1.8 }));
      // Outer turned groove
      g.appendChild(svgEl('circle', { r: 33, fill: 'none', stroke: ridgeDark, 'stroke-width': 2.2 }));
      g.appendChild(svgEl('circle', { r: 31.4, fill: 'none', stroke: ridgeLight, 'stroke-width': 1.1 }));
      // Inner recessed wooden well
      g.appendChild(svgEl('circle', { r: 26, fill: wellFill, stroke: ridgeDark, 'stroke-width': 1.2 }));
      // Fine inner lathe turning ring
      g.appendChild(svgEl('circle', { r: 19, fill: 'none', stroke: ridgeLight, 'stroke-width': 0.9 }));

      if (isKing) {
        // Finely engraved burnished-brass double-ring inlay + Thai geometric star (ฮอส)
        g.appendChild(svgEl('circle', {
          r: 23.5,
          fill: 'none',
          stroke: `url(#${u}-brass)`,
          'stroke-width': 2.6,
        }));
        g.appendChild(svgEl('circle', {
          r: 17.5,
          fill: 'none',
          stroke: `url(#${u}-brass)`,
          'stroke-width': 1.1,
          opacity: 0.88,
        }));
        // Crisp 8-point geometric brass star rosette
        g.appendChild(svgEl('path', {
          d: 'M 0 -13 L 3.4 -3.4 L 13 0 L 3.4 3.4 L 0 13 L -3.4 3.4 L -13 0 L -3.4 -3.4 Z',
          fill: `url(#${u}-brass)`,
          stroke: '#3a2909',
          'stroke-width': 0.9,
          'stroke-linejoin': 'miter',
        }));
        g.appendChild(svgEl('circle', {
          r: 3.1,
          fill: isBlackSide ? '#1c1917' : '#7b2219',
          stroke: '#e8cc84',
          'stroke-width': 1,
        }));
      } else {
        // Subtle tactile center dimple on standard man
        g.appendChild(svgEl('circle', {
          r: 8.5,
          fill: 'none',
          stroke: ridgeDark,
          'stroke-width': 1.1,
        }));
      }
      return g;
    }

    _drawPathArrows(path, color, markerId, dashed = false, width = 6.5) {
      if (!path || path.length < 2) return;
      for (let i = 0; i < path.length - 1; i++) {
        const a = this._sqCenter(path[i]);
        const b = this._sqCenter(path[i + 1]);
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.hypot(dx, dy) || 1;
        const padStart = i === 0 ? 18 : 9;
        const padEnd = i === path.length - 2 ? 22 : 9;
        const x1 = a.x + (dx / dist) * padStart;
        const y1 = a.y + (dy / dist) * padStart;
        const x2 = b.x - (dx / dist) * padEnd;
        const y2 = b.y - (dy / dist) * padEnd;
        const attrs = {
          x1, y1, x2, y2,
          stroke: color,
          'stroke-width': width,
          'stroke-linecap': 'round',
          opacity: 0.86,
        };
        if (dashed) attrs['stroke-dasharray'] = '9 7';
        if (i === path.length - 2) attrs['marker-end'] = `url(#${markerId})`;
        this.layerArrows.appendChild(svgEl('line', attrs));
        if (i > 0) {
          this.layerArrows.appendChild(svgEl('circle', {
            cx: a.x, cy: a.y, r: 7.5, fill: color, opacity: 0.85,
          }));
        }
      }
    }

    _renderArrows() {
      this.layerArrows.innerHTML = '';
      if (!this.showArrows) return;
      const u = this._uid;

      if (this.selectedSq !== null) {
        const selectedMoves = this.legalMoves.filter((m) => m.start === this.selectedSq);
        for (const mv of selectedMoves) {
          if (mv.path && mv.path.length > 2) {
            this._drawPathArrows(mv.path, '#5b9a6f', `${u}-arrow-sage`, true, 5);
          }
        }
      }

      for (const arrow of this.pvArrows) {
        const isHint = arrow.color === '#5b9a6f' || arrow.color === '#22c55e';
        const isWarn = arrow.color === '#c2544a';
        const col = isHint ? '#5b9a6f' : isWarn ? '#c2544a' : '#c89b3c';
        const marker = isHint ? `${u}-arrow-sage` : isWarn ? `${u}-arrow-rust` : `${u}-arrow-brass`;
        this._drawPathArrows(arrow.path, col, marker, false, 6.5);
      }
    }

    render() {
      const palette = BOARD_THEMES[this.theme] || BOARD_THEMES.wood;
      this.svg.style.borderColor = palette.border;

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
              x: vc * 100 + 7,
              y: vr * 100 + 20,
              fill: palette.coord,
              'font-size': '15',
              'font-family': "'Cascadia Mono', Consolas, ui-monospace, monospace",
              'font-weight': '600',
            });
            label.textContent = String(sq + 1);
            this.layerSquares.appendChild(label);
          }
        }
      }

      // Highlights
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
            fill: 'rgba(200, 155, 60, 0.34)',
          }));
        }
      }

      if (this.selectedSq !== null) {
        const { vr, vc } = this._sqCenter(this.selectedSq);
        this.layerHighlights.appendChild(svgEl('rect', {
          x: vc * 100, y: vr * 100, width: 100, height: 100,
          fill: 'rgba(200, 155, 60, 0.48)',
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
            cx: x, cy: y, r: 13, fill: 'none',
            stroke: '#5b9a6f', 'stroke-width': 3.5, 'stroke-dasharray': '5 4',
          }));
        }
        for (const tgt of targets) {
          const { x, y } = this._sqCenter(tgt);
          this.layerHighlights.appendChild(svgEl('circle', {
            cx: x, cy: y, r: 15, fill: 'rgba(91, 154, 111, 0.85)',
            stroke: '#f5f3ee', 'stroke-width': 2.5,
          }));
        }
      }

      // Pieces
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
