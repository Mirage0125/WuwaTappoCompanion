import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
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


def make_update_zip(version="1.6.7", extra=None, omit=None):
    data = {
        "VERSION.txt": version + "\n",
        "wuwa_tappo_companion.py": "print('companion')",
        "tappo_cdp.py": "# CDP module",
        "localization.py": "# localization module",
        "update_checker.py": "# checker",
        "Launch_Tappo_Elevated.ps1": "Write-Output 'launch'",
        "Cleanup_Legacy_CDP.ps1": "Write-Output 'cleanup'",
        "scripts/auto_update.ps1": "Write-Output 'update'",
        "scripts/restart_companion.ps1": "Write-Output 'restart companion'",
        **{f"assets/ui_bundle_parts/{index:02d}.b64": "asset bundle part" for index in range(1, 11)},
    }
    if extra:
        data.update(extra)
    for name in omit or ():
        data.pop(name, None)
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

    def run_update_helper(self, target, archive, parent_pid, version, log, ready, **kwargs):
        expected_sha256 = kwargs.pop("expected_sha256", None)
        if expected_sha256 is None:
            expected_sha256 = hashlib.sha256(Path(archive).read_bytes()).hexdigest()
        return app.run_exe_update_helper(
            target, archive, parent_pid, version, log, ready, expected_sha256, **kwargs
        )

    def test_exe_update_lock_is_exclusive_between_processes(self):
        child_script = (
            "import sys; from pathlib import Path; "
            "import wuwa_tappo_companion as app; "
            "handle = app.acquire_exe_update_lock(Path(sys.argv[1])); "
            "print('busy' if handle is None else 'locked'); "
            "app.release_exe_update_lock(handle) if handle is not None else None"
        )

        def try_lock(path):
            return app.subprocess.run(
                [app.sys.executable, "-c", child_script, str(path)],
                cwd=str(Path(__file__).resolve().parents[1]),
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            ).stdout.strip()

        with tempfile.TemporaryDirectory() as folder:
            lock_path = Path(folder) / ".exe-update.lock"
            handle = app.acquire_exe_update_lock(lock_path)
            self.assertIsNotNone(handle)
            try:
                self.assertEqual(try_lock(lock_path), "busy")
            finally:
                app.release_exe_update_lock(handle)
            self.assertEqual(try_lock(lock_path), "locked")

    def test_exe_update_helper_fails_before_ready_when_update_lock_is_busy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "download.exe"
            ready = root / "helper.ready"
            log = root / "launch.log"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            wait_calls = []

            with patch.object(app, "acquire_exe_update_lock", return_value=None):
                result = self.run_update_helper(
                    target,
                    archive,
                    1234,
                    "1.7.17",
                    log,
                    ready,
                    wait_for_parent=lambda *_args: wait_calls.append(True),
                    process_starter=lambda *_args: self.fail("A competing updater must not restart Companion"),
                )

            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(archive.read_bytes(), new_bytes)
            self.assertEqual(wait_calls, [])
            self.assertFalse(ready.exists())
            self.assertEqual(list(root.glob("*.update-*.tmp")), [])
            self.assertIn("Another EXE update is already in progress", log.read_text(encoding="utf-8"))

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
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}" + "\n"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / name
            result, expected_sha256 = updater.download_update_archive_verified(
                release_for(version), target,
                opener=self.make_opener(archive, checksum),
            )
            self.assertEqual(result, target.resolve())
            self.assertEqual(result.read_bytes(), archive)
            self.assertEqual(expected_sha256, hashlib.sha256(archive).hexdigest())
            self.assertEqual(app.read_verified_update_archive(result, expected_sha256), archive)

    def test_source_update_rejects_archive_modified_after_download(self):
        version = "1.6.7"
        archive = make_update_zip(version)
        name = f"WuwaTappo_Companion_v{version}_Update.zip"
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}" + "\n"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / name
            downloaded, expected_sha256 = updater.download_update_archive_verified(
                release_for(version), target,
                opener=self.make_opener(archive, checksum),
            )
            downloaded.write_bytes(archive + b"tampered")
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                app.read_verified_update_archive(downloaded, expected_sha256)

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

    def test_atomic_downloads_use_distinct_temporary_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "update.exe"
            temporary_names = []
            original_replace = Path.replace

            def record_replace(path, destination):
                if path.name.startswith(target.name + ".") and path.name.endswith(".download"):
                    temporary_names.append(path.name)
                return original_replace(path, destination)

            with patch.object(Path, "replace", new=record_replace):
                updater._write_download_atomically(target, b"first")
                updater._write_download_atomically(target, b"second")

            self.assertEqual(len(temporary_names), 2)
            self.assertNotEqual(temporary_names[0], temporary_names[1])
            self.assertEqual(target.read_bytes(), b"second")
            self.assertEqual(list(target.parent.glob("*.download")), [])

    def test_atomic_download_removes_partial_file_when_write_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "update.exe"
            original_write = Path.write_bytes

            def partial_write_then_fail(path, data):
                if path.name.startswith(target.name + ".") and path.name.endswith(".download"):
                    original_write(path, b"partial")
                    raise OSError("simulated disk write failure")
                return original_write(path, data)

            with patch.object(Path, "write_bytes", new=partial_write_then_fail):
                with self.assertRaisesRegex(OSError, "simulated disk write failure"):
                    updater._write_download_atomically(target, b"complete")

            self.assertFalse(target.exists())
            self.assertEqual(list(target.parent.glob("*.download")), [])

    def test_zip_download_removes_temporary_file_when_replace_fails(self):
        version = "1.6.7"
        archive = make_update_zip(version)
        name = f"WuwaTappo_Companion_v{version}_Update.zip"
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}" + "\n"
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / name
            original_replace = Path.replace

            def failing_replace(path, destination):
                if path.name.startswith(name + ".") and path.name.endswith(".download"):
                    raise OSError("simulated disk rename failure")
                return original_replace(path, destination)

            with patch.object(Path, "replace", new=failing_replace):
                with self.assertRaisesRegex(OSError, "simulated disk rename failure"):
                    updater.download_update_archive(
                        release_for(version),
                        target,
                        opener=self.make_opener(archive, checksum),
                    )

            self.assertFalse(target.exists())
            self.assertEqual(list(target.parent.glob(name + ".*.download")), [])

    def test_exe_download_removes_temporary_file_when_replace_fails(self):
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
            original_replace = Path.replace

            def failing_replace(path, destination):
                if path.name.startswith(name + ".") and path.name.endswith(".download"):
                    raise OSError("simulated disk rename failure")
                return original_replace(path, destination)

            with patch.object(Path, "replace", new=failing_replace):
                with self.assertRaisesRegex(OSError, "simulated disk rename failure"):
                    updater.download_exe_update(release, target, opener=opener)

            self.assertFalse(target.exists())
            self.assertEqual(list(target.parent.glob(name + ".*.download")), [])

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

    def test_update_zip_validator_requires_tappo_runtime_helpers(self):
        for helper_name in ("Launch_Tappo_Elevated.ps1", "Cleanup_Legacy_CDP.ps1"):
            with self.subTest(helper=helper_name):
                archive = make_update_zip(omit=(helper_name,))
                with self.assertRaisesRegex(RuntimeError, re.escape(helper_name)):
                    updater._validate_update_zip(archive, "1.6.7")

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
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}" + "\n"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "не совпадает"):
                updater.download_update_archive(
                    release_for("1.6.7"), Path(folder) / name,
                    opener=self.make_opener(archive, checksum),
                )

    def test_download_rejects_zip_path_traversal(self):
        archive = make_update_zip(extra={"../outside.txt": "bad"})
        name = "WuwaTappo_Companion_v1.6.7_Update.zip"
        checksum = f"{hashlib.sha256(archive).hexdigest()}  {name}" + "\n"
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
            result, expected_sha256 = updater.download_exe_update_verified(
                release, target, opener=opener
            )
            self.assertEqual(result, target.resolve())
            self.assertEqual(result.read_bytes(), executable)
            self.assertEqual(expected_sha256, hashlib.sha256(executable).hexdigest())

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

    def test_frozen_exe_updater_does_not_reuse_an_unverified_cached_file(self):
        version = "1.7.17"
        tag = "v" + version
        name = f"WuwaTappo_Companion_v{version}_Windows_x64.exe"
        checksum_name = name + ".sha256"
        repository = "Mirage0125/WuwaTappoCompanion"
        release = updater.LatestRelease(
            tag_name=tag,
            version=version,
            name="Wuwa Tappo Companion " + version,
            url=f"https://github.com/{repository}/releases/tag/{tag}",
            repository=repository,
            exe_asset_name=name,
            exe_url=f"https://github.com/{repository}/releases/download/{tag}/{name}",
            exe_checksum_asset_name=checksum_name,
            exe_checksum_url=f"https://github.com/{repository}/releases/download/{tag}/{checksum_name}",
        )

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cached_file = root / "updates" / name
            cached_file.parent.mkdir(parents=True)
            cached_file.write_bytes(b"stale or modified cached EXE")

            companion = app.CompanionApp.__new__(app.CompanionApp)
            companion.closing = False
            companion._update_download_busy = False
            companion._update_install_started = False
            companion._pending_update_release = None
            companion._pending_exe_update = None
            companion._pending_exe_update_sha256 = None
            companion.update_check_status_var = type(
                "StatusVar", (), {"set": lambda self, _value: None}
            )()

            with (
                patch.object(app, "IS_WINDOWS", True),
                patch.object(app, "settings_path", return_value=root / "settings.json"),
                patch.object(app.threading, "Thread") as thread,
            ):
                companion._download_exe_update(release)

            thread.assert_called_once()
            thread.return_value.start.assert_called_once()
            self.assertEqual(thread.call_args.kwargs["name"], "GitHubExeUpdateDownload")
            self.assertEqual(thread.call_args.kwargs["args"][1], cached_file)
            self.assertEqual(companion._pending_update_release, release)
            self.assertIsNone(companion._pending_exe_update)
            self.assertIsNone(companion._pending_exe_update_sha256)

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



    def test_cleanup_stale_source_update_bootstraps_preserves_recent_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stale = root / "WuwaTappoCompanion_Updater_stale"
            recent = root / "WuwaTappoCompanion_Updater_recent"
            stale.mkdir()
            recent.mkdir()
            os.utime(stale, (500, 500))
            os.utime(recent, (1500, 1500))

            with patch.object(app.tempfile, "gettempdir", return_value=root):
                app.cleanup_stale_source_update_bootstraps(max_age_seconds=900, now=2000)

            self.assertFalse(stale.exists())
            self.assertTrue(recent.is_dir())


    def test_failed_exe_version_blocks_automatic_retry_but_allows_manual_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(app, "settings_path", return_value=Path(folder) / "settings.json"):
                self.assertEqual(app.read_exe_update_failed_version(), "")
                app.record_exe_update_failed_version("1.7.17")
                self.assertEqual(app.read_exe_update_failed_version(), "1.7.17")
                self.assertTrue(app.should_block_automatic_exe_update("1.7.17"))
                self.assertFalse(app.should_block_automatic_exe_update("1.7.18"))
                self.assertFalse(
                    app.should_block_automatic_exe_update("1.7.17", force_manual=True)
                )
                app.clear_exe_update_failed_version()
                self.assertEqual(app.read_exe_update_failed_version(), "")
                self.assertFalse(app.should_block_automatic_exe_update("1.7.17"))

    def test_failed_exe_version_marker_rejects_malformed_content(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(app, "settings_path", return_value=Path(folder) / "settings.json"):
                marker = app.exe_update_failed_version_path()
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("../1.7.17", encoding="ascii")
                self.assertEqual(app.read_exe_update_failed_version(), "")
                self.assertFalse(app.should_block_automatic_exe_update("1.7.17"))

    def test_exe_update_helper_arguments_use_the_temporary_companion_copy(self):
        helper = Path(r"C:\Users\Test\AppData\updates\Updater.exe")
        target = Path(r"C:\Users\Test\Downloads\Companion.exe")
        archive = Path(r"C:\Users\Test\AppData\updates\new.exe")
        log = Path(r"C:\Users\Test\AppData\logs\launch.log")
        ready = Path(r"C:\Users\Test\AppData\updates\Updater.ready")
        expected_sha256 = "a" * 64
        args = app.build_exe_update_helper_arguments(
            helper, target, archive, 4321, "1.7.16", log, ready, expected_sha256
        )
        self.assertEqual(args[0], str(helper))
        self.assertEqual(
            args[1:],
            [
                "--apply-exe-update", str(target), str(archive), "4321",
                "1.7.16", str(log), str(ready), expected_sha256,
            ],
        )

    def test_exe_update_helper_copy_is_made_from_the_running_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            running_exe = root / "Companion.exe"
            running_exe.write_bytes(b"running companion binary")
            os.utime(running_exe, (500, 500))
            helper = app.prepare_exe_update_helper_copy(
                root / "helpers", source_executable=running_exe
            )
            self.assertTrue(helper.is_file())
            self.assertTrue(helper.name.startswith("WuwaTappoCompanion_UpdateHelper_"))
            self.assertEqual(helper.read_bytes(), running_exe.read_bytes())
            self.assertGreater(helper.stat().st_mtime, 500)

    def test_exe_update_helper_copy_removes_partial_file_after_copy_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            running_exe = root / "Companion.exe"
            helper_directory = root / "helpers"
            running_exe.write_bytes(b"running companion binary")

            def partial_copy(_source, destination):
                Path(destination).write_bytes(b"partial")
                raise OSError("simulated disk copy failure")

            with patch.object(app.shutil, "copyfile", side_effect=partial_copy):
                with self.assertRaisesRegex(OSError, "simulated disk copy failure"):
                    app.prepare_exe_update_helper_copy(
                        helper_directory, source_executable=running_exe
                    )

            self.assertEqual(list(helper_directory.glob("*.exe")), [])

    def test_exe_update_helper_copy_rejects_same_size_corruption(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            running_exe = root / "Companion.exe"
            helper_directory = root / "helpers"
            running_exe.write_bytes(b"running companion binary")
            original_copyfile = app.shutil.copyfile

            def corrupt_copy(source, destination):
                result = original_copyfile(source, destination)
                with Path(destination).open("r+b") as stream:
                    stream.seek(0)
                    stream.write(b"X")
                return result

            with patch.object(app.shutil, "copyfile", side_effect=corrupt_copy):
                with self.assertRaisesRegex(OSError, "does not match the running executable"):
                    app.prepare_exe_update_helper_copy(
                        helper_directory, source_executable=running_exe
                    )

            self.assertEqual(list(helper_directory.glob("*.exe")), [])

    def test_exe_update_helper_installs_verified_file_and_starts_new_companion(self):
        class RunningProcess:
            pid = 9876

            def wait(self, timeout=None):
                raise app.subprocess.TimeoutExpired("Companion.exe", timeout)

            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "new.exe"
            log = root / "launch.log"
            ready = root / "helper.ready"
            startup_marker = Path(str(ready) + ".started")
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            waited = []
            started = []

            def start_process(path, marker_path=None):
                started.append(Path(path))
                self.assertEqual(Path(marker_path), startup_marker)
                startup_marker.write_text("started", encoding="ascii")
                return RunningProcess()

            with patch.object(app, "settings_path", return_value=root / "settings.json"):
                app.record_exe_update_failed_version("1.7.16")
                result = self.run_update_helper(
                    target,
                    archive,
                    1234,
                    "1.7.17",
                    log,
                    ready,
                    wait_for_parent=lambda pid, timeout: waited.append((pid, timeout)),
                    process_starter=start_process,
                )
                self.assertEqual(app.read_exe_update_failed_version(), "") 

            self.assertEqual(result, 0)
            self.assertEqual(waited, [(1234, 90.0)])
            self.assertEqual(started, [target])
            self.assertEqual(target.read_bytes(), new_bytes)
            self.assertFalse(archive.exists())
            self.assertFalse(ready.exists())
            self.assertFalse(startup_marker.exists())
            self.assertFalse(list(root.glob("*.backup-*.bak")))
            self.assertIn("GUI startup confirmed", log.read_text(encoding="utf-8"))

    def test_exe_update_helper_restores_previous_exe_when_new_build_exits(self):
        class ExitedProcess:
            pid = 1111

            def wait(self, timeout=None):
                return 1

            def poll(self):
                return 1

        class RunningProcess:
            pid = 2222

            def wait(self, timeout=None):
                raise app.subprocess.TimeoutExpired("Companion.exe", timeout)

            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "new.exe"
            log = root / "launch.log"
            ready = root / "helper.ready"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            started_images = []

            def start_process(path, marker_path=None):
                started_images.append(Path(path).read_bytes())
                return ExitedProcess() if marker_path is not None else RunningProcess()

            with patch.object(app, "settings_path", return_value=root / "settings.json"):
                result = self.run_update_helper(
                    target,
                    archive,
                    1234,
                    "1.7.17",
                    log,
                    ready,
                    wait_for_parent=lambda _pid, _timeout: None,
                    process_starter=start_process,
                )
                self.assertEqual(app.read_exe_update_failed_version(), "1.7.17")

            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(started_images, [new_bytes, old_bytes])
            self.assertIn("Previous EXE restored from backup", log.read_text(encoding="utf-8"))
            self.assertFalse(ready.exists())

    def test_exe_update_helper_rolls_back_when_new_process_never_confirms_startup(self):
        class HungProcess:
            pid = 3333

            def __init__(self):
                self.exit_code = None
                self.terminated = False

            def poll(self):
                return self.exit_code

            def terminate(self):
                self.terminated = True
                self.exit_code = 1

            def wait(self, timeout=None):
                return self.exit_code

        class RunningProcess:
            pid = 4444

            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "new.exe"
            log = root / "launch.log"
            ready = root / "helper.ready"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            launched = []
            hung_process = HungProcess()

            def start_process(path, marker_path=None):
                launched.append(Path(path).read_bytes())
                return hung_process if marker_path is not None else RunningProcess()

            result = self.run_update_helper(
                target,
                archive,
                1234,
                "1.7.17",
                log,
                ready,
                wait_for_parent=lambda _pid, _timeout: None,
                process_starter=start_process,
                startup_timeout=0.01,
            )

            self.assertEqual(result, 1)
            self.assertTrue(hung_process.terminated)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(launched, [new_bytes, old_bytes])
            self.assertIn("did not confirm startup", log.read_text(encoding="utf-8"))

    def test_exe_update_helper_preserves_backup_if_updated_process_tree_cannot_be_stopped(self):
        class RunningProcess:
            pid = 5555

            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "new.exe"
            log = root / "launch.log"
            ready = root / "helper.ready"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            started = []

            def start_process(path, marker_path=None):
                started.append((Path(path), marker_path))
                return RunningProcess()

            with (
                patch.object(
                    app,
                    "wait_for_companion_startup",
                    side_effect=TimeoutError("simulated startup timeout"),
                ),
                patch.object(app, "stop_companion_process_tree", return_value=False) as stop_tree,
            ):
                result = self.run_update_helper(
                    target,
                    archive,
                    1234,
                    "1.7.17",
                    log,
                    ready,
                    wait_for_parent=lambda _pid, _timeout: None,
                    process_starter=start_process,
                )

            stop_tree.assert_called_once()
            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), new_bytes)
            backups = list(root.glob("Companion.exe.backup-*.bak"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), old_bytes)
            self.assertEqual(len(started), 1)
            self.assertIn("backup retained", log.read_text(encoding="utf-8"))

    def test_companion_startup_requires_a_short_stable_runtime_after_marker(self):
        class ExitsAfterMarkerProcess:
            def __init__(self):
                self.poll_count = 0

            def poll(self):
                self.poll_count += 1
                return None if self.poll_count == 1 else 1

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "startup.started"
            marker.write_text("started", encoding="ascii")
            process = ExitsAfterMarkerProcess()

            with self.assertRaisesRegex(RuntimeError, "during startup verification"):
                app.wait_for_companion_startup(
                    process,
                    marker,
                    timeout=1.0,
                    stability_period=0.01,
                )

            self.assertFalse(marker.exists())
            self.assertGreaterEqual(process.poll_count, 2)

    def test_exe_update_helper_cleanup_retries_after_windows_releases_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "WuwaTappoCompanion_UpdateHelper_locked.exe"
            helper.write_bytes(b"temporary helper")
            original_unlink = Path.unlink
            attempts = []

            def unlink_after_lock_release(path, *args, **kwargs):
                if path == helper and len(attempts) < 2:
                    attempts.append(True)
                    raise PermissionError("simulated Windows executable lock")
                return original_unlink(path, *args, **kwargs)

            with patch.object(Path, "unlink", new=unlink_after_lock_release):
                app.remove_exe_update_helper_when_unlocked(
                    helper, attempts=4, retry_interval=0
                )

            self.assertEqual(len(attempts), 2)
            self.assertFalse(helper.exists())

    def test_exe_update_helper_rejects_modified_staged_copy_before_closing_companion(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "download.exe"
            ready = root / "helper.ready"
            log = root / "launch.log"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            wait_calls = []
            original_copy2 = app.shutil.copy2

            def corrupt_staged_copy(source, destination):
                result = original_copy2(source, destination)
                if Path(source) == archive:
                    with Path(destination).open("r+b") as stream:
                        stream.seek(32)
                        stream.write(b"X")
                return result

            with patch.object(app.shutil, "copy2", side_effect=corrupt_staged_copy):
                result = self.run_update_helper(
                    target, archive, 1234, "1.7.17", log, ready,
                    wait_for_parent=lambda *_args: wait_calls.append(True),
                    process_starter=lambda *_args: self.fail("Companion must not be restarted"),
                )

            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(wait_calls, [])
            self.assertFalse(ready.exists())
            self.assertEqual(list(root.glob("*.update-*.tmp")), [])
            self.assertIn("does not match the verified download", log.read_text(encoding="utf-8"))

    def test_exe_update_helper_rejects_published_sha256_mismatch_before_closing_companion(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "download.exe"
            ready = root / "helper.ready"
            log = root / "launch.log"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            wait_calls = []

            result = self.run_update_helper(
                target, archive, 1234, "1.7.17", log, ready,
                expected_sha256="0" * 64,
                wait_for_parent=lambda *_args: wait_calls.append(True),
                process_starter=lambda *_args: self.fail("Companion must not be restarted"),
            )

            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(wait_calls, [])
            self.assertFalse(ready.exists())
            self.assertEqual(list(root.glob("*.update-*.tmp")), [])
            self.assertIn("published SHA-256", log.read_text(encoding="utf-8"))

    def test_exe_update_helper_rechecks_published_sha_after_parent_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "download.exe"
            ready = root / "helper.ready"
            log = root / "launch.log"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            restarted = []

            def alter_staged_file_after_parent_exit(_pid, _timeout):
                staged_files = list(root.glob("Companion.exe.update-*.tmp"))
                self.assertEqual(len(staged_files), 1)
                with staged_files[0].open("r+b") as stream:
                    stream.seek(32)
                    stream.write(b"X")

            result = self.run_update_helper(
                target,
                archive,
                1234,
                "1.7.17",
                log,
                ready,
                wait_for_parent=alter_staged_file_after_parent_exit,
                process_starter=lambda path: restarted.append(Path(path)),
            )

            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(restarted, [target])
            self.assertFalse(ready.exists())
            self.assertEqual(list(root.glob("*.update-*.tmp")), [])
            self.assertEqual(list(root.glob("*.backup-*.bak")), [])
            self.assertIn("no longer matches the published SHA-256", log.read_text(encoding="utf-8"))

    def test_exe_update_helper_rejects_modified_backup_before_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "download.exe"
            ready = root / "helper.ready"
            log = root / "launch.log"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            new_bytes = b"MZ" + (b"N" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(new_bytes)
            wait_calls = []
            restarted = []
            original_copy2 = app.shutil.copy2

            def corrupt_backup_copy(source, destination):
                result = original_copy2(source, destination)
                if Path(source) == target:
                    with Path(destination).open("r+b") as stream:
                        stream.seek(32)
                        stream.write(b"X")
                return result

            with patch.object(app.shutil, "copy2", side_effect=corrupt_backup_copy):
                result = self.run_update_helper(
                    target, archive, 1234, "1.7.17", log, ready,
                    wait_for_parent=lambda *_args: wait_calls.append(True),
                    process_starter=lambda path: restarted.append(Path(path)),
                )

            self.assertEqual(result, 1)
            self.assertEqual(wait_calls, [True])
            self.assertEqual(restarted, [target])
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertFalse(list(root.glob("*.backup-*.bak")))
            self.assertIn("backup does not match the installed EXE", log.read_text(encoding="utf-8"))

    def test_exe_update_helper_rejects_non_executable_before_closing_companion(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Companion.exe"
            archive = root / "download.exe"
            log = root / "launch.log"
            ready = root / "helper.ready"
            old_bytes = b"MZ" + (b"O" * (1024 * 1024))
            target.write_bytes(old_bytes)
            archive.write_bytes(b"not an executable" + (b"X" * (1024 * 1024)))
            wait_calls = []

            result = self.run_update_helper(
                target,
                archive,
                1234,
                "1.7.17",
                log,
                ready,
                wait_for_parent=lambda *_args: wait_calls.append(True),
                process_starter=lambda _path: self.fail("Companion must not be restarted"),
            )

            self.assertEqual(result, 1)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(wait_calls, [])
            self.assertFalse(ready.exists())
            self.assertIn("not a valid Windows EXE", log.read_text(encoding="utf-8"))

    def test_exe_update_startup_marker_is_written_by_the_new_companion(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "updates" / "startup.started"
            app.write_exe_update_startup_marker(marker)
            self.assertEqual(marker.read_text(encoding="ascii"), "started")

    @unittest.skipUnless(app.IS_WINDOWS, "Requires the Windows process API")
    @unittest.skipUnless(
        os.environ.get("WUWA_COMPANION_TEST_EXE"),
        "Requires a PyInstaller one-file EXE built by the Windows CI job",
    )
    def test_packaged_onefile_exe_can_apply_an_update_to_a_second_copy(self):
        built_exe = Path(os.environ["WUWA_COMPANION_TEST_EXE"]).resolve()
        self.assertTrue(built_exe.is_file(), f"Packaged EXE not found: {built_exe}")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / "UpdateHelper.exe"
            target = root / "InstalledCompanion.exe"
            archive = root / "ReleaseCompanion.exe"
            ready = root / "helper.ready"
            old_started = root / "old_companion.started"
            log = root / "update.log"
            shutil.copy2(built_exe, helper)
            shutil.copy2(built_exe, target)
            shutil.copy2(built_exe, archive)

            taskkill = (
                Path(os.environ.get("SystemRoot", r"C:\Windows"))
                / "System32" / "taskkill.exe"
            )
            parent = None
            helper_process = None
            launched_pid = None

            try:
                # Run the installed one-file build first so its bootloader owns
                # the target EXE image while the separate helper stages the update.
                parent = app.subprocess.Popen(
                    [str(target), "--exe-update-started", str(old_started)],
                    cwd=str(root),
                    stdin=app.subprocess.DEVNULL,
                    stdout=app.subprocess.DEVNULL,
                    stderr=app.subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=getattr(app.subprocess, "DETACHED_PROCESS", 0),
                )
                startup_deadline = app.time.monotonic() + 30.0
                while not old_started.is_file() and parent.poll() is None:
                    if app.time.monotonic() >= startup_deadline:
                        break
                    app.time.sleep(0.05)
                self.assertTrue(
                    old_started.is_file(),
                    "Installed one-file Companion did not confirm GUI startup",
                )
                self.assertIsNone(parent.poll(), "Installed Companion exited before updater startup")

                helper_process = app.subprocess.Popen(
                    [
                        str(helper),
                        "--apply-exe-update",
                        str(target),
                        str(archive),
                        str(parent.pid),
                        "ci-smoke",
                        str(log),
                        str(ready),
                        hashlib.sha256(archive.read_bytes()).hexdigest(),
                    ],
                    cwd=str(root),
                    stdin=app.subprocess.DEVNULL,
                    stdout=app.subprocess.DEVNULL,
                    stderr=app.subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=getattr(app.subprocess, "DETACHED_PROCESS", 0),
                )

                # Do not stop the old app until the helper has opened its process
                # wait handle and atomically staged the new EXE.
                ready_deadline = app.time.monotonic() + 30.0
                while not ready.is_file() and helper_process.poll() is None:
                    if app.time.monotonic() >= ready_deadline:
                        break
                    app.time.sleep(0.05)
                self.assertTrue(
                    ready.is_file(),
                    "Update helper did not secure the old process handle and create its ready marker",
                )
                self.assertIsNone(parent.poll(), "Old Companion exited before the ready handshake")

                terminate_parent = app.subprocess.run(
                    [str(taskkill), "/PID", str(parent.pid), "/T", "/F"],
                    stdin=app.subprocess.DEVNULL,
                    stdout=app.subprocess.DEVNULL,
                    stderr=app.subprocess.DEVNULL,
                    creationflags=getattr(app.subprocess, "CREATE_NO_WINDOW", 0),
                    check=False,
                    timeout=10.0,
                )
                self.assertEqual(
                    terminate_parent.returncode,
                    0,
                    "Could not close the old one-file Companion process tree",
                )
                parent.wait(timeout=10.0)

                helper_exit = helper_process.wait(timeout=120.0)
                output = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
                self.assertEqual(helper_exit, 0, output)
                self.assertTrue(target.is_file())
                self.assertFalse(archive.exists())
                self.assertEqual(list(root.glob("InstalledCompanion.exe.backup-*.bak")), [])
                self.assertIn("GUI startup confirmed", output)

                match = re.search(r"GUI startup confirmed; PID=(\d+)", output)
                self.assertIsNotNone(match, output)
                launched_pid = int(match.group(1))

            finally:
                if parent is not None and parent.poll() is None:
                    app.subprocess.run(
                        [str(taskkill), "/PID", str(parent.pid), "/T", "/F"],
                        stdin=app.subprocess.DEVNULL,
                        stdout=app.subprocess.DEVNULL,
                        stderr=app.subprocess.DEVNULL,
                        creationflags=getattr(app.subprocess, "CREATE_NO_WINDOW", 0),
                        check=False,
                        timeout=10.0,
                    )
                    try:
                        parent.wait(timeout=5.0)
                    except app.subprocess.TimeoutExpired:
                        pass
                if helper_process is not None and helper_process.poll() is None:
                    app.subprocess.run(
                        [str(taskkill), "/PID", str(helper_process.pid), "/T", "/F"],
                        stdin=app.subprocess.DEVNULL,
                        stdout=app.subprocess.DEVNULL,
                        stderr=app.subprocess.DEVNULL,
                        creationflags=getattr(app.subprocess, "CREATE_NO_WINDOW", 0),
                        check=False,
                        timeout=10.0,
                    )
                app.subprocess.run(
                    [str(taskkill), "/IM", target.name, "/T", "/F"],
                    stdin=app.subprocess.DEVNULL,
                    stdout=app.subprocess.DEVNULL,
                    stderr=app.subprocess.DEVNULL,
                    creationflags=getattr(app.subprocess, "CREATE_NO_WINDOW", 0),
                    check=False,
                    timeout=10.0,
                )
                if launched_pid is not None:
                    app.subprocess.run(
                        [str(taskkill), "/PID", str(launched_pid), "/T", "/F"],
                        stdin=app.subprocess.DEVNULL,
                        stdout=app.subprocess.DEVNULL,
                        stderr=app.subprocess.DEVNULL,
                        creationflags=getattr(app.subprocess, "CREATE_NO_WINDOW", 0),
                        check=False,
                        timeout=10.0,
                    )
                try:
                    old_started.unlink()
                except OSError:
                    pass

    def test_wait_for_windows_process_exit_waits_for_the_exact_child(self):
        child = app.subprocess.Popen(
            [app.sys.executable, "-c", "import time; time.sleep(0.2)"],
            stdin=app.subprocess.DEVNULL,
            stdout=app.subprocess.DEVNULL,
            stderr=app.subprocess.DEVNULL,
        )
        try:
            ready_signals = []
            app.wait_for_windows_process_exit(
                child.pid,
                timeout=5.0,
                on_wait_started=lambda: ready_signals.append(child.poll()),
            )
            self.assertEqual(len(ready_signals), 1)
            self.assertIsNone(ready_signals[0])
            self.assertIsNotNone(child.poll())
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5.0)

    @unittest.skipUnless(app.IS_WINDOWS, "Requires the Windows process API")
    def test_wait_for_windows_process_exit_times_out_for_a_live_child(self):
        child = app.subprocess.Popen(
            [app.sys.executable, "-c", "import time; time.sleep(5)"],
            stdin=app.subprocess.DEVNULL,
            stdout=app.subprocess.DEVNULL,
            stderr=app.subprocess.DEVNULL,
        )
        try:
            with self.assertRaises(TimeoutError):
                app.wait_for_windows_process_exit(child.pid, timeout=0.05)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5.0)

    @unittest.skipUnless(app.IS_WINDOWS, "Requires the Windows process API")
    def test_wait_for_windows_process_exit_accepts_an_already_exited_process(self):
        child = app.subprocess.Popen(
            [app.sys.executable, "-c", "pass"],
            stdin=app.subprocess.DEVNULL,
            stdout=app.subprocess.DEVNULL,
            stderr=app.subprocess.DEVNULL,
        )
        child.wait(timeout=5.0)
        ready_signals = []
        app.wait_for_windows_process_exit(
            child.pid,
            timeout=1.0,
            on_wait_started=lambda: ready_signals.append(True),
        )
        self.assertEqual(ready_signals, [True])

    def test_exception_after_exe_helper_launch_stops_process_and_cleans_copy(self):
        class FakeVar:
            def get(self):
                return True

            def set(self, _value):
                pass

        class FakeProcess:
            pid = 12345

            def __init__(self):
                self.exit_code = None
                self.terminated = False

            def poll(self):
                return self.exit_code

            def terminate(self):
                self.terminated = True
                self.exit_code = 1

            def wait(self, timeout=None):
                return self.exit_code

        class FakeRoot:
            def after(self, *_args):
                raise RuntimeError("simulated Tk scheduling failure")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = root / "settings.json"
            download = root / "verified-update.exe"
            download.write_bytes(b"MZ" + (b"X" * (1024 * 1024)))
            process = FakeProcess()

            companion = object.__new__(app.CompanionApp)
            companion.closing = False
            companion._update_install_started = False
            companion.auto_install_updates_var = FakeVar()
            companion._pending_update_release = release_for("1.7.17")
            companion._pending_exe_update = download
            companion._pending_exe_update_sha256 = hashlib.sha256(download.read_bytes()).hexdigest()
            companion.running = False
            companion.launch_pending = False
            companion.external_tappo_restart_pending = False
            companion._remember_tappo_for_update_restart = lambda: None
            companion._save_settings = lambda: None
            companion.root = FakeRoot()
            companion.update_check_status_var = FakeVar()
            companion._update_installer_process = None
            companion._update_installer_helper_path = None
            companion._update_installer_ready_path = None
            companion._update_installer_started_at = None
            companion._restart_tappo_after_update_pending = False

            with (
                patch.object(app, "IS_WINDOWS", True),
                patch.object(app.sys, "frozen", True, create=True),
                patch.object(app, "settings_path", return_value=settings),
                patch.object(app, "launch_log_path", return_value=root / "launch.log"),
                patch.object(app, "write_launch_log"),
                patch.object(app.subprocess, "Popen", return_value=process),
                patch.object(
                    app,
                    "stop_companion_process_tree",
                    side_effect=lambda child, timeout: (child.terminate() or True),
                ) as stop_tree,
                patch.object(app, "schedule_exe_update_helper_cleanup") as cleanup,
            ):
                cleanup.side_effect = lambda path: Path(path).unlink()
                companion._try_install_pending_exe_update()

            stop_tree.assert_called_once_with(process, timeout=10.0)

            self.assertTrue(process.terminated)
            cleanup.assert_called_once()
            helper_path = cleanup.call_args.args[0]
            self.assertTrue(helper_path.name.startswith("WuwaTappoCompanion_UpdateHelper_"))
            self.assertFalse(helper_path.exists())
            self.assertFalse(companion._update_install_started)
            self.assertIsNone(companion._update_installer_process)
            self.assertIsNone(companion._update_installer_helper_path)

    def test_failed_exe_helper_start_stops_the_complete_helper_tree(self):
        class FakeVar:
            def set(self, _value):
                pass

        class FakeProcess:
            def __init__(self):
                self.exit_code = None

            def poll(self):
                return self.exit_code

        process = FakeProcess()
        companion = object.__new__(app.CompanionApp)
        companion._update_installer_helper_path = None
        companion._update_installer_ready_path = None
        companion._update_install_started = True
        companion._update_installer_process = process
        companion._update_installer_started_at = 1.0
        companion._restart_tappo_after_update_pending = True
        companion._save_settings = lambda: None
        companion.update_check_status_var = FakeVar()
        companion.dialogs = type("Dialogs", (), {"showerror": lambda *_args, **_kwargs: None})()
        companion.root = object()

        with patch.object(app, "stop_companion_process_tree", return_value=True) as stop_tree:
            companion._fail_update_installer_start("Helper timed out")

        stop_tree.assert_called_once_with(process, timeout=10.0)
        self.assertIsNone(companion._update_installer_process)
        self.assertFalse(companion._update_install_started)

    def test_failed_source_helper_start_removes_only_its_bootstrap_folder(self):
        class FakeVar:
            def set(self, _value):
                pass

        class FakeDialogs:
            def showerror(self, *_args, **_kwargs):
                pass

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bootstrap = root / "WuwaTappoCompanion_Updater_test"
            bootstrap.mkdir()
            helper = bootstrap / "auto_update.ps1"
            ready = bootstrap / "updater.ready"
            helper.write_text("helper", encoding="utf-8")
            ready.write_text("ready", encoding="ascii")
            sibling = root / "unrelated.keep"
            sibling.write_text("preserve", encoding="ascii")

            companion = object.__new__(app.CompanionApp)
            companion._update_installer_helper_path = helper
            companion._update_installer_ready_path = ready
            companion._update_install_started = True
            companion._update_installer_process = None
            companion._update_installer_started_at = 1.0
            companion._update_installer_ready_check_scheduled = False
            companion._restart_tappo_after_update_pending = True
            companion._save_settings = lambda: None
            companion.update_check_status_var = FakeVar()
            companion.dialogs = FakeDialogs()
            companion.root = object()

            companion._fail_update_installer_start("Source helper failed")

            self.assertFalse(bootstrap.exists())
            self.assertTrue(sibling.is_file())
            self.assertIsNone(companion._update_installer_helper_path)
            self.assertFalse(companion._update_install_started)



    def test_failed_exe_helper_start_schedules_helper_and_ready_file_cleanup(self):
        class FakeVar:
            def set(self, value):
                self.value = value

        class FakeDialogs:
            def showerror(self, *_args, **_kwargs):
                pass

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / "WuwaTappoCompanion_UpdateHelper_failed.exe"
            ready = Path(str(helper) + ".ready")
            helper.write_bytes(b"temporary helper")
            ready.write_text("ready", encoding="ascii")
            update_lock = root / ".exe-update.lock"
            update_lock.write_bytes(b"lock")

            companion = object.__new__(app.CompanionApp)
            companion._update_installer_helper_path = helper
            companion._update_installer_ready_path = ready
            companion._update_install_started = True
            companion._update_installer_process = None
            companion._update_installer_started_at = 1.0
            companion._restart_tappo_after_update_pending = True
            companion._save_settings = lambda: None
            companion.update_check_status_var = FakeVar()
            companion.dialogs = FakeDialogs()
            companion.root = object()

            with patch.object(app, "schedule_exe_update_helper_cleanup") as cleanup:
                companion._fail_update_installer_start("Helper failed")

            cleanup.assert_called_once_with(helper)
            self.assertFalse(ready.exists())
            self.assertTrue(update_lock.is_file(), "EXE helper cleanup must not remove its shared lock directory")
            self.assertIsNone(companion._update_installer_helper_path)
            self.assertIsNone(companion._update_installer_ready_path)
            self.assertFalse(companion._update_install_started)
            self.assertFalse(companion._restart_tappo_after_update_pending)

    def test_replace_executable_with_retry_waits_for_windows_file_release(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            staged = root / "staged.exe"
            target = root / "Companion.exe"
            staged.write_bytes(b"new executable")
            target.write_bytes(b"old executable")
            original_replace = app.os.replace
            attempts = []

            def delayed_replace(source, destination):
                attempts.append((Path(source), Path(destination)))
                if len(attempts) < 3:
                    raise PermissionError("simulated executable image lock")
                return original_replace(source, destination)

            with patch.object(app.os, "replace", side_effect=delayed_replace):
                app.replace_executable_with_retry(
                    staged, target, timeout=1.0, retry_interval=0.01
                )

            self.assertEqual(len(attempts), 3)
            self.assertEqual(target.read_bytes(), b"new executable")
            self.assertFalse(staged.exists())

    def test_replace_executable_with_retry_preserves_original_after_timeout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            staged = root / "staged.exe"
            target = root / "Companion.exe"
            staged.write_bytes(b"new executable")
            target.write_bytes(b"old executable")

            with patch.object(app.os, "replace", side_effect=PermissionError("still locked")):
                with self.assertRaisesRegex(TimeoutError, "Windows kept the executable locked"):
                    app.replace_executable_with_retry(
                        staged, target, timeout=0.05, retry_interval=0.01
                    )

            self.assertEqual(target.read_bytes(), b"old executable")
            self.assertEqual(staged.read_bytes(), b"new executable")

    @unittest.skipUnless(app.IS_WINDOWS, "Requires taskkill process-tree support")
    def test_stop_companion_process_tree_stops_pyinstaller_parent_and_child(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "child.pid"
            child_code = (
                "import subprocess, sys, time; "
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(str(child.pid)); "
                "time.sleep(60)"
            )
            parent = app.subprocess.Popen(
                [app.sys.executable, "-c", child_code, str(pid_file)],
                stdin=app.subprocess.DEVNULL,
                stdout=app.subprocess.DEVNULL,
                stderr=app.subprocess.DEVNULL,
            )
            child_pid = None
            try:
                deadline = app.time.monotonic() + 5.0
                while not pid_file.is_file() and app.time.monotonic() < deadline:
                    app.time.sleep(0.05)
                self.assertTrue(pid_file.is_file(), "Child process did not start")
                child_pid = int(pid_file.read_text(encoding="ascii"))
                self.assertTrue(app.stop_companion_process_tree(parent, timeout=5.0))
                app.wait_for_windows_process_exit(child_pid, timeout=5.0)
                self.assertIsNotNone(parent.poll())
            finally:
                if parent.poll() is None:
                    parent.terminate()
                    parent.wait(timeout=5.0)
                if child_pid is not None:
                    taskkill_executable = (
                        Path(app.os.environ.get("SystemRoot", r"C:\Windows"))
                        / "System32" / "taskkill.exe"
                    )
                    app.subprocess.run(
                        [str(taskkill_executable), "/PID", str(child_pid), "/T", "/F"],
                        stdin=app.subprocess.DEVNULL,
                        stdout=app.subprocess.DEVNULL,
                        stderr=app.subprocess.DEVNULL,
                        check=False,
                        timeout=5.0,
                    )
                    try:
                        app.wait_for_windows_process_exit(child_pid, timeout=1.0)
                    except TimeoutError:
                        pass

    def test_updater_ready_marker_is_rechecked_before_companion_closes(self):
        class RunningProcess:
            def poll(self):
                return None

        class FakeRoot:
            def __init__(self):
                self.calls = []

            def after(self, delay, callback, *args):
                self.calls.append((delay, callback, args))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / "WuwaTappoCompanion_UpdateHelper_ready.exe"
            ready = Path(str(helper) + ".ready")
            ready.write_text("ready", encoding="ascii")
            process = RunningProcess()

            companion = object.__new__(app.CompanionApp)
            companion.closing = False
            companion._update_installer_process = process
            companion._update_installer_helper_path = helper
            companion._update_installer_ready_path = ready
            companion._update_installer_started_at = app.time.monotonic()
            companion._update_installer_ready_check_scheduled = False
            companion.root = FakeRoot()
            companion.close = lambda: None

            companion._poll_update_installer_start()
            companion._poll_update_installer_start()

            self.assertTrue(companion._update_installer_ready_check_scheduled)
            self.assertEqual(len(companion.root.calls), 1)
            delay, callback, args = companion.root.calls[0]
            self.assertEqual(delay, 500)
            self.assertEqual(callback, companion._confirm_update_installer_ready)
            self.assertEqual(args, (process, ready))
            self.assertIs(companion._update_installer_process, process)

    def test_updater_that_exits_after_ready_keeps_companion_open(self):
        class ExitedProcess:
            def poll(self):
                return 7

        class FakeVar:
            def set(self, _value):
                pass

        class FakeDialogs:
            def showerror(self, *_args, **_kwargs):
                pass

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / "WuwaTappoCompanion_UpdateHelper_exited.exe"
            ready = Path(str(helper) + ".ready")
            helper.write_bytes(b"temporary helper")
            ready.write_text("ready", encoding="ascii")
            process = ExitedProcess()

            companion = object.__new__(app.CompanionApp)
            companion.closing = False
            companion._update_install_started = True
            companion._update_installer_process = process
            companion._update_installer_helper_path = helper
            companion._update_installer_ready_path = ready
            companion._update_installer_started_at = app.time.monotonic()
            companion._update_installer_ready_check_scheduled = True
            companion._restart_tappo_after_update_pending = True
            companion._save_settings = lambda: None
            companion.update_check_status_var = FakeVar()
            companion.dialogs = FakeDialogs()
            companion.root = object()

            with (
                patch.object(app, "stop_companion_process_tree", return_value=True) as stop_tree,
                patch.object(app, "schedule_exe_update_helper_cleanup") as cleanup,
                patch.object(app, "launch_log_path", return_value=root / "launch.log"),
                patch.object(app, "write_launch_log"),
            ):
                companion._confirm_update_installer_ready(process, ready)

            stop_tree.assert_called_once_with(process, timeout=10.0)
            cleanup.assert_called_once_with(helper)
            self.assertFalse(ready.exists())
            self.assertFalse(companion._update_install_started)
            self.assertIsNone(companion._update_installer_process)
            self.assertIsNone(companion._update_installer_helper_path)
            self.assertFalse(companion._restart_tappo_after_update_pending)

    def test_exe_update_helper_cleanup_removes_handshake_markers_after_unlock(self):
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "WuwaTappoCompanion_UpdateHelper_test.exe"
            ready = Path(str(helper) + ".ready")
            started = Path(str(ready) + ".started")
            helper.write_bytes(b"temporary helper")
            ready.write_text("ready", encoding="ascii")
            started.write_text("started", encoding="ascii")

            with patch.object(
                app,
                "remove_exe_update_helper_when_unlocked",
                side_effect=lambda path: Path(path).unlink(),
            ):
                app.cleanup_exe_update_helper_and_markers(helper)

            self.assertFalse(helper.exists())
            self.assertFalse(ready.exists())
            self.assertFalse(started.exists())

    def test_stale_helper_cleanup_schedules_only_old_exe_copies(self):
        with tempfile.TemporaryDirectory() as folder:
            app_data = Path(folder)
            helper_directory = app_data / "updates" / "helpers"
            helper_directory.mkdir(parents=True)
            old_helper = helper_directory / "WuwaTappoCompanion_UpdateHelper_old.exe"
            recent_helper = helper_directory / "WuwaTappoCompanion_UpdateHelper_recent.exe"
            old_helper.write_bytes(b"old")
            recent_helper.write_bytes(b"recent")
            os.utime(old_helper, (500, 500))
            os.utime(recent_helper, (1500, 1500))

            with (
                patch.object(app, "settings_path", return_value=app_data / "settings.json"),
                patch.object(app, "schedule_exe_update_helper_cleanup") as schedule_cleanup,
            ):
                app.cleanup_stale_exe_update_helpers(max_age_seconds=900, now=2000)

            schedule_cleanup.assert_called_once_with(old_helper)



    def test_stale_helper_cleanup_preserves_markers_for_existing_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            app_data = Path(folder)
            helper_directory = app_data / "updates" / "helpers"
            helper_directory.mkdir(parents=True)
            active_helper = helper_directory / "WuwaTappoCompanion_UpdateHelper_active.exe"
            active_ready = Path(str(active_helper) + ".ready")
            orphan_helper = helper_directory / "WuwaTappoCompanion_UpdateHelper_orphan.exe"
            orphan_ready = Path(str(orphan_helper) + ".ready")
            active_helper.write_bytes(b"active helper")
            active_ready.write_text("ready", encoding="ascii")
            orphan_ready.write_text("ready", encoding="ascii")
            os.utime(orphan_ready, (500, 500))

            with (
                patch.object(app, "settings_path", return_value=app_data / "settings.json"),
                patch.object(app, "schedule_exe_update_helper_cleanup") as schedule_cleanup,
            ):
                app.cleanup_stale_exe_update_helpers(max_age_seconds=900, now=2000)

            schedule_cleanup.assert_not_called()

            self.assertTrue(active_ready.exists())
            self.assertFalse(orphan_ready.exists())

    def test_exe_update_helper_cleanup_removes_released_helper_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "WuwaTappoCompanion_UpdateHelper_test.exe"
            helper.write_bytes(b"temporary helper")
            app.remove_exe_update_helper_when_unlocked(
                helper, attempts=1, retry_interval=0
            )
            self.assertFalse(helper.exists())

    def test_exe_updater_no_longer_references_a_powershell_update_script(self):
        root = Path(__file__).resolve().parents[1]
        app_source = (root / "wuwa_tappo_companion.py").read_text(encoding="utf-8-sig")
        self.assertNotIn("auto_update_exe.ps1", app_source)
        self.assertNotIn("build_exe_update_arguments", app_source)
        self.assertNotIn("write_ascii_powershell_script", app_source)
        self.assertIn("prepare_exe_update_helper_copy(helper_directory)", app_source)
        self.assertIn('sys.argv[1:2] == ["--apply-exe-update"]', app_source)
        self.assertIn('root.after(250, write_exe_update_startup_marker, startup_marker_path)', app_source)
        self.assertIn("wait_for_companion_startup(new_process", app_source)

    def test_source_updater_allows_tappo_to_stay_open_and_restarts_companion(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "scripts" / "auto_update.ps1").read_text(encoding="utf-8-sig")
        self.assertNotIn("$tappo = Get-CimInstance", source)
        self.assertNotIn("Wuwa Tappo всё ещё запущен", source)
        self.assertIn("$restartProcess = Start-Companion", source)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell 5.1 source update integration test")
    def test_source_update_installs_files_and_restarts_companion_on_windows_powershell_51(self):
        root = Path(__file__).resolve().parents[1]
        powershell = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        )
        if not powershell.is_file():
            self.skipTest("Windows PowerShell 5.1 is not installed")

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            install_root = base / "install"
            install_root.mkdir()
            installed_entry = install_root / "wuwa_tappo_companion.py"
            old_entry = "previous Companion source\n"
            installed_entry.write_text(old_entry, encoding="utf-8")

            archive = base / "Update.zip"
            archive_bytes = make_update_zip("1.7.17")
            archive.write_bytes(archive_bytes)
            expected_sha256 = hashlib.sha256(archive_bytes).hexdigest()

            bootstrap = base / "bootstrap"
            bootstrap.mkdir()
            updater_script = bootstrap / "auto_update.ps1"
            source_updater = (root / "scripts" / "auto_update.ps1").read_text(
                encoding="utf-8-sig"
            )
            source_updater = source_updater.replace(
                "Start-Sleep -Seconds 7", "Start-Sleep -Milliseconds 400"
            )
            updater_script.write_text(source_updater, encoding="utf-8-sig")

            started = base / "companion-started.txt"
            finished = base / "companion-finished.txt"
            restart_script = base / "restart_stub.py"
            restart_script.write_text(
                "from pathlib import Path\n"
                "import time\n"
                f"STARTED = Path({str(started)!r})\n"
                f"FINISHED = Path({str(finished)!r})\n"
                "STARTED.write_text('started', encoding='ascii')\n"
                "time.sleep(3)\n"
                "FINISHED.write_text('finished', encoding='ascii')\n",
                encoding="utf-8",
            )

            log_path = base / "update.log"
            ready_path = base / "updater.ready"
            backup_root = base / "backups"
            args = [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(updater_script),
                "-InstallRoot",
                str(install_root),
                "-ArchivePath",
                str(archive),
                "-ExpectedSha256",
                expected_sha256,
                "-ParentProcessId",
                "2147483647",
                "-ExpectedVersion",
                "1.7.17",
                "-RestartPython",
                app.sys.executable,
                "-RestartScript",
                str(restart_script),
                "-BackupRoot",
                str(backup_root),
                "-LogPath",
                str(log_path),
                "-ReadyPath",
                str(ready_path),
            ]
            result = subprocess.run(
                args,
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )

            finish_deadline = time.monotonic() + 6
            while not finished.is_file() and time.monotonic() < finish_deadline:
                time.sleep(0.05)
            time.sleep(0.2)

            log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else "<no updater log>"
            diagnostics = (
                f"return code: {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}\n"
                f"updater log:\n{log_text}\n"
                f"Companion started: {started.is_file()}\n"
                f"Companion finished: {finished.is_file()}"
            )
            self.assertEqual(result.returncode, 0, diagnostics)
            self.assertTrue(started.is_file(), diagnostics)
            self.assertTrue(finished.is_file(), diagnostics)
            self.assertEqual(installed_entry.read_text(encoding="utf-8"), "print('companion')")
            self.assertEqual((install_root / "VERSION.txt").read_text(encoding="utf-8").strip(), "1.7.17")
            self.assertTrue((install_root / "tappo_cdp.py").is_file())
            self.assertTrue((install_root / "assets" / "ui_bundle_parts" / "01.b64").is_file())
            self.assertFalse(archive.exists(), "A successfully applied Update.zip should be removed.")
            self.assertTrue((backup_root / ".source-update.lock").is_file())
            backups = list(backup_root.rglob("wuwa_tappo_companion.py"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), old_entry)
            self.assertIn("Обновление v1.7.17 успешно завершено", log_text)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell file-lock integration test")
    def test_source_update_does_not_restart_companion_when_rollback_is_incomplete(self):
        root = Path(__file__).resolve().parents[1]
        powershell = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        )
        if not powershell.is_file():
            self.skipTest("Windows PowerShell 5.1 is not installed")

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            install_root = base / "install"
            install_root.mkdir()
            installed_entry = install_root / "wuwa_tappo_companion.py"
            old_entry = "previous Companion source\n"
            installed_entry.write_text(old_entry, encoding="utf-8")

            archive = base / "Update.zip"
            archive_bytes = make_update_zip("1.7.17")
            archive.write_bytes(archive_bytes)
            expected_sha256 = hashlib.sha256(archive_bytes).hexdigest()

            bootstrap = base / "bootstrap"
            bootstrap.mkdir()
            updater_script = bootstrap / "auto_update.ps1"
            source_updater = (root / "scripts" / "auto_update.ps1").read_text(
                encoding="utf-8-sig"
            )
            source_updater = source_updater.replace(
                "Start-Sleep -Seconds 7", "Start-Sleep -Milliseconds 400"
            )
            updater_script.write_text(source_updater, encoding="utf-8-sig")

            lock_script = base / "hold_file_lock.ps1"
            lock_script.write_text(
                r"""param(
    [string]$TargetPath,
    [string]$ReadyPath,
    [string]$ReleasePath,
    [string]$DonePath,
    [string]$ErrorPath
)
$handle = $null
$lockError = $null
try {
    $handle = [System.IO.File]::Open(
        $TargetPath,
        [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::Read,
        [System.IO.FileShare]::Read
    )
    [System.IO.File]::WriteAllText($ReadyPath, 'ready')
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Path -LiteralPath $ReleasePath)) {
        if ((Get-Date) -ge $deadline) { throw 'Test lock release timed out.' }
        Start-Sleep -Milliseconds 50
    }
}
catch {
    $lockError = $_.Exception.ToString()
    [System.IO.File]::WriteAllText($ErrorPath, $lockError)
}
finally {
    if ($handle) { $handle.Dispose() }
}
if ($lockError) { exit 1 }
[System.IO.File]::WriteAllText($DonePath, 'done')
""",
                encoding="utf-8-sig",
            )

            counter = base / "restart-count.txt"
            restart_marker = base / "unexpected-rollback-restart.txt"
            lock_ready = base / "lock.ready"
            lock_release = base / "lock.release"
            lock_done = base / "lock.done"
            lock_error = base / "lock.error"
            restart_script = base / "restart_stub.py"
            restart_script.write_text(
                "from pathlib import Path\n"
                f"COUNTER = Path({str(counter)!r})\n"
                f"RESTART_MARKER = Path({str(restart_marker)!r})\n"
                "count = int(COUNTER.read_text(encoding='ascii')) + 1 if COUNTER.exists() else 1\n"
                "COUNTER.write_text(str(count), encoding='ascii')\n"
                "if count > 1:\n"
                "    RESTART_MARKER.write_text('rollback restart attempted', encoding='ascii')\n"
                "raise SystemExit(1)\n",
                encoding="utf-8",
            )

            log_path = base / "update.log"
            ready_path = base / "updater.ready"
            backup_root = base / "backups"
            args = [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(updater_script),
                "-InstallRoot",
                str(install_root),
                "-ArchivePath",
                str(archive),
                "-ExpectedSha256",
                expected_sha256,
                "-ParentProcessId",
                "2147483647",
                "-ExpectedVersion",
                "1.7.17",
                "-RestartPython",
                app.sys.executable,
                "-RestartScript",
                str(restart_script),
                "-BackupRoot",
                str(backup_root),
                "-LogPath",
                str(log_path),
                "-ReadyPath",
                str(ready_path),
            ]

            lock_process = subprocess.Popen(
                [
                    str(powershell),
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(lock_script),
                    str(installed_entry),
                    str(lock_ready),
                    str(lock_release),
                    str(lock_done),
                    str(lock_error),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                close_fds=True,
            )
            lock_output = ""
            try:
                lock_deadline = time.monotonic() + 10
                while (
                    not lock_ready.is_file()
                    and not lock_error.is_file()
                    and lock_process.poll() is None
                    and time.monotonic() < lock_deadline
                ):
                    time.sleep(0.05)
                self.assertTrue(
                    lock_ready.is_file(),
                    "The test process did not acquire the file lock. "
                    + (
                        lock_error.read_text(encoding="utf-8", errors="replace")
                        if lock_error.is_file()
                        else ""
                    ),
                )
                result = subprocess.run(
                    args,
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    check=False,
                )
            finally:
                lock_release.write_text("release", encoding="ascii")
                try:
                    lock_output, _ = lock_process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    lock_process.kill()
                    lock_output, _ = lock_process.communicate(timeout=5)
                    self.fail("The file-lock process did not stop after release.")

            log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else "<no updater log>"
            diagnostics = (
                f"return code: {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}\n"
                f"lock process output:\n{lock_output}\n"
                f"updater log:\n{log_text}\n"
                f"lock done: {lock_done.is_file()}"
            )
            self.assertTrue(lock_done.is_file(), "The file-lock process did not release its handle.\n" + diagnostics)
            self.assertEqual(result.returncode, 1, diagnostics)
            self.assertFalse(
                restart_marker.exists(),
                "The old Companion was launched despite an incomplete rollback.\n" + diagnostics,
            )
            self.assertFalse(counter.exists(), "Companion was launched despite incomplete rollback.\n" + diagnostics)
            self.assertIn("Откат не завершён", log_text)
            self.assertIn("Companion оставлен закрытым", log_text)
            self.assertTrue(installed_entry.is_file())
            backups = list(backup_root.rglob("wuwa_tappo_companion.py"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), old_entry)



    @unittest.skipUnless(os.name == "nt", "Windows PowerShell process-tree rollback integration test")
    def test_source_update_stops_new_companion_process_tree_before_rollback(self):
        root = Path(__file__).resolve().parents[1]
        powershell = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        )
        if not powershell.is_file():
            self.skipTest("Windows PowerShell 5.1 is not installed")

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            install_root = base / "install"
            install_root.mkdir()
            installed_entry = install_root / "wuwa_tappo_companion.py"
            old_entry = "previous Companion source\n"
            installed_entry.write_text(old_entry, encoding="utf-8")

            archive = base / "Update.zip"
            archive_bytes = make_update_zip("1.7.17")
            archive.write_bytes(archive_bytes)
            expected_sha256 = hashlib.sha256(archive_bytes).hexdigest()

            child_lock_ready = base / "child-lock.ready"
            child_lock_script = base / "hold_updated_file.ps1"
            child_lock_script.write_text(
                r"""param([string]$TargetPath, [string]$ReadyPath)
$handle = [System.IO.File]::Open(
    $TargetPath,
    [System.IO.FileMode]::Open,
    [System.IO.FileAccess]::Read,
    [System.IO.FileShare]::Read
)
try {
    [System.IO.File]::WriteAllText($ReadyPath, 'ready')
    Start-Sleep -Seconds 60
}
finally {
    if ($handle) { $handle.Dispose() }
}
""",
                encoding="utf-8-sig",
            )

            bootstrap = base / "bootstrap"
            bootstrap.mkdir()
            updater_script = bootstrap / "auto_update.ps1"
            source_updater = (root / "scripts" / "auto_update.ps1").read_text(
                encoding="utf-8-sig"
            )
            ready_literal = str(child_lock_ready).replace("'", "''")
            forced_failure = (
                f"$childLockReadyPath = '{ready_literal}'\n"
                "$deadline = (Get-Date).AddSeconds(10)\n"
                "while (-not (Test-Path -LiteralPath $childLockReadyPath)) {\n"
                "    if ((Get-Date) -ge $deadline) { throw 'Timed out waiting for the test child file lock.' }\n"
                "    Start-Sleep -Milliseconds 50\n"
                "}\n"
                "throw 'Forced post-start process-tree rollback test.'"
            )
            self.assertEqual(source_updater.count("Start-Sleep -Seconds 7"), 1)
            source_updater = source_updater.replace(
                "Start-Sleep -Seconds 7", forced_failure, 1
            )
            updater_script.write_text(source_updater, encoding="utf-8-sig")

            restart_count = base / "restart-count.txt"
            rollback_started = base / "rollback-started.txt"
            restart_script = base / "restart_stub.py"
            restart_script.write_text(
                "from pathlib import Path\n"
                "import subprocess\n"
                "import time\n"
                f"POWERSHELL = Path({str(powershell)!r})\n"
                f"LOCK_SCRIPT = Path({str(child_lock_script)!r})\n"
                f"TARGET = Path({str(installed_entry)!r})\n"
                f"READY = Path({str(child_lock_ready)!r})\n"
                f"COUNTER = Path({str(restart_count)!r})\n"
                f"ROLLBACK_STARTED = Path({str(rollback_started)!r})\n"
                "count = int(COUNTER.read_text(encoding='ascii')) + 1 if COUNTER.exists() else 1\n"
                "COUNTER.write_text(str(count), encoding='ascii')\n"
                "if count == 1:\n"
                "    child = subprocess.Popen(\n"
                "        [str(POWERSHELL), '-NoProfile', '-NonInteractive', '-File', str(LOCK_SCRIPT), str(TARGET), str(READY)],\n"
                "        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,\n"
                "        close_fds=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),\n"
                "    )\n"
                "    deadline = time.monotonic() + 10\n"
                "    while not READY.is_file():\n"
                "        if child.poll() is not None:\n"
                "            raise SystemExit('Child lock process exited before acquiring the file.')\n"
                "        if time.monotonic() >= deadline:\n"
                "            child.kill()\n"
                "            raise SystemExit('Timed out waiting for the child file lock.')\n"
                "        time.sleep(0.05)\n"
                "    time.sleep(60)\n"
                "else:\n"
                "    ROLLBACK_STARTED.write_text('started', encoding='ascii')\n",
                encoding="utf-8",
            )

            log_path = base / "update.log"
            ready_path = base / "updater.ready"
            backup_root = base / "backups"
            args = [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(updater_script),
                "-InstallRoot",
                str(install_root),
                "-ArchivePath",
                str(archive),
                "-ExpectedSha256",
                expected_sha256,
                "-ParentProcessId",
                "2147483647",
                "-ExpectedVersion",
                "1.7.17",
                "-RestartPython",
                app.sys.executable,
                "-RestartScript",
                str(restart_script),
                "-BackupRoot",
                str(backup_root),
                "-LogPath",
                str(log_path),
                "-ReadyPath",
                str(ready_path),
            ]
            result = subprocess.run(
                args,
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )

            log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else "<no updater log>"
            diagnostics = (
                f"return code: {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}\n"
                f"updater log:\n{log_text}\n"
                f"child lock acquired: {child_lock_ready.is_file()}\n"
                f"rollback Companion restarted: {rollback_started.is_file()}"
            )
            self.assertEqual(result.returncode, 1, diagnostics)
            self.assertTrue(child_lock_ready.is_file(), diagnostics)
            self.assertIn("Откат завершён", log_text)
            self.assertNotIn("Откат не завершён", log_text)
            self.assertEqual(installed_entry.read_text(encoding="utf-8"), old_entry)
            self.assertTrue(rollback_started.is_file(), diagnostics)
            self.assertEqual(restart_count.read_text(encoding="ascii"), "2")
            backups = list(backup_root.rglob("wuwa_tappo_companion.py"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), old_entry)



    def test_resume_tappo_after_update_clears_pending_flag_when_helper_accepts_launch(self):
        class FakeVar:
            def __init__(self, value=None):
                self.value = value
            def get(self):
                return self.value
            def set(self, value):
                self.value = value

        companion = SimpleNamespace(
            closing=False,
            _restart_tappo_after_update_pending=True,
            auto_farm_on_start_var=FakeVar(False),
            auto_farm_start_pending=False,
            cdp_status_var=FakeVar(),
            launch_pending=False,
            launch_cdp_port=None,
            launch_tappo=Mock(),
            _save_settings=Mock(),
        )

        def accept_launch(**_kwargs):
            # This is the successful return state of _launch_tappo_impl:
            # launch_pending is already false, while the CDP port is assigned.
            companion.launch_pending = False
            companion.launch_cdp_port = 32145

        companion.launch_tappo.side_effect = accept_launch
        with (
            patch.object(app, "get_tappo_process_ids", return_value=[1234]),
            patch.object(app, "is_tappo_running", return_value=True),
            patch.object(app, "write_launch_log"),
        ):
            app.CompanionApp._resume_tappo_after_update(companion)

        companion.launch_tappo.assert_called_once_with(close_existing_process_ids=[1234])
        self.assertIsNotNone(companion.launch_cdp_port)
        self.assertFalse(companion._restart_tappo_after_update_pending)
        companion._save_settings.assert_called_once_with()

    def test_resume_tappo_after_update_keeps_pending_flag_when_helper_did_not_accept_launch(self):
        class FakeVar:
            def __init__(self, value=None):
                self.value = value
            def get(self):
                return self.value
            def set(self, value):
                self.value = value

        companion = SimpleNamespace(
            closing=False,
            _restart_tappo_after_update_pending=True,
            auto_farm_on_start_var=FakeVar(False),
            auto_farm_start_pending=False,
            cdp_status_var=FakeVar(),
            launch_pending=False,
            launch_cdp_port=None,
            launch_tappo=Mock(),
            _save_settings=Mock(),
        )
        with (
            patch.object(app, "get_tappo_process_ids", return_value=[]),
            patch.object(app, "is_tappo_running", return_value=False),
            patch.object(app, "write_launch_log"),
        ):
            app.CompanionApp._resume_tappo_after_update(companion)

        companion.launch_tappo.assert_called_once_with()
        self.assertIsNone(companion.launch_cdp_port)
        self.assertTrue(companion._restart_tappo_after_update_pending)
        companion._save_settings.assert_not_called()

if __name__ == "__main__":
    unittest.main()
