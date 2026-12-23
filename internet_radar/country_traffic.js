(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.CountryTraffic = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const number = new Intl.NumberFormat('pt-BR', {minimumFractionDigits: 1, maximumFractionDigits: 1});
  const names = typeof Intl.DisplayNames === 'function' ? new Intl.DisplayNames(['pt-BR'], {type: 'region'}) : null;
  const labels = {normal: 'Normal', relevant: 'Relevante', critical: 'Crítico', unknown: 'Sem dados'};
  const regionalCountries = new Set(['CN', 'IN', 'AU', 'NZ', 'JP']);

  function percentage(value) {
    return Number.isFinite(value) ? `${number.format(value)}%` : '—';
  }

  function variation(value, status) {
    if (!Number.isFinite(value)) return {text: '—', className: 'country-neutral'};
    const className = status === 'critical' ? 'country-variation-critical' :
      status === 'relevant' ? 'country-variation-relevant' : 'country-variation-normal';
    if (Math.abs(value) < .05) return {text: '▸ 0,0%', className};
    if (value > 0) return {text: `▲ +${percentage(value)}`, className};
    return {text: `▼ −${percentage(-value)}`, className};
  }

  function visibleRows(countries, expanded) {
    const alert = item => item.status === 'relevant' || item.status === 'critical';
    return [...countries.filter(alert), ...countries.filter(item => !alert(item))].slice(0, expanded ? 30 : 10);
  }

  function dateText(value, timezone) {
    if (!value) return '—';
    const point = new Date(value);
    if (!Number.isFinite(point.getTime())) return '—';
    return new Intl.DateTimeFormat('pt-BR', {dateStyle: 'short', timeStyle: 'short', timeZone: timezone || 'UTC'}).format(point);
  }

  function init() {
    const body = document.getElementById('country-rows');
    const expand = document.getElementById('country-expand');
    const health = document.getElementById('country-health');
    let data = null, expanded = false, loading = false;
    const english = () => globalThis.RadarI18n?.english === true;
    function cell(row, text, className) {
      const td = document.createElement('td');
      if (className) td.className = className;
      if (text) td.textContent = text;
      row.append(td);
      return td;
    }
    function render() {
      const countries = Array.isArray(data?.countries) ? data.countries.filter(item => !regionalCountries.has(item.code)) : [];
      const rows = visibleRows(countries, expanded);
      body.replaceChildren();
      for (const [index, item] of rows.entries()) {
        const row = document.createElement('tr');
        const country = cell(row);
        const rank = document.createElement('span');
        rank.className = 'country-rank'; rank.textContent = `${index + 1}.`;
        const code = document.createElement('span');
        code.className = 'country-code'; code.textContent = item.code;
        let title = item.name || item.code;
        try { title = names?.of(item.code) || title; } catch (_) { /* Use API name. */ }
        country.append(rank, document.createTextNode(title), code);
        cell(row, percentage(item.reference_share));
        cell(row, percentage(item.current_share));
        const state = Object.hasOwn(labels, item.status) ? item.status : 'unknown';
        const change = variation(item.variation, state);
        cell(row, change.text, change.className);
        const status = cell(row);
        const badge = document.createElement('span'); badge.className = 'country-status';
        const dot = document.createElement('i'); dot.className = `country-dot ${state}`; dot.setAttribute('aria-hidden', 'true');
        badge.append(dot, document.createTextNode(labels[state])); status.append(badge);
        if (state === 'unknown' && item.error) status.title = item.error;
        body.append(row);
      }
      if (!rows.length) {
        const row = document.createElement('tr'), td = cell(row, 'Aguardando dados reais da Cloudflare Radar.', 'muted');
        td.colSpan = 5; body.append(row);
      }
      expand.disabled = countries.length <= 10;
      expand.setAttribute('aria-expanded', String(expanded && countries.length > 10));
      const expandedCount = countries.length || 30;
      expand.textContent = english() ? (expanded ? 'Collapse to 10 countries ▴' : `Expand to ${expandedCount} countries ▾`) :
        (expanded ? 'Recolher para 10 países ▴' : `Expandir para ${expandedCount} países ▾`);
      const timezone = data?.timezone;
      const parts = [data?.fresh ? `${english() ? 'Reference hour' : 'Hora de referência'}: ${dateText(data.current_hour, timezone)}` :
        (english() ? 'Reference hour unavailable or delayed' : 'Hora de referência indisponível ou atrasada')];
      if (data?.reference_start && data?.reference_end) parts.push(`Ranking: ${dateText(data.reference_start, timezone)} ${english() ? 'to' : 'a'} ${dateText(data.reference_end, timezone)}`);
      else if (data?.reference_end) parts.push(`${english() ? '90-day ranking through' : 'Ranking de 90 dias até'} ${dateText(data.reference_end, timezone)}`);
      const ready = countries.filter(item => item.variation != null && item.current_share != null).length;
      parts.push(`${ready}/${data?.countries?.length ? countries.length : 30} ${english() ? 'countries with complete data' : 'países com dados completos'}`);
      if (data?.error) parts.push(`${english() ? 'Partial collection' : 'Coleta parcial'}: ${data.error}`);
      health.textContent = parts.join(' · ');
    }
    async function load() {
      if (loading) return;
      loading = true;
      try {
        const response = await fetch('/api/countries', {cache: 'no-store'});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        data = await response.json(); render();
      } catch (error) {
        data = null; render();
        health.textContent = english() ? `Failed to update countries: ${error.message}. Awaiting the next collection.` :
          `Falha ao atualizar países: ${error.message}. Aguardando nova coleta.`;
      } finally { loading = false; }
    }
    expand.addEventListener('click', () => { expanded = !expanded; render(); });
    load(); setInterval(load, 60000);
  }

  return {init, percentage, variation, visibleRows};
});
