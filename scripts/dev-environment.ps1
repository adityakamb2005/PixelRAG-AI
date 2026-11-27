# Session-only Windows development storage. Dot-source before project commands.
[CmdletBinding()]
param(
    [switch]$Quiet,
    [switch]$PassThru
)

# A child scope keeps helper functions/preferences out of the caller's session.
# Process environment changes deliberately survive and are inherited by children.
& {
    param([string]$RepositoryRoot, [bool]$Silent, [bool]$ReturnReport)
    $ErrorActionPreference = 'Stop'

    function Assert-ProjectStoragePath([string]$Path) {
        $absolute = [IO.Path]::GetFullPath($Path)
        $privateRoot = [IO.Path]::Combine($RepositoryRoot, '.local')
        if ([IO.Path]::GetPathRoot($absolute) -ine 'A:\' -or
            -not ($absolute.Equals($privateRoot, [StringComparison]::OrdinalIgnoreCase) -or
                  $absolute.StartsWith($privateRoot + '\', [StringComparison]::OrdinalIgnoreCase))) {
            throw 'Development storage must remain inside this repository on A:.'
        }
        # Resolve-Path alone does not dereference Windows junctions. Refuse every
        # existing reparse-point ancestor, including the checkout itself, instead.
        $cursor = $absolute
        while ($cursor) {
            try {
                # Read the entry itself, including dangling links; Test-Path can
                # report false for a link whose destination does not yet exist.
                $attributes = [IO.File]::GetAttributes($cursor)
                if (($attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
                    ($attributes -band [IO.FileAttributes]::Directory) -eq 0) {
                    throw 'Development storage contains a file or reparse-point directory.'
                }
            } catch [IO.FileNotFoundException] { }
              catch [IO.DirectoryNotFoundException] { }
            $parent = [IO.Path]::GetDirectoryName($cursor)
            if ($parent -eq $cursor) { break }
            $cursor = $parent
        }
        return $absolute
    }

    if ([IO.Path]::GetPathRoot($RepositoryRoot) -ine 'A:\') {
        throw 'This Windows development bootstrap requires the checkout on A:.'
    }
    $private = Join-Path $RepositoryRoot '.local'
    $folders = @(
        'tmp', 'tmp\pixelrag-ai', 'cache\npm', 'cache\pip', 'cache\uv', 'cache\huggingface',
        'cache\huggingface\hub', 'cache\huggingface\xet', 'cache\torch',
        'cache\playwright', 'cache\xdg', 'cache\node', 'cache\python',
        'cache\next-swc', 'cache\playwright-transform', 'cache\node-gyp',
        'cache\uv\python', 'logs', 'logs\npm', 'builds', 'test-artifacts',
        'validation', 'reports', 'tools\uv-environments', 'tools\bin', 'tools\npm',
        'test-artifacts\playwright-report'
    )
    # Validate the complete set before creating directories or changing variables.
    $destinations = @($folders | ForEach-Object { Assert-ProjectStoragePath (Join-Path $private $_) })
    $reuse = [ordered]@{}
    foreach ($entry in @(
        @('npm', 'npm-cache', 'cache\npm'),
        @('uv', 'uv-cache', 'cache\uv'),
        @('playwright', 'ms-playwright', 'cache\playwright')
    )) {
        $legacy = Assert-ProjectStoragePath (Join-Path $private $entry[1])
        $reuse[$entry[0]] = if (Test-Path -LiteralPath $legacy -PathType Container) {
            $legacy
        } else { Join-Path $private $entry[2] }
    }
    foreach ($destination in $destinations) {
        [IO.Directory]::CreateDirectory($destination) | Out-Null
    }
    $paths = [ordered]@{
        TEMP = (Join-Path $private 'tmp')
        TMP = (Join-Path $private 'tmp')
        TMPDIR = (Join-Path $private 'tmp')
        UV_CACHE_DIR = $reuse.uv
        UV_PYTHON_INSTALL_DIR = (Join-Path $private 'cache\uv\python')
        UV_PYTHON_BIN_DIR = (Join-Path $private 'tools\bin')
        UV_TOOL_DIR = (Join-Path $private 'tools\uv-environments')
        UV_TOOL_BIN_DIR = (Join-Path $private 'tools\bin')
        PIP_CACHE_DIR = (Join-Path $private 'cache\pip')
        npm_config_cache = $reuse.npm
        npm_config_logs_dir = (Join-Path $private 'logs\npm')
        npm_config_prefix = (Join-Path $private 'tools\npm')
        npm_package_config_node_gyp_devdir = (Join-Path $private 'cache\node-gyp')
        XDG_CACHE_HOME = (Join-Path $private 'cache\xdg')
        NODE_COMPILE_CACHE = (Join-Path $private 'cache\node')
        NEXT_SWC_PATH = (Join-Path $private 'cache\next-swc')
        HF_HOME = (Join-Path $private 'cache\huggingface')
        HF_HUB_CACHE = (Join-Path $private 'cache\huggingface\hub')
        HF_XET_CACHE = (Join-Path $private 'cache\huggingface\xet')
        TORCH_HOME = (Join-Path $private 'cache\torch')
        PLAYWRIGHT_BROWSERS_PATH = $reuse.playwright
        PLAYWRIGHT_HTML_OUTPUT_DIR = (Join-Path $private 'test-artifacts\playwright-report')
        PWTEST_CACHE_DIR = (Join-Path $private 'cache\playwright-transform')
        PYTHONPYCACHEPREFIX = (Join-Path $private 'cache\python')
        AI_WORK_DIR = (Join-Path $private 'tmp\pixelrag-ai')
    }
    foreach ($entry in $paths.GetEnumerator()) {
        $resolved = Assert-ProjectStoragePath $entry.Value
        [IO.Directory]::CreateDirectory($resolved) | Out-Null
        [Environment]::SetEnvironmentVariable($entry.Key, $resolved, 'Process')
    }
    $controls = [ordered]@{
        UV_PYTHON_DOWNLOADS = 'never'
        UV_PYTHON_INSTALL_BIN = '0'
        UV_CONCURRENT_BUILDS = '1'
        UV_CONCURRENT_DOWNLOADS = '1'
        UV_CONCURRENT_INSTALLS = '1'
        OMP_NUM_THREADS = '1'
        OPENBLAS_NUM_THREADS = '1'
        MKL_NUM_THREADS = '1'
        RAYON_NUM_THREADS = '1'
        NEXT_TELEMETRY_DISABLED = '1'
    }
    foreach ($entry in $controls.GetEnumerator()) {
        [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value, 'Process')
    }

    $git = Get-Command git -CommandType Application -ErrorAction Stop
    & $git.Source -C $RepositoryRoot check-ignore --quiet -- .local/tmp/storage-probe
    if ($LASTEXITCODE -ne 0) { throw 'The project .local directory must be ignored by Git.' }
    $warnings = [Collections.Generic.List[string]]::new()
    $disk = [ordered]@{}
    foreach ($driveName in @('A', 'C')) {
        $drive = [IO.DriveInfo]::new($driveName + ':\')
        $disk[$driveName] = [pscustomobject]@{ FreeBytes = $drive.AvailableFreeSpace; TotalBytes = $drive.TotalSize }
    }
    $available = $null; $commitLimit = $null; $committed = $null; $commitFree = $null
    try {
        $memory = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
        if ($null -eq $memory -or $null -eq $memory.CommitLimit -or $null -eq $memory.AvailableBytes) {
            throw 'Memory counters unavailable.'
        }
        $available = [long]$memory.AvailableBytes
        $commitLimit = [long]$memory.CommitLimit
        $committed = [long]$memory.CommittedBytes
        $commitFree = [Math]::Max([long]0, $commitLimit - $committed)
    } catch {
        $warnings.Add('Memory counters are unavailable; check resources before expensive commands.')
    }
    if ($disk.A.FreeBytes -lt 5GB) { $warnings.Add('A: has less than 5 GiB free; avoid installations and builds.') }
    if ($disk.C.FreeBytes -lt 1GB) { $warnings.Add('C: has less than 1 GiB free. Windows and existing runtimes still depend on it.') }
    if ($null -ne $available -and $available -lt 2GB) { $warnings.Add('Available physical RAM is below 2 GiB; use lightweight commands only.') }
    if ($null -ne $commitFree -and $commitFree -lt 2GB) { $warnings.Add('Available system commit is below 2 GiB; avoid builds, installs and parallel tests.') }
    $tools = [ordered]@{}
    foreach ($name in @('node', 'npm', 'uv', 'git')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        $tools[$name] = if ($command) { $command.Source } else { $null }
    }
    $venvs = @('services\api\.venv', 'services\ai\.venv') | ForEach-Object {
        $path = Join-Path $RepositoryRoot $_
        [pscustomobject]@{ Path = $path; PythonExists = (Test-Path -LiteralPath (Join-Path $path 'Scripts\python.exe')) }
    }
    $report = [pscustomobject]@{
        RepositoryRoot = $RepositoryRoot
        Paths = [pscustomobject]$paths
        Controls = [pscustomobject]$controls
        Disk = [pscustomobject]$disk
        Memory = [pscustomobject]@{ AvailablePhysicalBytes = $available; CommitLimitBytes = $commitLimit; CommittedBytes = $committed; AvailableCommitBytes = $commitFree }
        HeavyOperationsRecommended = ($null -ne $available -and $available -ge 4GB -and $null -ne $commitFree -and $commitFree -ge 4GB -and $disk.A.FreeBytes -ge 5GB -and $disk.C.FreeBytes -ge 1GB)
        Warnings = @($warnings.ToArray())
        Tools = [pscustomobject]$tools
        VirtualEnvironments = @($venvs)
        ExistingModelRoot = (Join-Path $private 'models')
        PersistentEnvironmentChanged = $false
        PathChanged = $false
    }
    if (-not $Silent) {
        Write-Host 'PixelRAG development storage configured for this process and its children.'
        foreach ($entry in $paths.GetEnumerator()) { Write-Host ($entry.Key + '=' + $entry.Value) }
        Write-Host ('A: free {0:N2} GiB; C: free {1:N2} GiB' -f ($disk.A.FreeBytes / 1GB), ($disk.C.FreeBytes / 1GB))
        if ($null -ne $available) { Write-Host ('RAM available {0:N2} GiB; commit available {1:N2} GiB' -f ($available / 1GB), ($commitFree / 1GB)) }
        foreach ($warning in $warnings) { Write-Warning $warning }
        Write-Host 'Cache relocation does not increase RAM or commit. The bootstrap does not start Docker or install tools/models.'
    }
    if ($ReturnReport) { $report }
} -RepositoryRoot ([IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))) -Silent ([bool]$Quiet) -ReturnReport ([bool]$PassThru)
