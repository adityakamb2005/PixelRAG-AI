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
