import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { copyFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptsDir, '..');
const npmCommand = process.platform === 'win32' ? 'npm.cmd' : 'npm';
const npxCommand = process.platform === 'win32' ? 'npx.cmd' : 'npx';
const qodFallbackBuild = process.argv.includes('--qod-fallback');
const signedReleaseBuild = process.argv.includes('--signed');

if (qodFallbackBuild) {
  process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE = 'prototype';
  process.env.EXPO_PUBLIC_PROTOTYPE_QOD_RESULT = 'failure';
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
await run(npxCommand, ['expo', 'prebuild', '--platform', 'android', '--clean']);

const androidRoot = path.join(projectRoot, 'android');
const gradleCommand = process.platform === 'win32' ? 'gradlew.bat' : './gradlew';
await run(gradleCommand, ['assembleRelease'], androidRoot);

const sourceApk = path.join(androidRoot, 'app', 'build', 'outputs', 'apk', 'release', 'app-release.apk');
const outputDir = path.join(projectRoot, 'dist');
const configuredMode = process.env.EXPO_PUBLIC_TRAFIK_YZ_MODE?.trim().toLowerCase() === 'live'
  ? 'final'
  : 'prototype';
const outputFileName = qodFallbackBuild
  ? signedReleaseBuild
    ? 'trafik-yz-prototype-qod-fallback-signed-release.apk'
    : 'trafik-yz-prototype-qod-fallback-release.apk'
  : signedReleaseBuild
    ? `trafik-yz-${configuredMode}-signed-release.apk`
    : 'trafik-yz-prototype-release.apk';
const outputApk = path.join(outputDir, outputFileName);
await mkdir(outputDir, { recursive: true });
await copyFile(sourceApk, outputApk);

console.log(`\nAndroid APK hazır: ${outputApk}`);
