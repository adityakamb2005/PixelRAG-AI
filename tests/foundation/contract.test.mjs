import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import YAML from 'yaml';

const contract = YAML.parse(await readFile(new URL('../../contracts/openapi.yaml', import.meta.url), 'utf8'));
const verbs = new Set(['get', 'post', 'put', 'patch', 'delete', 'options', 'head']);
const operations = Object.entries(contract.paths).flatMap(([path, item]) =>
  Object.entries(item).filter(([verb]) => verbs.has(verb)).map(([verb, operation]) => ({ path, verb, operation, item })));

test('canonical contract is OpenAPI 3.1 with unique operation IDs', () => {
  assert.match(contract.openapi, /^3\.1\./);
  const ids = operations.map(({ operation }) => operation.operationId);
  assert.ok(ids.length > 10);
  assert.ok(ids.every(Boolean));
  assert.equal(new Set(ids).size, ids.length);
});

test('internal operations have explicit service security and public operations user security', () => {
  const schemes = contract.components.securitySchemes;
  const tokenSchemes = Object.entries(schemes).filter(([, scheme]) => scheme.type === 'http' && scheme.scheme === 'bearer').map(([name]) => name);
  assert.ok(tokenSchemes.length >= 1);
  const internal = operations.filter(({ path }) => path.startsWith('/internal/'));
  assert.ok(internal.length >= 3);
  for (const { path, operation, item } of operations) {
    if (/health|ready|live/.test(path)) continue;
    const security = operation.security ?? contract.security;
    assert.ok(security?.length, `${path} must require auth`);
    assert.ok(security.every(requirement => Object.keys(requirement).length > 0), `${path} cannot allow anonymous alternative`);
    if (path.startsWith('/internal/')) {
      assert.ok(operation.security, `${path} must override public security`);
      const names = security.flatMap(requirement => Object.keys(requirement));
      assert.ok(names.every(name => /internal|service/i.test(name)), `${path} requires service-specific security`);
      assert.ok(operation.servers?.length || item.servers?.length, `${path} must identify private AI server`);
    }
  }
});

test('public request schemas never accept caller-supplied ownership', () => {
  const resolve = schema => schema?.$ref ? contract.components.schemas[schema.$ref.split('/').at(-1)] : schema;
  for (const { path, operation } of operations.filter(({ path }) => !path.startsWith('/internal/'))) {
    for (const media of Object.values(operation.requestBody?.content ?? {})) {
      const schema = resolve(media.schema);
      assert.ok(!schema?.properties?.owner_id, `${path} must derive owner from JWT`);
    }
  }
});

test('document states, page numbers and citation bounds match MVP invariants', () => {
  const { Document, Job, Page, Citation, Message } = contract.components.schemas;
  assert.deepEqual(Document.properties.status.enum, ['upload_pending', 'queued', 'processing', 'ready', 'failed', 'deleting']);
  assert.deepEqual(Job.properties.kind.enum, ['ingest', 'delete']);
  assert.deepEqual(Job.properties.status.enum, ['queued', 'rendering', 'embedding', 'indexing', 'completed', 'failed']);
  for (const schema of [Page, Citation]) {
    assert.equal(schema.properties.page_number.minimum, 1);
    assert.equal(schema.properties.page_number.maximum, 100);
  }
  assert.ok(Citation.required.includes('page_id'));
  assert.ok(Citation.required.includes('index_version'));
  assert.equal(Citation.properties.rank.maximum, 10);
  assert.equal(Message.properties.citations.maxItems, 10);
});

test('uploads are asynchronous, answers synchronous, duplicate-sensitive POSTs require keys', () => {
  for (const id of ['uploadDocument', 'askQuestion']) {
    const { operation } = operations.find(({ operation }) => operation.operationId === id);
    assert.ok(operation.parameters.some(param => param.$ref?.endsWith('/IdempotencyKey')));
    assert.ok(operation.responses[id === 'uploadDocument' ? '202' : '201']);
  }
  const key = contract.components.parameters.IdempotencyKey;
  assert.equal(key.in, 'header');
  assert.equal(key.required, true);
  assert.equal(key.schema.format, 'uuid');
  assert.equal(contract.components.responses.SignedAsset.headers['Cache-Control'].schema.const, 'no-store');
});

test('evaluation manifest is a schema only and requires real handwritten input', async () => {
  const schema = JSON.parse(await readFile(new URL('../../evaluation/avl-manifest.schema.json', import.meta.url), 'utf8'));
  assert.equal(schema.properties.permission_confirmed.const, true);
  assert.equal(schema.properties.contains_handwriting.const, true);
  assert.ok(schema.required.includes('sha256'));
});
