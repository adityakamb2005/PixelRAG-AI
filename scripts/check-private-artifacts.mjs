// Guard tracked artifacts, including files added with git add --force. No document content is read.
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const importedExperimentArchives = new Set([
  'baseline.zip', 'retrieval.zip', 'retrieval-results.zip', 'oracle.zip',
  'contract-retry.zip', 'candidate-4b.zip', 'candidate-4b-results.zip', 'followups.zip',
]);

export function privateArtifact(file) {
  const normalized = file.replaceAll('\\', '/').toLowerCase();
  const name = normalized.split('/').at(-1);
  const downloadName = name.replace(/ \([^()]+\)(?=\.(?:json|zip)$)/, '');
  const fixture = normalized.startsWith('tests/fixtures/');
  if (normalized.startsWith('.local/') || normalized.startsWith('.worktrees/')) return true;
  if (/\.(?:faiss|safetensors|npz|npy|pt|pth|gguf)$/.test(name)) return true;
  if (name.endsWith('.gpg') || name === 'database.sql') return true;
  if (/^pixelrag-complete-gpu-(?:input|results).*\.zip$/.test(name)) return true;
  if (/^pixelrag-document-[a-z0-9_-]+-(?:input|results)\.zip$/.test(downloadName)) return true;
  if (/^(?:pixelrag-vlm-private|pixelrag-v3-crop-[a-z0-9_-]+|private-vlm-reports-[a-f0-9-]+)\.zip$/.test(downloadName)) return true;
  if (/^pytorch_model.*\.bin$/.test(name)) return true;
  if (downloadName.endsWith('.private.json')) return true;
  if (fixture) return false;
  return name.endsWith('.pdf') || importedExperimentArchives.has(downloadName)
    || /^(?:generation|retrieval|evaluation|answers|rankings)\.json$/.test(downloadName);
}

export function checkTracked(directory) {
  const result = spawnSync('git', ['ls-files', '-z'], { cwd: directory, encoding: 'utf8', shell: false });
  if (result.status !== 0) throw new Error('git_inventory_failed');
  const files = result.stdout.split('\0').filter(Boolean);
  return { checked_files: files.length, blocked_artifacts: files.filter(privateArtifact).length };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const result = checkTracked(fileURLToPath(new URL('../', import.meta.url)));
    console.log(JSON.stringify({ ...result, passed: result.blocked_artifacts === 0 }));
    if (result.blocked_artifacts) process.exitCode = 1;
  } catch {
    console.log(JSON.stringify({ passed: false, code: 'artifact_inventory_failed' }));
    process.exitCode = 1;
  }
}
