import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseEnv } from 'node:util';
import { isIP } from 'node:net';

const root = fileURLToPath(new URL('../', import.meta.url));
const placeholder = value => !value?.trim() || /REPLACE|YOUR_PROJECT|YOUR_/i.test(value);

async function loadEnv(filename, processEnv) {
  try {
    return { ...parseEnv(await readFile(filename, 'utf8')), ...processEnv };
  } catch (error) {
    if (error.code === 'ENOENT') return { ...processEnv };
    // Never echo a malformed configuration line, path, or secret value.
    throw new Error('Cannot read environment configuration. Check file syntax and permissions.');
  }
}

function publicKey(value) {
  if (placeholder(value)) return false;
  if (/^sb_publishable_[A-Za-z0-9_-]+$/.test(value)) return true;
  try {
    // Classification only. JWT authorization is always performed by Supabase/API.
    const parts = value.split('.');
    return parts.length === 3 && JSON.parse(Buffer.from(parts[1], 'base64url').toString()).role === 'anon';
  } catch { return false; }
}

function serverKey(value) {
  if (placeholder(value)) return false;
  if (/^sb_secret_[A-Za-z0-9_-]+$/.test(value)) return true;
  try {
    const parts = value.split('.');
    return parts.length === 3 && JSON.parse(Buffer.from(parts[1], 'base64url').toString()).role === 'service_role';
  } catch { return false; }
}

function httpUrl(value, allowLocal = true) {
  if (placeholder(value)) return false;
  try {
    const url = new URL(value);
    return !url.username && !url.password && !url.search && !url.hash &&
      (url.protocol === 'https:' || (allowLocal && url.protocol === 'http:' &&
        ['localhost', '127.0.0.1', '[::1]', 'ai', 'kong'].includes(url.hostname)));
  } catch { return false; }
}

function privateAIUrl(value) {
  if (placeholder(value) || !/^https?:\/\//i.test(value) || /[\u0000-\u0020\\?#]/.test(value)) return false;
  try {
    const url = new URL(value);
    const authority = value.split('://')[1]?.split('/')[0] ?? '';
    if (!['https:', 'http:'].includes(url.protocol) || authority.includes('@') ||
        url.username || url.password || (url.port && Number(url.port) < 1)) return false;
    if (url.protocol === 'https:') return true;
    // Validate literal addresses without DNS or accepting URL's numeric-host aliases.
    const raw = value.match(/^http:\/\/(\[[^\]]+\]|[^/:]+)(?::\d+)?(?:\/|$)/i)?.[1]?.toLowerCase();
    if (['localhost', 'ai'].includes(raw)) return true;
    const host = raw?.replace(/^\[|\]$/g, '');
    const private4 = parts => parts[0] === 127 || parts[0] === 10 ||
      (parts[0] === 172 && parts[1] >= 16 && parts[1] <= 31) || (parts[0] === 192 && parts[1] === 168);
    if (isIP(host ?? '') === 4) return private4(host.split('.').map(Number));
    if (isIP(host ?? '') === 6) {
      const normalized = url.hostname.replace(/^\[|\]$/g, '');
      if (normalized === '::1' || /^f[cd][0-9a-f]{2}:/i.test(normalized)) return true;
      const mapped = normalized.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/i);
      if (mapped) {
        const high = parseInt(mapped[1], 16), low = parseInt(mapped[2], 16);
        return private4([high >> 8, high & 255, low >> 8, low & 255]);
      }
    }
    return false;
  } catch { return false; }
}

export async function inspectEnvironment({ directory = root, processEnv = process.env } = {}) {
  const server = await loadEnv(path.join(directory, '.env'), processEnv);
  const web = await loadEnv(path.join(directory, 'apps/web/.env.local'), processEnv);
  const checks = [];
  const check = (component, name, ready, action) => checks.push({ component, name, ready: Boolean(ready), action });
  const secret = server.SUPABASE_SECRET_KEY ?? server.SUPABASE_SERVICE_ROLE_KEY;
  const supabase = server.SUPABASE_URL?.replace(/\/$/, '');
  check('web', 'public configuration', httpUrl(web.NEXT_PUBLIC_SUPABASE_URL) &&
    publicKey(web.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) && httpUrl(web.NEXT_PUBLIC_API_BASE_URL) &&
    httpUrl(web.NEXT_PUBLIC_APP_URL), 'Configure the four public values in apps/web/.env.local; use a publishable or legacy anon key.');
  const unexpected = Object.entries(web).some(([name, value]) => name.startsWith('NEXT_PUBLIC_') &&
    (/SECRET|SERVICE_ROLE|DATABASE|VLM_API_KEY|AI_SERVICE_TOKEN/.test(name) || serverKey(value)));
  check('web', 'server credentials excluded', !unexpected, 'Remove server credentials from NEXT_PUBLIC_ variables and rotate exposed credentials.');
  check('api/worker', 'PostgreSQL connection', !placeholder(server.DATABASE_URL) && (() => {
    try { return ['postgres:', 'postgresql:'].includes(new URL(server.DATABASE_URL).protocol); }
    catch { return false; }
  })(), 'Set DATABASE_URL using the intended Supabase database connection, not its REST endpoint.');
  check('api/worker/ai', 'Supabase server configuration', httpUrl(supabase) && serverKey(secret),
    'Set SUPABASE_URL and SUPABASE_SECRET_KEY (or legacy SUPABASE_SERVICE_ROLE_KEY) in server configuration.');
  check('api', 'project-bound JWT verification', httpUrl(supabase) &&
    server.SUPABASE_JWT_ISSUER === `${supabase}/auth/v1` &&
    server.SUPABASE_JWKS_URL === `${supabase}/auth/v1/.well-known/jwks.json`,
  'Set issuer/JWKS for the same Supabase project; enable ES256 or RS256 signing.');
  check('integration', 'matching Supabase projects', httpUrl(supabase) &&
    supabase === web.NEXT_PUBLIC_SUPABASE_URL?.replace(/\/$/, ''), 'Use the same intended Supabase project in web and server configuration.');
  check('api/worker/ai', 'private AI connection', privateAIUrl(server.AI_SERVICE_URL) &&
    !placeholder(server.AI_SERVICE_TOKEN) && server.AI_SERVICE_TOKEN.length >= 32,
  'Configure a private AI_SERVICE_URL and a shared random AI_SERVICE_TOKEN of at least 32 characters.');
  let appOrigin;
  try { appOrigin = new URL(web.NEXT_PUBLIC_APP_URL).origin; } catch { /* Report missing configuration below. */ }
  const origins = (server.CORS_ORIGINS || 'http://localhost:3000').split(',').map(value => value.trim());
  check('integration', 'browser origin allowed', appOrigin && !origins.includes('*') && origins.includes(appOrigin),
    'Set CORS_ORIGINS to exact browser origins, including the configured app origin.');
  const revision = server.EMBEDDING_MODEL_REVISION;
  let modelExists = false;
  if (server.EMBEDDING_MODEL_PATH && /^[a-f0-9]{40}$/.test(revision || '') &&
      path.basename(server.EMBEDDING_MODEL_PATH.replace(/[\\/]+$/, '')) === revision) {
    try { modelExists = (await stat(server.EMBEDDING_MODEL_PATH)).isDirectory(); } catch { /* No path is printed. */ }
  }
  check('ai', 'pinned local embedding snapshot', modelExists && server.EMBEDDING_DEVICE === 'cuda',
    'Provision Linux CUDA, the locked GPU profile and a reviewed local Qwen snapshot ending in its exact 40-hex revision. Container paths must be checked inside that container.');
  check('ai', 'hosted vision provider', httpUrl(server.VLM_BASE_URL, false) &&
    !placeholder(server.VLM_API_KEY) && !placeholder(server.VLM_MODEL),
  'Set a reviewed image-capable VLM_BASE_URL, VLM_API_KEY and VLM_MODEL on the AI service.');
  return checks;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const checks = await inspectEnvironment();
    console.log('Local configuration inspection only. No credentials or configured values are printed.');
    for (const item of checks) {
      console.log(`${item.ready ? 'CONFIGURED' : 'MISSING/INVALID'} [${item.component}] ${item.name}`);
      if (!item.ready) console.log(`  ${item.action}`);
    }
    console.log('Live migrations, Auth, Storage, service connectivity, GPU inference and retrieval are separate unverified gates.');
    process.exitCode = checks.every(item => item.ready) ? 0 : 1;
  } catch {
    console.error('Environment inspection failed. Check file syntax and permissions; no configuration values were logged.');
    process.exitCode = 1;
  }
}
