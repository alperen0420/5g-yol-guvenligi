import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import os from 'node:os';
import path from 'node:path';

import { startStaticServer } from './static-server.mjs';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptsDir, '..');
const appPort = Number(process.env.APP_PORT || 4173);

function lanAddresses() {
  try {
    return Object.values(os.networkInterfaces())
      .flatMap((entries) => entries || [])
      .filter((entry) => entry.family === 'IPv4' && !entry.internal)
      .map((entry) => entry.address);
  } catch {
    return [];
  }
}

let staticServer;
try {
  const started = await startStaticServer({
    rootDir: path.join(projectRoot, 'web'),
    port: appPort,
  });
  staticServer = started.server;
} catch (error) {
  console.error(`\nFrontend sunucusu başlatılamadı: ${error.message}`);
  console.error(`${appPort} portunu kullanan başka bir program varsa kapatıp yeniden dene.\n`);
  process.exit(1);
}

console.log('\nTrafik YZ hazırlanıyor.');
console.log(`Yerel uygulama: http://localhost:${appPort}/home.html`);
for (const address of lanAddresses()) {
  console.log(`Yerel ağ: http://${address}:${appPort}/home.html`);
}
console.log('Metro geliştirme bağlantısı birazdan terminalde görünecek.\n');

// `npx.cmd` cannot be spawned directly on some Windows/Node combinations
// (notably Node 24, where it may fail with EINVAL). Run the local Metro CLI with
// the current Node executable instead; this is shell-independent on every OS.
const metroCli = path.join(projectRoot, 'node_modules', 'expo', 'bin', 'cli');
const metroProcess = spawn(process.execPath, [metroCli, 'start', '--lan'], {
  cwd: projectRoot,
  env: {
    ...process.env,
    EXPO_PUBLIC_APP_PORT: String(appPort),
  },
  stdio: 'inherit',
});

let shuttingDown = false;
function shutdown(exitCode = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  if (!metroProcess.killed) metroProcess.kill('SIGTERM');
  staticServer.close(() => process.exit(exitCode));
}

metroProcess.on('error', (error) => {
  console.error(`Metro başlatılamadı: ${error.message}`);
  shutdown(1);
});
metroProcess.on('exit', (code) => shutdown(code || 0));
process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));
