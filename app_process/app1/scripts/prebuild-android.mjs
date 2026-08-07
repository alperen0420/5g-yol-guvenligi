import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptsDir, '..');
const npxCommand = process.platform === 'win32' ? 'npx.cmd' : 'npx';

function run(command, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd: projectRoot,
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

await run(npxCommand, ['expo', 'prebuild', '--platform', 'android', '--clean']);

// Expo, yalnız Android istendiğinde dahi package.json'a ios komutunu ekleyebilir.
// Teslim sözleşmesi Android-only olduğundan üretilen bu komutu deterministik biçimde temizle.
const packagePath = path.join(projectRoot, 'package.json');
const packageJson = JSON.parse(await readFile(packagePath, 'utf8'));
delete packageJson.scripts?.ios;
await writeFile(packagePath, `${JSON.stringify(packageJson, null, 2)}\n`, 'utf8');
