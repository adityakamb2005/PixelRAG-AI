import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import YAML from 'yaml';

const read = relative => readFile(new URL(`../../${relative}`, import.meta.url), 'utf8');
test('Compose credentials are scoped to each process and retain legacy key fallback', async () => {
  const compose = YAML.parse(await read('infrastructure/docker/compose.yaml'));
  for (const service of Object.values(compose.services)) assert.equal(service.env_file, undefined);
  const ai = compose.services.ai.environment;
  assert.equal(ai.DATABASE_URL, undefined);
  assert.ok(!Object.keys(ai).some(name => name.startsWith('NEXT_PUBLIC_') || name.includes('JWT')));
  assert.ok(ai.VLM_API_KEY && ai.AI_SERVICE_TOKEN && ai.SUPABASE_SECRET_KEY);
  assert.match(ai.SUPABASE_SECRET_KEY, /SUPABASE_SECRET_KEY:-\$\{SUPABASE_SERVICE_ROLE_KEY:-/);
  for (const name of ['api', 'worker']) {
    const env = compose.services[name].environment;
    assert.ok(env.DATABASE_URL && env.SUPABASE_JWKS_URL && env.AI_SERVICE_TOKEN);
    assert.ok(!Object.keys(env).some(key => key.startsWith('VLM_') || key === 'HF_TOKEN' || key.startsWith('NEXT_PUBLIC_')));
    assert.equal(env.AI_SERVICE_URL, 'http://ai:8001');
    assert.equal(env.SUPABASE_SECRET_KEY, ai.SUPABASE_SECRET_KEY);
  }
  // New AI environment options must be deliberately forwarded, never silently lost.
  const config = await read('services/ai/src/pixelrag_ai/config.py');
  for (const match of config.matchAll(/os\.getenv\("([A-Z_]+)"/g)) {
    if (match[1] !== 'SUPABASE_SERVICE_ROLE_KEY') assert.ok(Object.hasOwn(ai, match[1]), match[1]);
  }
});

test('deployment isolates AI and worker ingress, limits resources and drops privileges', async () => {
  const compose = YAML.parse(await read('infrastructure/docker/compose.yaml'));
  assert.equal(compose.services.ai.ports, undefined);
  assert.equal(compose.services.worker.ports, undefined);
  assert.deepEqual(compose.services.worker.profiles, ['processing']);
  assert.equal(compose.services.api.profiles, undefined);
  assert.equal(compose.services.ai.profiles, undefined);
  assert.ok(compose.services.api.ports.every(port => port.startsWith('127.0.0.1:')));
  for (const service of Object.values(compose.services)) {
    assert.equal(service.read_only, true);
    assert.ok(service.mem_limit);
    assert.ok(service.cap_drop.includes('ALL'));
    assert.ok(service.security_opt.includes('no-new-privileges:true'));
  }
  for (const name of ['api', 'ai']) {
    const dockerfile = await read(`infrastructure/docker/${name}.Dockerfile`);
    assert.match(dockerfile, /USER app/);
    assert.match(dockerfile, /uv sync --locked/);
    assert.doesNotMatch(dockerfile, /COPY\s+\.\s+\./);
  }
  const ignore = await read('.dockerignore');
  assert.match(ignore, /\*\*\/\.env/);
  assert.match(ignore, /\.local/);
  assert.match(ignore, /\*\*\/\*\.npz/);
  assert.match(ignore, /generation\.json/);
});

test('standalone cloud host exposes AI only through loopback and receives AI-only secrets', async () => {
  const compose = YAML.parse(await read('infrastructure/docker/compose.cloud-gpu.yaml'));
  assert.deepEqual(Object.keys(compose.services), ['ai']);
  const ai = compose.services.ai;
  assert.deepEqual(ai.ports, ['127.0.0.1:8001:8001']);
  assert.deepEqual(ai.deploy.resources.reservations.devices, [
    { driver: 'nvidia', count: 1, capabilities: ['gpu'] },
  ]);
  assert.match(ai.env_file[0], /PIXELRAG_AI_ENV_FILE:\?/);
  assert.equal(ai.read_only, true);
  assert.ok(ai.security_opt.includes('no-new-privileges:true'));
  assert.ok(ai.cap_drop.includes('ALL'));
  assert.ok(ai.mem_limit);
  assert.equal(ai.environment.HF_HUB_OFFLINE, '1');
  assert.equal(ai.environment.TRANSFORMERS_OFFLINE, '1');
  const snapshot = ai.volumes[0];
  assert.equal(snapshot.read_only, true);
  assert.equal(snapshot.bind.create_host_path, false);
  assert.equal(snapshot.target.split('/').at(-1), ai.environment.EMBEDDING_MODEL_REVISION);
  assert.match(ai.environment.EMBEDDING_MODEL_REVISION, /^[a-f0-9]{40}$/);
  const pin = JSON.parse(await read('services/ai/src/pixelrag_ai/model-pin.json'));
  assert.equal(ai.environment.EMBEDDING_MODEL_REVISION, pin.revision);
  const dockerfile = await read('infrastructure/docker/ai.Dockerfile');
  assert.match(dockerfile, /--require-hashes.*-r \/app\/requirements-gpu\.lock/);
  assert.match(dockerfile, /--build-constraints \/app\/requirements-build\.lock --require-build-hashes --no-deps/);
  const example = await read('infrastructure/docker/cloud/.env.example');
  const names = example.split(/\r?\n/).filter(line => line && !line.startsWith('#')).map(line => line.split('=')[0]);
  assert.ok(names.includes('AI_SERVICE_TOKEN'));
  assert.ok(names.includes('VLM_API_KEY'));
  assert.ok(!names.some(name => name === 'DATABASE_URL' || name.startsWith('NEXT_PUBLIC_') || name.includes('JWT')));
});

test('CUDA 13 compatibility build stays opt-in and uses only the Python 3.12 candidate', async () => {
  const dockerfile = await read('infrastructure/docker/ai.Dockerfile');
  const candidate = dockerfile.split('FROM service AS gpu-cu130-candidate')[1].split('FROM service AS gpu')[0];
  assert.match(candidate, /ARG PIXELRAG_CU130_LOCK=cu130-py312\.lock/);
  assert.match(candidate, /case "\$PIXELRAG_CU130_LOCK" in cu130-py312\.lock\|cu130-py312-requalification\.lock\)/);
  assert.match(candidate, /--require-hashes.*--torch-backend cu130.*-r "\/app\/\$PIXELRAG_CU130_LOCK"/);
  assert.match(candidate, /uv pip check/);
  assert.match(candidate, /USER app/);
  assert.doesNotMatch(candidate, /py313|requirements-gpu\.lock/);
  const cloud = YAML.parse(await read('infrastructure/docker/compose.cloud-gpu.yaml'));
  assert.equal(cloud.services.ai.build.target, 'gpu');
});

test('Linux functional suites and all Python advisory gates run independently', async () => {
  const workflow = YAML.parse(await read('.github/workflows/implementation.yml'));
  const functional = workflow.jobs.python;
  const advisory = workflow.jobs['python-advisories'];
  assert.equal(functional.strategy['fail-fast'], false);
  assert.ok(functional.steps.some(step => step.run === 'npm run test:runtime'));
  assert.ok(functional.steps.every(step => !step.run?.includes('audit-python-locks.py')));
  assert.equal(advisory.strategy['fail-fast'], false);
  const expectedScans = new Map([
    ['cpu', ''],
    ['incumbent-gpu', ' --incumbent-gpu'],
    ['cuda13-py312', ' --candidate-cu130'],
    ['cuda13-py313', ' --candidate-colab-cu130'],
    ['requalification', ' --requalification'],
  ]);
  assert.deepEqual(advisory.strategy.matrix.profile, [...expectedScans.keys()]);
  const command = 'uv run --no-project --python 3.12 python scripts/audit-python-locks.py';
  const scans = advisory.steps.filter(step => step.run?.startsWith(command));
  assert.deepEqual(scans.map(step => [step.if, step.run]), [...expectedScans].map(
    ([profile, flag]) => [`matrix.profile == '${profile}'`, command + flag],
  ));
  assert.ok(scans.every(step => step['continue-on-error'] === undefined));
});
