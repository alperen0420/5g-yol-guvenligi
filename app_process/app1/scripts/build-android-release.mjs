import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { copyFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptsDir, '..');
const npmCommand = process.platform === 'win32' ? 'npm.cmd' : 'npm';
const qodFallbackBuild = process.argv.includes('--qod-fallback');
const prototypeReleaseBuild = process.argv.includes('--prototype') || qodFallbackBuild;
const signedReleaseBuild = process.argv.includes('--signed');

if (qodFallbackBuild) {
  process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE = 'prototype';
  process.env.EXPO_PUBLIC_PROTOTYPE_QOD_RESULT = 'failure';
} else if (prototypeReleaseBuild) {
  process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE = 'prototype';
} else if (process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE?.trim().toLowerCase() !== 'live') {
  throw new Error(
    'Final release yalnız EXPO_PUBLIC_TRAFIK_YZ_MODE=live açıkça verildiğinde üretilebilir.',
  );
}

const configuredMode = process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE === 'live' ? 'final' : 'prototype';

if (configuredMode === 'final') {
  const apiBase = process.env.EXPO_PUBLIC_API_BASE?.trim();
  if (!apiBase) throw new Error('Canlı APK için EXPO_PUBLIC_API_BASE zorunludur.');
  let parsedApiBase;
  try {
    parsedApiBase = new URL(apiBase);
  } catch (_error) {
    throw new Error('EXPO_PUBLIC_API_BASE mutlak bir http:// veya https:// adresi olmalıdır.');
  }
  if (!['http:', 'https:'].includes(parsedApiBase.protocol)) {
    throw new Error('EXPO_PUBLIC_API_BASE yalnız http:// veya https:// kullanabilir.');
  }
  if (['localhost', '127.0.0.1', '::1'].includes(parsedApiBase.hostname)) {
    throw new Error('Canlı API adresi Galaxy S25 tarafından erişilebilir olmalı; localhost kullanılamaz.');
  }
  if (!/\/api\/v1\/?$/.test(parsedApiBase.pathname)) {
    throw new Error('Canlı EXPO_PUBLIC_API_BASE adresi /api/v1 ile bitmelidir.');
  }
  const imageReference = process.env.EXPO_PUBLIC_DOCKER_IMAGE_NAME?.trim() || '';
  const configuredDigest = process.env.EXPO_PUBLIC_DOCKER_IMAGE_SHA256?.trim().toLowerCase() || '';
  const normalizedDigest = configuredDigest.startsWith('sha256:')
    ? configuredDigest
    : configuredDigest ? `sha256:${configuredDigest}` : '';
  if (!/^[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}$/i.test(imageReference)) {
    throw new Error(
      'Canlı APK için EXPO_PUBLIC_DOCKER_IMAGE_NAME latest/tag değil, name@sha256:<64-hex> biçiminde sabitlenmelidir.',
    );
  }
  if (!/^sha256:[a-f0-9]{64}$/.test(normalizedDigest)) {
    throw new Error('Canlı APK için EXPO_PUBLIC_DOCKER_IMAGE_SHA256 zorunludur.');
  }
  if (!imageReference.toLowerCase().endsWith(`@${normalizedDigest}`)) {
    throw new Error('Docker image referansı ile EXPO_PUBLIC_DOCKER_IMAGE_SHA256 birbiriyle eşleşmiyor.');
  }
  process.env.EXPO_PUBLIC_DOCKER_IMAGE_SHA256 = normalizedDigest;
  process.env.EXPO_PUBLIC_REQUIRE_CELLULAR ||= 'true';
  process.env.EXPO_PUBLIC_BLOCK_WIFI_DURING_NV ||= 'true';
  if (
    process.env.EXPO_PUBLIC_QOD_DURATION_SECONDS
    && Number(process.env.EXPO_PUBLIC_QOD_DURATION_SECONDS) !== 300
  ) {
    throw new Error('Canlı APK için QoD süresi tam 300 saniye olmalıdır.');
  }
  if (
    process.env.EXPO_PUBLIC_RECORDING_DURATION_SECONDS
    && Math.abs(Number(process.env.EXPO_PUBLIC_RECORDING_DURATION_SECONDS) - 113.92) > 0.001
  ) {
    throw new Error('Canlı APK için kayıt süresi tam 113,92 saniye olmalıdır.');
  }
  process.env.EXPO_PUBLIC_QOD_DURATION_SECONDS = '300';
  process.env.EXPO_PUBLIC_RECORDING_DURATION_SECONDS = '113.92';
}

if (signedReleaseBuild) {
  const requiredSigningVariables = [
    'TRAFIK_YZ_RELEASE_STORE_FILE',
    'TRAFIK_YZ_RELEASE_STORE_PASSWORD',
    'TRAFIK_YZ_RELEASE_KEY_ALIAS',
    'TRAFIK_YZ_RELEASE_KEY_PASSWORD',
  ];
  const missing = requiredSigningVariables.filter((name) => !process.env[name]?.trim());
  if (missing.length > 0) {
    throw new Error(`İmzalı APK için eksik ortam değişkenleri: ${missing.join(', ')}`);
  }
  const storeFile = path.resolve(projectRoot, process.env.TRAFIK_YZ_RELEASE_STORE_FILE);
  if (!existsSync(storeFile)) throw new Error(`Release keystore bulunamadı: ${storeFile}`);
  process.env.TRAFIK_YZ_RELEASE_STORE_FILE = storeFile;
}

function run(command, args, cwd = projectRoot) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd,
      env: { ...process.env, CI: '1' },
      stdio: 'inherit',
    });
    child.on('error', reject);
    child.on('exit', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${command} ${args.join(' ')} komutu ${code} koduyla durdu.`));
    });
  });
}

await run(npmCommand, ['run', 'check']);
await run(process.execPath, ['scripts/prebuild-android.mjs']);

const androidRoot = path.join(projectRoot, 'android');
const gradleCommand = process.platform === 'win32' ? 'gradlew.bat' : './gradlew';
await run(gradleCommand, ['assembleRelease'], androidRoot);

const sourceApk = path.join(androidRoot, 'app', 'build', 'outputs', 'apk', 'release', 'app-release.apk');
const outputDir = path.join(projectRoot, 'dist');
const outputFileName = qodFallbackBuild
  ? signedReleaseBuild
    ? 'trafik-yz-prototype-qod-fallback-signed-release.apk'
    : 'trafik-yz-prototype-qod-fallback-release.apk'
  : signedReleaseBuild
    ? `trafik-yz-${configuredMode}-signed-release.apk`
    : `trafik-yz-${configuredMode}-release.apk`;
const outputApk = path.join(outputDir, outputFileName);
await mkdir(outputDir, { recursive: true });
await copyFile(sourceApk, outputApk);

console.log(`\nAndroid APK hazır: ${outputApk}`);
