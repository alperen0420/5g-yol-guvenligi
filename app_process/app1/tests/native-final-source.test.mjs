import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const require = createRequire(import.meta.url);

async function source(path) {
  return readFile(new URL(path, import.meta.url), 'utf8');
}

async function sourceFirst(paths) {
  let lastError;
  for (const path of paths) {
    try {
      return await source(path);
    } catch (error) {
      lastError = error;
    }
  }
  throw lastError;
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
  assert.match(plugin, /usesCleartextTraffic'\] = 'false'/);
  assert.match(plugin, /trafik_yz_network_security_config/);
  assert.match(plugin, /cleartextTrafficPermitted="false"/);
  assert.match(plugin, /EXPO_PUBLIC_API_BASE/);
  assert.match(plugin, /TRAFIK_YZ_RELEASE_STORE_FILE/);
  assert.match(plugin, /trafikYzHasReleaseSigning \? signingConfigs\.release : signingConfigs\.debug/);
  assert.equal(JSON.parse(appConfig).expo.android.package, 'com.trafikyz.mobile');
  assert.equal(JSON.parse(appConfig).expo.ios, undefined);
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

test('Android native modülü tam HLS varyantını 113,92 saniyeye kırpar ve doğrulanmış MP4 olarak dışa aktarır', async () => {
  const [recording, foregroundService, manifest] = await Promise.all([
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/HlsRecordingManager.kt'),
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/RecordingForegroundService.kt'),
    source('../modules/trafik-yz-final/android/src/main/AndroidManifest.xml'),
  ]);

  assert.match(recording, /MimeTypes\.APPLICATION_M3U8/);
  assert.match(recording, /Transformer\.Builder/);
  assert.match(recording, /variant\.width == targetWidth && variant\.height == targetHeight/);
  assert.match(recording, /"240p" -> 426 to 240/);
  assert.match(recording, /"1080p" -> 1920 to 1080/);
  assert.match(recording, /HLS_TARGET_VARIANT_MISSING/);
  assert.match(recording, /HLS_VARIANT_URL_MISMATCH/);
  assert.match(recording, /ClippingConfiguration/);
  assert.match(recording, /MP4_DURATION_MISMATCH/);
  assert.doesNotMatch(recording, /normalizedHeight/);
  assert.match(recording, /RECORDING_DEADLINE_EXCEEDED/);
  assert.match(recording, /INSUFFICIENT_STORAGE/);
  assert.match(recording, /MessageDigest\.getInstance\("SHA-256"\)/);
  assert.match(recording, /MediaMetadataRetriever/);
  assert.match(recording, /MP4_RESOLUTION_MISMATCH/);
  assert.match(recording, /MP4_AUDIO_MISSING/);
  assert.match(recording, /MP4_AV_SYNC_MISMATCH/);
  assert.match(recording, /MediaExtractor/);
  assert.match(recording, /observedInBackground/);
  assert.match(recording, /TrafikYzQualification/);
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

test('native upload dosyayı akış halinde yollar, Bearer/cookie ve idempotency anahtarını korur', async () => {
  const [network, module] = await Promise.all([
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/NetworkOperations.kt'),
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/TrafikYzFinalModule.kt'),
  ]);

  assert.match(network, /ProgressRequestBody/);
  assert.match(network, /Idempotency-Key/);
  assert.match(network, /CookieManager/);
  assert.match(network, /Authorization/);
  assert.match(network, /startsWith\("Bearer "\)/);
  assert.match(network, /response\.first != 202/);
  assert.match(network, /accepted/);
  assert.match(network, /PROCESSING/);
  assert.match(network, /64 \* 1024/);
  assert.doesNotMatch(network, /readBytes\(/);
  assert.match(module, /executeForeground[\s\S]*network\.upload/);
  assert.match(module, /Video backend'e aktarılıyor/);
});

test('canlı final akışı varsayılan veri SIMini ister ve Wi-Fi yerine hücresel ağa bağlanır', async () => {
  const [cellular, manifest, module, service, bridge, runtime] = await Promise.all([
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/CellularNetworkManager.kt'),
    source('../modules/trafik-yz-final/android/src/main/AndroidManifest.xml'),
    source('../modules/trafik-yz-final/android/src/main/java/expo/modules/trafikyzfinal/TrafikYzFinalModule.kt'),
    source('../web/js/services/live-final-service.js'),
    source('../web/js/native/final-native-bridge.js'),
    source('../src/runtime-config.ts'),
  ]);

  assert.match(cellular, /TRANSPORT_CELLULAR/);
  assert.match(cellular, /NET_CAPABILITY_INTERNET/);
  assert.match(cellular, /NET_CAPABILITY_VALIDATED/);
  assert.match(cellular, /onCapabilitiesChanged/);
  assert.match(cellular, /requestNetwork/);
  assert.match(cellular, /bindProcessToNetwork/);
  assert.match(cellular, /network\.socketFactory/);
  assert.match(cellular, /network\.getAllByName/);
  assert.match(cellular, /CELLULAR_NETWORK_UNAVAILABLE/);
  assert.match(manifest, /ACCESS_NETWORK_STATE/);
  assert.match(manifest, /ACCESS_WIFI_STATE/);
  assert.match(manifest, /CHANGE_NETWORK_STATE/);
  assert.doesNotMatch(manifest, /READ_PHONE_NUMBERS|READ_PHONE_STATE/);
  assert.match(module, /acquireCellularNetwork/);
  assert.match(module, /releaseCellularNetwork/);
  assert.match(service, /ensureCellularRoute[\s\S]*postRedirect/);
  assert.match(service, /WIFI_MUST_BE_DISABLED/);
  assert.match(service, /GET_NETWORK_STATUS/);
  assert.match(service, /CELLULAR_INTERNET_NOT_VALIDATED/);
  assert.match(cellular, /wifiManager\.isWifiEnabled/);
  assert.match(service, /networkPolicy: networkPolicy\(\)/);
  assert.match(service, /RELEASE_CELLULAR_NETWORK/);
  assert.match(bridge, /ACQUIRE_CELLULAR_NETWORK/);
  assert.match(bridge, /RESOLVE_HLS_VARIANT/);
  assert.match(bridge, /REQUEST_NOTIFICATION_PERMISSION/);
  assert.match(service, /NOTIFICATION_PERMISSION_REQUIRED/);
  assert.match(runtime, /return mode === 'live'/);
});

test('Galaxy S25 edge-to-edge ekranı native insetler ve 48 dp dokunma hedefleriyle korunur', async () => {
  const [app, screen, appCss, finalCss, appConfig] = await Promise.all([
    source('../App.tsx'),
    source('../src/screens/AppScreen.tsx'),
    source('../web/app.css'),
    source('../web/final.css'),
    source('../app.json'),
  ]);
  const config = JSON.parse(appConfig);

  assert.match(app, /SafeAreaProvider/);
  assert.match(screen, /useSafeAreaInsets/);
  assert.match(screen, /--native-safe-/);
  assert.match(screen, /system-bars/);
  assert.match(appCss, /--safe-top/);
  assert.match(appCss, /100dvh/);
  assert.match(finalCss, /Galaxy S25/);
  assert.match(finalCss, /min-height: 48px/);
  assert.equal(config.expo.android.edgeToEdgeEnabled, true);
  assert.equal(config.expo.android.softwareKeyboardLayoutMode, 'resize');
  assert.equal(config.expo.android.allowBackup, false);
});

test('prototip yalnız native medya adımlarını gerçeğe bağlar; final release açıkça canlı mod ister', async () => {
  const [prototype, selector, runtime] = await Promise.all([
    source('../web/js/services/prototype-final-service.js'),
    source('../web/js/services/final-service.js'),
    source('../src/runtime-config.ts'),
  ]);

  assert.match(prototype, /startRecording: LiveFinalService\.startRecording/);
  assert.match(prototype, /prepareLifeboxArchive: LiveFinalService\.prepareLifeboxArchive/);
  assert.match(prototype, /cleanupRun: LiveFinalService\.cleanupRun/);
  assert.match(prototype, /resolveHlsVariant: LiveFinalService\.resolveHlsVariant/);
  assert.match(prototype, /prototypeQodResult === "failure"/);
  assert.match(selector, /config\.mode === "live"/);
  assert.match(selector, /config\.mode === "prototype"/);
  assert.match(runtime, /return __DEV__ \? 'mock' : 'live'/);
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
  assert.match(screen, /isInternalAppUrl\(event\.nativeEvent\.url\)/);
  assert.match(service, /NativeCommand\.HTTP_REQUEST/);
  assert.match(service, /authReturnUrl/);
  assert.match(service, /numberVerificationPrompt/);
  assert.match(service, /Authorization: authorization/);
  assert.match(service, /getInference[\s\S]*requireAuthorization: true/);
  assert.match(service, /getResult[\s\S]*requireAuthorization: true/);
  assert.match(bridge, /CLEANUP_RUN/);
});

test('GitHub iş akışı kurulum yapılabilir release APK üretir', async () => {
  const [workflow, buildScript, prebuildScript, deviceScript] = await Promise.all([
    sourceFirst([
      '../../.github/workflows/android-app.yml',
      '../../backend_patch/.github/workflows/android-app.yml',
    ]),
    source('../scripts/build-android-release.mjs'),
    source('../scripts/prebuild-android.mjs'),
    source('../scripts/device-rehearsal.mjs'),
  ]);

  assert.match(workflow, /branches:[\s\S]*feature\/app/);
  assert.match(workflow, /npm run android:release/);
  assert.match(workflow, /EXPO_PUBLIC_TRAFIK_YZ_MODE: live/);
  assert.match(workflow, /TRAFIK_YZ_DOCKER_IMAGE_SHA256/);
  assert.match(workflow, /actions\/upload-artifact@v4/);
  assert.match(workflow, /sha256sum/);
  assert.match(buildScript, /prebuild-android\.mjs/);
  assert.match(prebuildScript, /expo.*prebuild/s);
  assert.match(prebuildScript, /delete packageJson\.scripts\?\.ios/);
  assert.match(buildScript, /assembleRelease/);
  assert.match(buildScript, /trafik-yz-\$\{configuredMode\}-release\.apk/);
  assert.match(buildScript, /trafik-yz-prototype-qod-fallback-release\.apk/);
  assert.match(buildScript, /trafik-yz-final-signed-release\.apk|trafik-yz-\$\{configuredMode\}-signed-release\.apk/);
  assert.match(buildScript, /requiredSigningVariables/);
  assert.match(buildScript, /\/api\\\/v1/);
  assert.match(buildScript, /EXPO_PUBLIC_TRAFIK_YZ_MODE=live/);
  assert.match(buildScript, /QoD süresi tam 300 saniye/);
  assert.match(buildScript, /kayıt süresi tam 113,92 saniye/);
  assert.match(buildScript, /name@sha256/);
  assert.match(deviceScript, /adb.*devices/s);
  assert.match(deviceScript, /install.*-r/s);
  assert.match(deviceScript, /512 \* 1024 \* 1024/);
  assert.match(deviceScript, /SM-S931/);
  assert.match(deviceScript, /gsm\.sim\.state/);
  assert.match(deviceScript, /mobile_data/);
  assert.match(deviceScript, /collectQualificationRuns/);
  assert.match(deviceScript, /Üç kaydın hiçbirinde uygulama arka plana alınmadı/);
});

test('paket yalnız Android final uygulaması olduğunu açıkça uygular', async () => {
  const [packageJson, appConfig, moduleConfig] = await Promise.all([
    source('../package.json'),
    source('../app.json'),
    source('../modules/trafik-yz-final/expo-module.config.json'),
  ]);
  assert.equal(JSON.parse(packageJson).scripts.ios, undefined);
  assert.equal(JSON.parse(appConfig).expo.ios, undefined);
  assert.deepEqual(JSON.parse(moduleConfig).platforms, ['android']);
});
