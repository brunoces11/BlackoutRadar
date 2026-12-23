import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import process from 'node:process';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';

test('Target Mode intercepta, seleciona, copia e libera os controles', async () => {
  const dom = new JSDOM('<!doctype html><html lang="pt-BR"><body><div id="root"></div></body></html>', { url: 'http://localhost/' });
  const { window } = dom;
  const { document } = window;
  for (const name of ['window', 'document', 'Element', 'HTMLElement', 'HTMLInputElement', 'HTMLTextAreaElement', 'HTMLImageElement', 'SVGElement', 'Text', 'Node']) globalThis[name] = window[name];
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  globalThis.DOMMatrixReadOnly = class { is2D = true; a = 1; b = 0; c = 0; d = 1; };
  let copied = '';
  Object.defineProperty(window.navigator, 'clipboard', { value: { writeText: async (value) => { copied = value; } } });
  Object.defineProperty(globalThis, 'navigator', { value: window.navigator, configurable: true });
  window.HTMLElement.prototype.getBoundingClientRect = () => ({ top: 80, left: 20, right: 140, bottom: 120, width: 120, height: 40, x: 20, y: 80, toJSON() {} });
  window.HTMLElement.prototype.getClientRects = () => [{ width: 120, height: 40 }];

  const bundle = await build({ entryPoints: ['src/components/target-mode/TargetMode.tsx'], bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react'], loader: { '.css': 'empty' } });
  const require = createRequire(import.meta.url);
  const Module = require('node:module');
  const componentModule = new Module(import.meta.filename);
  componentModule.filename = import.meta.filename;
  componentModule.paths = Module._nodeModulePaths(process.cwd());
  componentModule._compile(bundle.outputFiles[0].text, import.meta.filename);
  const TargetMode = componentModule.exports.default;

  let clicks = 0;
  const root = createRoot(document.getElementById('root'));
  await act(async () => root.render(React.createElement(React.Fragment, null,
    React.createElement('button', { id: 'one', onClick: () => clicks++ }, '1H'),
    React.createElement('button', { id: 'two', onClick: () => clicks++ }, '1D'),
    React.createElement(TargetMode))));
  const one = document.getElementById('one');
  const two = document.getElementById('two');
  let pointed = one;
  document.elementFromPoint = () => pointed;
  const toggle = async () => act(async () => window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'H', ctrlKey: true, shiftKey: true, bubbles: true })));
  const pointer = async (target, ctrlKey = false) => {
    pointed = target;
    await act(async () => target.dispatchEvent(new window.MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, ctrlKey, clientX: 30, clientY: 90 })));
  };

  await act(async () => one.click());
  assert.equal(clicks, 1);
  await toggle();
  assert.ok(document.querySelector('[data-target-mode-root]'));
  await pointer(one);
  await act(async () => one.click());
  assert.equal(clicks, 1);
  assert.equal(document.querySelectorAll('.target-mode-selected-box').length, 1);
  assert.equal(document.querySelectorAll('.target-mode-selected-label').length, 1);
  assert.match(copied, /language:'pt-BR'/);
  assert.match(copied, /uid:"one"/);
  assert.match(copied, /active language/);
  await pointer(two, true);
  assert.equal(document.querySelectorAll('.target-mode-selected-box').length, 2);
  assert.equal(document.querySelectorAll('.target-mode-selected-label').length, 2);
  assert.match(copied, /^Targets\[/);
  assert.match(copied, /uid:"two"/);
  await toggle();
  assert.equal(document.querySelector('[data-target-mode-root]'), null);
  await act(async () => two.click());
  assert.equal(clicks, 2);
  await act(async () => root.unmount());
  dom.window.close();
});
