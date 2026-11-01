import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { inspectEnvironment } from '../../scripts/check-environment.mjs';

const jwt = role => `header.${Buffer.from(JSON.stringify({ role })).toString('base64url')}.signature`;

test('AI configuration inspection recognizes private network transports and rejects unsafe endpoints', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'pixelrag-private-ai-'));
  try {
    const allowed = ['http://ai:8001', 'http://localhost:8001', 'http://127.0.0.1:8001',
      'http://10.1.2.3:8001', 'http://172.16.1.2:8001', 'http://192.168.1.2:8001',
      'http://[::1]:8001', 'http://[fd12::1]:8001', 'http://[::ffff:192.168.1.2]:8001',
      'https://gpu.example.invalid/gateway/pixelrag/'];
    const denied = ['http://public.example.invalid:8001', 'http://8.8.8.8', 'http://169.254.169.254',
      'http://[fe80::1]', 'http://127.1', 'http://ai:0', 'https://name:fixture@gpu.example.invalid',
      'https://gpu.example.invalid?', 'https://gpu.example.invalid#', 'https:gpu.example.invalid', 'http://ai:8001/\n'];
    for (const [urls, ready] of [[allowed, true], [denied, false]]) {
      for (const AI_SERVICE_URL of urls) {
        const checks = await inspectEnvironment({ directory, processEnv: { AI_SERVICE_URL, AI_SERVICE_TOKEN: 'fixture-token'.repeat(4) } });
        assert.equal(checks.find(item => item.name === 'private AI connection').ready, ready, AI_SERVICE_URL);
        assert.doesNotMatch(JSON.stringify(checks), /fixture-token|name:fixture/);
      }
    }
  } finally { await rm(directory, { recursive: true, force: true }); }
});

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
