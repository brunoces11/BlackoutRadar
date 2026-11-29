(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ContinentalCharts = api;
})(globalThis, function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const W = 520, H = 220.8, L = 42, R = 12, T = 12, B = 26;
  const x = (i, count, view = {start: 0, end: count - 1}) =>
    L + (i - view.start) * (W - L - R) / Math.max(1, view.end - view.start);
  // Uniform linear projection from 0 to 100; 50 remains the historical reference.
  const y = value => T + (1 - value / 100) * (H - T - B);
  const periodLabel = hours => ({1: '1 hora', 4: '4 horas', 8: '8 horas', 12: '12 horas',
    24: '1 dia', 168: '1 semana', 720: '1 mês', 2160: '3 meses', 4464: '6 meses', 8760: '1 ano'})[hours];

  // Zoom around the grabbed time, bounded by real hourly observations.
  function zoomWindow(view, delta, anchor, count) {
    const max = Math.max(0, count - 1);
    if (max <= 1) return {start: 0, end: max};
    anchor = Math.max(0, Math.min(1, anchor));
    const span = Math.max(1, Math.min(max, (view.end - view.start) * Math.exp(-delta / 150)));
    const pivot = view.start + (view.end - view.start) * anchor;
    const start = Math.max(0, Math.min(max - span, pivot - span * anchor));
    return {start, end: start + span};
  }

  // Move the visible time range without changing its duration or inventing history.
  function panWindow(view, delta, count) {
    const max = Math.max(0, count - 1);
    const span = Math.max(0, Math.min(max, view.end - view.start));
    const start = Math.max(0, Math.min(max - span, view.start - delta * span / (W - L - R)));
    return {start, end: start + span};
  }

  // Monotone cubic Hermite interpolation: rounded lines without invented peaks.
  // A missing observation always starts a new segment.
  function curve(points) {
    if (!points.length) return '';
    const slopes = points.slice(1).map((p, i) => (p[1] - points[i][1]) / (p[0] - points[i][0]));
    const tangents = points.map((_, i) => {
      if (!i) return slopes[0] || 0;
      if (i === points.length - 1) return slopes[i - 1] || 0;
      const a = slopes[i - 1], b = slopes[i];
      return a * b > 0 ? 2 * a * b / (a + b) : 0;
    });
    for (let i = 0; i < slopes.length; i++) {
      if (slopes[i] === 0) { tangents[i] = 0; tangents[i + 1] = 0; continue; }
      const a = tangents[i] / slopes[i], b = tangents[i + 1] / slopes[i];
      const norm = Math.hypot(a, b);
      if (norm > 3) {
        tangents[i] *= 3 / norm;
        tangents[i + 1] *= 3 / norm;
      }
    }
    const f = v => Number(v.toFixed(3));
    let path = `M${f(points[0][0])},${f(points[0][1])}`;
    for (let i = 1; i < points.length; i++) {
      const [ax, ay] = points[i - 1], [bx, by] = points[i], d = (bx - ax) / 3;
      path += ` C${f(ax + d)},${f(ay + tangents[i - 1] * d)} ${f(bx - d)},${f(by - tangents[i] * d)} ${f(bx)},${f(by)}`;
    }
    return path;
  }

  function seriesPath(values) {
    const segments = [];
    let segment = [];
    values.forEach((value, i) => {
      if (value && Number.isFinite(value[0])) segment.push([x(i, values.length), y(value[0])]);
      else if (segment.length) { segments.push(curve(segment)); segment = []; }
    });
    if (segment.length) segments.push(curve(segment));
    return segments.join(' ');
  }

  function init() {
    const period = document.getElementById('continental-period');
    let hours = Number(period.value), payload = null, requestId = 0, view = null, drag = null;
    const hidden = new Set();
    const charts = {};
    const dateText = (value, withTime = true, withYear = false) => new Date(value).toLocaleString('pt-BR', {
      timeZone: payload?.timezone || 'America/Sao_Paulo', day: '2-digit', month: '2-digit',
      ...(withYear ? {year: '2-digit'} : {}),
      ...(withTime ? {hour: '2-digit', minute: '2-digit'} : {})
    });
    const el = (tag, attrs = {}, text) => {
      const node = document.createElementNS(NS, tag);
      Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value));
      if (text !== undefined) node.textContent = text;
      return node;
    };

    function updateView() {
      const n = payload.times.length, span = view.end - view.start;
      const scale = Math.max(1, n - 1) / Math.max(1, span);
      const shift = L * (1 - scale) - view.start * (W - L - R) / Math.max(1, span);
      const first = Date.parse(payload.times[0]);
      const step = n > 1 ? (Date.parse(payload.times.at(-1)) - first) / (n - 1) : 0;
      const ticks = Math.max(1, Math.min(5, Math.floor(span) + 1));
      for (const chart of Object.values(charts)) {
        chart.lines.setAttribute('transform', `matrix(${scale} 0 0 1 ${shift} 0)`);
        chart.ticks.replaceChildren();
        for (let tick = 0; tick < ticks; tick++) {
          const i = view.start + span * tick / Math.max(1, ticks - 1);
          const time = new Date(first + i * step);
          const label = span <= 24 ? time.toLocaleTimeString('pt-BR', {
            timeZone: payload.timezone || 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit'
          }) : dateText(time, false, span > 2160);
          chart.ticks.append(el('text', {x: x(i, n, view), y: H - 10,
            'text-anchor': tick === 0 ? 'start' : tick === ticks - 1 ? 'end' : 'middle',
            fill: '#98adbf', 'font-size': 12}, label));
        }
      }
    }

    function resetView() {
      if (!payload) return;
      const end = payload.times.length - 1;
      view = {start: Math.max(0, end - hours), end};
      updateView();
    }

    function clearDrag() {
      if (!drag) return;
      const {root, pointerId} = drag;
      drag = null;
      root.removeAttribute('data-dragging');
      if (root.hasPointerCapture(pointerId)) root.releasePointerCapture(pointerId);
    }

    function axisPosition(root, event) {
      const rect = root.getBoundingClientRect();
      return {x: (event.clientX - rect.left) * W / rect.width,
        y: (event.clientY - rect.top) * H / rect.height};
    }

    function bindAxis(root) {
      root.onpointerdown = event => {
        if (!payload || drag || event.button !== 0) return;
        const pos = axisPosition(root, event);
        if (pos.y < T || pos.y > H || pos.x < L || pos.x > W - R) return;
        event.preventDefault();
        root.focus({preventScroll: true});
        const mode = pos.y >= H - B ? 'zoom' : 'pan';
        drag = {root, mode, pointerId: event.pointerId, x: pos.x, view: {...view}, anchor: (pos.x - L) / (W - L - R)};
        root.setAttribute('data-dragging', mode);
        root.setPointerCapture(event.pointerId);
      };
      root.onpointermove = event => {
        if (!drag || drag.root !== root || drag.pointerId !== event.pointerId) return;
        event.preventDefault();
        const delta = axisPosition(root, event).x - drag.x;
        view = drag.mode === 'pan' ? panWindow(drag.view, delta, payload.times.length) :
          zoomWindow(drag.view, delta, drag.anchor, payload.times.length);
        updateView();
      };
      const endDrag = event => {
        if (!drag || drag.root !== root || drag.pointerId !== event.pointerId) return;
        clearDrag();
      };
      root.onpointerup = endDrag;
      root.onpointercancel = endDrag;
      root.onlostpointercapture = endDrag;
      root.ondblclick = event => {
        const pos = axisPosition(root, event);
        if (pos.y >= T && pos.y <= H && pos.x >= L && pos.x <= W - R) resetView();
      };
      root.onkeydown = event => {
        if (!payload || !['+', '=', '-', '_', 'Home', 'ArrowLeft', 'ArrowRight'].includes(event.key)) return;
        event.preventDefault();
        if (event.key === 'Home') resetView();
        else if (event.key.startsWith('Arrow')) {
          view = panWindow(view, (event.key === 'ArrowLeft' ? 1 : -1) * (W - L - R) / 10, payload.times.length);
          updateView();
        }
        else { view = zoomWindow(view, ['+', '='].includes(event.key) ? 60 : -60, .5, payload.times.length); updateView(); }
      };
    }

    function render() {
      if (!payload) return;
      for (const [source, data] of Object.entries(payload.sources)) {
        const root = document.getElementById(`${source}-chart`);
        root.replaceChildren();
        for (let value = 0; value <= 100; value += 10) {
          root.append(el('line', {x1: L, x2: W - R, y1: y(value), y2: y(value),
            stroke: value === 50 ? '#a8bbc9' : '#293b4e', 'stroke-width': value === 50 ? 1.4 : 1,
            ...(value === 50 ? {'stroke-dasharray': '5 5'} : {})}));
          root.append(el('text', {x: L - 9, y: y(value) + 4, 'text-anchor': 'end',
            fill: value === 50 ? '#e8eef6' : '#98adbf', 'font-size': 13}, String(value)));
        }
        const clipId = `continental-clip-${source}`;
        const defs = el('defs'), clip = el('clipPath', {id: clipId, clipPathUnits: 'userSpaceOnUse'});
        clip.append(el('rect', {x: L, y: T - 2, width: W - L - R, height: H - B - T + 4}));
        defs.append(clip); root.append(defs);
        const clipped = el('g', {'clip-path': `url(#${clipId})`}), lines = el('g');
        for (const series of data.series) {
          if (!hidden.has(series.code)) lines.append(el('path', {d: seriesPath(series.points),
            fill: 'none', stroke: series.color, 'stroke-width': 2.1,
            'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'vector-effect': 'non-scaling-stroke'}));
        }
        clipped.append(lines); root.append(clipped);
        root.append(el('rect', {x: L, y: T, width: W - L - R, height: H - B - T,
          fill: 'transparent', class: 'continental-plot-handle', 'aria-hidden': 'true'}));
        const ticks = el('g', {'pointer-events': 'none'});
        root.append(ticks, el('rect', {x: L, y: H - B, width: W - L - R, height: B,
          fill: 'transparent', class: 'continental-axis-handle', 'aria-hidden': 'true'}));
        charts[source] = {lines, ticks};
        bindAxis(root);
      }
      updateView();
      const note = document.getElementById('continents-health');
      const ready = Object.values(payload.sources).every(data => data.ready === data.series.length);
      note.textContent = ready ? `Atualizado: ${dateText(payload.times.at(-1))}` :
        `NetFlows ${payload.sources.netflows.ready}/6 · HTTP ${payload.sources.http.ready}/6 atualizados`;
      note.title = Object.entries(payload.sources).flatMap(([source, data]) =>
        data.series.filter(s => s.error).map(s => `${source} · ${s.label}: ${s.error}`)).join('\n');
      const legend = document.getElementById('continent-legend');
      legend.replaceChildren();
      for (const series of payload.sources.netflows.series) {
        const button = document.createElement('button'); button.type = 'button';
        button.setAttribute('aria-pressed', String(!hidden.has(series.code)));
        button.style.setProperty('--continent-color', series.color);
        const swatch = document.createElement('i'); swatch.setAttribute('aria-hidden', 'true');
        const label = document.createElement('span'); label.textContent = series.label;
        button.append(swatch, label);
        button.onclick = () => { hidden.has(series.code) ? hidden.delete(series.code) : hidden.add(series.code); render(); };
        legend.append(button);
      }
    }

    async function load() {
      const id = ++requestId;
      const requested = 8760; // The selector sets the initial span within the retained year.
      document.getElementById('continental-period-note').textContent = 'Carregando…';
      try {
        const response = await fetch(`/api/continents?hours=${requested}`, {cache: 'no-store'});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (id !== requestId) return;
        if (data.hours !== requested) throw new Error('Aguardando atualização do monitor');
        if (!payload || payload.hours !== data.hours || payload.times.length !== data.times.length) {
          const end = data.times.length - 1;
          view = {start: Math.max(0, end - hours), end};
        } else if (view.end < payload.times.length - 1 - 1e-6) {
          // Keep a historical view on the same timestamps when a new hourly sample arrives.
          const step = (Date.parse(data.times.at(-1)) - Date.parse(data.times[0])) / Math.max(1, data.times.length - 1);
          const shift = step ? (Date.parse(payload.times[0]) - Date.parse(data.times[0])) / step : 0;
          view = panWindow({start: view.start + shift, end: view.end + shift}, 0, data.times.length);
        }
        clearDrag();
        payload = data;
        render();
        document.getElementById('continental-period-note').textContent = '';
      } catch (error) {
        if (id !== requestId) return;
        document.getElementById('continental-period-note').textContent =
          `Gráficos sem atualização: ${error.message}${payload ? ` · exibindo ${periodLabel(payload.hours)}` : ''}`;
      }
    }
    period.onchange = () => {
      hours = Number(period.value);
      clearDrag();
      if (payload) resetView(); else load();
    };
    load();
    setInterval(load, 60000);
  }
  return {curve, seriesPath, y, periodLabel, zoomWindow, panWindow, init};
});
