import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import update_checker as updater
import wuwa_tappo_companion as app


class FakeResponse:
    def __init__(self, data):
        if isinstance(data, bytes):
            self.data = data
        elif isinstance(data, str):
            self.data = data.encode("utf-8")
        else:
            self.data = json.dumps(data).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, limit):
        return self.data[:limit]


def make_update_zip(version="1.6.7", extra=None):
    data = {
        "VERSION.txt": version + "\n",
        "wuwa_tappo_companion.py": "print('companion')",
        "tappo_cdp.py": "# CDP module",
        "localization.py": "# localization module",
        "update_checker.py": "# checker",
        "scripts/auto_update.ps1": "Write-Output 'update'",
        "scripts/auto_update_exe.ps1": "Write-Output 'exe update'",
        "scripts/restart_companion.ps1": "Write-Output 'restart companion'",
        **{f"assets/ui_bundle_parts/{index:02d}.b64": "asset bundle part" for index in range(1, 11)},
    }
    if extra:
        data.update(extra)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in data.items():
            archive.writestr(name, value)
    return stream.getvalue()


def release_for(version, repository="Mirage0125/WuwaTappoCompanion"):
    tag = "v" + version
    archive_name = f"WuwaTappo_Companion_v{version}_Update.zip"
    checksum_name = archive_name + ".sha256"
    return updater.LatestRelease(
        tag_name=tag,
        version=version,
        name="Wuwa Tappo Companion " + version,
        url=f"https://github.com/{repository}/releases/tag/{tag}",
        repository=repository,
        update_asset_name=archive_name,
        update_url=f"https://github.com/{repository}/releases/download/{tag}/{archive_name}",
        checksum_asset_name=checksum_name,
        checksum_url=f"https://github.com/{repository}/releases/download/{tag}/{checksum_name}",
    )


class AutomaticUpdateTests(unittest.TestCase):
    def make_opener(self, archive, checksum):
        def opener(request, timeout):
            if request.full_url.endswith(".sha256"):
                return FakeResponse(checksum)
            if request.full_url.endswith("_Update.zip"):
                return FakeResponse(archive)
            self.fail("Unexpected URL: " + request.full_url)
        return opener

    def test_release_metadata_finds_exact_update_and_checksum_assets(self):
        version = "1.6.7"
        tag = "v" + version
        archive_name = f"WuwaTappo_Companion_v{version}_Update.zip"
        checksum_name = archive_name + ".sha256"
        payload = {
            "tag_name": tag,
            "name": "Wuwa Tappo Companion " + version,
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": archive_name,
                    "browser_download_url":
                        f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{archive_name}",
                },
                {
                    "name": checksum_name,
                    "browser_download_url":
                        f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{checksum_name}",
                },
            ],
        }
        response = FakeResponse(payload)
        latest = updater.fetch_latest_release(
            "Mirage0125/WuwaTappoCompanion",
            opener=lambda *_args, **_kwargs: response,
        )
        self.assertEqual(latest.version, version)
        self.assertTrue(latest.update_url.endswith(archive_name))
        self.assertTrue(latest.checksum_url.endswith(checksum_name))

    def test_download_verifies_checksum_version_and_required_files(self):
        version = "1.6.7"
        archive = make_update_zip(version)
        name = f"WuwaTappo_Companion_v{version}_Update.zip"
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}\n"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / name
            result = updater.download_update_archive(
                release_for(version), target,
                opener=self.make_opener(archive, checksum),
            )
            self.assertEqual(result, target.resolve())
            self.assertEqual(result.read_bytes(), archive)

    def test_download_rejects_mismatched_checksum(self):
        version = "1.6.7"
        archive = make_update_zip(version)
        name = f"WuwaTappo_Companion_v{version}_Update.zip"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                updater.download_update_archive(
                    release_for(version), Path(folder) / name,
                    opener=self.make_opener(archive, "0" * 64 + "  " + name),
                )

    def test_update_zip_validator_requires_manual_restart_helper(self):
        archive = make_update_zip()
        rebuilt = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive), "r") as original:
            with zipfile.ZipFile(rebuilt, "w", zipfile.ZIP_DEFLATED) as target:
                for name in original.namelist():
                    if name != "scripts/restart_companion.ps1":
                        target.writestr(name, original.read(name))
        with self.assertRaisesRegex(RuntimeError, "restart_companion.ps1"):
            updater._validate_update_zip(rebuilt.getvalue(), "1.6.7")

    def test_update_zip_validator_requires_localization_module(self):
        archive = make_update_zip()
        rebuilt = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive), "r") as original:
            with zipfile.ZipFile(rebuilt, "w", zipfile.ZIP_DEFLATED) as target:
                for name in original.namelist():
                    if name != "localization.py":
                        target.writestr(name, original.read(name))
        with self.assertRaisesRegex(RuntimeError, "localization.py"):
            updater._validate_update_zip(rebuilt.getvalue(), "1.6.7")

    def test_download_rejects_archive_for_another_release_version(self):
        archive = make_update_zip("1.6.6")
        name = "WuwaTappo_Companion_v1.6.7_Update.zip"
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "не совпадает"):
                updater.download_update_archive(
                    release_for("1.6.7"), Path(folder) / name,
                    opener=self.make_opener(archive, checksum),
                )

    def test_download_rejects_zip_path_traversal(self):
        archive = make_update_zip(extra={"../outside.txt": "bad"})
        name = "WuwaTappo_Companion_v1.6.7_Update.zip"
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "небезопасный путь"):
                updater.download_update_archive(
                    release_for("1.6.7"), Path(folder) / name,
                    opener=self.make_opener(archive, checksum),
                )

    def test_release_metadata_finds_exact_exe_and_checksum_assets(self):
        version = "1.7.0"
        tag = "v" + version
        exe_name = f"WuwaTappo_Companion_v{version}_Windows_x64.exe"
        checksum_name = exe_name + ".sha256"
        payload = {
            "tag_name": tag,
            "name": "Wuwa Tappo Companion " + version,
            "draft": False,
            "prerelease": False,
            "assets": [
                {"name": exe_name, "browser_download_url": f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{exe_name}"},
                {"name": checksum_name, "browser_download_url": f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{checksum_name}"},
            ],
        }
        latest = updater.fetch_latest_release(
            "Mirage0125/WuwaTappoCompanion",
            opener=lambda *_args, **_kwargs: FakeResponse(payload),
        )
        self.assertEqual(latest.exe_asset_name, exe_name)
        self.assertTrue(latest.exe_url.endswith(exe_name))
        self.assertEqual(latest.exe_checksum_asset_name, checksum_name)
        self.assertTrue(latest.exe_checksum_url.endswith(checksum_name))

    def test_download_verifies_complete_windows_exe_and_sha256(self):
        import hashlib
        version = "1.7.0"
        tag = "v" + version
        name = f"WuwaTappo_Companion_v{version}_Windows_x64.exe"
        checksum_name = name + ".sha256"
        executable = b"MZ" + (b"\x00" * (1024 * 1024))
        checksum = f"{hashlib.sha256(executable).hexdigest()}  {name}\n"

        release = updater.LatestRelease(
            tag_name=tag,
            version=version,
            name="Wuwa Tappo Companion " + version,
            url=f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/tag/{tag}",
            repository="Mirage0125/WuwaTappoCompanion",
            exe_asset_name=name,
            exe_url=f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{name}",
            exe_checksum_asset_name=checksum_name,
            exe_checksum_url=f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{checksum_name}",
        )

        def opener(request, timeout):
            if request.full_url.endswith(".sha256"):
                return FakeResponse(checksum)
            if request.full_url.endswith(".exe"):
                return FakeResponse(executable)
            self.fail("Unexpected URL: " + request.full_url)

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / name
            result = updater.download_exe_update(release, target, opener=opener)
            self.assertEqual(result, target.resolve())
            self.assertEqual(result.read_bytes(), executable)

    def test_exe_download_rejects_a_checksum_mismatch(self):
        import hashlib
        version = "1.7.0"
        tag = "v" + version
        name = f"WuwaTappo_Companion_v{version}_Windows_x64.exe"
        checksum_name = name + ".sha256"
        executable = b"MZ" + (b"\x00" * (1024 * 1024))
        release = updater.LatestRelease(
            tag_name=tag, version=version, name="Wuwa Tappo Companion",
            url=f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/tag/{tag}",
            repository="Mirage0125/WuwaTappoCompanion",
            exe_asset_name=name,
            exe_url=f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{name}",
            exe_checksum_asset_name=checksum_name,
            exe_checksum_url=f"https://github.com/Mirage0125/WuwaTappoCompanion/releases/download/{tag}/{checksum_name}",
        )
        def opener(request, timeout):
            return FakeResponse(("0" * 64) + "  " + name) if request.full_url.endswith(".sha256") else FakeResponse(executable)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "Контрольная сумма EXE"):
                updater.download_exe_update(release, Path(folder) / name, opener=opener)

    def test_download_rejects_non_github_asset_urls(self):
        release = release_for("1.6.7")
        release = updater.LatestRelease(
            **{**release.__dict__, "update_url": "https://example.invalid/update.zip"}
        )
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "Адреса файлов"):
                updater.download_update_archive(
                    release, Path(folder) / "update.zip",
                    opener=lambda *_args, **_kwargs: self.fail("network must not be called"),
                )



    def test_exe_update_command_uses_direct_file_execution(self):
        values = {
            "TargetExePath": r"C:\Users\Test\Downloads\Companion.exe",
            "ArchivePath": r"C:\Users\Test\AppData\updates\new.exe",
            "ExpectedSha256": "a" * 64,
            "ExpectedSize": 14000000,
            "ParentProcessId": 4321,
            "ExpectedVersion": "1.7.16",
            "BackupRoot": r"C:\Users\Test\AppData\backups",
            "LogPath": r"C:\Users\Test\AppData\logs\launch.log",
            "ReadyPath": r"C:\Users\Test\Temp\updater.ready",
        }
        args = app.build_exe_update_arguments(
            Path(r"C:\Users\Test\Temp\auto_update_exe.ps1"), values
        )
        self.assertIn("-File", args)
        self.assertNotIn("-EncodedCommand", args)
        self.assertEqual(args[args.index("-ExpectedSha256") + 1], "a" * 64)
        self.assertEqual(args[args.index("-ExpectedSize") + 1], "14000000")
        self.assertEqual(args[args.index("-ParentProcessId") + 1], "4321")
        self.assertEqual(args[args.index("-ExpectedVersion") + 1], "1.7.16")

    def test_sha256_file_reads_the_complete_downloaded_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "update.exe"
            target.write_bytes(b"MZ" + (b"companion" * 4096))
            self.assertEqual(app.sha256_file(target), hashlib.sha256(target.read_bytes()).hexdigest())

    def test_exe_updater_script_is_ascii_and_copied_without_encoding_ambiguity(self):
        root = Path(__file__).resolve().parents[1]
        source = root / "scripts" / "auto_update_exe.ps1"
        source_text = source.read_text(encoding="utf-8-sig")
        self.assertTrue(all(ord(character) < 128 for character in source_text))

        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "auto_update_exe.ps1"
            result = app.write_ascii_powershell_script(source, destination)
            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), source_text.encode("ascii"))
            self.assertFalse(destination.read_bytes().startswith(bytes((239, 187, 191))))

            non_ascii_source = Path(folder) / "non_ascii.ps1"
            non_ascii_source.write_text("$message = 'ошибка'\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ASCII-only"):
                app.write_ascii_powershell_script(non_ascii_source, destination)

    @unittest.skipUnless(app.IS_WINDOWS, "Requires Windows PowerShell")
    def test_direct_exe_update_command_runs_a_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / "probe-helper.ps1"
            helper.write_text(
                "param([string]$TargetExePath, [string]$ArchivePath, [string]$ExpectedSha256, [long]$ExpectedSize, [int]$ParentProcessId, "
                "[string]$ExpectedVersion, [string]$BackupRoot, [string]$LogPath, [string]$ReadyPath)\n"
                "Set-Content -LiteralPath $ReadyPath -Value 'ready'\n"
                "Write-Output 'HELPER_REACHED'\n",
                encoding="ascii",
            )
            ready = root / "ready.txt"
            values = {
                "TargetExePath": str(root / "Companion.exe"),
                "ArchivePath": str(root / "new.exe"),
                "ExpectedSha256": "a" * 64,
                "ExpectedSize": 14000000,
                "ParentProcessId": 4321,
                "ExpectedVersion": "1.7.16",
                "BackupRoot": str(root / "backups"),
                "LogPath": str(root / "launch.log"),
                "ReadyPath": str(ready),
            }
            command = app.build_exe_update_arguments(helper, values)
            output_path = root / "powershell-output.log"
            with output_path.open("w", encoding="utf-8") as output_stream:
                process = app.subprocess.Popen(
                    command,
                    stdin=app.subprocess.DEVNULL,
                    stdout=output_stream,
                    stderr=app.subprocess.STDOUT,
                    close_fds=True,
                    creationflags=getattr(app.subprocess, "CREATE_NO_WINDOW", 0),
                )
                return_code = process.wait(timeout=20)
            output = output_path.read_text(encoding="utf-8", errors="replace")
            self.assertEqual(return_code, 0, output)
            self.assertTrue(ready.is_file(), output)
            self.assertIn("HELPER_REACHED", output)

    def test_source_updater_allows_tappo_to_stay_open_and_restarts_companion(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "scripts" / "auto_update.ps1").read_text(encoding="utf-8-sig")
        self.assertNotIn("$tappo = Get-CimInstance", source)
        self.assertNotIn("Wuwa Tappo всё ещё запущен", source)
        self.assertIn("$restartProcess = Start-Companion", source)

    @unittest.skipUnless(app.IS_WINDOWS, "Requires Windows PowerShell")
    def test_exe_updater_script_parses_with_windows_powershell(self):
        root = Path(__file__).resolve().parents[1]
        source = root / "scripts" / "auto_update_exe.ps1"
        escaped_path = str(source).replace("'", "''")
        command = (
            "$tokens = $null; $parseErrors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{escaped_path}', [ref]$tokens, [ref]$parseErrors); "
            "if ($parseErrors.Count -gt 0) { "
            "$parseErrors | ForEach-Object { Write-Error $_.Message }; exit 1 "
            "}"
        )
        result = app.subprocess.run(
            [
                app.powershell_executable(), "-NoLogo", "-NoProfile",
                "-NonInteractive", "-Command", command,
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_exe_updater_restarts_new_build_and_restores_old_build_on_failure(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "scripts" / "auto_update_exe.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("$newProcess = Start-Companion", source)
        self.assertIn("function Start-Companion", source)
        self.assertIn("$env:PYINSTALLER_RESET_ENVIRONMENT = '1'", source)
        self.assertIn("PYINSTALLER_RESET_ENVIRONMENT", source)
        self.assertIn("Start-Companion | Out-Null", source)
        self.assertIn("Previous EXE restored from backup", source)
        self.assertTrue(all(ord(character) < 128 for character in source))
        self.assertIn("Get-Process -Id $ParentProcessId", source)
        self.assertIn("TCL_LIBRARY", source)
        self.assertIn("TK_LIBRARY", source)
        self.assertIn("TCLLIBPATH", source)
        self.assertIn("$incomingPath", source)
        self.assertIn("Assert-ExecutableFile", source)
        self.assertIn("$windowTitle -like 'Wuwa Tappo Companion v*'", source)
        self.assertIn("$Process.MainWindowHandle", source)
        self.assertIn("ExpectedSha256", source)
        self.assertIn("ExpectedSize", source)
        self.assertNotIn("Copy-Item -LiteralPath $ArchivePath -Destination $TargetExePath -Force", source)
        self.assertNotIn("Get-CimInstance", source)
        self.assertIn("[System.IO.File]::WriteAllText($ReadyPath, 'ready'", source)
        self.assertNotIn("Write-UpdateStatus", source)

        app_source = (root / "wuwa_tappo_companion.py").read_text(encoding="utf-8-sig")
        self.assertIn('output_path = bootstrap_dir / "powershell-output.log"', app_source)
        self.assertIn("stdout=output_stream", app_source)
        self.assertIn("stderr=subprocess.STDOUT", app_source)
        self.assertIn("build_exe_update_arguments(helper_path, values)", app_source)
        self.assertIn("write_ascii_powershell_script(source_helper, helper_path)", app_source)
        self.assertIn('self.root.after(150, self._poll_update_installer_start)', app_source)

if __name__ == "__main__":
    unittest.main()
