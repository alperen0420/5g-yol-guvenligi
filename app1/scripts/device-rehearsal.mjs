import { createHash } from 'node:crypto';
import { createReadStream, existsSync } from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const projectRoot = fileURLToPath(new URL('..', import.meta.url));
const checkOnly = process.argv.includes('--check-only');
const apkArgument = process.argv.slice(2).find((value) => !value.startsWith('--'));
const apkPath = path.resolve(projectRoot, apkArgument || 'dist/trafik-yz-prototype-release.apk');
const adb = process.env.ADB_PATH?.trim() || 'adb';

function adbRun(serial, args, { allowFailure = false } = {}) {
  const result = spawnSync(adb, ['-s', serial, ...args], { encoding: 'utf8' });
  if (result.error) {
    throw new Error(`adb çalıştırılamadı: ${result.error.message}`);
  }
  if (result.status !== 0 && !allowFailure) {
    throw new Error((result.stderr || result.stdout || `adb ${args.join(' ')} başarısız oldu.`).trim());
  }
  return String(result.stdout || '').trim();
}

function connectedDevices() {
  const result = spawnSync(adb, ['devices'], { encoding: 'utf8' });
  if (result.error) throw new Error('Android platform-tools bulunamadı. Android Studio SDK Platform-Tools kurup adb komutunu PATH içine ekleyin.');
  if (result.status !== 0) throw new Error((result.stderr || 'adb devices başarısız oldu.').trim());
  return String(result.stdout || '')
    .split(/\r?\n/)
    .slice(1)
    .map((line) => line.trim().split(/\s+/))
    .filter((parts) => parts.length >= 2 && parts[1] === 'device')
    .map(([serial]) => serial);
}

async function sha256(filePath) {
  const digest = createHash('sha256');
  for await (const chunk of createReadStream(filePath)) digest.update(chunk);
  return digest.digest('hex');
}

function freeDataBytes(serial) {
  const output = adbRun(serial, ['shell', 'df', '-k', '/data']);
  const rows = output.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const values = rows.at(-1)?.split(/\s+/) || [];
  const availableKiB = Number(values.at(-3));
  return Number.isFinite(availableKiB) ? availableKiB * 1024 : 0;
}

const devices = connectedDevices();
const requestedSerial = process.env.ANDROID_SERIAL?.trim();
const serial = requestedSerial || (devices.length === 1 ? devices[0] : null);
if (!serial || !devices.includes(serial)) {
  throw new Error(
    devices.length === 0
      ? 'USB hata ayıklaması açık, izin verilmiş bir Android cihaz bulunamadı.'
      : `Birden fazla cihaz bağlı (${devices.join(', ')}). ANDROID_SERIAL ile hedef cihazı seçin.`,
  );
}

const apiLevel = Number(adbRun(serial, ['shell', 'getprop', 'ro.build.version.sdk']));
if (!Number.isFinite(apiLevel) || apiLevel < 24) throw new Error(`Android API ${apiLevel || '?'} desteklenmiyor; en az API 24 gerekli.`);

const freeBytes = freeDataBytes(serial);
if (freeBytes > 0 && freeBytes < 512 * 1024 * 1024) {
  throw new Error(`Cihazda yalnız ${(freeBytes / 1024 / 1024).toFixed(0)} MiB boş alan var; prova için en az 512 MiB boşaltın.`);
}

console.log(`Cihaz hazır: ${serial} · Android API ${apiLevel} · boş alan ${(freeBytes / 1024 / 1024 / 1024).toFixed(2)} GiB`);

if (checkOnly) process.exit(0);
if (!existsSync(apkPath)) throw new Error(`APK bulunamadı: ${apkPath}\nÖnce npm run android:release çalıştırın veya APK yolunu argüman olarak verin.`);

console.log(`APK SHA-256: ${await sha256(apkPath)}`);
try {
  console.log(adbRun(serial, ['install', '-r', apkPath]));
} catch (error) {
  if (String(error.message).includes('INSTALL_FAILED_UPDATE_INCOMPATIBLE')) {
    throw new Error(
      'Cihazda farklı anahtarla imzalanmış com.trafikyz.mobile kurulu. Verileri silmeyi kabul ediyorsanız önce adb uninstall com.trafikyz.mobile çalıştırıp kurulumu yineleyin.',
    );
  }
  throw error;
}
if (apiLevel >= 33) {
  adbRun(
    serial,
    ['shell', 'pm', 'grant', 'com.trafikyz.mobile', 'android.permission.POST_NOTIFICATIONS'],
    { allowFailure: true },
  );
}
adbRun(serial, ['shell', 'am', 'force-stop', 'com.trafikyz.mobile']);
adbRun(serial, ['shell', 'monkey', '-p', 'com.trafikyz.mobile', '-c', 'android.intent.category.LAUNCHER', '1']);

const installedPath = adbRun(serial, ['shell', 'pm', 'path', 'com.trafikyz.mobile']);
const pid = adbRun(serial, ['shell', 'pidof', 'com.trafikyz.mobile'], { allowFailure: true });
if (!installedPath.startsWith('package:')) throw new Error('APK kurulduktan sonra paket doğrulanamadı.');

console.log(`Kurulum doğrulandı: ${installedPath}`);
console.log(pid ? `Uygulama çalışıyor · PID ${pid}` : 'Uygulama açma komutu gönderildi; ekranı cihazdan doğrulayın.');
console.log('\nŞimdi docs/FINAL_CANLI_DEMO_PROVASI.md içindeki Mobil-only prova sırasını uygulayın.');
