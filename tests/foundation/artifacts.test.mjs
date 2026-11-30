import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';
import { privateArtifact, checkTracked } from '../../scripts/check-private-artifacts.mjs';

test('private evidence and weights cannot become tracked source; public fixtures remain supported', () => {
  for (const file of ['.local/evaluation/report.json', '.worktrees/cache.bin', 'notes.PDF', 'page-vectors.npz',
    'model.safetensors', 'pytorch_model-00001.bin', 'backup/index.faiss', 'generation (2).json',
    'retrieval.json', 'evaluation.json', 'retrieval (2).json', 'generation (copy).json',
    'weights.pt', 'vectors.npy', 'backup/database.sql', 'backup/restore.gpg',
    'pixelrag-complete-gpu-input.zip', 'pixelrag-complete-gpu-results-pixelrag-gpu-run.zip'])
    assert.equal(privateArtifact(file), true, file);
  for (const file of ['tests/fixtures/render.pdf', 'tests/fixtures/generation.json', 'notebooks/vlm-model-pin.json',
    'evaluation/avl-manifest.schema.json', 'apps/web/public/logo.svg', 'notebooks/pixelrag_colab_vlm.ipynb'])
    assert.equal(privateArtifact(file), false, file);
});

test('forced staging of an ignored report is caught without reading or logging its contents', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'pixelrag-artifact-'));
  try {
    for (const args of [['init', '--quiet'], ['config', 'user.name', 'Fixture'], ['config', 'user.email', 'fixture@example.invalid']])
      assert.equal(spawnSync('git', args, { cwd: directory }).status, 0);
    await writeFile(path.join(directory, '.gitignore'), 'generation.json\n');
    await writeFile(path.join(directory, 'generation.json'), 'PRIVATE fixture content; never a model result');
    assert.equal(spawnSync('git', ['add', '--force', '--', 'generation.json'], { cwd: directory }).status, 0);
    const result = checkTracked(directory);
    assert.deepEqual(result, { checked_files: 1, blocked_artifacts: 1 });
    assert.doesNotMatch(JSON.stringify(result), /PRIVATE|generation\.json/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});
