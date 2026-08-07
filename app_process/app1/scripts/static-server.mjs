import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import path from 'node:path';

const MIME_TYPES = new Map([
  ['.css', 'text/css; charset=utf-8'],
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.m3u8', 'application/vnd.apple.mpegurl'],
  ['.md', 'text/markdown; charset=utf-8'],
  ['.mp4', 'video/mp4'],
  ['.png', 'image/png'],
  ['.svg', 'image/svg+xml'],
  ['.webp', 'image/webp'],
  ['.woff2', 'font/woff2'],
]);

function sendText(response, statusCode, body, contentType = 'text/plain; charset=utf-8') {
  response.writeHead(statusCode, {
    'Cache-Control': 'no-store',
    'Content-Length': Buffer.byteLength(body),
    'Content-Type': contentType,
    'X-Content-Type-Options': 'nosniff',
  });
  response.end(body);
}

function resolveRequestPath(rootDir, requestPath) {
  let decodedPath;
  try {
    decodedPath = decodeURIComponent(requestPath);
  } catch {
    return null;
  }

  const target = path.resolve(rootDir, decodedPath.replace(/^\/+/, ''));
  if (target === rootDir || target.startsWith(`${rootDir}${path.sep}`)) return target;
  return null;
}

function parseRange(rangeHeader, size) {
  const match = /^bytes=(\d*)-(\d*)$/.exec(rangeHeader || '');
  if (!match) return null;

  const [, rawStart, rawEnd] = match;
  if (!rawStart && !rawEnd) return null;

  let start;
  let end;
  if (!rawStart) {
    const suffixLength = Number(rawEnd);
    if (!Number.isInteger(suffixLength) || suffixLength <= 0) return null;
    start = Math.max(0, size - suffixLength);
    end = size - 1;
  } else {
    start = Number(rawStart);
    end = rawEnd ? Number(rawEnd) : size - 1;
  }

  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || start >= size || end < start) {
    return null;
  }
  return { start, end: Math.min(end, size - 1) };
}

async function serveFile(request, response, targetPath) {
  let fileStat;
  try {
    fileStat = await stat(targetPath);
  } catch {
    sendText(response, 404, 'Dosya bulunamadı.');
    return;
  }

  if (!fileStat.isFile()) {
    sendText(response, 404, 'Dosya bulunamadı.');
    return;
  }

  const contentType = MIME_TYPES.get(path.extname(targetPath).toLowerCase()) || 'application/octet-stream';
  const commonHeaders = {
    'Accept-Ranges': 'bytes',
    'Access-Control-Allow-Origin': '*',
    'Cache-Control': 'no-store',
    'Content-Type': contentType,
    'X-Content-Type-Options': 'nosniff',
  };
  const requestedRange = request.headers.range;

  if (requestedRange) {
    const range = parseRange(requestedRange, fileStat.size);
    if (!range) {
      response.writeHead(416, { ...commonHeaders, 'Content-Range': `bytes */${fileStat.size}` });
      response.end();
      return;
    }

    response.writeHead(206, {
      ...commonHeaders,
      'Content-Length': range.end - range.start + 1,
      'Content-Range': `bytes ${range.start}-${range.end}/${fileStat.size}`,
    });
    if (request.method === 'HEAD') response.end();
    else createReadStream(targetPath, range).pipe(response);
    return;
  }

  response.writeHead(200, { ...commonHeaders, 'Content-Length': fileStat.size });
  if (request.method === 'HEAD') response.end();
  else createReadStream(targetPath).pipe(response);
}

export async function startStaticServer({ rootDir, port = 4173, host = '0.0.0.0' }) {
  const absoluteRoot = path.resolve(rootDir);
  const rootStat = await stat(absoluteRoot);
  if (!rootStat.isDirectory()) throw new Error(`Web kökü klasör değil: ${absoluteRoot}`);

  const server = createServer(async (request, response) => {
    if (!request.url || !['GET', 'HEAD'].includes(request.method || '')) {
      sendText(response, 405, 'Yalnızca GET ve HEAD desteklenir.');
      return;
    }

    const requestUrl = new URL(request.url, 'http://localhost');
    if (requestUrl.pathname === '/health') {
      sendText(response, 200, JSON.stringify({ ok: true }), 'application/json; charset=utf-8');
      return;
    }
    if (requestUrl.pathname === '/') {
      response.writeHead(302, { Location: '/home.html' });
      response.end();
      return;
    }

    const targetPath = resolveRequestPath(absoluteRoot, requestUrl.pathname);
    if (!targetPath) {
      sendText(response, 403, 'Geçersiz dosya yolu.');
      return;
    }
    await serveFile(request, response, targetPath);
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => {
      server.off('error', reject);
      resolve();
    });
  });

  const address = server.address();
  const resolvedPort = typeof address === 'object' && address ? address.port : port;
  return { server, port: resolvedPort, rootDir: absoluteRoot };
}
