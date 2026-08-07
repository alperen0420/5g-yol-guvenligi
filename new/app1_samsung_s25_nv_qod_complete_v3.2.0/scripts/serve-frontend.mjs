import { fileURLToPath } from 'node:url';
import path from 'node:path';

import { startStaticServer } from './static-server.mjs';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(scriptsDir, '..');
const port = Number(process.env.APP_PORT || 4173);

const { server } = await startStaticServer({
  rootDir: path.join(projectRoot, 'web'),
  port,
});

console.log(`Frontend hazır: http://localhost:${port}/home.html`);

function close() {
  server.close(() => process.exit(0));
}

process.on('SIGINT', close);
process.on('SIGTERM', close);
