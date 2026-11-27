"""Lightweight Windows bootstrap checks; no installs, models, services or builds."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/dev-environment.ps1"


def ps_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(os.name == "nt", "The bootstrap targets native Windows PowerShell")
class DevelopmentEnvironmentTests(unittest.TestCase):
    def run_ps(self, code):
        result = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
             "$ErrorActionPreference='Stop'; "
             "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); " + code],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_powershell_syntax(self):
        result = self.run_ps(
            "$tokens=$null; $errors=$null; "
            f"[Management.Automation.Language.Parser]::ParseFile({ps_literal(SCRIPT)},"
            "[ref]$tokens,[ref]$errors) | Out-Null; "
            "@{errors=@($errors).Count} | ConvertTo-Json -Compress"
        )
        self.assertEqual(result["errors"], 0)

    def test_repeat_initialization_in_another_directory_is_local_and_ignored(self):
        result = self.run_ps(
            "$guarded=@('PATH','USERPROFILE','APPDATA','LOCALAPPDATA'); $original=@{}; "
            "foreach($key in $guarded){$original[$key]=[Environment]::GetEnvironmentVariable($key,'Process')}; "
            "$persistent=@{}; $names=@('TEMP','TMP','UV_CACHE_DIR','npm_config_cache','PATH'); "
            "foreach($scope in @('User','Machine')){foreach($key in $names){"
            "$persistent[$scope+$key]=[Environment]::GetEnvironmentVariable($key,$scope)}}; "
            f"$first=. {ps_literal(SCRIPT)} -Quiet -PassThru; "
            f"Set-Location {ps_literal(ROOT / '.local/tmp')}; "
            f"$second=. {ps_literal(SCRIPT)} -Quiet -PassThru; "
            "$same=($first.Paths | ConvertTo-Json -Compress) -eq ($second.Paths | ConvertTo-Json -Compress); "
            "$preserved=$true; foreach($key in $guarded){"
            "if($original[$key] -ne [Environment]::GetEnvironmentVariable($key,'Process')){$preserved=$false}}; "
            "foreach($scope in @('User','Machine')){foreach($key in $names){"
            "if($persistent[$scope+$key] -ne [Environment]::GetEnvironmentVariable($key,$scope)){$preserved=$false}}}; "
            "$ignored=$true; foreach($property in $second.Paths.PSObject.Properties){"
            "git -C $second.RepositoryRoot check-ignore --quiet -- ($property.Value+'\\probe'); "
            "if($LASTEXITCODE -ne 0){$ignored=$false}}; "
            "@{same=$same; preserved=$preserved; ignored=$ignored; report=$second} | ConvertTo-Json -Depth 8 -Compress"
        )
        self.assertTrue(result["same"])
        self.assertTrue(result["preserved"])
        self.assertTrue(result["ignored"])
        self.assertEqual(Path(result["report"]["RepositoryRoot"]), ROOT)
        private = (ROOT / ".local").resolve()
        for value in result["report"]["Paths"].values():
            path = Path(value).resolve()
            self.assertEqual(path.drive.lower(), "a:")
            self.assertTrue(path.is_relative_to(private))
            self.assertTrue(path.is_dir())
        for name, legacy in (("UV_CACHE_DIR", "uv-cache"), ("npm_config_cache", "npm-cache"),
                             ("PLAYWRIGHT_BROWSERS_PATH", "ms-playwright")):
            if (private / legacy).is_dir():
                self.assertEqual(Path(result["report"]["Paths"][name]), private / legacy)

    def test_child_python_inherits_redirects_and_writes_temp_and_bytecode_on_a(self):
        fixture = ROOT / ".local/validation" / ("environment-probe-" + uuid4().hex)
        fixture.mkdir(parents=True)
        module = fixture / "storage_probe.py"
        module.write_text("VALUE = 17\n", encoding="utf-8")
        child = (
            "import importlib.util,json,os,sys,tempfile; "
            f"p={str(module)!r}; "
            "s=importlib.util.spec_from_file_location('storage_probe',p); "
            "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
            "f=tempfile.NamedTemporaryFile(); "
            "print(json.dumps({'temp':f.name,'cache':m.__cached__,'prefix':sys.pycache_prefix,"
            "'uv':os.environ['UV_CACHE_DIR'],'value':m.VALUE})); f.close()"
        )
        result = self.run_ps(
            f". {ps_literal(SCRIPT)} -Quiet; "
            f"& {ps_literal(ROOT / 'services/api/.venv/Scripts/python.exe')} -c {ps_literal(child)}"
        )
        self.assertEqual(result["value"], 17)
        for key in ("temp", "cache", "prefix", "uv"):
            self.assertTrue(Path(result[key]).resolve().is_relative_to((ROOT / ".local").resolve()))
            self.assertEqual(Path(result[key]).drive.lower(), "a:")
        self.assertTrue(Path(result["cache"]).is_file())

    def test_unsafe_directory_collision_fails_before_environment_or_directory_creation(self):
        # This fixture is a new, tiny ignored copy of the bootstrap only. No existing
        # cache, symlink, system directory or historical artifact is changed/deleted.
        fixture = ROOT / ".local/validation" / ("unsafe-environment-probe-" + uuid4().hex)
        scripts = fixture / "scripts"
        scripts.mkdir(parents=True)
        copy = scripts / SCRIPT.name
        copy.write_bytes(SCRIPT.read_bytes())
        collision = fixture / ".local/cache/node"
        collision.parent.mkdir(parents=True)
        collision.write_text("file is not a safe cache directory", encoding="utf-8")
        result = self.run_ps(
            "$env:HF_HOME='unchanged-probe'; $failed=$false; "
            f"try {{. {ps_literal(copy)} -Quiet}} catch {{$failed=$true}}; "
            f"@{{failed=$failed; preserved=($env:HF_HOME -eq 'unchanged-probe'); "
            f"unexpectedDirectory=(Test-Path -LiteralPath {ps_literal(fixture / '.local/tmp')})}} "
            "| ConvertTo-Json -Compress"
        )
        self.assertTrue(result["failed"])
        self.assertTrue(result["preserved"])
        self.assertFalse(result["unexpectedDirectory"])

    def test_existing_node_inherits_temp_and_compile_cache(self):
        nodes = list((ROOT / ".local/npm-cache/_npx").glob("*/node_modules/node/bin/node.exe"))
        if not nodes:
            self.skipTest("No existing cached Node binary; this check must not download one")
        fixture = ROOT / ".local/validation" / ("node-environment-probe-" + uuid4().hex)
        fixture.mkdir(parents=True)
        (fixture / "module.cjs").write_text("module.exports = 17;\n", encoding="ascii")
        probe = fixture / "probe.cjs"
        probe.write_text(
            "const fs=require('node:fs'),os=require('node:os'),m=require('node:module');\n"
            "const value=require('./module.cjs');\n"
            "console.log(JSON.stringify({version:process.version,temp:fs.realpathSync.native(os.tmpdir()),"
            "compileCache:m.getCompileCacheDir(),value}));\n"
            "m.flushCompileCache();\n", encoding="ascii",
        )
        result = self.run_ps(f". {ps_literal(SCRIPT)} -Quiet; & {ps_literal(nodes[0])} {ps_literal(probe)}")
        self.assertEqual(result["value"], 17)
        for key in ("temp", "compileCache"):
            self.assertTrue(Path(result[key]).resolve().is_relative_to((ROOT / ".local").resolve()))
            self.assertEqual(Path(result[key]).drive.lower(), "a:")

    def test_commit_space_above_int32_range_is_reported_without_overflow(self):
        result = self.run_ps(
            "function Get-CimInstance { param($ClassName) "
            "[pscustomobject]@{AvailableBytes=6GB;CommitLimit=16GB;CommittedBytes=8GB} }; "
            f"$report=. {ps_literal(SCRIPT)} -Quiet -PassThru; "
            "$report.Memory | ConvertTo-Json -Compress"
        )
        self.assertEqual(result["AvailableCommitBytes"], 8 * 1024 ** 3)
        self.assertEqual(result["AvailablePhysicalBytes"], 6 * 1024 ** 3)


if __name__ == "__main__":
    unittest.main()
