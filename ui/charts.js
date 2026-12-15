/**
 * MakhosArena Flat SVG Eval & Move-Time Charts — Zero external dependencies.
 * Adapts cleanly to Dark (Obsidian Graphite) and Light (Daylight Study) themes.
 */
(function (global) {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';

  function el(tag, attrs = {}) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  }

  function themeColors() {
    const cs = getComputedStyle(document.documentElement);
    const get = (name, fallback) => (cs.getPropertyValue(name) || '').trim() || fallback;
    return {
      plotBg: get('--surface-input', '#151412'),
      border: get('--border', '#302d28'),
      muted: get('--ink-muted', '#9b9489'),
      accent: get('--accent', '#c89b3c'),
      win: get('--win', '#5b9a6f'),
      loss: get('--loss', '#c2544a'),
      ink: get('--ink', '#ece8e1'),
    };
  }

  function clampEval(cp) {
    const v = Math.max(-1000, Math.min(1000, Number(cp) || 0));
    return v / 1000;
  }

  function renderEvalChart(container, points, activePly, onSelectPly) {
    container.innerHTML = '';
    const c = themeColors();
    const width = 310;
    const height = 140;
    const padL = 30;
    const padR = 8;
    const padT = 8;
    const padB = 18;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;
    const midY = padT + plotH / 2;

    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, class: 'arena-chart-svg' });

    svg.appendChild(el('rect', {
      x: padL, y: padT, width: plotW, height: plotH,
      fill: c.plotBg, stroke: c.border, 'stroke-width': 1,
    }));
    svg.appendChild(el('line', {
      x1: padL, y1: midY, x2: padL + plotW, y2: midY,
      stroke: c.border, 'stroke-dasharray': '3 3',
    }));

    for (const [label, y] of [['+10', padT + 9], ['0', midY + 3.5], ['-10', padT + plotH - 2]]) {
      const t = el('text', {
        x: padL - 4, y, 'text-anchor': 'end', 'font-size': '9.5',
        fill: c.muted, 'font-family': "'Cascadia Mono', Consolas, monospace",
      });
      t.textContent = label;
      svg.appendChild(t);
    }

    const valid = (points || []).filter((p) => p.cp !== null && p.cp !== undefined);
    const maxPly = Math.max(1, ...((points || []).map((p) => p.ply)), activePly || 1);

    if (valid.length === 0) {
      const empty = el('text', {
        x: padL + plotW / 2, y: midY + 4, 'text-anchor': 'middle',
        'font-size': '11', fill: c.muted,
      });
      empty.textContent = 'No evaluations recorded';
      svg.appendChild(empty);
      container.appendChild(svg);
      return;
    }

    const xOf = (ply) => padL + (ply / maxPly) * plotW;
    const yOf = (cp) => midY - clampEval(cp) * (plotH * 0.45);

    const coords = valid.map((p) => ({ x: xOf(p.ply), y: yOf(p.cp), p }));
    const polyPts = coords.map((pt) => `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(' ');
    const areaPts = `${coords[0].x.toFixed(1)},${midY} ${polyPts} ${coords[coords.length - 1].x.toFixed(1)},${midY}`;

    svg.appendChild(el('polygon', {
      points: areaPts, fill: c.accent, 'fill-opacity': '0.16',
    }));
    svg.appendChild(el('polyline', {
      points: polyPts, fill: 'none', stroke: c.accent, 'stroke-width': 1.8,
    }));

    if (activePly > 0) {
      const cx = xOf(activePly);
      svg.appendChild(el('line', {
        x1: cx, y1: padT, x2: cx, y2: padT + plotH,
        stroke: c.ink, 'stroke-width': 1.1, opacity: 0.7,
      }));
    }

    for (const pt of coords) {
      const badge = pt.p.classification || '';
      const dotColor = badge === '??' ? c.loss
        : badge === '?' ? '#c27b40'
        : badge === '!!' || badge === '!' ? c.win
        : pt.p.ply === activePly ? c.ink : c.accent;
      const r = (pt.p.ply === activePly || badge === '??' || badge === '!!') ? 3.8 : 2.3;
      const circle = el('circle', {
        cx: pt.x, cy: pt.y, r, fill: dotColor, style: 'cursor:pointer',
      });
      const title = el('title');
      title.textContent = `Ply ${pt.p.ply} (${pt.p.notation || ''}): ${(pt.p.cp / 100).toFixed(2)}${badge ? ' ' + badge : ''}`;
      circle.appendChild(title);
      circle.addEventListener('click', () => {
        if (onSelectPly) onSelectPly(pt.p.ply);
      });
      svg.appendChild(circle);
    }

    container.appendChild(svg);
  }

  function renderTimeChart(container, points, activePly, onSelectPly) {
    container.innerHTML = '';
    const c = themeColors();
    const width = 310;
    const height = 104;
    const padL = 34;
    const padR = 8;
    const padT = 8;
    const padB = 16;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, class: 'arena-chart-svg' });
    svg.appendChild(el('rect', {
      x: padL, y: padT, width: plotW, height: plotH,
      fill: c.plotBg, stroke: c.border, 'stroke-width': 1,
    }));

    const timed = (points || []).filter((p) => p.time_ms !== null && p.time_ms !== undefined && p.time_ms >= 0);
    if (timed.length === 0) {
      const empty = el('text', {
        x: padL + plotW / 2, y: padT + plotH / 2 + 4, 'text-anchor': 'middle',
        'font-size': '11', fill: c.muted,
      });
      empty.textContent = 'No move times recorded';
      svg.appendChild(empty);
      container.appendChild(svg);
      return;
    }

    const maxMs = Math.max(10, ...timed.map((p) => Number(p.time_ms) || 0));
    const maxPly = Math.max(1, ...timed.map((p) => p.ply));
    const barW = Math.max(2, Math.min(9, plotW / (maxPly + 1) - 1));

    const maxLabel = el('text', {
      x: padL - 4, y: padT + 9, 'text-anchor': 'end', 'font-size': '9',
      fill: c.muted, 'font-family': "'Cascadia Mono', Consolas, monospace",
    });
    maxLabel.textContent = `${Math.round(maxMs)}`;
    svg.appendChild(maxLabel);

    for (const p of timed) {
      const h = Math.max(2, ((Number(p.time_ms) || 0) / maxMs) * (plotH - 4));
      const x = padL + ((p.ply - 0.5) / maxPly) * plotW - barW / 2;
      const y = padT + plotH - h;
      const fill = p.ply === activePly
        ? c.accent
        : (p.player === 'black' ? '#7a7368' : '#b4483c');
      const rect = el('rect', {
        x, y, width: barW, height: h, fill, style: 'cursor:pointer',
      });
      const title = el('title');
      title.textContent = `Ply ${p.ply} (${p.notation || ''}): ${p.time_ms} ms`;
      rect.appendChild(title);
      rect.addEventListener('click', () => {
        if (onSelectPly) onSelectPly(p.ply);
      });
      svg.appendChild(rect);
    }

    container.appendChild(svg);
  }

  global.MakhosCharts = { renderEvalChart, renderTimeChart };
})(window);
