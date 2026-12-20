const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, 'dashboard.html'), 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)][0][1];
const start = script.indexOf('  let healthStatus=null');
const end = script.indexOf('  async function load()', start);
assert.ok(start >= 0 && end > start);

function setup(english = false) {
  class Element {
    constructor() { this.hidden = false; this.children = []; this.listeners = {}; this.open = false; }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    replaceChildren() { this.children = []; }
    append(item) { this.children.push(item); }
    showModal() { this.open = true; }
  }
  const ids = Object.fromEntries(['health', 'health-errors', 'health-dialog', 'header-updated'].map(id => [id, new Element()]));
  const context = vm.createContext({document: {createElement: () => new Element()}, $: id => ids[id],
    timezone: 'UTC', dateText: value => value || '—', RadarI18n: {english}});
  vm.runInContext(script.slice(start, end), context);
  return {ids, run: code => vm.runInContext(code, context), context};
}

test('last collection uses the client timezone for both languages', () => {
  const timestamp = '2026-12-01T20:30:00Z';
  const expected = new Date(timestamp).toLocaleString('pt-BR', {
    year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit',
    second:'2-digit', timeZoneName:'shortOffset'
  });
  for (const english of [false, true]) {
    const app = setup(english);
    app.context.status = {interval_seconds: 900, timezone: 'Pacific/Honolulu',
      last_run: {calculated_at: timestamp, state: 'OK', coverage: {errors: []}}, os: {}};
    app.run('renderHealth(status)');
    assert.equal(app.ids['header-updated'].textContent,
      (english ? 'Last update: ' : 'Última atualização: ') + expected);
    assert.equal(app.ids['header-updated'].dateTime, '2026-12-01T20:30:00.000Z');
  }
});

test('healthy collection hides the button; partial failures expose original details in a safe modal', () => {
  const app = setup();
  app.context.status = {interval_seconds: 900, timezone: 'UTC', last_run: {
    calculated_at: new Date().toISOString(), state: 'OK', coverage: {errors: []}}, os: {}};
  app.run('renderHealth(status)');
  assert.equal(app.ids.health.hidden, true);
  app.context.status.last_run.state = 'PARCIAL';
  app.context.status.last_run.coverage.errors = ['netflows AF: HTTP 429', '<script>bad</script>'];
  app.run('renderHealth(status)');
  assert.equal(app.ids.health.hidden, false);
  assert.equal(app.ids.health.textContent, 'Parcial');
  assert.equal(app.ids.health.className, 'badge health-partial');
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent === 'netflows AF: HTTP 429'));
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent === '<script>bad</script>'));
  app.ids.health.listeners.click();
  assert.equal(app.ids['health-dialog'].open, true);
  app.context.status.last_run.state = 'OK'; app.context.status.last_run.coverage.errors = [];
  app.run('renderHealth(status)');
  assert.equal(app.ids.health.hidden, true);
});

test('missing, stale, unavailable, OS and unexplained partial states describe only known conditions', () => {
  const app = setup();
  app.context.status = {interval_seconds: 900, timezone: 'UTC', last_run: null, os: {error: 'timeout'}};
  app.run('renderHealth(status)');
  assert.equal(app.ids.health.hidden, false);
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent === 'OS: timeout'));
  app.context.status.last_run = {calculated_at: '2020-01-01T00:00:00Z', state: 'INDISPONIVEL', coverage: {errors: []}};
  app.run('renderHealth(status)');
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent.includes('último ciclo está indisponível')));
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent.includes('intervalo configurado')));
  app.context.status.last_run.calculated_at = null;
  app.run('renderHealth(status)');
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent.includes('Data da última coleta indisponível ou inválida')));
  app.context.status.last_run = {calculated_at: new Date().toISOString(), state: 'PARCIAL', coverage: {errors: []}};
  app.context.status.os.error = null;
  app.run('renderHealth(status)');
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent.includes('sem detalhes adicionais')));
});

test('fast status updates cannot hide a full dashboard failure; recovery clears it', () => {
  const app = setup(true);
  app.context.status = {interval_seconds: 900, timezone: 'UTC', last_run: {
    calculated_at: new Date().toISOString(), state: 'OK', coverage: {errors: []}}, os: {}};
  app.run("renderHealth(status); healthPageError='HTTP 503'; updateHealthError(); renderHealth(status)");
  assert.match(app.ids['header-updated'].textContent, /^Last update: /);
  assert.equal(app.ids.health.hidden, false);
  assert.equal(app.ids.health.textContent, 'Error');
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent === 'Dashboard update failed: HTTP 503'));
  app.run('healthPageError=null; updateHealthError()');
  assert.equal(app.ids.health.hidden, true);
});

test('partial collection is yellow in both languages; dashboard failures and stale data take precedence', () => {
  for (const english of [false, true]) {
    const app = setup(english);
    app.context.status = {interval_seconds: 900, last_run: {
      calculated_at: new Date().toISOString(), state: 'PARCIAL', coverage: {errors: ['netflows AS: HTTP 429']}}, os: {}};
    app.run('renderHealth(status)');
    assert.equal(app.ids.health.textContent, english ? 'Partial' : 'Parcial');
    assert.equal(app.ids.health.className, 'badge health-partial');
    app.run("healthPageError='HTTP 503'; updateHealthError(); renderHealth(status)");
    assert.equal(app.ids.health.textContent, english ? 'Error' : 'Erro');
    assert.equal(app.ids.health.className, 'badge health-error');
    app.context.status.last_run.calculated_at = '2020-01-01T00:00:00Z';
    app.run('healthPageError=null; renderHealth(status)');
    assert.equal(app.ids.health.className, 'badge health-error');
    app.context.status.last_run.calculated_at = new Date().toISOString();
    app.context.status.last_run.state = 'INDISPONIVEL';
    app.run('renderHealth(status)');
    assert.equal(app.ids.health.className, 'badge health-error');
  }
});

test('collection history assigns yellow only to partial or preliminary states', () => {
  const app = setup();
  app.ids['run-rows'] = app.context.document.createElement('tbody');
  const runsStart = script.indexOf('  function renderRuns(runs)');
  const runsEnd = script.indexOf('  function renderAlerts(alerts)', runsStart);
  vm.runInContext(script.slice(runsStart, runsEnd), app.context);
  app.context.runs = ['OK', 'PARCIAL', 'PRELIMINAR', 'INDISPONIVEL'].map(state => ({state, errors: []}));
  app.run('renderRuns(runs)');
  assert.deepEqual(app.ids['run-rows'].children.map(row => row.children[1].className), ['ok', 'partial', 'partial', 'bad']);
  assert.deepEqual(app.ids['run-rows'].children.map(row => row.children[1].textContent), ['OK', 'PARCIAL', 'PRELIMINAR', 'INDISPONIVEL']);
});

test('OS collection status uses the selected language in healthy, waiting and error states', () => {
  const app = setup(true);
  const ids = app.ids;
  for (const id of ['os-total', 'os-pending', 'os-acknowledge', 'os-health', 'os-limits', 'os-calibration']) {
    ids[id] = {replaceChildren() {}, append() {}};
  }
  app.context.document.querySelectorAll = () => [];
  app.context.numberText = String;
  const osStart = script.indexOf('  function renderOS(data)');
  assert.ok(osStart >= 0 && osStart < start);
  vm.runInContext('let lastOSNotification=0;\n' + script.slice(osStart, start), app.context);
  app.context.data = {total: 0, pending: 0, systems: [{available: true}]};
  app.run('renderOS(data)');
  assert.equal(ids['os-health'].textContent, 'Complete hours · updated every cycle');
  app.context.data.systems[0].available = false;
  app.run('renderOS(data)');
  assert.equal(ids['os-health'].textContent, 'Awaiting valid, recent data');
  app.context.data.error = 'HTTP 503';
  app.run('renderOS(data)');
  assert.equal(ids['os-health'].textContent, 'Collection unavailable: HTTP 503');
  app.context.RadarI18n.english = false;
  app.run('renderOS(data)');
  assert.equal(ids['os-health'].textContent, 'Coleta indisponível: HTTP 503');
});

test('OS card alert level follows current drop thresholds, independent of historical peak and stored level', () => {
  const helperStart = script.indexOf('  function osAlertLevel(');
  const helperEnd = script.indexOf('  function osGaugeZones(', helperStart);
  assert.ok(helperStart >= 0 && helperEnd > helperStart);
  const context = vm.createContext({});
  vm.runInContext(script.slice(helperStart, helperEnd), context);
  const limits = {peak_pct: 5.72, medium_pct: 9, critical_pct: 15};
  assert.equal(context.osAlertLevel(6.77, limits), 0);
  assert.equal(context.osAlertLevel(9, limits), 1);
  assert.equal(context.osAlertLevel(14.99, limits), 1);
  assert.equal(context.osAlertLevel(15, limits), 2);
  assert.equal(context.osAlertLevel(6.77, {medium_pct: 15, critical_pct: 9}), null);
  assert.equal(context.osAlertLevel(6.77, {medium_pct: 9, critical_pct: 15}), 0);
});

test('source update label follows the selected language after refresh', async () => {
  const ids = {};
  const status = {timezone: 'UTC', last_run: {coverage: {source_last_updated_at: 'source-time'}}};
  const context = vm.createContext({
    RadarI18n: {english: true},
    $: id => ids[id] ||= {style: {}},
    fetch: async url => ({ok: true, json: async () => url === '/api/status' ? status : {}}),
    renderAlerts: () => true, renderSignalAlerts() {}, renderOS() {}, renderHealth() {}, clearTimelineDrag() {},
    resetTimelineView() {}, drawChart() {}, renderRuns() {}, updateHealthError() {},
    dateText: value => value || '—', ContinentalCharts: {timeSync: {refresh() {}, sync() {}}},
  });
  vm.runInContext("let timelineRequest=0,days=30,timezone='UTC',timelineHistory=null,timelineView=null,timelineDailyHistory=null,timelineHourlyHistory=null,timelineSelectionPending=false,healthPageError=null; const healthText=(pt,en)=>RadarI18n.english?en:pt;", context);
  const loadStart = script.indexOf('  async function load()');
  const loadEnd = script.indexOf('  async function refreshAlerts()', loadStart);
  assert.ok(loadStart >= 0 && loadEnd > loadStart);
  vm.runInContext(script.slice(loadStart, loadEnd), context);
  await vm.runInContext('load()', context);
  assert.equal(ids['source-update'].textContent, 'Source updated: source-time');
  context.RadarI18n.english = false;
  await vm.runInContext('load()', context);
  assert.equal(ids['source-update'].textContent, 'Fonte atualizada: source-time');
});
