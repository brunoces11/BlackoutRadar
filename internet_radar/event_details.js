(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.EventDetails = api;
})(globalThis, function () {
  'use strict';
  const systems = {WINDOWS: 'Windows', MACOSX: 'macOS', LINUX: 'Linux', IOS: 'iOS', ANDROID: 'Android'};
  const level = value => value === 2 ? 'Altíssimo' : value === 1 ? 'Intermediário' : 'Normal';
  const number = value => Number.isFinite(value) ? value.toLocaleString('pt-BR', {maximumFractionDigits: 2}) : '—';
  const node = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  };
  const t = text => globalThis.RadarI18n?.t(text) ?? text;
  const field = (list, label, value) => list.append(node('dt', t(label)), node('dd', value ?? 'Não informado'));
  function safeLink(value) {
    try {
      const url = new URL(value);
      return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
    } catch (_) { return null; }
  }
  function rawDetails(parent, raw) {
    if (!raw) { parent.append(node('p', t('Dados completos da fonte não foram armazenados para este registro.'))); return; }
    const details = node('details');
    details.append(node('summary', t('Todos os dados registrados')), node('pre', JSON.stringify(raw, null, 2), 'event-raw'));
    parent.append(details);
  }
  function location(item) {
    const raw = item.raw || {};
    if (item.source === 'anomalies') {
      if (raw.type === 'LOCATION') return raw.locationDetails?.name || raw.locationDetails?.code || 'Local não informado';
      if (raw.asnDetails) return `AS${raw.asnDetails.asn} ${raw.asnDetails.name || ''}`.trim();
      return 'Âmbito não informado';
    }
    return item.location || (raw.locationsDetails || []).map(v => v.name || v.code).join(', ') ||
      (raw.locations || []).join(', ') || 'Local não informado';
  }
  function renderEvent(item, date) {
    const entry = node('details', undefined, 'event-entry'), raw = item.raw || {};
    entry.dataset.key = item.key;
    entry.append(node('summary', `${item.is_simulation ? 'TESTE · ' : ''}${item.source === 'anomalies' ? 'Anomalia' : 'Outage'} · ${location(item)} · ${date(item.start_at)}${item.pending ? ' · Não verificado' : ''}`));
    const fields = node('dl', undefined, 'event-fields');
    field(fields, 'ID', item.event_id);
    field(fields, 'Início', date(item.start_at));
    field(fields, 'Encerramento na fonte', item.end_at ? date(item.end_at) : 'Sem encerramento informado');
    field(fields, 'Estado na fonte', item.source_status || raw.eventType);
    field(fields, 'Descrição', raw.description);
    field(fields, 'Causa / tipo', [raw.outage?.outageCause, raw.outage?.outageType].filter(Boolean).join(' · ') || null);
    field(fields, 'Redes (ASN)', (raw.asnsDetails || (raw.asnDetails ? [raw.asnDetails] : [])).map(v => `AS${v.asn} ${v.name || ''}`).join(', ') || null);
    field(fields, 'Fontes de tráfego', (raw.visibleInDataSources || []).join(', ') || raw.dataSource);
    field(fields, 'Outage vinculado', raw.outageId);
    field(fields, 'Verificação local', item.pending ? 'Pendente' : item.acknowledged_at ? date(item.acknowledged_at) : 'Sem alerta pendente');
    if (item.alerted_at) field(fields, 'Alerta emitido', date(item.alerted_at));
    field(fields, 'Última observação', date(item.last_seen_at));
    entry.append(fields);
    const href = safeLink(raw.linkedUrl);
    if (href) {
      const link = node('a', t('Abrir referência fornecida pela fonte'));
      link.href = href; link.target = '_blank'; link.rel = 'noopener noreferrer'; entry.append(link);
    }
    rawDetails(entry, item.raw);
    return entry;
  }
  function renderOS(item, date) {
    const entry = node('details', undefined, 'event-entry');
    entry.dataset.key = item.key;
    entry.append(node('summary', `${systems[item.os] || item.os} · ${level(item.highest_level)} · ${date(item.started_at)}${item.pending ? ' · Não verificado' : ''}`));
    const fields = node('dl', undefined, 'event-fields');
    field(fields, 'Episódio', '#' + item.episode_id);
    field(fields, 'Início / detecção', `${date(item.started_at)} / ${date(item.detected_at)}`);
    field(fields, 'Encerramento', item.ended_at ? date(item.ended_at) : 'Sem encerramento registrado');
    field(fields, 'Maior nível registrado', level(item.highest_level));
    entry.append(fields);
    for (const notice of item.notices || []) {
      entry.append(node('h4', `Alerta #${notice.notification_id} · ${level(notice.level)}`));
      const data = node('dl', undefined, 'event-fields');
      field(data, 'Emitido / verificado', `${date(notice.created_at)} / ${notice.acknowledged_at ? date(notice.acknowledged_at) : 'Pendente'}`);
      const sample = notice.sample;
      if (sample) {
        field(data, 'Hora medida', date(sample.hour));
        field(data, 'Queda vs. mediana', number(sample.drop_pct) + '%');
        field(data, 'Índice atual / mediana', `${number(sample.current * 100)} / ${number(sample.baseline * 100)}`);
        field(data, 'Controle', 'Mediana da mesma hora nas quatro semanas anteriores; índices normalizados de 0 a 100.');
        field(data, 'Amostras de controle', (sample.controls || []).map(v => `${date(v.hour)}: ${number(v.value * 100)}`).join(' · ') || 'Não armazenadas');
        field(data, 'Atualização da fonte', date(sample.source_updated_at));
      } else field(data, 'Medição do disparo', 'Não armazenada para este alerta');
      entry.append(data);
    }
    rawDetails(entry, item);
    return entry;
  }
  function init(timezone = () => 'America/Sao_Paulo') {
    const date = value => {
      if (!value) return '—';
      const time = new Date(value);
      return Number.isNaN(time.getTime()) ? 'Data não informada' : time.toLocaleString('pt-BR', {
        timeZone: timezone(), year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
      });
    };
    for (const kind of ['outage', 'os']) {
      const toggle = document.getElementById(`${kind}-details`);
      const dialog = document.getElementById(`${kind}-dialog`);
      const list = document.getElementById(`${kind}-pending-items`);
      const note = document.getElementById(`${kind}-details-note`);
      const more = document.getElementById(`${kind}-details-more`);
      const refresh = document.getElementById(`${kind}-details-refresh`);
      let next = null, requestId = 0;
      async function load(append = false) {
        const id = ++requestId, offset = append ? next : 0;
        if (offset === null) return;
        more.disabled = refresh.disabled = true;
        note.textContent = 'Carregando detalhes…';
        try {
          const response = await fetch(`/api/events?kind=${kind}&offset=${offset}`, {cache: 'no-store'});
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const data = await response.json();
          if (id !== requestId) return;
          if (data.kind !== kind || !Array.isArray(data.items)) throw new Error('Resposta de detalhes inválida');
          const expanded = new Set([...list.children].filter(item => item.open).map(item => item.dataset.key));
          if (!append) list.replaceChildren();
          const existing = new Set([...list.children].map(item => item.dataset.key));
          for (const item of data.items) {
            if (existing.has(item.key)) continue;
            const entry = kind === 'os' ? renderOS(item, date) : renderEvent(item, date);
            entry.open = expanded.has(item.key) || list.children.length === 0;
            list.append(entry); existing.add(item.key);
          }
          next = data.next_offset;
          more.hidden = next === null;
          note.textContent = data.total ? `${list.children.length} de ${data.total} registros · pendências primeiro, depois os mais recentes.` : 'Nenhum evento registrado.';
        } catch (error) {
          if (id === requestId) note.textContent = `Não foi possível carregar os detalhes: ${error.message}. Tente Atualizar.${list.children.length ? ' Os registros exibidos são da consulta anterior.' : ''}`;
        } finally {
          if (id === requestId) more.disabled = refresh.disabled = false;
        }
      }
      toggle.addEventListener('toggle', () => {
        if (toggle.open) { if (!dialog.open) dialog.showModal(); load(); }
        else if (dialog.open) dialog.close();
      });
      dialog.addEventListener('close', () => { toggle.open = false; });
      more.addEventListener('click', () => load(true));
      refresh.addEventListener('click', () => load());
    }
  }
  return {init, renderEvent, renderOS, safeLink};
});
