const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, 'i18n.js'), 'utf8');

function setup(url) {
  const values = ['Incidentes globais', ' Dados externos que não devem mudar ', 'Atividade por continente'];
  const nodes = values.map(value => ({nodeValue: value, parentElement: {closest: () => false}}));
  const attr = {value: 'Ajuda sobre histórico das verificações', getAttribute(k) { return k === 'aria-label' ? this.value : null; }, setAttribute(k, v) { this.value = v; }};
  const document = {documentElement: {}, body: {}, title: 'Internet Radar · Tráfego por continente',
    createTreeWalker() { let index = 0; return {nextNode() { this.currentNode = nodes[index++]; return !!this.currentNode; }}; },
    querySelectorAll() { return [attr]; }};
  let destination;
  const window = {location: {href: url, search: new URL(url).search, assign(value) { destination = value; }}};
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

test('switching language retains unrelated query parameters and hash', () => {
  const app = setup('http://localhost:8765/?notification=12#chart');
  app.window.RadarI18n.switchLanguage('en');
  assert.equal(app.destination(), 'http://localhost:8765/?notification=12&lang=en#chart');
  const en = setup(app.destination()); en.window.RadarI18n.switchLanguage('pt');
  assert.equal(en.destination(), 'http://localhost:8765/?notification=12#chart');
});
