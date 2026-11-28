import unittest
from unittest import mock

import wuwa_tappo_companion as companion


class TappoLaunchSecurityTests(unittest.TestCase):
    def test_reserves_dynamic_loopback_port(self):
        port = companion.get_dynamic_loopback_port()
        self.assertGreaterEqual(port, 1)
        self.assertLessEqual(port, 65535)


    def test_launch_button_reports_unexpected_callback_exceptions(self):
        class FakeVar:
            value = ""
            def set(self, value):
                self.value = value

        class FakeRoot:
            def update_idletasks(self):
                return None

        app = object.__new__(companion.CompanionApp)
        app.cdp_status_var = FakeVar()
        app.root = FakeRoot()
        def fail_launch(**_kwargs):
            raise RuntimeError("diagnostic test")
        app._launch_tappo_impl = fail_launch

        with mock.patch.object(companion, "write_launch_log") as log:
            with mock.patch.object(companion.messagebox, "showerror") as showerror:
                app.launch_tappo()

        self.assertIn("Ошибка обработчика запуска", app.cdp_status_var.value)
        self.assertIn("RuntimeError: diagnostic test", app.cdp_status_var.value)
        log.assert_called()
        showerror.assert_called_once()

    def test_second_launch_is_ignored_while_first_helper_is_pending(self):
        class FakeVar:
            value = ""
            def set(self, value):
                self.value = value

        class FakeApp:
            launch_pending = True
            launch_started_at = None
            cdp_status_var = FakeVar()
            def _refresh_tappo_launch_controls(self):
                self.refreshed = True

        app = FakeApp()
        with mock.patch.object(companion, "write_launch_log") as log:
            companion.CompanionApp._launch_tappo_impl(app)
        self.assertIn("уже выполняется", app.cdp_status_var.value)
        self.assertTrue(app.refreshed)
        log.assert_called_once()


class ExternalTappoRestartTests(unittest.TestCase):
    class FakeVar:
        def __init__(self):
            self.value = ""
        def set(self, value):
            self.value = value

    class FakeRoot:
        def __init__(self):
            self.scheduled = []
        def after(self, delay, callback):
            self.scheduled.append((delay, callback))

    def make_app(self):
        app = object.__new__(companion.CompanionApp)
        app.closing = False
        app.tappo_started_by_companion = False
        app.external_tappo_prompted = False
        app.external_tappo_restart_pending = False
        app.external_tappo_restart_deadline = 0.0
        app.auto_farm_start_pending = False
        app.cdp_status_var = self.FakeVar()
        app.root = self.FakeRoot()
        return app

    def test_declining_external_restart_leaves_tappo_running(self):
        app = self.make_app()
        with mock.patch.object(companion.messagebox, "askyesno", return_value=False):
            with mock.patch.object(companion, "request_tappo_close") as close_request:
                with mock.patch.object(companion, "write_launch_log"):
                    app._prompt_external_tappo_restart()
        self.assertTrue(app.external_tappo_prompted)
        self.assertFalse(app.external_tappo_restart_pending)
        self.assertIn("оставлен запущенным", app.cdp_status_var.value)
        close_request.assert_not_called()

    def test_accepting_external_restart_delegates_close_to_elevated_launcher(self):
        app = self.make_app()
        app.launch_tappo = mock.Mock()
        with mock.patch.object(companion.messagebox, "askyesno", return_value=True):
            with mock.patch.object(companion, "get_tappo_process_ids", return_value=[123, 456]):
                with mock.patch.object(companion, "write_launch_log"):
                    companion.CompanionApp._prompt_external_tappo_restart(app)
        app.launch_tappo.assert_called_once_with(close_existing_process_ids=[123, 456])
        self.assertTrue(app.external_tappo_prompted)
        self.assertIn("штатно закрою", app.cdp_status_var.value)

    def test_external_restart_if_tappo_closed_during_prompt_uses_normal_launch(self):
        app = self.make_app()
        app.launch_tappo = mock.Mock()
        with mock.patch.object(companion.messagebox, "askyesno", return_value=True):
            with mock.patch.object(companion, "get_tappo_process_ids", return_value=[]):
                with mock.patch.object(companion, "write_launch_log"):
                    companion.CompanionApp._prompt_external_tappo_restart(app)
        app.launch_tappo.assert_called_once_with()

    def test_elevated_helper_accepts_process_ids_and_sends_wm_close(self):
        from pathlib import Path
        helper = Path(companion.__file__).resolve().parent / "Launch_Tappo_Elevated.ps1"
        source = helper.read_text(encoding="utf-8-sig")
        self.assertIn("$CloseProcessIds", source)
        self.assertIn("EnumWindows", source)
        self.assertIn("PostMessageW", source)
        self.assertIn("0x0010", source)  # WM_CLOSE
        self.assertIn("close-failed", source)
        self.assertIn("AddSeconds(20)", source)

    def test_close_process_ids_are_serialized_for_powershell(self):
        from pathlib import Path
        import base64
        args = companion.build_powershell_encoded_arguments(
            Path("Launch_Tappo_Elevated.ps1"),
            {"ExecutablePath": "C:/WuwaTappo.exe", "Port": 9222,
             "StatusPath": "C:/temp/status.json", "DiagnosticPath": "C:/temp/helper.log",
             "CloseProcessIds": "123,456"},
            Path("C:/temp/fallback.trace"), Path("C:/temp/helper.log"), Path("C:/temp/status.json"),
        )
        decoded = base64.b64decode(args.rsplit(" ", 1)[-1]).decode("utf-16-le")
        self.assertIn("CloseProcessIds = '123,456'", decoded)

    def test_non_windows_process_query_is_empty(self):
        with mock.patch.object(companion, "IS_WINDOWS", False):
            self.assertEqual(companion.get_tappo_process_ids(), [])
            self.assertEqual(companion.request_tappo_close([123]), 0)



if __name__ == "__main__":
    unittest.main()
