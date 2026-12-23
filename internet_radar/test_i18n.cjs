const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, 'i18n.js'), 'utf8');

function setup(url, {storage, cards = []} = {}) {
  const values = ['Incidentes globais', ' Dados externos que não devem mudar ', 'Atividade por continente'];
  const nodes = values.map(value => ({nodeValue: value, parentElement: {closest: () => false}}));
  const attr = {value: 'Ajuda sobre histórico das verificações', getAttribute(k) { return k === 'aria-label' ? this.value : null; }, setAttribute(k, v) { this.value = v; }};
  const document = {documentElement: {}, body: {}, title: 'Internet Radar · Tráfego por continente',
    createTreeWalker() { let index = 0; return {nextNode() { this.currentNode = nodes[index++]; return !!this.currentNode; }}; },
    querySelectorAll(selector) { return selector === 'details' ? cards : [attr]; }};
  let destination;
  const window = {location: {href: url, search: new URL(url).search, assign(value) { destination = value; }}};
  if (storage) window.sessionStorage = {
    getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key)
  };
  vm.runInNewContext(script, {window, document, URL, URLSearchParams, NodeFilter: {SHOW_TEXT: 4}});
  return {window, document, nodes, attr, destination: () => destination};
}

test('Portuguese is default and English translates fixed copy and accessibility while leaving unknown data intact', () => {
  const pt = setup('http://localhost:8765/'); pt.window.RadarI18n.apply();
  assert.equal(pt.document.documentElement.lang, 'pt-BR');
  assert.equal(pt.nodes[0].nodeValue, 'Incidentes globais');
  const en = setup('http://localhost:8765/?lang=en'); en.window.RadarI18n.apply();
  assert.equal(en.document.documentElement.lang, 'en-US');
  assert.equal(en.nodes[0].nodeValue, 'Global incidents');
  assert.equal(en.nodes[1].nodeValue, ' Dados externos que não devem mudar ');
  assert.equal(en.nodes[2].nodeValue, 'Activity by continent');
  assert.equal(en.attr.value, 'Help with collection history');
  assert.equal(en.window.RadarI18n.help('history', [])[0], 'Collection history');
});

test('both language switches preserve expanded and collapsed cards without persisting dialog entries', () => {
  const storage = new Map();
  const card = open => ({open, closest: () => null});
  const ptCards = [card(true), card(false), {open: true, closest: () => ({})}, card(true)];
  const pt = setup('http://localhost:8765/?notification=12#chart', {storage, cards: ptCards});
  pt.window.RadarI18n.switchLanguage('en');
  const enCards = [card(false), card(false), card(false)];
  const en = setup(pt.destination(), {storage, cards: enCards});
  en.window.RadarI18n.restoreExpandedCards();
  assert.deepEqual(enCards.map(card => card.open), [true, false, true]);
  assert.equal(storage.size, 0);
  enCards[1].open = true;
  en.window.RadarI18n.switchLanguage('pt');
  const reloadedCards = [card(false), card(false), card(false)];
  const reloaded = setup(en.destination(), {storage, cards: reloadedCards});
  reloaded.window.RadarI18n.restoreExpandedCards();
  assert.deepEqual(reloadedCards.map(card => card.open), [true, true, true]);
  reloadedCards[0].open = false;
  reloaded.window.RadarI18n.restoreExpandedCards();
  assert.equal(reloadedCards[0].open, false);
});

test('notification settings start collapsed after a language switch', () => {
  const storage = new Map();
  const original = [{id: 'notification-settings', open: true, closest: () => null}, {open: true, closest: () => null}];
  const app = setup('http://localhost:8765/', {storage, cards: original});
  app.window.RadarI18n.switchLanguage('en');
  const reloaded = [{id: 'notification-settings', open: false, closest: () => null}, {open: false, closest: () => null}];
  setup(app.destination(), {storage, cards: reloaded}).window.RadarI18n.restoreExpandedCards();
  assert.deepEqual(reloaded.map(card => card.open), [false, true]);
});

test('unavailable or invalid session storage does not block language switching or translation', () => {
  const app = setup('http://localhost:8765/');
  Object.defineProperty(app.window, 'sessionStorage', {get() { throw new Error('Storage blocked'); }});
  app.window.RadarI18n.switchLanguage('en');
  assert.equal(app.destination(), 'http://localhost:8765/?lang=en');
  assert.doesNotThrow(() => app.window.RadarI18n.restoreExpandedCards());
  const storage = new Map([['blackout-radar-language-cards', '{invalid']]);
  const invalid = setup(app.destination(), {storage});
  assert.doesNotThrow(() => invalid.window.RadarI18n.restoreExpandedCards());
  invalid.window.RadarI18n.apply();
  assert.equal(invalid.document.documentElement.lang, 'en-US');
});

test('switching language retains unrelated query parameters and hash', () => {
  const app = setup('http://localhost:8765/?notification=12#chart');
  app.window.RadarI18n.switchLanguage('en');
  assert.equal(app.destination(), 'http://localhost:8765/?notification=12&lang=en#chart');
  const en = setup(app.destination()); en.window.RadarI18n.switchLanguage('pt');
  assert.equal(en.destination(), 'http://localhost:8765/?notification=12#chart');
});
