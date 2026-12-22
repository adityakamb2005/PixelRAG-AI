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
    'pixelrag-complete-gpu-input.zip', 'pixelrag-complete-gpu-results-pixelrag-gpu-run.zip',
    'scratch/pixelrag-document-a1234567-results.zip', 'pixelrag-document-followups-a1234567-results (2).zip',
    'pixelrag-document-evaluation-input.zip', 'pixelrag-document-held-out-input (copy).ZIP',
    'pixelrag-document-followups-input.zip', 'tests/fixtures/pixelrag-vlm-private.zip',
    'pixelrag-v3-crop-a1234_wr.zip', 'private-vlm-reports-7238b631-166e-4af0-acb0-639e5319aa3d.zip',
    'exports/candidate-4b-results.zip', 'exports/followups.zip', 'retrieval-results.zip',
    'exports/references.private.json', 'grounding-review.private (2).json', 'answers.json', 'rankings.json'])
    assert.equal(privateArtifact(file), true, file);
  for (const file of ['tests/fixtures/render.pdf', 'tests/fixtures/generation.json', 'notebooks/vlm-model-pin.json',
    'tests/fixtures/oracle.zip', 'tests/fixtures/answers.json', 'pixelrag-colab-retrieval-source.zip',
    'evaluation/avl-manifest.schema.json', 'apps/web/public/logo.svg', 'notebooks/pixelrag_colab_vlm.ipynb'])
    assert.equal(privateArtifact(file), false, file);
});

test('staged reports and renamed downloads are caught without reading or logging their contents', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'pixelrag-artifact-'));
  try {
    for (const args of [['init', '--quiet'], ['config', 'user.name', 'Fixture'], ['config', 'user.email', 'fixture@example.invalid']])
      assert.equal(spawnSync('git', args, { cwd: directory }).status, 0);
    await writeFile(path.join(directory, '.gitignore'), 'generation.json\n');
    await writeFile(path.join(directory, 'generation.json'), 'PRIVATE fixture content; never a model result');
    const download = 'pixelrag-document-a1234567-results (2).zip';
    await writeFile(path.join(directory, download), 'PRIVATE fixture content; never an archive');
    assert.equal(spawnSync('git', ['add', '--force', '--', 'generation.json'], { cwd: directory }).status, 0);
    assert.equal(spawnSync('git', ['add', '--', download], { cwd: directory }).status, 0);
    const result = checkTracked(directory);
    assert.deepEqual(result, { checked_files: 2, blocked_artifacts: 2 });
    assert.doesNotMatch(JSON.stringify(result), /PRIVATE|generation\.json|pixelrag-document/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});
