import { readFile, writeFile } from 'node:fs/promises';
import { transform } from 'esbuild';
import { URL } from 'node:url';

// Keep this adaptation reproducible after npm ci, in development and production.
// Time-only future points must remain navigable without inventing price data.
const root = new URL('../node_modules/lightweight-charts/', import.meta.url);
const metadata = JSON.parse(await readFile(new URL('package.json', root), 'utf8'));
if (metadata.version !== '5.4.0') throw new Error('Review future navigation before upgrading lightweight-charts.');
const file = new URL('dist/lightweight-charts.development.mjs', root);
let source = await readFile(file, 'utf8');
const original = /_private__maxRightOffset\(\) \{\s*return this\._private__options\.fixRightEdge\s*\? 0\s*: \(this\._private__width \/ this\._private__barSpacing\) - Math\.min\(2 \/\* Constants\.MinVisibleBarsCount \*\/, this\._private__points\.length, this\._private__width \/ this\._private__barSpacing\);\s*\}/g;
const replacement = '_private__maxRightOffset() {\n        // BTC Graph: allow future navigation without synthetic prices.\n        return this._private__options.fixRightEdge ? 0 : Number.POSITIVE_INFINITY;\n    }';
if (!source.includes('// BTC Graph: allow future navigation')) {
  if ([...source.matchAll(original)].length !== 1) throw new Error('Unexpected time scale implementation; adaptation not applied.');
  source = source.replace(original, replacement);
  await writeFile(file, source);
}
// Price/coordinate conversion otherwise returns null once every real candle
// is left of the viewport. Retain the last real close as the scale reference.
const firstBar = 'return this._private__data._internal_search(startTimePoint, 1 /* MismatchDirection.NearestRight */);';
if (!source.includes('// BTC Graph: retain a real price reference')) {
  if (source.split(firstBar).length !== 2) throw new Error('Unexpected series reference implementation.');
  source = source.replace(firstBar, '// BTC Graph: retain a real price reference in the empty future.\n        '
    + firstBar.replace(';', '\n            ?? this._private__data._internal_search(startTimePoint, -1 /* MismatchDirection.NearestLeft */);'));
  await writeFile(file, source);
}
const production = await transform(source, { format: 'esm', minify: true, legalComments: 'inline', target: 'es2020' });
await writeFile(new URL('dist/lightweight-charts.production.mjs', root), production.code);
