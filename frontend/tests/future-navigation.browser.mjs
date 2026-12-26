import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { spawnSync } from 'node:child_process';
import process from 'node:process';

// Exercise the real installed chart and React pointer handlers, not chart mocks.
const harness = `
import React from 'react';
import { createRoot } from 'react-dom/client';
import BtcChart from './src/BtcChart';
// Chrome virtual-time mode can throttle animation frames in a hidden page.
// Drive the same callbacks with its deterministic timer clock during this test.
window.requestAnimationFrame = callback => setTimeout(() => callback(performance.now()),16);
window.cancelAnimationFrame = id => clearTimeout(id);
const wait = () => new Promise(resolve => setTimeout(resolve, 50));
const ensure = (condition, message) => { if (!condition) throw new Error(message); };
const root = createRoot(document.getElementById('root'));
const base = Math.floor(Date.now()/3600000)*3600;
const steps = {'15M':900, '1H':3600, '8H':28800, '1D':86400, '1W':604800};
let points=[], chosen, period='1H';
const candle = time => ({time, open:50000, high:51000, low:49000, close:50500});
let data = [base-10800,base-7200,base].map(candle);
const render = () => root.render(React.createElement(BtcChart, {
 data, resolution:period, timeZone:'UTC', markingOptions:true, optionPoints:points,
 onOptionPoint(point) { chosen=point; points=[{...point,id:'scenario',resolution:period,model_version:1,contracts:[{instrument_name:'BTC-1FEB30-50000-C',option_type:'call',strike:50000,quote_currency:'BTC',state:'loading',estimate_btc:null,reason:null,reference:null}]}]; render(); },
 onDeleteOptionPoint(){},onOlder(){},drawingTool:null,onDrawingComplete(){},drawings:[],onDrawingsChange(){},onSelect(){},selectedId:null
}));
const xFor = (scale,q) => {const i=Math.floor(q),x=scale.logicalToCoordinate(i),next=scale.logicalToCoordinate(i+1);return x+(q-i)*(next-x);};
async function run() { try {
 render(); await wait(); await wait();
 const chart=window.actualChart, scale=chart.timeScale();
 scale.setVisibleLogicalRange({from:490,to:520});chart.takeScreenshot();await wait();
 ensure(chart.priceScale('right').getVisibleRange()!==null,'Auto price scale was lost in the empty future');
 ensure(Number.isFinite(window.actualCandles.coordinateToPrice(200)),'Empty future has no price conversion');
 scale.setVisibleLogicalRange({from:0,to:8});chart.takeScreenshot();await wait();
 chart.priceScale('right').setAutoScale(false);
 chart.priceScale('right').setVisibleRange({from:40000,to:60000});
 scale.setVisibleLogicalRange({from:490,to:520}); chart.takeScreenshot(); await wait();
 let range=scale.getVisibleLogicalRange();
 ensure(Math.abs(range.from-490)<0.01 && Math.abs(range.to-520)<0.01, 'Future range was clamped: '+JSON.stringify(range));
 const svg=document.querySelector('.drawing-layer'), bounds=svg.getBoundingClientRect();
 const price=55000, logical=504.25, x=xFor(scale,logical), y=window.actualCandles.priceToCoordinate(price);
 document.querySelector('.option-point-input').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,clientX:bounds.left+x,clientY:bounds.top+y}));
 await wait(); await wait();
 ensure(chosen?.kind==='projection','Future click did not create a scenario');
 const expectedTime=Math.round(base+(logical-2)*3600);
 ensure(Math.abs(chosen.time-expectedTime)<=1,'Future time mapping failed');
 ensure(Math.abs(chosen.price-price)<0.02,'Future price mapping failed');
 ensure(window.actualCandles.data().length===3,'Historical candle data was changed');
 const anchor={...chosen};
 data=[...data,candle(base+3600)];render();await wait();chart.takeScreenshot();await wait();
 ensure(Math.abs(parseFloat(document.querySelector('.option-point').style.left)-x)<1,'Anchor moved when real candle arrived');
 const results=[];
 for(const [resolution,step] of Object.entries(steps)) {
  period=resolution;data=[base-3*step,base-2*step,base].map(candle);render();await wait();
  const q=2+(anchor.time-base)/step;
  scale.setVisibleLogicalRange({from:q-10,to:q+10});chart.takeScreenshot();await wait();await wait();
  const expected=xFor(scale,q), dot=document.querySelector('.option-point');
  ensure(dot && Math.abs(parseFloat(dot.style.left)-expected)<1,'Resolution changed anchor: '+JSON.stringify({period,q,expected,actual:dot?.style.left,range:scale.getVisibleLogicalRange()}));
  ensure(Math.abs(window.actualCandles.coordinateToPrice(parseFloat(dot.style.top))-price)<0.02,'Price anchor moved: '+period);
  ensure(points[0].time===anchor.time && points[0].price===anchor.price,'Stored scenario changed');
  results.push({resolution,anchorPreserved:true});
 }
 window.dispatchEvent(new KeyboardEvent('keydown',{code:'Space',key:' ',bubbles:true}));await wait();
 const pan=document.querySelector('.pan-layer');ensure(pan,'Space pan not enabled');pan.setPointerCapture=()=>{};
 const before=scale.getVisibleLogicalRange();
 pan.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,button:0,pointerId:1,clientX:600,clientY:200}));
 pan.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,buttons:1,pointerId:1,clientX:300,clientY:200}));
 chart.takeScreenshot();await wait();
 ensure(scale.getVisibleLogicalRange().from>before.from+1,'Mouse drag did not move into the future');
 pan.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,pointerId:1}));window.dispatchEvent(new KeyboardEvent('keyup',{code:'Space',key:' '}));await wait();
 ensure(!document.querySelector('.pan-layer') && document.querySelector('.option-point-input'),'Previous marking tool not restored');
 document.getElementById('result').textContent=JSON.stringify({ok:true,range,click:anchor,resolutions:results,mousePan:true,realCandlesUnchanged:true});
} catch(error) { document.getElementById('result').textContent=JSON.stringify({ok:false,error:String(error),stack:error.stack}); } }
run();
`;
const actual = resolve(`node_modules/lightweight-charts/dist/lightweight-charts.${process.argv[2] === 'production' ? 'production' : 'development'}.mjs`);
const bundle = await build({ stdin: { contents: harness, resolveDir: resolve('.'), loader: 'jsx' }, bundle: true, write: false,
  platform: 'browser', format: 'iife', define: { 'process.env.NODE_ENV': '"production"' }, plugins: [{
    name: 'capture-public-chart-api', setup(builder) {
      builder.onResolve({ filter: /^lightweight-charts$/ }, () => ({ path: 'capture', namespace: 'capture' }));
      builder.onLoad({ filter: /.*/, namespace: 'capture' }, () => ({ resolveDir: resolve('.'), contents:
        `export * from ${JSON.stringify(actual)}; import {createChart as original,CandlestickSeries} from ${JSON.stringify(actual)};
         export function createChart(...args){const chart=original(...args);window.actualChart=chart;const add=chart.addSeries.bind(chart);
         chart.addSeries=(definition,...rest)=>{const series=add(definition,...rest);if(definition===CandlestickSeries)window.actualCandles=series;return series;};return chart;}` }));
    },
  }] });
const directory = await mkdtemp(join(tmpdir(), 'btc-future-navigation-'));
const html = join(directory, 'test.html');
const css = await readFile('src/styles.css', 'utf8');
await writeFile(html, `<!doctype html><html><head><style>${css}\nhtml,body{margin:0}#root{width:1000px;height:700px;display:flex}.chart{width:1000px;height:700px;flex:none}</style></head><body><div id="root"></div><pre id="result">pending</pre><script>${bundle.outputFiles[0].text.replaceAll('</script>', '<\\/script>')}</script></body></html>`);
const browser = process.env.CHROME_PATH ?? 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const run = spawnSync(browser, ['--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  `--user-data-dir=${join(directory, 'profile')}`, '--dump-dom', '--virtual-time-budget=10000', '--window-size=1100,900', pathToFileURL(html).href],
{ encoding: 'utf8', timeout: 45000, windowsHide: true, maxBuffer: 8 * 1024 * 1024 });
assert.equal(run.status, 0, String(run.error ?? run.stderr));
const output = run.stdout.match(/<pre id="result">([^<]*)<\/pre>/)?.[1];
assert.ok(output && output !== 'pending', 'Browser did not finish the scenario test');
const result = JSON.parse(output.replaceAll('&quot;', '"').replaceAll('&amp;', '&').replaceAll('&gt;', '>').replaceAll('&lt;', '<'));
assert.equal(result.ok, true, JSON.stringify(result));
process.stdout.write(`${JSON.stringify(result)}\n`);
