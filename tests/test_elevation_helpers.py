import unittest
from pathlib import Path
from unittest import mock

import wuwa_tappo_companion as companion


class ElevationHelperTests(unittest.TestCase):
    def test_powershell_encoded_bootstrap_preserves_paths_and_parameters(self):
        import base64
        script = Path("/tmp/Wuwa Tappo/Launch_Tappo_Elevated.ps1")
        values = {
            "ExecutablePath": "X:\\game\\Wuthering Waves\\WuwaTappo.exe",
            "Port": 54321,
            "StatusPath": "C:\\Users\\Test User\\AppData\\Local\\status.json",
            "DiagnosticPath": "C:\\Users\\Test User\\AppData\\Local\\helper.log",
            "CloseProcessIds": "1234,5678",
        }
        args = companion.build_powershell_encoded_arguments(
            script, values, Path("/tmp/fallback.trace"), Path("/tmp/helper.log"), Path("/tmp/status.json")
        )
        self.assertIn("-EncodedCommand", args)
        encoded = args.rsplit(" ", 1)[-1]
        decoded = base64.b64decode(encoded).decode("utf-16-le")
        self.assertIn("POWERSHELL BOOTSTRAP STARTED", decoded)
        self.assertIn("& $helperPath @helperArguments", decoded)
        self.assertIn("X:\\game\\Wuthering Waves\\WuwaTappo.exe", decoded)
        self.assertIn("Port = 54321", decoded)
        self.assertIn("CloseProcessIds = '1234,5678'", decoded)
        self.assertIn("BOOTSTRAP ERROR:", decoded)
        self.assertIn("powershell-bootstrap", decoded)

    def test_powershell_single_quote_escapes_embedded_apostrophe(self):
        self.assertEqual(companion._powershell_single_quote("C:\\Users\\O'Brien\\file.ps1"), "'C:\\Users\\O''Brien\\file.ps1'")

    def test_helper_start_marker_ignores_companion_dispatch_trace_until_helper_writes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp_dir:
            trace = Path(temp_dir) / "attempt.trace"
            trace.write_text("Companion dispatched elevated helper; port=12345\n", encoding="utf-8")
            self.assertFalse(companion._elevated_helper_has_started([trace]))
            trace.write_text(
                "Companion dispatched elevated helper; port=12345\n"
                "[2026-11-12 06:00:00.000] PID=321 HELPER STARTED\n",
                encoding="utf-8",
            )
            self.assertTrue(companion._elevated_helper_has_started([trace]))
            trace.write_text("[2026-11-13 03:00:00.000] POWERSHELL BOOTSTRAP STARTED\n", encoding="utf-8")
            self.assertTrue(companion._elevated_helper_has_started([trace]))

    def test_launch_uses_local_companion_working_directory_and_helper_handshake(self):
        source = companion.app_resource_path("wuwa_tappo_companion.py").read_text(encoding="utf-8-sig")
        self.assertIn("str(helper.parent),\n                startup_markers=[diagnostic_path, helper_fallback_trace, status_path]", source)
        self.assertIn("startup_timeout=10.0", source)
        self.assertIn("build_powershell_encoded_arguments(", source)
        self.assertIn("повышенный helper подтвердил старт", source)
        self.assertIn("POWERSHELL BOOTSTRAP STARTED", source)
        self.assertIn('launch_status.get("stage") == "powershell-bootstrap"', source)
        self.assertNotIn("params, str(executable.parent)", source)

    def test_helper_has_no_invalid_pid_colon_interpolation(self):
        script = companion.app_resource_path("Launch_Tappo_Elevated.ps1")
        text = script.read_text(encoding="utf-8-sig")
        self.assertNotIn("$targetId:", text)
        self.assertIn(
            '"Graceful WM_CLOSE requests for PID={0}: {1}" -f $targetId, $sent',
            text,
        )

    def test_legacy_registry_value_must_be_exact_old_format(self):
        import tappo_cdp
        self.assertTrue(tappo_cdp.is_legacy_cdp_argument("--remote-debugging-port=9222"))
        self.assertTrue(tappo_cdp.is_legacy_cdp_argument("--remote-debugging-port=65535"))
        for value in (
            "--remote-debugging-port=0",
            "--remote-debugging-port=65536",
            "--remote-debugging-port=9222 --some-other-flag",
            "other-setting",
            None,
            9222,
        ):
            with self.subTest(value=value):
                self.assertFalse(tappo_cdp.is_legacy_cdp_argument(value))

    def test_elevated_launch_uses_temporary_hklm_setting_and_exact_cleanup(self):
        script = companion.app_resource_path("Launch_Tappo_Elevated.ps1")
        text = script.read_text(encoding="utf-8")
        self.assertIn("Software\\Policies\\Microsoft\\Edge\\WebView2\\AdditionalBrowserArguments", text)
        self.assertIn("[Microsoft.Win32.Registry]::LocalMachine", text)
        self.assertIn("$key.SetValue($valueName, $expectedValue", text)
        self.assertIn("$key.DeleteValue($valueName, $false)", text)
        self.assertIn("$current -ceq $expectedValue", text)
        self.assertIn("Test-TappoCdpPage", text)
        self.assertNotIn("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", text)
        self.assertNotIn("$BrowserArguments", text)
        self.assertIn("Start-Process", text)
        self.assertLess(text.index("$key.SetValue($valueName, $expectedValue"), text.index("Start-Process -FilePath"))
        self.assertIn("за 60 секунд ($script:LastCdpProbe)", text)
        self.assertIn("$process.WaitForExit()", text)
        self.assertNotIn("New-ItemProperty", text)
        self.assertNotIn("SetEnvironmentVariable", text)
        self.assertIn("registry = 'HKLM temporary'", text)
        self.assertIn("$script:LastCdpProbe", text)
        self.assertIn("$wsUri.IsLoopback", text)
        self.assertIn("type=$typeSummary origin=$origin $socketSummary", text)
        self.assertIn("список CDP-целей пуст", text)
        self.assertIn("$wsPort -eq $CandidatePort", text)
        self.assertIn("System.Web.Script.Serialization.JavaScriptSerializer", text)
        self.assertIn("Get-TargetStrings", text)
        self.assertIn("$typeTokens -contains 'page'", text)
        self.assertIn("$isTauriMainPage", text)
        self.assertIn("$isPage -or $isTauriMainPage", text)
        self.assertIn("$pageUri.Host -ieq 'tauri.localhost'", text)
        self.assertIn("$typeTokens.Count -gt 0 -and -not $isPage", text)
        self.assertIn("Recovered stale exact CDP registry value before launch", text)
        self.assertIn("Get-Process -Name 'WuwaTappo', 'Wuwa Tappo'", text)
        self.assertIn("Диспетчер задач → Подробности", text)
        self.assertIn("status = 'unverified'", text)
        self.assertIn("leaving Tappo running", text)
        self.assertNotIn("$uri.Host -ceq 'tauri.localhost'", text)
        self.assertIn("за 60 секунд ($script:LastCdpProbe)", text)


    def test_launch_retries_registry_key_marked_for_deletion_and_does_not_delete_policy_keys(self):
        script = companion.app_resource_path("Launch_Tappo_Elevated.ps1")
        text = script.read_text(encoding="utf-8-sig")
        self.assertIn("for ($attempt = 1; $attempt -le 6; $attempt++)", text)
        self.assertIn("marked for deletion", text)
        self.assertIn("$key = $registryRoot.CreateSubKey($registryPath)", text)
        self.assertNotIn("$registryRoot.DeleteSubKey($candidate, $false)", text)
        self.assertIn("$key.DeleteValue($valueName, $false)", text)

    def test_original_font_files_are_bundled(self):
        fonts_dir = Path(__file__).resolve().parents[1] / "fonts"
        font_files = [path for path in fonts_dir.iterdir()
                      if path.is_file() and path.suffix.lower() in {".ttf", ".otf", ".ttc"}]
        names = {path.name for path in font_files}
        self.assertEqual(len(font_files), 19)
        self.assertIn("ofont.ru_Faberge.ttf", names)
        self.assertIn("Lagu Sans Regular.otf", names)
        self.assertIn("Lagu Sans Regular Italic.otf", names)

    def test_custom_font_families_are_discovered_separately(self):
        self.assertEqual(
            companion.discover_font_families(["Segoe UI", "Faberge", "LaguSans-Regular"]),
            ("Faberge", "LaguSans-Regular"),
        )
        self.assertEqual(companion.discover_font_families(["Segoe UI"]), (None, None))
        self.assertEqual(
            companion.font_for_label_text(("Faberge", 12, "bold"), "Lagu Sans", "Баланс: 12345"),
            ("Lagu Sans", 12, "bold"),
        )
        self.assertEqual(
            companion.font_for_label_text(("Faberge", 12, "bold"), "Lagu Sans", "Баланс"),
            ("Faberge", 12, "bold"),
        )
        source = companion.app_resource_path("wuwa_tappo_companion.py").read_text(encoding="utf-8-sig")
        self.assertIn("AddFontResourceExW", source)
        self.assertIn("FR_PRIVATE", source)

    def test_cleanup_script_refuses_to_remove_cdp_value_while_tappo_runs(self):
        script = companion.app_resource_path("Cleanup_Legacy_CDP.ps1")
        text = script.read_text(encoding="utf-8-sig")
        self.assertIn("Get-Process -Name 'WuwaTappo', 'Wuwa Tappo'", text)
        self.assertIn("Очистка отменена", text)
        self.assertLess(text.index("$runningTappo"), text.index("Remove-ItemProperty"))

    def test_autostart_is_per_user_and_named_for_task_manager(self):
        self.assertEqual(
            companion.AUTOSTART_RUN_KEY,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
        )
        self.assertEqual(companion.AUTOSTART_VALUE_NAME, "Wuwa Tappo Companion")

    def test_launch_provisions_user_writable_fallback_trace_before_helper_dispatch(self):
        source = companion.app_resource_path("wuwa_tappo_companion.py").read_text(encoding="utf-8")
        self.assertIn('helper_fallback_trace = Path(str(status_path) + ".trace")', source)
        self.assertIn('helper_fallback_trace.write_text(', source)
        self.assertIn('fallbackTrace={helper_fallback_trace}', source)
        self.assertIn('полный архив версии {VERSION}.', source)

    def test_autostart_command_uses_hidden_local_vbs_bootstrap(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(companion, "IS_WINDOWS", True):
                with mock.patch.dict(
                    companion.os.environ,
                    {"SystemRoot": r"C:\Windows", "LOCALAPPDATA": temp_dir},
                    clear=False,
                ):
                    command = companion.build_autostart_command()
        self.assertIn("wscript.exe", command.casefold())
        self.assertIn("//B", command)
        self.assertIn("//NoLogo", command)
        self.assertIn("autostart_launcher.vbs", command)
        self.assertNotIn("Start.vbs", command)

    def test_autostart_bootstrap_sets_working_directory_and_records_launch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            app = root / "Wuwa Tappo Companion.exe"
            app.write_text("", encoding="utf-8")
            local_app_data = root / "Local App Data"
            with mock.patch.object(companion, "IS_WINDOWS", True):
                with mock.patch.object(companion.sys, "frozen", True, create=True):
                    with mock.patch.object(companion.sys, "executable", str(app)):
                        with mock.patch.dict(
                            companion.os.environ,
                            {"LOCALAPPDATA": str(local_app_data)},
                            clear=False,
                        ):
                            script = companion.build_autostart_launcher_script()
            self.assertIn(f'appPath = "{app.resolve()}"', script)
            self.assertIn(f'workingDirectory = "{root.resolve()}"', script)
            self.assertIn('shell.CurrentDirectory = workingDirectory', script)
            self.assertIn('" --autostart-launch"', script)
            self.assertIn("LAUNCH DISPATCHED", script)
            self.assertIn("autostart.log", script)

    def test_source_start_vbs_sets_its_folder_and_forwards_launcher_arguments(self):
        script = companion.app_resource_path("Start.vbs").read_text(encoding="utf-8-sig")
        self.assertIn("shell.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)", script)
        self.assertIn("For Each argument In WScript.Arguments", script)
        self.assertIn("& extraArguments", script)

    def test_autostart_log_uses_same_utf16_encoding_as_vbs_launcher(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(companion, "IS_WINDOWS", True):
                with mock.patch.dict(companion.os.environ, {"LOCALAPPDATA": temp_dir}, clear=False):
                    companion.write_autostart_log("COMPANION STARTED; PID=123")
                    content = companion.autostart_log_path().read_text(encoding="utf-16")
        self.assertIn("COMPANION STARTED; PID=123", content)

    def test_autostart_registry_changes_are_not_available_outside_windows(self):
        with mock.patch.object(companion, "IS_WINDOWS", False):
            with self.assertRaisesRegex(OSError, "только в Windows"):
                companion.set_autostart_enabled(True)
            with self.assertRaisesRegex(OSError, "только в Windows"):
                companion.build_autostart_command()


if __name__ == "__main__":
    unittest.main()
