const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, 'dashboard.html'), 'utf8');
const i18n = fs.readFileSync(path.join(__dirname, 'i18n.js'), 'utf8');
const client = [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)]
  .map(match => match[1]).find(source => source.includes("const feedbackMessage = document.getElementById('mac-vote-message')"));
const modal = html.match(/<dialog class="event-dialog" id="mac-vote-dialog"[\s\S]*?<\/dialog>/)[0];

async function setup(english) {
  const elements = new Map();
  for (const id of ['mac-vote-open', 'mac-vote-dialog', 'mac-vote-form', 'mac-vote-feedback', 'mac-vote-message', 'mac-vote-success-icon', 'mac-vote-email']) {
    elements.set(id, {textContent: '', hidden: true, dataset: {}, events: {}, value: 'user@example.com',
      addEventListener(name, handler) { this.events[name] = handler; },
      showModal() { this.open = true; }, reset() { this.resets = (this.resets || 0) + 1; }});
  }
  const submit = {disabled: false};
  elements.get('mac-vote-form').querySelector = () => submit;
  const nodes = modal.replace(/<[^>]*>/g, '\n').split('\n').filter(text => text.trim())
    .map(nodeValue => ({nodeValue, parentElement: {closest: () => false}}));
  const close = {value: 'Fechar', getAttribute(key) { return key === 'aria-label' ? this.value : null; }, setAttribute(key, value) { this.value = value; }};
  const document = {documentElement: {}, body: {},
    getElementById: id => elements.get(id), querySelectorAll: () => [close],
    createTreeWalker() { let index = 0; return {nextNode() { this.currentNode = nodes[index++]; return !!this.currentNode; }}; }};
  const window = {location: {search: english ? '?lang=en' : ''}};
  let result = {ok: true, status: 200, data: {count: 1, created: true}};
  const context = vm.createContext({window, document, URLSearchParams, NodeFilter: {SHOW_TEXT: 4},
    async fetch(url, options) {
      const response = options?.method === 'POST' ? result : {ok: true, data: {count: 0}};
      return {...response, json: async () => response.data};
    }});
  vm.runInContext(i18n, context);
  context.RadarI18n = window.RadarI18n;
  window.RadarI18n.apply();
  vm.runInContext(client, context);
  await new Promise(resolve => setImmediate(resolve));
  return {elements, nodes, close, submit,
    respond(value) { result = value; },
    send() { return elements.get('mac-vote-form').events.submit({preventDefault() {}}); }};
}

for (const english of [false, true]) {
  const lang = english ? 'English' : 'Portuguese';
  test(`${lang}: modal copy, accessible close and green confirmation for new and previously counted votes`, async () => {
    const app = await setup(english), e = id => app.elements.get(id);
    const copy = app.nodes.map(node => node.nodeValue);
    assert.ok(copy.includes(english ? 'Vote for the macOS client' : 'Vote no cliente macOS'));
    assert.ok(copy.includes(english ? 'Enter your email to register your vote.' : 'Deixe seu e-mail para registrar seu voto.'));
    assert.ok(copy.includes(english ? 'Confirm vote' : 'Confirmar voto'));
    assert.equal(app.close.value, english ? 'Close' : 'Fechar');
    e('mac-vote-open').events.click();
    assert.equal(e('mac-vote-feedback').hidden, true);
    await app.send();
    assert.equal(e('mac-vote-feedback').dataset.state, 'success');
    assert.equal(e('mac-vote-success-icon').hidden, false);
    assert.equal(e('mac-vote-message').textContent, english ? 'Thank you! Your vote has been counted.' : 'Obrigado! Seu voto foi considerado.');
    assert.equal(e('mac-vote-form').resets, 1);
    assert.match(e('mac-vote-open').textContent, english ? /^1 vote/ : /^1 voto/);
    e('mac-vote-open').events.click();
    assert.equal(e('mac-vote-feedback').hidden, true);
    assert.equal(e('mac-vote-success-icon').hidden, true);
    app.respond({ok: true, status: 200, data: {count: 1, created: false}});
    await app.send();
    assert.equal(e('mac-vote-message').textContent, english ? 'Thank you! Your vote was already counted.' : 'Obrigado! Seu voto já foi considerado anteriormente.');
    assert.equal(e('mac-vote-success-icon').hidden, false);
  });

  test(`${lang}: failed submissions show no success mark and can be retried`, async () => {
    const app = await setup(english), e = id => app.elements.get(id);
    app.respond({ok: false, status: 503, data: {error: 'unavailable'}});
    await app.send();
    assert.equal(e('mac-vote-feedback').dataset.state, 'error');
    assert.equal(e('mac-vote-success-icon').hidden, true);
    assert.equal(app.submit.disabled, false);
    assert.match(e('mac-vote-message').textContent, english ? /^Could not register/ : /^Não foi possível registrar/);
    app.respond({ok: true, status: 200, data: {count: 1, created: true}});
    await app.send();
    assert.equal(e('mac-vote-feedback').dataset.state, 'success');
  });
}
