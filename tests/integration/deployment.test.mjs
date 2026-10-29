import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import YAML from 'yaml';

const read = relative => readFile(new URL(`../../${relative}`, import.meta.url), 'utf8');
test('deployment isolates AI and worker ingress, limits resources and drops privileges', async () => {
  const compose = YAML.parse(await read('infrastructure/docker/compose.yaml'));
  assert.equal(compose.services.ai.ports, undefined);
  assert.equal(compose.services.worker.ports, undefined);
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
