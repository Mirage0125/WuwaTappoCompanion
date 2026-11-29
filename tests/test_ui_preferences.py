import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import wuwa_tappo_companion as app


class UiPreferenceTests(unittest.TestCase):
    def test_only_the_light_palette_is_available(self):
        self.assertEqual(set(app.CompanionApp.THEMES), {"Основная белая тема"})
        palette = app.CompanionApp.THEMES["Основная белая тема"]
        self.assertEqual(palette["body"], "#FEF1DC")
        self.assertEqual(palette["text"], "#8E5E43")
        self.assertEqual(palette["accent"], "#FED291")

    def test_theme_assets_are_always_light(self):
        fake = SimpleNamespace()
        self.assertEqual(app.CompanionApp._theme_asset_key(fake), "white")

    def test_navigation_icons_use_distinct_files_for_selected_tabs(self):
        from pathlib import Path

        expected = {
            "home": ("home.png", "homeA.png"),
            "auto": ("auto.png", "autoA.png"),
            "settings": ("set.png", "setA.png"),
            "logs": ("logs.png", "logsA.png"),
        }
        assets_dir = Path(app.__file__).resolve().parent / "assets"

        for page, (inactive, active) in expected.items():
            with self.subTest(page=page):
                self.assertEqual(app.navigation_icon_filename(page, False), inactive)
                self.assertEqual(app.navigation_icon_filename(page, True), active)
                self.assertTrue((assets_dir / inactive).is_file())
                self.assertTrue((assets_dir / active).is_file())

        with self.assertRaises(ValueError):
            app.navigation_icon_filename("unknown", True)

    def test_theme_controls_and_mutable_theme_state_are_removed(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertNotIn("theme_var", source)
        self.assertNotIn("theme_combo", source)
        self.assertNotIn("_on_theme_change", source)
        self.assertNotIn('self._setting_row(page, "Тема"', source)

    def test_legacy_theme_setting_is_saved_as_light(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('"theme": "Основная белая тема"', source)

    def test_hotkey_maps_common_keys(self):
        self.assertEqual(app.hotkey_keysym_to_vk("End"), 0x23)
        self.assertEqual(app.hotkey_keysym_to_vk("F8"), 0x77)
        self.assertEqual(app.hotkey_keysym_to_vk("KP_5"), 0x65)
        self.assertEqual(app.hotkey_keysym_to_vk("KP_Add"), 0x6B)
        self.assertEqual(app.hotkey_keysym_to_vk("a"), ord("A"))
        self.assertIsNone(app.hotkey_keysym_to_vk("NoSuchKey"))

    def test_hotkey_format_order(self):
        self.assertEqual(
            app.format_hotkey("F8", app.MOD_CONTROL | app.MOD_SHIFT),
            "Ctrl+Shift+F8",
        )

    def test_default_hotkey_is_plain_end(self):
        self.assertEqual(app.format_hotkey("End", 0), "End")

    def test_apply_hotkey_updates_all_labels_and_persists_normalized_modifiers(self):
        class FakeVar:
            def __init__(self):
                self.value = None

            def set(self, value):
                self.value = value

        fake = SimpleNamespace(
            hotkey_display_var=FakeVar(),
            hotkey_summary_var=FakeVar(),
            hotkey_var=FakeVar(),
            _save_settings=Mock(),
        )
        with patch.object(app, "write_launch_log"):
            app.CompanionApp._apply_hotkey(
                fake, "End", app.VK_END, app.MOD_CONTROL | app.MOD_ALT | 0x0080
            )

        self.assertEqual(fake.hotkey_key, "End")
        self.assertEqual(fake.hotkey_vk, app.VK_END)
        self.assertEqual(fake.hotkey_modifiers, app.MOD_CONTROL | app.MOD_ALT)
        self.assertEqual(fake.hotkey_display_var.value, "Ctrl+Alt+End")
        self.assertEqual(fake.hotkey_summary_var.value, "Клавиша Ctrl+Alt+End")
        self.assertIn("Ctrl+Alt+End", fake.hotkey_var.value)
        fake._save_settings.assert_called_once_with()

    def test_reset_hotkey_requests_plain_end(self):
        calls = []
        fake = SimpleNamespace(
            running=False,
            _apply_hotkey=lambda *args, **kwargs: calls.append((args, kwargs)),
        )
        app.CompanionApp._reset_hotkey(fake)
        self.assertEqual(
            calls,
            [(("End", app.VK_END, 0), {"log_action": "reset to default"})],
        )



    def test_settings_rows_reserve_a_separate_control_column(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn("layout.grid_columnconfigure(1, weight=0, minsize=control_width)", source)
        self.assertIn("row.control_box = control_box", source)
        self.assertIn("text_box.winfo_width()", source)
        self.assertIn("self._make_switch(row.control_box", source)

    def test_switches_are_native_and_uploaded_companion_logo_and_navigation_art_are_used(self):
        from pathlib import Path
        source_path = Path(app.__file__).resolve()
        source = source_path.read_text(encoding="utf-8-sig")
        asset_parts = source_path.parent / "assets" / "ui_bundle_parts"
        self.assertIn("Draw an accessible native ON/OFF pill", source)
        self.assertNotIn("ActiveButton.png", source)
        self.assertNotIn("InactiveButton.png", source)
        self.assertIn('load_companion_photo("WuwaTappoCompanionLogo.png")', source)
        self.assertIn('load_companion_photo(filename)', source)
        self.assertNotIn('logo_holder, text="Companion"', source)
        self.assertIn("self.logo_image = logo", source)
        for index in range(1, 11):
            self.assertTrue((asset_parts / f"{index:02d}.b64").is_file())

    def test_exe_build_requires_full_asset_bundle_and_runtime_helpers_without_exe_powershell_updater(self):
        from pathlib import Path
        root = Path(app.__file__).resolve().parent
        build_script = (root / "Build_EXE.bat").read_text(encoding="utf-8-sig")
        self.assertIn('"assets;assets"', build_script)
        self.assertIn('"scripts;scripts"', build_script)
        self.assertIn("for %%I in (01 02 03 04 05 06 07 08 09 10)", build_script)
        self.assertIn('Launch_Tappo_Elevated.ps1', build_script)
        self.assertIn('Cleanup_Legacy_CDP.ps1', build_script)
        self.assertIn('scripts\\restart_companion.ps1', build_script)
        self.assertNotIn('scripts\\auto_update_exe.ps1', build_script)
        self.assertIn(":missing_logo", build_script)
        self.assertIn(":missing_launch_helper", build_script)
        self.assertIn(":missing_cdp_cleanup", build_script)
        self.assertFalse((root / "scripts" / "auto_update_exe.ps1").exists())

    def test_manual_update_button_is_present_and_uses_the_same_release_checker(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('text="Проверить обновления"', source)
        self.assertIn("command=self._manual_update_check", source)
        self.assertIn("fetch_latest_release(", source)
        self.assertIn("self.update_check_status_var.set(message)", source)
        self.assertIn("Обновлений нет · последняя", source)

    def test_numeric_entry_controls_and_dynamic_hotkey_use_number_font(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('font=self._number_font(9)', source)
        self.assertIn('font=self._number_font(11)', source)
        self.assertIn('number_font=self._number_font(10, "bold")', source)
        self.assertIn('self._number_font_spec', source)
        self.assertIn('any(char.isdigit() for char in self._text)', source)

    def test_switch_state_labels_are_explicit(self):
        self.assertEqual(app.switch_state_label(True), "ВКЛ")
        self.assertEqual(app.switch_state_label(False), "ВЫКЛ")

    def test_maximize_button_toggles_between_normal_and_zoomed(self):
        class FakeRoot:
            def __init__(self):
                self.current_state = "normal"
            def state(self, value=None):
                if value is not None:
                    self.current_state = value
                return self.current_state

        fake = SimpleNamespace(root=FakeRoot())
        app.CompanionApp._toggle_maximize(fake)
        self.assertEqual(fake.root.current_state, "zoomed")
        app.CompanionApp._toggle_maximize(fake)
        self.assertEqual(fake.root.current_state, "normal")

    def test_maximize_falls_back_to_zoomed_attribute_when_state_is_unavailable(self):
        class FakeRoot:
            def __init__(self):
                self.zoomed = False
            def state(self, value=None):
                raise app.tk.TclError("wm state zoomed is unsupported")
            def attributes(self, name, value=...):
                if name != "-zoomed":
                    raise app.tk.TclError("unknown attribute")
                if value is not ...:
                    self.zoomed = bool(value)
                return self.zoomed

        fake = SimpleNamespace(root=FakeRoot())
        app.CompanionApp._toggle_maximize(fake)
        self.assertTrue(fake.root.zoomed)
        app.CompanionApp._toggle_maximize(fake)
        self.assertFalse(fake.root.zoomed)

    def test_topbar_maximize_icon_is_wired_to_window_maximize(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('self._header_button(controls, "◇", self._toggle_maximize, width=58)', source)
        self.assertNotIn('self._header_button(controls, "◇", self._toggle_topmost, width=58)', source)

    def test_auto_scale_uses_window_dimensions_and_stays_between_85_and_125(self):
        self.assertEqual(app.calculate_auto_ui_scale(996, 632), 1.0)
        self.assertEqual(app.calculate_auto_ui_scale(824, 612), 0.85)
        self.assertEqual(app.calculate_auto_ui_scale(1920, 1200), 1.25)
        self.assertEqual(app.calculate_auto_ui_scale(900, 580), 0.9)
        self.assertGreaterEqual(app.calculate_auto_ui_scale(1, 1), 0.85)
        self.assertLessEqual(app.calculate_auto_ui_scale(10000, 10000), 1.25)

    def test_manual_zoom_controls_are_replaced_by_automatic_scale(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('Автомасштаб · {round(self.ui_scale * 100)}%', source)
        self.assertIn('автоматически подстраивается под окно в диапазоне 85–125%', source)
        self.assertNotIn('self._header_button(zoom_row,', source)
        self.assertNotIn('def _zoom_in(', source)
        self.assertNotIn('def _zoom_out(', source)
        self.assertNotIn('def _change_ui_scale(', source)
        self.assertNotIn('def _reset_ui_scale(', source)

    def test_legacy_saved_ui_scale_is_ignored(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('ui_scale is now derived from the current window size.', source)
        self.assertIn('legacy manually-saved value from older releases.', source)
        self.assertIn('self.ui_scale = 1.0', source)

    def test_copy_all_logs_sends_entire_text_to_clipboard(self):
        class FakeWidget:
            def winfo_exists(self):
                return True
            def get(self, start, end):
                self.assertion = (start, end)
                return "line one\nline two"
        widget = FakeWidget()
        root = SimpleNamespace(
            clipboard_clear=Mock(), clipboard_append=Mock(), update_idletasks=Mock()
        )
        fake = SimpleNamespace(
            log_text_widget=widget,
            root=root,
            dialogs=SimpleNamespace(showerror=Mock()),
        )
        fake._copy_content_to_clipboard = lambda content, error_title="Не удалось скопировать текст": (
            app.CompanionApp._copy_content_to_clipboard(fake, content, error_title=error_title)
        )
        result = app.CompanionApp._copy_log_text(fake, selection_only=False)
        self.assertEqual(result, "break")
        self.assertEqual(widget.assertion, ("1.0", "end-1c"))
        root.clipboard_clear.assert_called_once_with()
        root.clipboard_append.assert_called_once_with("line one\nline two")
        root.update_idletasks.assert_called_once_with()

    def test_copy_selected_logs_does_nothing_without_selection(self):
        class FakeWidget:
            def winfo_exists(self):
                return True
            def get(self, start, end):
                raise app.tk.TclError("no selection")
        root = SimpleNamespace(clipboard_clear=Mock(), clipboard_append=Mock(), update_idletasks=Mock())
        fake = SimpleNamespace(log_text_widget=FakeWidget(), root=root)
        self.assertEqual(app.CompanionApp._copy_log_text(fake, selection_only=True), "break")
        root.clipboard_clear.assert_not_called()
        root.clipboard_append.assert_not_called()


    def test_active_tappo_cdp_value_is_excluded_from_cleanup_list(self):
        fake = SimpleNamespace(launch_cdp_port=45678)
        entries = [
            {"hive": "HKLM", "value": "--remote-debugging-port=45678"},
            {"hive": "HKLM", "value": "--remote-debugging-port=12345"},
            {"hive": "HKCU", "value": "--remote-debugging-port=23456"},
        ]
        stale = app.CompanionApp._stale_legacy_cdp_entries(fake, entries)
        self.assertEqual(stale, entries[1:])

    def test_cleanup_does_not_remove_active_tappo_cdp_setting(self):
        fake = SimpleNamespace(
            launch_pending=False,
            launch_cdp_port=45678,
            root=object(),
            _refresh_tappo_launch_controls=Mock(),
        )
        fake.dialogs = SimpleNamespace(showwarning=Mock(), askyesno=Mock())
        fake._stale_legacy_cdp_entries = lambda entries=None: app.CompanionApp._stale_legacy_cdp_entries(fake, entries)
        active = [{"hive": "HKLM", "value": "--remote-debugging-port=45678"}]
        with patch.object(app, "is_tappo_running", return_value=False):
            with patch.object(app.tappo_cdp, "find_legacy_cdp_entries", return_value=active):
                app.CompanionApp.cleanup_legacy_cdp_setup(fake)
        warning = fake.dialogs.showwarning
        askyesno = fake.dialogs.askyesno
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[0], "Очистка пока недоступна")
        askyesno.assert_not_called()
        fake._refresh_tappo_launch_controls.assert_not_called()

    def test_cleanup_refuses_to_run_while_tappo_is_running(self):
        fake = SimpleNamespace(
            launch_pending=False,
            launch_cdp_port=None,
            root=object(),
        )
        fake.dialogs = SimpleNamespace(showwarning=Mock())
        with patch.object(app, "is_tappo_running", return_value=True):
            with patch.object(app.tappo_cdp, "find_legacy_cdp_entries") as find_entries:
                app.CompanionApp.cleanup_legacy_cdp_setup(fake)
        warning = fake.dialogs.showwarning
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[0], "Очистка пока недоступна")
        find_entries.assert_not_called()

    def test_windows_alt_uses_windows_keypress_mask_only(self):
        self.assertEqual(
            app.tkinter_state_to_hotkey_modifiers(0x20000, "win32"),
            app.MOD_ALT,
        )
        # On Windows these bits can represent other keyboard state; they must
        # not silently turn a plain key into Alt+Key.
        self.assertEqual(app.tkinter_state_to_hotkey_modifiers(0x0008, "win32"), 0)
        self.assertEqual(app.tkinter_state_to_hotkey_modifiers(0x0080, "win32"), 0)

    def test_windows_hotkey_modifiers_can_be_combined(self):
        state = 0x20000 | 0x0004 | 0x0001
        self.assertEqual(
            app.tkinter_state_to_hotkey_modifiers(state, "win32"),
            app.MOD_ALT | app.MOD_CONTROL | app.MOD_SHIFT,
        )

    def test_x11_alt_masks_remain_supported(self):
        self.assertEqual(
            app.tkinter_state_to_hotkey_modifiers(0x0008, "linux"),
            app.MOD_ALT,
        )
        self.assertEqual(
            app.tkinter_state_to_hotkey_modifiers(0x0080, "linux"),
            app.MOD_ALT,
        )

    def test_hotkey_state_ignores_unrelated_bits(self):
        self.assertEqual(
            app.tkinter_state_to_hotkey_modifiers(0x0002 | 0x0010 | 0x0100, "win32"),
            0,
        )


    def test_automatic_updates_require_explicit_opt_in_and_migrate_safely(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('self.auto_install_updates_var = tk.BooleanVar(value=False)', source)
        self.assertIn('auto_install_updates_enabled_from_settings(data)', source)
        self.assertIn('"auto_install_updates_safe_default_migrated": True', source)
        self.assertIn('self._try_install_pending_exe_update()', source)

        enabled = app.auto_install_updates_enabled_from_settings
        self.assertFalse(enabled({}))
        self.assertFalse(enabled({"auto_install_updates_opt_in": False}))
        self.assertTrue(enabled({"auto_install_updates_opt_in": True}))  # deliberate v1.6.9 opt-in
        self.assertFalse(enabled({
            "auto_install_updates_opt_in": True,
            "auto_install_updates_opt_out": False,
        }))  # ambiguous v1.7.0/v1.7.1 state: require opt-in again
        self.assertFalse(enabled({"auto_install_updates_opt_out": True}))
        self.assertTrue(enabled({
            "auto_install_updates_safe_default_migrated": True,
            "auto_install_updates_opt_in": True,
        }))  # explicit choice saved after migration
        self.assertFalse(enabled({
            "auto_install_updates_safe_default_migrated": True,
            "auto_install_updates_opt_in": False,
        }))

    def test_release_omits_deleted_exe_powershell_updater_and_keeps_image_bundle(self):
        from pathlib import Path
        root = Path(app.__file__).resolve().parent
        package_script = (root / "scripts" / "package_release.ps1").read_text(encoding="utf-8-sig")
        workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertNotIn("'scripts/auto_update_exe.ps1'", package_script)
        patch_items = package_script.split("$patchItems = @(", 1)[1].split(")", 1)[0]
        self.assertIn("'Launch_Tappo_Elevated.ps1'", patch_items)
        self.assertIn("'Cleanup_Legacy_CDP.ps1'", patch_items)
        source_updater_path = root / "scripts" / "auto_update.ps1"
        self.assertTrue(
            source_updater_path.read_bytes().startswith(b"\xef\xbb\xbf"),
            "The Windows PowerShell 5.1 updater must retain its UTF-8 BOM.",
        )
        source_updater = source_updater_path.read_text(encoding="utf-8-sig")
        self.assertIn("function Get-FileSha256", source_updater)
        self.assertNotIn("Get-FileHash", source_updater)
        self.assertIn("$newLaunchHelper = Join-Path $stage 'Launch_Tappo_Elevated.ps1'", source_updater)
        self.assertIn("$newCdpCleanupHelper = Join-Path $stage 'Cleanup_Legacy_CDP.ps1'", source_updater)
        expected_sha_parameter = "[ValidatePattern('^[0-9a-fA-F]{64}" + chr(92) + "z')][string]$ExpectedSha256"
        self.assertIn(expected_sha_parameter, source_updater)
        self.assertIn("Assert-ArchiveSha256", source_updater)
        self.assertIn("[System.IO.FileShare]::None", source_updater)
        self.assertIn("$sourceUpdateLock.Dispose()", source_updater)
        self.assertIn("$sourceUpdateLockPath = Join-Path $BackupRoot '.source-update.lock'", source_updater)
        self.assertIn("$bootstrapDirectory = Split-Path -Parent $PSCommandPath", source_updater)
        self.assertIn("Remove-Item -LiteralPath $bootstrapDirectory -Recurse -Force -ErrorAction SilentlyContinue", source_updater)
        app_source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('"-ExpectedSha256"', app_source)
        source_update_method = app_source.split("def _try_install_pending_update(", 1)[1].split("def _fail_update_installer_start(", 1)[0]
        self.assertIn("powershell_executable(),", source_update_method)
        self.assertNotIn('"powershell.exe"', source_update_method)
        self.assertIn("self._update_installer_helper_path = helper_path", app_source)
        self.assertIn("cleanup_stale_source_update_bootstraps()", app_source)
        self.assertFalse((root / "scripts" / "auto_update_exe.ps1").exists())
        for index in range(1, 11):
            self.assertTrue((root / "assets" / "ui_bundle_parts" / f"{index:02d}.b64").is_file())

    def test_release_exe_build_keeps_relative_data_paths_at_repository_root(self):
        from pathlib import Path
        root = Path(app.__file__).resolve().parent
        workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("--workpath build/exe", workflow)
        self.assertNotIn("--specpath build", workflow)
        self.assertIn('--add-data "Launch_Tappo_Elevated.ps1;."', workflow)
        self.assertIn('--add-data "assets;assets"', workflow)

if __name__ == "__main__":
    unittest.main()
