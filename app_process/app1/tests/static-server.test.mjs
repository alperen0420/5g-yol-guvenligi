import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import { startStaticServer } from '../scripts/static-server.mjs';

const testsDir = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(testsDir, '..', 'web');
let server;
let baseUrl;

before(async () => {
  const started = await startStaticServer({ rootDir: webRoot, host: '127.0.0.1', port: 0 });
  server = started.server;
  baseUrl = `http://127.0.0.1:${started.port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

test('sağlık ve ana sayfa HTTP üzerinden erişilebilir', async () => {
  const health = await fetch(`${baseUrl}/health`);
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { ok: true });

  const home = await fetch(`${baseUrl}/home.html`);
  assert.equal(home.status, 200);
  assert.match(home.headers.get('content-type'), /^text\/html/);
  const html = await home.text();
  assert.match(html, /Analiz akışı/);
  assert.match(html, /ZIP oluştur ve Lifebox’a paylaş/);
  assert.match(html, /Beş dakika video uzunluğu değil/);
  assert.match(html, /maximum-scale=1\.0, user-scalable=no/);
});

test('üç mobil sayfada pinch zoom kapalıdır', async () => {
  for (const page of ['home.html', 'history.html', 'settings.html']) {
    const response = await fetch(`${baseUrl}/${page}`);
    assert.equal(response.status, 200);
    assert.match(await response.text(), /minimum-scale=1\.0, maximum-scale=1\.0, user-scalable=no/);
  }
});

test('sayfa verisi çizildikten sonra native geçiş katmanına hazır sinyali gider', async () => {
  const response = await fetch(`${baseUrl}/js/app.js`);
  const source = await response.text();
  assert.match(source, /trafik-yz-app-shell-v1/);
  assert.match(source, /route-ready/);
  assert.match(source, /requestAnimationFrame/);
});

test('ES modülleri doğru MIME türüyle sunulur', async () => {
  const moduleResponse = await fetch(`${baseUrl}/js/app.js`);
  assert.equal(moduleResponse.status, 200);
  assert.match(moduleResponse.headers.get('content-type'), /^text\/javascript/);
});

test('ikon fontu yerel ve doğru MIME türüyle sunulur', async () => {
  const response = await fetch(`${baseUrl}/assets/fonts/material-symbols-outlined.woff2`);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('content-type'), 'font/woff2');
  assert.ok((await response.arrayBuffer()).byteLength > 3_000_000);
});

test('Android WebView video oynatıcısı için byte-range desteklenir', async () => {
  const response = await fetch(`${baseUrl}/assets/road-demo.mp4`, {
    headers: { Range: 'bytes=0-15' },
  });
  assert.equal(response.status, 206);
  assert.match(response.headers.get('content-range'), /^bytes 0-15\//);
  assert.equal((await response.arrayBuffer()).byteLength, 16);
});

test('web kökü dışındaki dosyalar sunulmaz', async () => {
  const response = await fetch(`${baseUrl}/package.json`);
  assert.equal(response.status, 404);
});
