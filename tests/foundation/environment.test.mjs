import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { inspectEnvironment } from '../../scripts/check-environment.mjs';

const jwt = role => `header.${Buffer.from(JSON.stringify({ role })).toString('base64url')}.signature`;

test('configuration inspection recognizes modern keys without treating configuration as live evidence', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'pixelrag-config-'));
  try {
    const revision = 'a'.repeat(40);
    const model = path.join(directory, revision);
    await mkdir(model);
    await mkdir(path.join(directory, 'apps/web'), { recursive: true });
    await writeFile(path.join(directory, '.env'), [
      'SUPABASE_URL=https://project.supabase.co', 'SUPABASE_SECRET_KEY=sb_secret_private',
      'DATABASE_URL=postgresql://postgres:private@localhost/postgres',
      'SUPABASE_JWT_ISSUER=https://project.supabase.co/auth/v1',
      'SUPABASE_JWKS_URL=https://project.supabase.co/auth/v1/.well-known/jwks.json',
      'AI_SERVICE_URL=http://127.0.0.1:8001', `AI_SERVICE_TOKEN=${'private'.repeat(8)}`,
      'CORS_ORIGINS=http://localhost:3000', `EMBEDDING_MODEL_REVISION=${revision}`,
      `EMBEDDING_MODEL_PATH=${model.replaceAll('\\', '/')}`, 'EMBEDDING_DEVICE=cuda',
      'VLM_BASE_URL=https://provider.example/v1', 'VLM_API_KEY=private-provider', 'VLM_MODEL=vision',
    ].join('\n'));
    await writeFile(path.join(directory, 'apps/web/.env.local'), [
      'NEXT_PUBLIC_SUPABASE_URL=https://project.supabase.co',
      'NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=sb_publishable_public',
      'NEXT_PUBLIC_API_BASE_URL=http://localhost:8000', 'NEXT_PUBLIC_APP_URL=http://localhost:3000',
    ].join('\n'));
    const checks = await inspectEnvironment({ directory, processEnv: {} });
    assert.ok(checks.every(item => item.ready));
    assert.doesNotMatch(JSON.stringify(checks), /sb_secret_private|private-provider|postgres:private/);
    const invalid = await inspectEnvironment({ directory, processEnv: {
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: jwt('service_role'),
      SUPABASE_JWKS_URL: 'https://other.supabase.co/auth/v1/.well-known/jwks.json',
      CORS_ORIGINS: '*',
    } });
    for (const name of ['public configuration', 'server credentials excluded', 'project-bound JWT verification', 'browser origin allowed']) {
      assert.equal(invalid.find(item => item.name === name).ready, false);
    }
    const legacy = await inspectEnvironment({ directory, processEnv: {
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: jwt('anon'), SUPABASE_SECRET_KEY: jwt('service_role'),
    } });
    assert.ok(legacy.every(item => item.ready));
    const malformed = await inspectEnvironment({ directory, processEnv: {
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: 'sb_publishable_', SUPABASE_SECRET_KEY: '',
    } });
    assert.equal(malformed.find(item => item.name === 'public configuration').ready, false);
    assert.equal(malformed.find(item => item.name === 'Supabase server configuration').ready, false);
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test('absent credentials and secret public variables fail without leaking values', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'pixelrag-config-'));
  try {
    const checks = await inspectEnvironment({ directory, processEnv: { NEXT_PUBLIC_MISNAMED: 'sb_secret_do-not-log' } });
    assert.ok(checks.some(item => !item.ready));
    assert.equal(checks.find(item => item.name === 'server credentials excluded').ready, false);
    assert.doesNotMatch(JSON.stringify(checks), /do-not-log/);
    const cli = spawnSync(process.execPath, [fileURLToPath(new URL('../../scripts/check-environment.mjs', import.meta.url))], {
      env: { ...process.env, NEXT_PUBLIC_MISNAMED: 'sb_secret_do-not-log' }, encoding: 'utf8',
    });
    assert.equal(cli.status, 1);
    assert.doesNotMatch(cli.stdout + cli.stderr, /sb_secret_do-not-log/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});
