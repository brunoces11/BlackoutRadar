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
  assert.equal(app.ids.health.textContent, 'Erro');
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
  assert.equal(app.ids.health.hidden, false);
  assert.equal(app.ids.health.textContent, 'Error');
  assert.ok(app.ids['health-errors'].children.some(n => n.textContent === 'Dashboard update failed: HTTP 503'));
  app.run('healthPageError=null; updateHealthError()');
  assert.equal(app.ids.health.hidden, true);
});
