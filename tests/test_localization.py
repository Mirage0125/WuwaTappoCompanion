import unittest
from types import SimpleNamespace
from unittest.mock import Mock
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

    def test_dynamic_status_strings_keep_values_when_translated(self):
        self.assertEqual(
            translate_text("CDP подключён · порт 9222 · требуется вход в Tappo", "en"),
            "CDP connected · port 9222 · sign in to Tappo",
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

    def test_dialog_adapter_uses_native_messageboxes_and_preserves_parent(self):
        native = SimpleNamespace(
            showerror=Mock(return_value="ok"),
            showwarning=Mock(return_value="ok"),
            showinfo=Mock(return_value="ok"),
            askyesno=Mock(return_value=True),
            YES="yes",
            NO="no",
        )
        parent = object()
        dialogs = app.CompanionDialogs(SimpleNamespace())
        from unittest.mock import patch
        with patch.object(app, "messagebox", native):
            self.assertEqual(dialogs.showerror("Title", "Error text", parent=parent), "ok")
            self.assertEqual(dialogs.showwarning("Title", "Warning text", parent=parent), "ok")
            self.assertEqual(dialogs.showinfo("Title", "Info text", parent=parent), "ok")
            self.assertTrue(dialogs.askyesno("Title", "Continue?", parent=parent))
        native.showerror.assert_called_once_with("Title", "Error text", parent=parent)
        native.showwarning.assert_called_once_with("Title", "Warning text", parent=parent)
        native.showinfo.assert_called_once_with("Title", "Info text", parent=parent)
        native.askyesno.assert_called_once_with(
            "Title", "Continue?", parent=parent, default="yes"
        )

    def test_language_is_persisted_and_language_switch_rebuilds_the_interface(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('"language": self.locale', source)
        self.assertIn('values=("Русский", "English")', source)
        self.assertIn("for variable in tuple(self._localized_vars):", source)
        self.assertIn("self._build_ui()", source)
        self.assertIn("self._restore_running_controls()", source)

    def test_dialog_adapter_does_not_create_borderless_modal_windows(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn("messagebox.showerror(", source)
        self.assertIn("messagebox.showwarning(", source)
        self.assertIn("messagebox.showinfo(", source)
        self.assertIn("messagebox.askyesno(", source)
        self.assertIn("standard buttons", source)


if __name__ == "__main__":
    unittest.main()
