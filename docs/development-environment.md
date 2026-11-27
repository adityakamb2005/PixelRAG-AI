# Windows development storage and resources

This checkout is on A:. C: is critically short of space; all controllable PixelRAG
development writes must stay on A:. Initialize each PowerShell terminal or tool
process before running dependencies, tests or builds:

```powershell
Set-Location A:\PixelRAG-AI
. .\scripts\dev-environment.ps1
# Machine-readable paths/resources without console output:
$pixelragEnvironment = . .\scripts\dev-environment.ps1 -Quiet -PassThru
```

Use the absolute script path from another working directory. Dot-sourcing keeps
the process environment available to subsequent commands and their child processes.
Launching a separate `powershell -File ...` process cannot change its parent terminal.
The script derives the checkout from its own location and refuses storage outside
its A: `.local` directory, files in place of directories, and reparse-point ancestors
(including junctions). Repeated initialization reuses the same directories. It does
not edit persistent environment, PATH, registry, pagefile, profiles or system folders;
it does not install packages, download models or start Docker/services.
Initialization does not change the working directory. Run project commands inside
the A: checkout (or pass explicit A: project/output paths); npm's project installation
target follows the working directory, not its cache variable.

## Configured paths

All paths below are relative to the checkout. The canonical cache directories are
created even when an existing A: cache is selected for reuse; nothing is copied,
moved, linked, merged, pruned or deleted. All are covered by `.local/` in `.gitignore`
and excluded from Docker context. Existing `.local/evaluation`, `.local/models` and
the private sibling `A:\PixelRAG-AI.local` remain in place.

| Variables | Destination |
| --- | --- |
| `TEMP`, `TMP`, `TMPDIR` | `.local/tmp` |
| `UV_CACHE_DIR` | Existing `.local/uv-cache`; otherwise `.local/cache/uv` |
| `UV_PYTHON_INSTALL_DIR` | `.local/cache/uv/python` (future managed installs only) |
| `UV_PYTHON_BIN_DIR`, `UV_TOOL_BIN_DIR` | `.local/tools/bin` |
| `UV_TOOL_DIR` | `.local/tools/uv-environments` |
| `PIP_CACHE_DIR` | `.local/cache/pip` |
| `npm_config_cache` | Existing `.local/npm-cache`; otherwise `.local/cache/npm` |
| `npm_config_logs_dir` | `.local/logs/npm` |
| `npm_config_prefix` | `.local/tools/npm` (process-only npm prefix) |
| `npm_package_config_node_gyp_devdir` | `.local/cache/node-gyp` |
| `XDG_CACHE_HOME` | `.local/cache/xdg` |
| `NODE_COMPILE_CACHE` | `.local/cache/node` |
| `NEXT_SWC_PATH` | `.local/cache/next-swc` (downloaded SWC cache, not `.next`) |
| `HF_HOME` | `.local/cache/huggingface` |
| `HF_HUB_CACHE`, `HF_XET_CACHE` | `.local/cache/huggingface/hub` and `/xet` |
| `TORCH_HOME` | `.local/cache/torch` |
| `PLAYWRIGHT_BROWSERS_PATH` | Existing `.local/ms-playwright`; otherwise `.local/cache/playwright` |
| `PLAYWRIGHT_HTML_OUTPUT_DIR` | `.local/test-artifacts/playwright-report` (HTML reporter only) |
| `PWTEST_CACHE_DIR` | `.local/cache/playwright-transform` (installed Playwright 1.64.1 setting) |
| `PYTHONPYCACHEPREFIX` | `.local/cache/python` |
| `AI_WORK_DIR` | `.local/tmp/pixelrag-ai` (native development scratch only) |

The script also creates `.local/logs`, `builds`, `test-artifacts`, `validation` and
`reports`. No environment variable globally captures stdout/stderr: explicitly send
safe command output to `.local/logs` or `.local/reports`. Never capture credentials,
provider/document text or signed capabilities into general logs.

For uv 0.13.6, automatic Python downloads are deliberately disabled with
`UV_PYTHON_DOWNLOADS=never` and shim installation with `UV_PYTHON_INSTALL_BIN=0`.
Existing service virtualenvs are reused. A missing interpreter now fails instead
of triggering an unreviewed duplicate download. An explicit future managed install
must be deliberate, use A:, and be followed by environment verification.
`UV_CONCURRENT_BUILDS`, `UV_CONCURRENT_DOWNLOADS`, `UV_CONCURRENT_INSTALLS`,
`OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS` and `RAYON_NUM_THREADS`
are set to 1. Next telemetry is disabled. These controls do not serialize every
test runner or repair RAM/system-commit exhaustion.

Support was checked against installed uv 0.13.6, Python 3.12.16, npm 11.12.1,
Node 24.15.0, Next 16.4.3 and Playwright 1.64.1. References:
[uv variables](https://docs.astral.sh/uv/reference/environment/),
[Python bytecode prefix](https://docs.python.org/3.12/using/cmdline.html#envvar-PYTHONPYCACHEPREFIX),
[Node compile cache](https://nodejs.org/download/release/v24.15.0/docs/api/module.html#module-compile-cache),
[npm configuration](https://docs.npmjs.com/cli/v11/using-npm/config/#environment-variables),
[Hub storage](https://huggingface.co/docs/huggingface_hub/v0.36.0/package_reference/environment_variables)
and [Playwright browser storage](https://playwright.dev/docs/browsers#managing-browser-binaries).
Recheck version-specific settings when upgrading tools. These references establish
configuration semantics, not inference/deployment compatibility.
The current CPU service environments do not contain pip, Torch or huggingface_hub;
their cache variables are prepared from documented interfaces, not verified by
installing those packages. No weights or inference dependencies are downloaded.

## Outputs controlled by project configuration or explicit arguments

| Operation | Current A: location / required handling |
| --- | --- |
| Git | Checkout/object database stays on A:. Git configuration/credential tools may still access C:. |
| Python installs | Existing `services/api/.venv` and `services/ai/.venv` on A:. Keep new venvs under the checkout; never install into base Python. |
| Next build | `apps/web/.next` remains on A: and ignored; no `distDir` change is needed. |
| TypeScript | `apps/web/tsconfig.tsbuildinfo` remains on A: and ignored. |
| ESLint | Current lint has no cache flag. If enabling caching, pass `--cache-location <root>/.local/cache/eslint`; `.eslintcache` is also ignored. |
| Vitest/Vite | Installed caches remain in A: `node_modules/.vite` / `.vitest-cache`. Use `--maxWorkers=1 --no-file-parallelism`. Write optional reports under `.local/test-artifacts`. |
| pytest | Cache defaults to ignored `.pytest_cache` on A:; default temporary fixtures inherit redirected TEMP/TMP. Never point `--basetemp` at evidence or a shared cache: pytest deletes its basetemp. |
| Playwright | Default `apps/web/test-results`, HTML report and `.local/browser-evidence` are ignored. Use `--workers=1 --output=<root>/.local/test-artifacts/playwright` for explicit traces/results. Browser profiles/temp downloads inherit TEMP. No browser install is needed when the verified existing cache is compatible. |
| SQL tests | Existing PGlite harness uses in-memory PostgreSQL and a loopback wire bridge; cache relocation cannot reduce its RAM requirement. Do not start Docker. Any future disk-backed test database must explicitly use A:. |
| API generation | Writes tracked `apps/web/lib/api/generated.ts` on A:. Next may update tracked `next-env.d.ts`/agent rules. Review resulting changes; path redirection does not prevent them. |
| Validation copies | Prefer the existing checkout/dependencies; if isolation is necessary, use one bounded `.local/validation` copy. Avoid repeated large copies or system junctions. |
| Notebook reports/wheels | Explicitly use `.local/reports` / `.local/builds/wheels`. `uv build --out-dir .local/builds/wheels` still needs the existing reviewed hash constraints; this is not an instruction to build now. |
| PDF/FAISS/evaluation | Native scratch uses `AI_WORK_DIR`. Existing private `.local/evaluation`/`.local/colab` and permitted A: sibling paths remain supported. Keep every newly exported PDF/page/vector/report private and ignored. |
| Production artifacts | Durable FAISS/PNG/PDF persistence remains private Supabase Storage. Hosted DB, Linux container paths and Colab paths are unchanged. This bootstrap does not redirect production persistence into a local cache. |

Explicit command flags, custom scripts or an external tool can override these
settings. Inspect their destinations instead of assuming every write is redirected.
No blanket HOME/USERPROFILE/APPDATA/LOCALAPPDATA override is permitted. Existing
verified model snapshots under `.local/models/embedding/<revision>` are separate
from Hub download caches and are neither moved nor downloaded again.

## Existing runtimes and resource limits

The system Node/npm/Git and some uv executables live on C:. API/AI virtualenvs live
on A: but reference the existing managed Python base/standard library on C:.
Do not move those directories or recreate working environments just to relocate
caches. The Microsoft Store Python shim is not the service interpreter.

Use the existing supported Node 24 binary if the system Node is an unsupported
version; the bootstrap intentionally does not change PATH:

```powershell
$pixelragNode = Get-ChildItem "$env:npm_config_cache\_npx\*\node_modules\node\bin\node.exe" |
    Select-Object -First 1 -ExpandProperty FullName
& $pixelragNode --version # Must satisfy apps/web/package.json; do not assume the first match does.
# The existing npm CLI itself may remain on C:; its cache/logs/prefix are redirected.
```

For npm scripts, their child `node` commands must also find the selected runtime.
Use a temporary **process-only** PATH prefix around the approved command, restoring
it afterwards; never change the User/Machine PATH. For example, after verifying
`$pixelragNode`, use this lightweight configuration check:

```powershell
$pixelragSavedPath = $env:PATH
try {
    $env:PATH = (Split-Path $pixelragNode) + ';' + $env:PATH
    & $pixelragNode 'C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js' config get cache
} finally {
    $env:PATH = $pixelragSavedPath
}
```

Windows, runtime loading, security/credential services, Codex/IDE logs and OS crash
reporting can still write C:. Complete elimination of C: writes is not claimed.
The script never changes Windows pagefile/registry/resource settings or deletes
files to create headroom. If a tool cannot avoid a substantial C: write, stop that
operation and record the limitation.

The report shows actual available physical bytes and `CommitLimit - CommittedBytes`.
Warnings occur below 2 GiB RAM/commit, 1 GiB C: headroom or 5 GiB A: headroom.
`HeavyOperationsRecommended` requires at least 4 GiB free RAM and commit plus those
disk thresholds. These are conservative development safeguards, not measured build
minima or guarantees. Memory counters failing to load also prevents a positive
heavy-operation recommendation. Check resources again before expensive work; do
not rely on an old startup reading. Keep Docker stopped and use no local GPU fallback.

## Lightweight verification

```powershell
. .\scripts\dev-environment.ps1
services/api/.venv/Scripts/python.exe -m unittest discover -s scripts/tests -p test_dev_environment.py -v
.local/tools/uv/uv.exe cache dir
.local/tools/uv/uv.exe python dir
.local/tools/uv/uv.exe tool dir
git check-ignore .local/tmp/probe .local/cache/npm/probe .local/reports/probe
git status --short
```

The tests check PowerShell syntax, idempotence, dynamic root, Git ignore coverage,
child Python temp/bytecode inheritance, unchanged persistent/protected environment
and fail-closed rejection of an unsafe cache directory. They use tiny ignored
fixtures, not clean dependency installations, SQL/browser suites or builds.
Record before/after disk/memory and any environmental failures. This storage work
does not resolve the outstanding dependency advisories or establish GPU/VLM success.
