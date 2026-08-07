import { createHash } from 'node:crypto';
import { createReadStream, existsSync } from 'node:fs';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const projectRoot = fileURLToPath(new URL('..', import.meta.url));
const checkOnly = process.argv.includes('--check-only');
const requireS25 = process.argv.includes('--require-s25');
const qualification = process.argv.includes('--qualification');
const apkArgument = process.argv.slice(2).find((value) => !value.startsWith('--'));
const apkPath = path.resolve(projectRoot, apkArgument || 'dist/trafik-yz-final-release.apk');
const adb = process.env.ADB_PATH?.trim() || 'adb';

if (checkOnly && qualification) {
  throw new Error('--qualification gerçek APK kurulumu gerektirir; --check-only ile birlikte kullanılamaz.');
}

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

function validateQualificationEntry(entry) {
  if (entry.status !== 'READY') throw new Error(`Kayıt başarısız: ${entry.code || entry.message || 'bilinmeyen hata'}`);
  const duration = Number(entry.durationSeconds);
  if (!(duration >= 113.92 * 0.95 && duration <= 115.42)) {
    throw new Error(`MP4 süresi 113,92 sn hedefiyle eşleşmiyor: ${duration || '?'} sn`);
  }
  const resolution = `${Number(entry.outputWidth)}x${Number(entry.outputHeight)}`;
  if (!['1920x1080', '426x240'].includes(resolution)) {
    throw new Error(`MP4 çözünürlüğü final varyantlarından biri değil: ${resolution}`);
  }
  if (entry.completedWithinDeadline !== true || Number(entry.elapsedSeconds) > 300) {
    throw new Error(`Kayıt 300 sn cihaz sınırını aştı: ${entry.elapsedSeconds || '?'} sn`);
  }
  if (entry.audioPresent !== true || Number(entry.audioVideoDurationDeltaSeconds) > 0.5) {
    throw new Error(`Ses/video doğrulaması başarısız: A/V Δ=${entry.audioVideoDurationDeltaSeconds ?? '?'} sn`);
  }
}

function collectQualificationRuns(serial) {
  return new Promise((resolve, reject) => {
    const records = new Map();
    const process = spawn(adb, [
      '-s', serial, 'logcat', '-v', 'raw',
      'TrafikYzQualification:I', '*:S',
    ], { stdio: ['ignore', 'pipe', 'pipe'] });
    const timeout = setTimeout(() => {
      process.kill();
      reject(new Error('20 dakika içinde üç başarılı fiziksel HLS kaydı tamamlanmadı.'));
    }, 20 * 60 * 1000);

    let buffer = '';
    process.stdout.setEncoding('utf8');
    process.stdout.on('data', (chunk) => {
      buffer += chunk;
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() || '';
      for (const line of lines) {
        const jsonStart = line.indexOf('{');
        if (jsonStart < 0) continue;
        let entry;
        try { entry = JSON.parse(line.slice(jsonStart)); } catch { continue; }
        if (!entry.jobId || records.has(entry.jobId)) continue;
        try {
          validateQualificationEntry(entry);
        } catch (error) {
          clearTimeout(timeout);
          process.kill();
          reject(error);
          return;
        }
        records.set(entry.jobId, entry);
        console.log(
          `Fiziksel kayıt ${records.size}/3: ${entry.outputWidth}x${entry.outputHeight} · ${Number(entry.durationSeconds).toFixed(2)} sn · ${Number(entry.elapsedSeconds).toFixed(2)} sn cihaz süresi`,
        );
        if (records.size === 3) {
          clearTimeout(timeout);
          process.kill();
          const values = [...records.values()];
          if (!values.some((value) => value.observedInBackground === true)) {
            reject(new Error('Üç kaydın hiçbirinde uygulama arka plana alınmadı; en az bir provayı arka planda tamamlayın.'));
            return;
          }
          resolve(values);
          return;
        }
      }
    });
    process.on('error', (error) => {
      clearTimeout(timeout);
      reject(error);
    });
    process.stderr.setEncoding('utf8');
    process.stderr.on('data', (chunk) => {
      if (/device offline|unauthorized/i.test(chunk)) {
        clearTimeout(timeout);
        process.kill();
        reject(new Error(String(chunk).trim()));
      }
    });
  });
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

const manufacturer = adbRun(serial, ['shell', 'getprop', 'ro.product.manufacturer']);
const model = adbRun(serial, ['shell', 'getprop', 'ro.product.model']);
const androidRelease = adbRun(serial, ['shell', 'getprop', 'ro.build.version.release']);
const simState = adbRun(serial, ['shell', 'getprop', 'gsm.sim.state'], { allowFailure: true });
const mobileData = adbRun(serial, ['shell', 'settings', 'get', 'global', 'mobile_data'], { allowFailure: true });
const airplaneMode = adbRun(serial, ['shell', 'settings', 'get', 'global', 'airplane_mode_on'], { allowFailure: true });
const wifiEnabled = adbRun(serial, ['shell', 'settings', 'get', 'global', 'wifi_on'], { allowFailure: true });

if (requireS25) {
  if (manufacturer.toLowerCase() !== 'samsung' || !/^SM-S931/i.test(model)) {
    throw new Error(`Bağlı cihaz Galaxy S25 (SM-S931*) değil: ${manufacturer} ${model}`);
  }
  if (apiLevel < 35) {
    throw new Error(`Galaxy S25 Android API ${apiLevel} kullanıyor; final prova için API 35 veya daha yeni sistem gerekli.`);
  }
  if (!/(READY|LOADED)/i.test(simState)) {
    throw new Error(`Galaxy S25 üzerinde kullanıma hazır SIM bulunamadı (gsm.sim.state=${simState || '?'}).`);
  }
  if (airplaneMode === '1') throw new Error('Uçak modu açık. Final SIM/API provası için kapatın.');
  if (mobileData !== '1') throw new Error('Mobil veri kapalı. Varsayılan veri SIM’ini seçip mobil veriyi açın.');
}

const freeBytes = freeDataBytes(serial);
if (freeBytes > 0 && freeBytes < 512 * 1024 * 1024) {
  throw new Error(`Cihazda yalnız ${(freeBytes / 1024 / 1024).toFixed(0)} MiB boş alan var; prova için en az 512 MiB boşaltın.`);
}

console.log(`Cihaz hazır: ${manufacturer} ${model} · Android ${androidRelease} / API ${apiLevel} · boş alan ${(freeBytes / 1024 / 1024 / 1024).toFixed(2)} GiB`);
console.log(`SIM durumu: ${simState || '?'} · mobil veri: ${mobileData === '1' ? 'açık' : 'kapalı/bilinmiyor'} · uçak modu: ${airplaneMode === '1' ? 'açık' : 'kapalı'}`);
if (wifiEnabled === '1') {
  console.warn('Uyarı: Wi-Fi açık. Uygulama canlı akışı hücresel ağa sabitler; final provasında yine de Wi-Fi ve VPN’i kapatın.');
}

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
  console.log('Android 13+ bildirim izni uygulama içinde, ilk kayıt öncesinde istenecek.');
}
if (qualification) adbRun(serial, ['logcat', '-c']);
adbRun(serial, ['shell', 'am', 'force-stop', 'com.trafikyz.mobile']);
adbRun(serial, ['shell', 'monkey', '-p', 'com.trafikyz.mobile', '-c', 'android.intent.category.LAUNCHER', '1']);

const installedPath = adbRun(serial, ['shell', 'pm', 'path', 'com.trafikyz.mobile']);
const pid = adbRun(serial, ['shell', 'pidof', 'com.trafikyz.mobile'], { allowFailure: true });
if (!installedPath.startsWith('package:')) throw new Error('APK kurulduktan sonra paket doğrulanamadı.');

console.log(`Kurulum doğrulandı: ${installedPath}`);
console.log(pid ? `Uygulama çalışıyor · PID ${pid}` : 'Uygulama açma komutu gönderildi; ekranı cihazdan doğrulayın.');
if (qualification) {
  console.log('\nQualification başladı: akışı üç kez tamamlayın; kayıtlardan en az birinde uygulamayı arka plana alın.');
  await collectQualificationRuns(serial);
  console.log('Qualification geçti: 3/3 kayıt, çözünürlük, süre, A/V senkronu, 300 sn sınırı ve arka plan devamı doğrulandı.');
}
console.log('\nŞimdi docs/FINAL_CANLI_DEMO_PROVASI.md içindeki Mobil-only prova sırasını uygulayın.');
