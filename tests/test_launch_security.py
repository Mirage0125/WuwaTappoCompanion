import unittest
from types import SimpleNamespace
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
        app.dialogs = SimpleNamespace(showerror=mock.Mock())
        def fail_launch(**_kwargs):
            raise RuntimeError("diagnostic test")
        app._launch_tappo_impl = fail_launch

        with mock.patch.object(companion, "write_launch_log") as log:
            app.launch_tappo()
        showerror = app.dialogs.showerror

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
        app.dialogs = SimpleNamespace(askyesno=mock.Mock())
        return app

    def test_declining_external_restart_leaves_tappo_running(self):
        app = self.make_app()
        app.dialogs.askyesno.return_value = False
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
        app.dialogs.askyesno.return_value = True
        with mock.patch.object(companion, "get_tappo_process_ids", return_value=[123, 456]):
            with mock.patch.object(companion, "write_launch_log"):
                companion.CompanionApp._prompt_external_tappo_restart(app)
        app.launch_tappo.assert_called_once_with(close_existing_process_ids=[123, 456])
        self.assertTrue(app.external_tappo_prompted)
        self.assertIn("штатно закрою", app.cdp_status_var.value)

    def test_external_restart_if_tappo_closed_during_prompt_uses_normal_launch(self):
        app = self.make_app()
        app.launch_tappo = mock.Mock()
        app.dialogs.askyesno.return_value = True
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



    def test_language_combobox_ignores_mouse_wheel(self):
        from pathlib import Path
        source = Path(companion.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('self.language_combo.bind("<MouseWheel>", lambda _event: "break")', source)
        self.assertIn('self.language_combo.bind("<Button-4>", lambda _event: "break")', source)
        self.assertIn('self.language_combo.bind("<Button-5>", lambda _event: "break")', source)


class TappoUpdateResumeTests(unittest.TestCase):
    class FakeVar:
        def __init__(self, value=None):
            self.value = value
        def get(self):
            return self.value
        def set(self, value):
            self.value = value

    def make_app(self, auto_farm=False):
        app = SimpleNamespace(
            closing=False,
            _restart_tappo_after_update_pending=True,
            auto_farm_on_start_var=self.FakeVar(auto_farm),
            auto_farm_start_pending=False,
            launch_pending=False,
            launch_cdp_port=None,
            cdp_status_var=self.FakeVar(""),
            _save_settings=mock.Mock(),
            launch_tappo=mock.Mock(),
            dialogs=SimpleNamespace(showwarning=mock.Mock()),
            root=object(),
        )
        def launch(**kwargs):
            # The real launcher clears this guard after the helper is accepted.
            app.launch_pending = False
            app.launch_cdp_port = 54532
        app.launch_tappo.side_effect = launch
        return app

    def test_resume_restarts_existing_tappo_and_preserves_auto_farm_choice(self):
        app = self.make_app(auto_farm=True)
        with mock.patch.object(companion, "get_tappo_process_ids", return_value=[123, 456]):
            with mock.patch.object(companion, "is_tappo_running", return_value=True):
                with mock.patch.object(companion, "write_launch_log"):
                    companion.CompanionApp._resume_tappo_after_update(app)
        app.launch_tappo.assert_called_once_with(close_existing_process_ids=[123, 456])
        self.assertTrue(app.auto_farm_start_pending)
        self.assertFalse(app._restart_tappo_after_update_pending)
        app._save_settings.assert_called_once_with()

    def test_resume_launches_tappo_if_it_closed_during_update(self):
        app = self.make_app(auto_farm=False)
        with mock.patch.object(companion, "get_tappo_process_ids", return_value=[]):
            with mock.patch.object(companion, "is_tappo_running", return_value=False):
                with mock.patch.object(companion, "write_launch_log"):
                    companion.CompanionApp._resume_tappo_after_update(app)
        app.launch_tappo.assert_called_once_with()
        self.assertFalse(app.auto_farm_start_pending)
        self.assertFalse(app._restart_tappo_after_update_pending)
        app._save_settings.assert_called_once_with()

    def test_resume_keeps_recovery_flag_when_helper_dispatch_fails(self):
        app = self.make_app(auto_farm=True)
        app.launch_tappo.side_effect = None
        with mock.patch.object(companion, "get_tappo_process_ids", return_value=[]):
            with mock.patch.object(companion, "is_tappo_running", return_value=False):
                with mock.patch.object(companion, "write_launch_log") as log:
                    companion.CompanionApp._resume_tappo_after_update(app)
        self.assertFalse(app.auto_farm_start_pending)
        self.assertTrue(app._restart_tappo_after_update_pending)
        app._save_settings.assert_not_called()
        self.assertEqual(log.call_count, 2)
        self.assertIn("Не удалось подтвердить запуск Tappo", log.call_args_list[-1].args[0])

    def test_resume_does_not_guess_when_running_tappo_pid_is_unavailable(self):
        app = self.make_app(auto_farm=True)
        with mock.patch.object(companion, "get_tappo_process_ids", return_value=[]):
            with mock.patch.object(companion, "is_tappo_running", return_value=True):
                with mock.patch.object(companion, "write_launch_log"):
                    companion.CompanionApp._resume_tappo_after_update(app)
        app.launch_tappo.assert_not_called()
        app.dialogs.showwarning.assert_called_once()
        self.assertTrue(app._restart_tappo_after_update_pending)
        self.assertFalse(app.auto_farm_start_pending)

    def test_update_remembers_tappo_process_before_companion_exits(self):
        app = SimpleNamespace(tappo_running=False, _restart_tappo_after_update_pending=False)
        with mock.patch.object(companion, "is_tappo_running", return_value=True):
            with mock.patch.object(companion, "write_launch_log"):
                companion.CompanionApp._remember_tappo_for_update_restart(app)
        self.assertTrue(app._restart_tappo_after_update_pending)


if __name__ == "__main__":
    unittest.main()
