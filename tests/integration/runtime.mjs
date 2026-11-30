// Local-only PostgreSQL wire bridge. Executes real Python repository/queue SQL;
// Supabase schemas, auth tokens, object storage and AI are explicit test doubles.
import { PGlite } from '@electric-sql/pglite';
import { PGLiteSocketServer } from '@electric-sql/pglite-socket';
import { readFile, readdir } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import YAML from 'yaml';

const root = fileURLToPath(new URL('../../', import.meta.url));
const contract = YAML.parse(await readFile(path.join(root, 'contracts/openapi.yaml'), 'utf8'));
const expectedOperations = Object.entries(contract.paths).filter(([route]) => !route.startsWith('/internal/')).flatMap(([route, item]) =>
  Object.entries(item).filter(([method]) => ['get', 'post', 'patch', 'delete', 'put'].includes(method)).map(([method, operation]) => ({ path: route, method, id: operation.operationId, success: Object.keys(operation.responses).filter(code => /^2\d\d$/.test(code)) })));
const db = await PGlite.create();
let server;
try {
  await db.exec(await readFile(new URL('./supabase-stubs.sql', import.meta.url), 'utf8'));
  for (const filename of (await readdir(path.join(root, 'infrastructure/migrations'))).filter(f => f.endsWith('.sql')).sort())
    await db.exec(await readFile(path.join(root, 'infrastructure/migrations', filename), 'utf8'));
  server = new PGLiteSocketServer({ db, host: '127.0.0.1', port: 0, maxConnections: 1 });
  await server.start();
  const python = path.join(root, 'services/api/.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const code = await new Promise((resolve, reject) => {
    const child = spawn(python, ['-m', 'pytest', '../../tests/integration/test_runtime.py', '-vv', '--asyncio-mode=auto',
      '-o', 'asyncio_default_fixture_loop_scope=module', '-o', 'asyncio_default_test_loop_scope=module',
      ...(process.argv[2] ? ['-k', process.argv[2]] : [])], {
      cwd: path.join(root, 'services/api'), stdio: 'inherit',
      env: { ...process.env, PIXELRAG_RUNTIME_DATABASE_URL: `postgresql://postgres@${server.getServerConn()}/postgres`, PIXELRAG_EXPECTED_PUBLIC_OPERATIONS: JSON.stringify(expectedOperations) },
    });
    const timer = setTimeout(() => { child.kill(); reject(new Error('SQL runtime suite exceeded 120 seconds.')); }, 120000);
    child.on('error', error => { clearTimeout(timer); reject(error); });
    child.on('exit', code => { clearTimeout(timer); resolve(code); });
  });
  process.exitCode = code ?? 1;
} finally {
  if (server) await server.stop();
  await db.close();
}
