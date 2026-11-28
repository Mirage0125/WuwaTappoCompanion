from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import wuwa_tappo_companion as app


ROOT = Path(__file__).resolve().parents[1]


class ManualCompanionRestartTests(unittest.TestCase):
    class FakeVar:
        def __init__(self):
            self.value = ""

        def set(self, value):
            self.value = value

    def _fake_app(self, **overrides):
        fake = SimpleNamespace(
            closing=False,
            _update_install_started=False,
            _update_download_busy=False,
            _manual_update_check_busy=False,
            launch_pending=False,
            external_tappo_restart_pending=False,
            running=False,
            dialogs=SimpleNamespace(
                askyesno=Mock(return_value=True),
                showerror=Mock(),
                showwarning=Mock(),
                showinfo=Mock(),
            ),
            root=object(),
            _t=lambda value: value,
            update_check_status_var=self.FakeVar(),
            _pending_update_release=None,
            _pending_exe_update=None,
            _pending_update_archive=None,
            stop=Mock(),
            _try_install_pending_update=Mock(),
            _try_install_pending_exe_update=Mock(),
            _start_companion_process_restart=Mock(),
        )
        for name, value in overrides.items():
            setattr(fake, name, value)
        return fake

    def test_restart_button_is_after_update_check_button(self):
        source = (ROOT / "wuwa_tappo_companion.py").read_text(encoding="utf-8-sig")
        check_index = source.index('text="Проверить обновления"')
        restart_index = source.index('text=self._t("Перезагрузить компаньона")')
        self.assertLess(check_index, restart_index)
        self.assertIn("command=self._restart_companion", source)

    def test_verified_pending_source_update_can_be_installed_manually_when_auto_install_is_off(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "verified-update.zip"
            archive.write_bytes(b"verified")
            fake = self._fake_app(
                _pending_update_release=object(),
                _pending_update_archive=archive,
            )
            with patch.object(app.sys, "frozen", False, create=True):
                app.CompanionApp._restart_companion(fake)
            fake._try_install_pending_update.assert_called_once_with(force_manual=True)
            fake._start_companion_process_restart.assert_not_called()

    def test_verified_pending_exe_update_can_be_installed_manually(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / "verified-update.exe"
            executable.write_bytes(b"MZ")
            fake = self._fake_app(
                _pending_update_release=object(),
                _pending_exe_update=executable,
            )
            with patch.object(app.sys, "frozen", True, create=True):
                app.CompanionApp._restart_companion(fake)
            fake._try_install_pending_exe_update.assert_called_once_with(force_manual=True)
            fake._start_companion_process_restart.assert_not_called()

    def test_active_autofarm_requires_confirmation_and_is_stopped_before_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "verified-update.zip"
            archive.write_bytes(b"verified")
            fake = self._fake_app(
                running=True,
                _pending_update_release=object(),
                _pending_update_archive=archive,
            )
            fake.stop.side_effect = lambda **_kwargs: setattr(fake, "running", False)
            with patch.object(app.sys, "frozen", False, create=True):
                app.CompanionApp._restart_companion(fake)
            fake.dialogs.askyesno.assert_called_once()
            fake.stop.assert_called_once_with(show_message=False)
            fake._try_install_pending_update.assert_called_once_with(force_manual=True)

    def test_declining_restart_does_not_stop_the_current_operation(self):
        fake = self._fake_app(running=True)
        fake.dialogs.askyesno.return_value = False
        app.CompanionApp._restart_companion(fake)
        fake.stop.assert_not_called()
        fake._start_companion_process_restart.assert_not_called()

    def test_restart_is_refused_while_tappo_launch_is_pending(self):
        fake = self._fake_app(launch_pending=True, running=True)
        app.CompanionApp._restart_companion(fake)
        fake.dialogs.askyesno.assert_not_called()
        fake.stop.assert_not_called()
        self.assertIn("запуска", fake.update_check_status_var.value)

    def test_restart_waits_for_update_download_or_manual_check(self):
        for state_name in ("_update_download_busy", "_manual_update_check_busy"):
            with self.subTest(state_name=state_name):
                fake = self._fake_app(**{state_name: True})
                app.CompanionApp._restart_companion(fake)
                fake.dialogs.askyesno.assert_not_called()
                fake._start_companion_process_restart.assert_not_called()

    def test_without_pending_update_restarts_the_current_install(self):
        fake = self._fake_app()
        app.CompanionApp._restart_companion(fake)
        fake._start_companion_process_restart.assert_called_once()
        fake._try_install_pending_update.assert_not_called()
        fake._try_install_pending_exe_update.assert_not_called()

    def test_unavailable_helper_does_not_close_companion(self):
        fake = self._fake_app()
        with patch.object(app, "app_resource_path", return_value=Path("/not-found/restart_companion.ps1")):
            with patch.object(app, "write_launch_log"):
                app.CompanionApp._start_companion_process_restart(fake)
        fake.dialogs.showerror.assert_called_once()

    def test_restart_helper_waits_for_old_process_before_starting_the_new_one(self):
        helper = (ROOT / "scripts" / "restart_companion.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("WaitForExit(60000)", helper)
        self.assertIn("Start-Process", helper)
        self.assertNotIn("Stop-Process", helper)
        self.assertIn("scripts\\restart_companion.ps1", (ROOT / "Build_EXE.bat").read_text(encoding="utf-8-sig"))
        package = (ROOT / "scripts" / "package_release.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("'scripts/restart_companion.ps1'", package)
        self.assertIn("'tests/test_manual_restart.py'", package)

    def test_restart_button_has_an_english_translation(self):
        from localization import translate_text
        self.assertEqual(translate_text("Перезагрузить компаньона", "en"), "Restart Companion")


if __name__ == "__main__":
    unittest.main()
