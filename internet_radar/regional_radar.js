(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.RegionalRadar = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const labels = {normal: 'Normal', relevant: 'Relevante', critical: 'Crítico', unknown: 'Sem dados'};
  const englishLabels = {normal: 'Normal', relevant: 'Relevant', critical: 'Critical', unknown: 'No data'};
  function format(value) {
    const locale = globalThis.RadarI18n?.english === true ? 'en-US' : 'pt-BR';
    return new Intl.NumberFormat(locale, {minimumFractionDigits: 1, maximumFractionDigits: 1}).format(value);
  }

  function index(value) {
    return Number.isFinite(value) ? format(value) : '—';
  }

  function change(value) {
    if (!Number.isFinite(value)) return '—';
    if (Math.abs(value) < .05) return '0,0%';
    return `${value > 0 ? '+' : '−'}${format(Math.abs(value))}%`;
  }

  function sampleText(metric, source) {
    if (!metric?.fresh || !Number.isFinite(metric.score)) return '—';
    if (source === 'bgp') {
      const locale = globalThis.RadarI18n?.english === true ? 'en-US' : 'pt-BR';
      const prefixes = new Intl.NumberFormat(locale, {maximumFractionDigits: 0}).format(metric.value);
      return `${prefixes} · ${change(metric.delta_pct)}`;
    }
    return `${index(metric.score)} · ${change(metric.delta_pct)}`;
  }

  function locationState(location) {
    const metrics = [location.http, location.netflows, location.bgp].filter(metric => metric?.fresh);
    if (!metrics.length) return 'unknown';
    if (metrics.some(metric => metric.status === 'critical')) return 'critical';
    if (metrics.some(metric => metric.persistent)) return 'relevant';
    if (metrics.some(metric => metric.status === 'relevant')) return 'relevant';
    return 'normal';
  }

  function dateText(value, timezone) {
    if (!value) return '—';
    const date = new Date(value);
    if (!Number.isFinite(date.getTime())) return '—';
    return new Intl.DateTimeFormat('pt-BR', {dateStyle: 'short', timeStyle: 'short',
      timeZone: timezone || 'UTC'}).format(date);
  }

  function init() {
    const body = document.getElementById('regional-rows');
    const islandsBody = document.getElementById('pacific-islands-rows');
    const islandsAlert = document.getElementById('islands-alert');
    const islandsHealth = document.getElementById('islands-health');
    const islandsAck = document.getElementById('islands-ack');
    const alert = document.getElementById('regional-alert');
    const health = document.getElementById('regional-health');
    const acknowledge = document.getElementById('regional-ack');
    const legacyAck = document.getElementById('regional-legacy-ack');
    if (!body || !islandsBody || !alert || !health || !acknowledge || !islandsAlert || !islandsHealth || !islandsAck) return;
    const english = () => globalThis.RadarI18n?.english === true;
    const label = state => (english() ? englishLabels : labels)[state] || labels.unknown;
    const pct = value => Number.isFinite(value) ? `${format(value)}%` : '—';
    let data = null, loading = false;

    function cell(row, text, className) {
      const td = document.createElement('td');
      if (className) td.className = className;
      td.textContent = text;
      row.append(td);
      return td;
    }

    function renderMetric(row, metric, source) {
      const td = cell(row, '', 'regional-value');
      const main = document.createElement('span');
      main.textContent = sampleText(metric, source);
      const note = document.createElement('small');
      note.textContent = !metric?.fresh ? label('unknown') :
        `${label(metric.status)} · ${english() ? 'drop limit' : 'limite de queda'} ${pct(metric.relevant_drop)}`;
      td.append(main, note);
      if (metric?.error && !metric.fresh) td.title = metric.error;
      td.dataset.source = source;
    }

    function render() {
      const locations = Array.isArray(data?.locations) ? data.locations : [];
      body.replaceChildren();
      islandsBody.replaceChildren();
      for (const location of locations) {
        const row = document.createElement('tr');
        cell(row, location.name || location.code);
        renderMetric(row, location.http, 'http');
        renderMetric(row, location.netflows, 'netflows');
        renderMetric(row, location.bgp, 'bgp');
        const state = locationState(location);
        const signal = cell(row, '', 'regional-status');
        signal.dataset.state = state;
        const statusContent = document.createElement('span');
        statusContent.className = 'country-status';
        const dot = document.createElement('i');
        dot.className = `country-dot ${state}`;
        dot.setAttribute('aria-hidden', 'true');
        const statusText = document.createElement('span');
        statusText.textContent = label(state);
        statusContent.append(dot, statusText);
        signal.append(statusContent);
        (location.group_key === 'pacific_islands' ? islandsBody : body).append(row);
      }
      for (const targetBody of [body, islandsBody]) {
        if (targetBody.children.length) continue;
        const row = document.createElement('tr'), td = cell(row,
          english() ? 'Waiting for regional source data.' : 'Aguardando dados das fontes regionais.', 'muted');
        td.colSpan = 5; targetBody.append(row);
      }
      const asia = data?.groups?.asia_pacific;
      const islands = data?.groups?.pacific_islands;
      if (!asia || !islands) throw new Error('Regional group status unavailable');
      const asiaStates = locations.filter(item => item.group_key === 'asia_pacific').map(locationState);
      const signaled = asiaStates.filter(state => state === 'relevant' || state === 'critical').length;
      alert.dataset.level = asia.episode ? 'critical' : asiaStates.includes('critical') ? 'critical' : signaled ? 'relevant' : 'normal';
      alert.textContent = asia.episode
        ? (english() ? `Regional alert active · ${asia.episode.targets.join(', ')}` : `Alerta regional ativo · ${asia.episode.targets.join(', ')}`)
        : signaled ? (english() ? `Individual deviations: ${signaled}` : `Desvios individuais: ${signaled}`)
        : (english() ? 'No active regional interruption.' : 'Sem interrupção regional ativa.');
      const count = islands.affected?.length || 0;
      islandsAlert.dataset.level = islands.episode ? 'critical' : 'normal';
      islandsAlert.textContent = islands.evaluation === 'unknown'
        ? (english() ? `Incomplete data · ${count} confirmed islands in deviation` : `Dados incompletos · ${count} ilhas com desvio confirmado`)
        : islands.episode
        ? (english() ? `Islands alert active · ${count} islands in deviation` : `Alerta das ilhas ativo · ${count} ilhas em desvio`)
        : (english() ? `${count} of 3 islands in deviation` : `${count} de 3 ilhas em desvio`);
      const groupHealth = group => {
        const parts = [`${english() ? 'Coverage' : 'Cobertura'}: ${group.ready}/${group.targets}`,
          `${english() ? 'Reference' : 'Referência'}: ${dateText(group.reference_at, data?.timezone)}`,
          `${english() ? 'Source update' : 'Atualização da fonte'}: ${dateText(data?.last_updated_at, data?.timezone)}`];
        if (Number.isFinite(data?.source_age_minutes)) parts.push(`${english() ? 'Oldest source age' : 'Atraso da fonte mais antiga'}: ${data.source_age_minutes} min`);
        const errors = Object.keys(data?.errors || {}).length;
        if (errors) parts.push(`${english() ? 'Partial data' : 'Dados parciais'}: ${errors}`);
        return parts.join(' · ');
      };
      health.textContent = groupHealth(asia);
      islandsHealth.textContent = groupHealth(islands);
      for (const [button, group] of [[acknowledge, asia], [islandsAck, islands]]) {
        button.disabled = !(group.alerts.pending > 0);
        button.textContent = english() ? `Acknowledge alerts (${group.alerts.pending})` : `Reconhecer alertas (${group.alerts.pending})`;
      }
      if (legacyAck) {
        const pending = data?.legacy_alerts?.pending || 0;
        legacyAck.hidden = !pending;
        legacyAck.disabled = !pending;
        legacyAck.textContent = english() ? `Acknowledge legacy regional alerts (${pending})` : `Reconhecer alertas regionais antigos (${pending})`;
      }
    }

    async function load() {
      if (loading) return;
      loading = true;
      try {
        const response = await fetch('/api/regional', {cache: 'no-store'});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        data = await response.json(); render();
      } catch (error) {
        alert.dataset.level = 'normal';
        islandsAlert.dataset.level = 'normal';
        islandsAlert.textContent = english() ? 'Regional monitor could not be updated.' : 'Não foi possível atualizar o monitor regional.';
        islandsHealth.textContent = english() ? 'Waiting for the next update' : 'Aguardando atualização';
        alert.textContent = english() ? 'Regional monitor could not be updated.' : 'Não foi possível atualizar o monitor regional.';
        health.textContent = `${english() ? 'Waiting for the next update' : 'Aguardando atualização'}: ${error.message}`;
      } finally { loading = false; }
    }

    for (const [button, group, targetHealth] of [[acknowledge, 'asia_pacific', health], [islandsAck, 'pacific_islands', islandsHealth]]) {
      button.addEventListener('click', async () => {
        const through = data?.groups?.[group]?.alerts?.through_id;
        if (!Number.isInteger(through)) return;
        button.disabled = true;
        try {
          const response = await fetch(`/api/alerts/region/${group}/acknowledge`, {
            method: 'POST', headers: {'X-Requested-With': 'internet-radar', 'X-Alert-Through': String(through)}, cache: 'no-store'
          });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          await load();
        } catch (error) {
          targetHealth.textContent = `${english() ? 'Could not acknowledge alerts' : 'Falha ao reconhecer alertas'}: ${error.message}`;
          button.disabled = false;
        }
      });
    }
    if (legacyAck) legacyAck.addEventListener('click', async () => {
      const through = data?.legacy_alerts?.through_id;
      if (!Number.isInteger(through)) return;
      legacyAck.disabled = true;
      try {
        const response = await fetch('/api/alerts/region/legacy/acknowledge', {
          method: 'POST', headers: {'X-Requested-With': 'internet-radar', 'X-Alert-Through': String(through)}, cache: 'no-store'
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        await load();
      } catch (error) {
        health.textContent = `${english() ? 'Could not acknowledge alerts' : 'Falha ao reconhecer alertas'}: ${error.message}`;
        legacyAck.disabled = false;
      }
    });
    load(); setInterval(load, 60000);
  }

  return {init, index, change, sampleText, locationState};
});
