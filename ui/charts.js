/**
 * MakhosArena Interactive SVG Eval & Move-Time Charts — Zero external dependencies.
 */
(function (global) {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';

  function el(tag, attrs = {}) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  }

  function clampEval(cp) {
    // Smooth saturation to [-1000, +1000] cp so mate scores don't flatten middlegame swings.
    const v = Math.max(-1000, Math.min(1000, Number(cp) || 0));
    return v / 1000;
  }

  function renderEvalChart(container, points, activePly, onSelectPly) {
    container.innerHTML = '';
    const width = 420;
    const height = 150;
    const padL = 32;
    const padR = 10;
    const padT = 10;
    const padB = 22;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;
    const midY = padT + plotH / 2;

    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, class: 'arena-chart-svg' });

    // Grid & zero line
    svg.appendChild(el('rect', {
      x: padL, y: padT, width: plotW, height: plotH,
      fill: 'rgba(15, 23, 42, 0.35)', stroke: 'rgba(148,163,184,0.2)',
    }));
    svg.appendChild(el('line', {
      x1: padL, y1: midY, x2: padL + plotW, y2: midY,
      stroke: 'rgba(148, 163, 184, 0.45)', 'stroke-dasharray': '4 4',
    }));

    for (const [label, y] of [['+10', padT + 10], ['0', midY + 4], ['-10', padT + plotH - 2]]) {
      const t = el('text', {
        x: padL - 5, y, 'text-anchor': 'end', 'font-size': '10',
        fill: 'rgba(148,163,184,0.8)', 'font-family': 'ui-monospace, monospace',
      });
      t.textContent = label;
      svg.appendChild(t);
    }

    const valid = (points || []).filter((p) => p.cp !== null && p.cp !== undefined);
    const maxPly = Math.max(1, ...((points || []).map((p) => p.ply)), activePly || 1);

    if (valid.length === 0) {
      const empty = el('text', {
        x: padL + plotW / 2, y: midY + 4, 'text-anchor': 'middle',
        'font-size': '12', fill: 'rgba(148,163,184,0.7)',
      });
      empty.textContent = 'No eval annotations yet';
      svg.appendChild(empty);
      container.appendChild(svg);
      return;
    }

    const xOf = (ply) => padL + (ply / maxPly) * plotW;
    const yOf = (cp) => midY - clampEval(cp) * (plotH * 0.46);

    const coords = valid.map((p) => ({ x: xOf(p.ply), y: yOf(p.cp), p }));
    const polyPts = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
    const areaPts = `${coords[0].x.toFixed(1)},${midY} ${polyPts} ${coords[coords.length - 1].x.toFixed(1)},${midY}`;

    svg.appendChild(el('polygon', {
      points: areaPts, fill: 'rgba(56, 189, 248, 0.16)',
    }));
    svg.appendChild(el('polyline', {
      points: polyPts, fill: 'none', stroke: '#38bdf8', 'stroke-width': 2.2,
    }));

    // Active ply cursor
    if (activePly > 0) {
      const cx = xOf(activePly);
      svg.appendChild(el('line', {
        x1: cx, y1: padT, x2: cx, y2: padT + plotH,
        stroke: '#fbbf24', 'stroke-width': 1.6,
      }));
    }

    // Clickable dots + blunder markers
    for (const c of coords) {
      const badge = c.p.classification || '';
      const dotColor = badge === '??' ? '#ef4444'
        : badge === '?' ? '#f97316'
        : badge === '!!' ? '#22c55e'
        : c.p.ply === activePly ? '#fbbf24' : '#38bdf8';
      const r = (c.p.ply === activePly || badge === '??' || badge === '!!') ? 4.2 : 2.6;
      const circle = el('circle', {
        cx: c.x, cy: c.y, r, fill: dotColor, style: 'cursor:pointer',
      });
      const title = el('title');
      title.textContent = `Ply ${c.p.ply} (${c.p.notation || ''}): ${(c.p.cp / 100).toFixed(2)}${badge ? ' ' + badge : ''}`;
      circle.appendChild(title);
      circle.addEventListener('click', () => {
        if (onSelectPly) onSelectPly(c.p.ply);
      });
      svg.appendChild(circle);
    }

    container.appendChild(svg);
  }

  function renderTimeChart(container, points, activePly, onSelectPly) {
    container.innerHTML = '';
    const width = 420;
    const height = 110;
    const padL = 36;
    const padR = 10;
    const padT = 8;
    const padB = 18;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, class: 'arena-chart-svg' });
    svg.appendChild(el('rect', {
      x: padL, y: padT, width: plotW, height: plotH,
      fill: 'rgba(15, 23, 42, 0.35)', stroke: 'rgba(148,163,184,0.2)',
    }));

    const timed = (points || []).filter((p) => p.time_ms !== null && p.time_ms !== undefined && p.time_ms >= 0);
    if (timed.length === 0) {
      const empty = el('text', {
        x: padL + plotW / 2, y: padT + plotH / 2 + 4, 'text-anchor': 'middle',
        'font-size': '11', fill: 'rgba(148,163,184,0.7)',
      });
      empty.textContent = 'No move-time annotations yet';
      svg.appendChild(empty);
      container.appendChild(svg);
      return;
    }

    const maxMs = Math.max(10, ...timed.map((p) => Number(p.time_ms) || 0));
    const maxPly = Math.max(1, ...timed.map((p) => p.ply));
    const barW = Math.max(2, Math.min(10, plotW / (maxPly + 1) - 1));

    const maxLabel = el('text', {
      x: padL - 4, y: padT + 10, 'text-anchor': 'end', 'font-size': '9.5',
      fill: 'rgba(148,163,184,0.8)', 'font-family': 'ui-monospace, monospace',
    });
    maxLabel.textContent = `${Math.round(maxMs)}`;
    svg.appendChild(maxLabel);

    for (const p of timed) {
      const h = Math.max(2, ((Number(p.time_ms) || 0) / maxMs) * (plotH - 4));
      const x = padL + ((p.ply - 0.5) / maxPly) * plotW - barW / 2;
      const y = padT + plotH - h;
      const fill = p.ply === activePly
        ? '#fbbf24'
        : (p.player === 'black' ? '#f87171' : '#60a5fa');
      const rect = el('rect', {
        x, y, width: barW, height: h, rx: 1, fill, style: 'cursor:pointer',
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
