import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call
import tkinter

import wuwa_tappo_companion as app
from localization import LocalizedStringVar, translate_text


class LocalizationTests(unittest.TestCase):
    def test_core_interface_labels_have_english_translations(self):
        required = {
            "Главная": "Home",
            "Авто": "Auto",
            "Настройки": "Settings",
            "Логи": "Logs",
            "Язык интерфейса": "Interface language",
            "Автоматически устанавливать обновления": "Install updates automatically",
            "Ожидание файла кликов": "Waiting for click file",
            "Автосбор сундуков остановлен": "Chest collection stopped",
            "Автопроверка при запуске": "Automatic check on startup",
            "AFK-фарм остановлен": "AFK farming stopped",
            "Автосбор сундуков не запущен": "Chest collection is not running",
            "Точка не выбрана": "No target selected",
            "Оригинальный Wuwa Tappo запущен": "Original Wuwa Tappo started",
        }
        for source, expected in required.items():
            with self.subTest(source=source):
                self.assertEqual(translate_text(source, "en"), expected)

    def test_tappo_status_labels_use_complete_natural_english_phrases(self):
        cases = {
            "Подключение к оригинальному Tappo": "Original Tappo connection",
            "Запустите Tappo через Companion": "Launch Tappo from Companion",
            "Tappo уже запущен через Companion": "Tappo has already been launched by Companion",
            "Wuwa Tappo запущен через Companion": "Wuwa Tappo was launched by Companion",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                translated = translate_text(source, "en")
                self.assertEqual(translated, expected)
                self.assertNotIn("через", translated)

    def test_dynamic_status_strings_keep_values_when_translated(self):
        self.assertEqual(
            translate_text("CDP подключён · порт 9222 · требуется вход в Tappo", "en"),
            "CDP connected · port 9222 · sign in to Tappo",
        )
        self.assertEqual(
            translate_text("Подключено к оригинальному Tappo · локальный порт 9222", "en"),
            "Connected to the original Tappo app · local port 9222",
        )
        self.assertEqual(
            translate_text("Синхронизировано: 1 200 · Списано: 300", "en"),
            "Synced: 1 200 · Spent: 300",
        )
        self.assertEqual(
            translate_text("Осталось 04:32", "en"),
            "Time remaining: 04:32",
        )

    def test_russian_remains_the_default_locale(self):
        self.assertEqual(translate_text("Главная"), "Главная")
        self.assertEqual(translate_text("Главная", "ru"), "Главная")

    def test_localized_string_var_retranslates_without_losing_source(self):
        locale = {"value": "ru"}
        variable = LocalizedStringVar(
            master=tkinter.Tcl(),
            value="Главная",
            translator=lambda value: translate_text(value, locale["value"]),
        )
        self.assertEqual(variable.get(), "Главная")
        locale["value"] = "en"
        variable.retranslate()
        self.assertEqual(variable.get(), "Home")
        variable.set("Настройки")
        self.assertEqual(variable.get(), "Settings")
        locale["value"] = "ru"
        variable.retranslate()
        self.assertEqual(variable.get(), "Настройки")

    def test_dialog_adapter_routes_every_message_type_to_the_themed_window(self):
        parent = object()
        app_stub = SimpleNamespace(_show_companion_dialog=Mock(side_effect=[None, None, None, True]))
        dialogs = app.CompanionDialogs(app_stub)

        self.assertIsNone(dialogs.showerror("Title", "Error text", parent=parent))
        self.assertIsNone(dialogs.showwarning("Title", "Warning text", parent=parent))
        self.assertIsNone(dialogs.showinfo("Title", "Info text", parent=parent))
        self.assertTrue(dialogs.askyesno("Title", "Continue?", parent=parent, default="no"))

        self.assertEqual(
            app_stub._show_companion_dialog.call_args_list,
            [
                call("error", "Title", "Error text", parent=parent),
                call("warning", "Title", "Warning text", parent=parent),
                call("info", "Title", "Info text", parent=parent),
                call("question", "Title", "Continue?", parent=parent, default="no"),
            ],
        )

    def test_dialog_geometry_centers_on_owner_and_stays_inside_virtual_screen(self):
        width, height, x, y = app.calculate_companion_dialog_geometry(
            owner_x=100, owner_y=120, owner_width=800, owner_height=600,
            screen_x=0, screen_y=0, screen_width=1920, screen_height=1080,
            requested_width=480, requested_height=300, margin=24,
        )
        self.assertEqual((width, height, x, y), (480, 300, 260, 270))

        width, height, x, y = app.calculate_companion_dialog_geometry(
            owner_x=1700, owner_y=900, owner_width=500, owner_height=400,
            screen_x=0, screen_y=0, screen_width=1920, screen_height=1080,
            requested_width=800, requested_height=700, margin=24,
        )
        self.assertEqual((width, height), (800, 700))
        self.assertLessEqual(x + width, 1920 - 24)
        self.assertLessEqual(y + height, 1080 - 24)
        self.assertGreaterEqual(x, 24)
        self.assertGreaterEqual(y, 24)

        width, height, x, y = app.calculate_companion_dialog_geometry(
            owner_x=0, owner_y=0, owner_width=0, owner_height=0,
            screen_x=0, screen_y=0, screen_width=400, screen_height=260,
            requested_width=800, requested_height=700, margin=24,
        )
        self.assertEqual((width, height), (352, 212))
        self.assertGreaterEqual(x, 24)
        self.assertGreaterEqual(y, 24)


    def test_language_is_persisted_and_language_switch_rebuilds_the_interface(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('"language": self.locale', source)
        self.assertIn('values=("Русский", "English")', source)
        self.assertIn("for variable in tuple(self._localized_vars):", source)
        self.assertIn("self._build_ui()", source)
        self.assertIn("self._restore_running_controls()", source)

    def test_dialog_uses_themed_widgets_and_native_window_focus_management(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn("dialog.transient(owner)", source)
        self.assertIn("dialog.grab_set()", source)
        self.assertIn("dialog.focus_force()", source)
        self.assertIn("dialog.wait_window()", source)
        self.assertIn("dialog.winfo_reqheight()", source)
        self.assertIn("calculate_companion_dialog_geometry(", source)
        self.assertIn('text="×"', source)
        self.assertNotIn("dialog.overrideredirect(True)", source)
        self.assertNotIn("messagebox.showerror(", source)
        self.assertNotIn("messagebox.showwarning(", source)
        self.assertNotIn("messagebox.showinfo(", source)
        self.assertNotIn("messagebox.askyesno(", source)

    def test_dialog_action_labels_are_localized(self):
        self.assertEqual(translate_text("Да", "en"), "Yes")
        self.assertEqual(translate_text("Нет", "en"), "No")
        self.assertEqual(translate_text("ОК", "en"), "OK")


if __name__ == "__main__":
    unittest.main()
