import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const require = createRequire(import.meta.url);

async function source(path) {
  return readFile(new URL(path, import.meta.url), 'utf8');
}

test('release APK arayüzü bilgisayar sunucusu yerine paketlenmiş asset sunucusundan açar', async () => {
  const [appUrl, plugin, appConfig] = await Promise.all([
    source('../src/app-url.ts'),
    source('../plugins/withTrafikYzFinal.cjs'),
    source('../app.json'),
  ]);

  assert.match(appUrl, /Platform\.OS === 'android' && !__DEV__/);
  assert.match(appUrl, /ensureAssetServer/);
  assert.match(plugin, /trafik_yz_web/);
  assert.match(plugin, /usesCleartextTraffic/);
  assert.match(plugin, /TRAFIK_YZ_RELEASE_STORE_FILE/);
  assert.match(plugin, /trafikYzHasReleaseSigning \? signingConfigs\.release : signingConfigs\.debug/);
  assert.equal(JSON.parse(appConfig).expo.android.package, 'com.trafikyz.mobile');
});

test('release signing eklentisi debug buildi değiştirmeden yalnız release buildi takım anahtarına geçirir', () => {
  const { applyOptionalReleaseSigning } = require('../plugins/withTrafikYzFinal.cjs');
  const fixture = `
android {
    signingConfigs {
        debug {
            storeFile file('debug.keystore')
        }
    }
    buildTypes {
        debug {
            signingConfig signingConfigs.debug
        }
        release {
            signingConfig signingConfigs.debug
        }
    }
}
`;
  const output = applyOptionalReleaseSigning(fixture);

  assert.match(output, /debug \{\s+signingConfig signingConfigs\.debug/);
  assert.match(output, /release \{\s+signingConfig trafikYzHasReleaseSigning \? signingConfigs\.release : signingConfigs\.debug/);
  assert.equal(applyOptionalReleaseSigning(output), output);
});

test('Android native modülü HLS varyantını MP4 olarak dışa aktarır ve 5 dakika sınırını uygular', async () => {
  const [recording, foregroundService, manifest] = await Promise.all([
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/HlsRecordingManager.kt'),
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/RecordingForegroundService.kt'),
    source('../modules/trafik-yz-final/android/src/main/AndroidManifest.xml'),
  ]);

  assert.match(recording, /MimeTypes\.APPLICATION_M3U8/);
  assert.match(recording, /Transformer\.Builder/);
  assert.match(recording, /variant\.height == targetHeight/);
  assert.match(recording, /"240p" -> 240/);
  assert.match(recording, /"1080p" -> 1080/);
  assert.match(recording, /HLS_TARGET_VARIANT_MISSING/);
  assert.doesNotMatch(recording, /normalizedHeight/);
  assert.match(recording, /RECORDING_DEADLINE_EXCEEDED/);
  assert.match(recording, /INSUFFICIENT_STORAGE/);
  assert.match(recording, /MessageDigest\.getInstance\("SHA-256"\)/);
  assert.match(recording, /MediaMetadataRetriever/);
  assert.match(recording, /MP4_RESOLUTION_MISMATCH/);
  assert.match(recording, /RECORDING_CLEANUP_FAILED/);
  assert.match(recording, /deleteRecursively/);
  assert.match(foregroundService, /startForeground/);
  assert.match(manifest, /foregroundServiceType="dataSync"/);
  assert.match(manifest, /FOREGROUND_SERVICE_DATA_SYNC/);
  assert.match(manifest, /POST_NOTIFICATIONS/);
});

test('Lifebox ZIP MP4ü yeniden kodlamadan STORED olarak paketler', async () => {
  const files = await source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/FileOperations.kt');

  assert.match(files, /ZipEntry\.STORED/);
  assert.match(files, /Deflater\.NO_COMPRESSION/);
  assert.match(files, /sourceSha256/);
  assert.match(files, /SOURCE_SHA256_MISMATCH/);
  assert.match(files, /verifyStoredArchive/);
  assert.match(files, /ARCHIVE_SHA256_MISMATCH/);
  assert.match(files, /FileProvider\.getUriForFile/);
  assert.match(files, /lifebox/i);
});

test('native upload dosyayı akış halinde yollar, cookie ve idempotency anahtarını korur', async () => {
  const [network, module] = await Promise.all([
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/NetworkOperations.kt'),
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/TrafikYzFinalModule.kt'),
  ]);

  assert.match(network, /ProgressRequestBody/);
  assert.match(network, /Idempotency-Key/);
  assert.match(network, /CookieManager/);
  assert.match(network, /response\.first != 202/);
  assert.match(network, /64 \* 1024/);
  assert.doesNotMatch(network, /readBytes\(/);
  assert.match(module, /executeForeground[\s\S]*network\.upload/);
  assert.match(module, /Video backend'e aktarılıyor/);
});

test('prototip yalnız native medya adımlarını gerçeğe bağlar; canlı mod tüm servisi değiştirir', async () => {
  const [prototype, selector, runtime] = await Promise.all([
    source('../web/js/services/prototype-final-service.js'),
    source('../web/js/services/final-service.js'),
    source('../src/runtime-config.ts'),
  ]);

  assert.match(prototype, /startRecording: LiveFinalService\.startRecording/);
  assert.match(prototype, /prepareLifeboxArchive: LiveFinalService\.prepareLifeboxArchive/);
  assert.match(prototype, /cleanupRun: LiveFinalService\.cleanupRun/);
  assert.match(prototype, /prototypeQodResult === "failure"/);
  assert.match(selector, /config\.mode === "live"/);
  assert.match(selector, /config\.mode === "prototype"/);
  assert.match(runtime, /return __DEV__ \? 'mock' : 'prototype'/);
});

test('WebView native komutları çalıştırır ve Open Gateway dönüşünü uygulamaya taşır', async () => {
  const [screen, service, bridge] = await Promise.all([
    source('../src/screens/AppScreen.tsx'),
    source('../web/js/services/live-final-service.js'),
    source('../modules/trafik-yz-final/src/index.ts'),
  ]);

  assert.match(screen, /executeFinalNativeCommand/);
  assert.match(screen, /addFinalNativeProgressListener/);
  assert.match(screen, /trafikyz:\/\/auth\/callback/);
  assert.match(service, /NativeCommand\.HTTP_REQUEST/);
  assert.match(service, /authReturnUrl/);
  assert.match(bridge, /CLEANUP_RUN/);
});

test('GitHub iş akışı kurulum yapılabilir release APK üretir', async () => {
  const [workflow, buildScript, deviceScript] = await Promise.all([
    source('../.github/workflows/android-prototype.yml'),
    source('../scripts/build-android-release.mjs'),
    source('../scripts/device-rehearsal.mjs'),
  ]);

  assert.match(workflow, /npm run android:release/);
  assert.match(workflow, /actions\/upload-artifact@v4/);
  assert.match(workflow, /sha256sum/);
  assert.match(workflow, /qod_scenario/);
  assert.match(workflow, /android:release:qod-fallback/);
  assert.match(buildScript, /expo.*prebuild/s);
  assert.match(buildScript, /assembleRelease/);
  assert.match(buildScript, /trafik-yz-prototype-release\.apk/);
  assert.match(buildScript, /trafik-yz-prototype-qod-fallback-release\.apk/);
  assert.match(buildScript, /trafik-yz-final-signed-release\.apk|trafik-yz-\$\{configuredMode\}-signed-release\.apk/);
  assert.match(buildScript, /requiredSigningVariables/);
  assert.match(deviceScript, /adb.*devices/s);
  assert.match(deviceScript, /install.*-r/s);
  assert.match(deviceScript, /512 \* 1024 \* 1024/);
});
