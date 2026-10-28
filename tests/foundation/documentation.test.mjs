import assert from 'node:assert/strict';
import { readdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const root = fileURLToPath(new URL('../../', import.meta.url));
const ignored = new Set(['.git', 'node_modules', '.local', '.worktrees', '.venv', '.next', '.pytest_cache', '.ruff_cache', '__pycache__']);
async function markdownFiles(dir) {
  const entries = await readdir(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    if (ignored.has(entry.name)) continue;
    const target = path.join(dir, entry.name);
    if (entry.isDirectory()) files.push(...await markdownFiles(target));
    else if (entry.name.endsWith('.md')) files.push(target);
  }
  return files;
}

test('checked-in documentation has no broken relative Markdown file links', async () => {
  const broken = [];
  for (const file of await markdownFiles(root)) {
    const text = await readFile(file, 'utf8');
    for (const match of text.matchAll(/\[[^\]]*\]\(([^)]+)\)/g)) {
      const target = match[1].replace(/^<|>$/g, '').split('#')[0];
      if (!target || /^[a-z][a-z0-9+.-]*:/i.test(target)) continue;
      try { await stat(path.resolve(path.dirname(file), decodeURIComponent(target))); }
      catch { broken.push(`${path.relative(root, file)} -> ${target}`); }
    }
  }
  assert.deepEqual(broken, []);
});
