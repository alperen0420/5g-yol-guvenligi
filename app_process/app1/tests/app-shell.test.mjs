import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const appScreenUrl = new URL('../src/screens/AppScreen.tsx', import.meta.url);
const loadingOverlayUrl = new URL('../src/components/LoadingOverlay.tsx', import.meta.url);
const homePageUrl = new URL('../web/js/pages/home.js', import.meta.url);

test('native geçiş katmanı hedef sayfanın hazır sinyalini bekler', async () => {
  const source = await readFile(appScreenUrl, 'utf8');
  assert.match(source, /navigation-start/);
  assert.match(source, /route-ready/);
  assert.match(source, /MIN_TRANSITION_MS/);
  assert.match(source, /<LoadingOverlay/);
});

test('pinch zoom ve çoklu dokunma Android WebView katmanında kapalıdır', async () => {
  const source = await readFile(appScreenUrl, 'utf8');
  assert.match(source, /setBuiltInZoomControls=\{false\}/);
  assert.match(source, /setDisplayZoomControls=\{false\}/);
  assert.match(source, /gesturestart/);
  assert.match(source, /event\.touches\?\.length > 1/);
});

test('geçiş görseli spinner yerine otomotiv veri koridoru kullanır', async () => {
  const source = await readFile(loadingOverlayUrl, 'utf8');
  assert.doesNotMatch(source, /ActivityIndicator/);
  assert.match(source, /ROUTE \/ DATA/);
  assert.match(source, /DEVICE/);
  assert.match(source, /EDGE/);
  assert.match(source, /AI/);
});

test('kayıtlı doğrulanmış oturum Akışa dönüşte doğrulama katmanını parlatmaz', async () => {
  const source = await readFile(homePageUrl, 'utf8');
  assert.match(source, /dismissImmediately: isInitialRender/);
  assert.match(source, /overlay\.classList\.add\("hidden"\)/);
});
