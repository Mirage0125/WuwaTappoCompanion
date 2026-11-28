import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import wuwa_tappo_companion as app


class FakeText:
    def __init__(self):
        self.value = ""
        self.state = None
        self.top_index = "1.0"
        self.view = (0.0, 1.0)
        self.restored_index = None
        self.seen = None

    def winfo_exists(self):
        return True

    def configure(self, **kwargs):
        self.state = kwargs.get("state", self.state)

    def index(self, _index):
        return self.top_index

    def yview(self, index=None):
        if index is not None:
            self.restored_index = index
            self.top_index = index
            return None
        return self.view

    def see(self, index):
        self.seen = index

    def delete(self, _start, _end):
        self.value = ""

    def insert(self, _index, value):
        self.value = value


class FakeRoot:
    def __init__(self):
        self.scheduled = []
        self.cancelled = []

    def after(self, delay, callback):
        token = f"after-{len(self.scheduled) + 1}"
        self.scheduled.append((token, delay, callback))
        return token

    def after_cancel(self, token):
        self.cancelled.append(token)


class LogSessionTests(unittest.TestCase):
    def test_session_logs_are_grouped_in_unique_session_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                with patch.object(app, "_LOG_SESSION_ID", "20261112-123456-testid"):
                    main_log = app.launch_log_path()
                    helper_log = app.helper_log_path(54321)
                    self.assertEqual(main_log.parent, helper_log.parent)
                    self.assertEqual(main_log.name, "companion.log")
                    self.assertEqual(helper_log.name, "helper-54321.log")
                    self.assertEqual(main_log.parent.name, "20261112-123456-testid")
                    self.assertEqual(main_log.parent.parent.name, "logs")

    def test_helper_log_path_rejects_invalid_ports(self):
        for port in (0, -1, 65536):
            with self.subTest(port=port):
                with self.assertRaises(ValueError):
                    app.helper_log_path(port)

    def test_write_launch_log_appends_timestamped_event_to_session_file(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                with patch.object(app, "_LOG_SESSION_ID", "session-test"):
                    app.write_launch_log("Ошибка тестовой записи")
                    app.write_launch_log("Повторная ошибка")
                    content = app.launch_log_path().read_text(encoding="utf-8")
        self.assertIn("Ошибка тестовой записи", content)
        self.assertIn("Повторная ошибка", content)
        self.assertGreaterEqual(content.count("["), 2)


    def test_log_cleanup_keeps_current_session_and_newest_ten_archives(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            current_id = "20261127-180000-ffffffff"
            current = root / current_id
            current.mkdir()
            (current / "companion.log").write_text("ACTIVE SESSION", encoding="utf-8")

            archive_ids = [f"202611{i:02d}-120000-{i:08x}" for i in range(1, 15)]
            for session_id in archive_ids:
                folder = root / session_id
                folder.mkdir()
                (folder / "companion.log").write_text("normal event", encoding="utf-8")
                (folder / "helper-12345.log").write_text("helper ERROR", encoding="utf-8")

            removed = app.prune_archived_log_sessions(current_session_id=current_id, root=root)

            remaining = sorted(path.name for path in root.iterdir() if path.is_dir())
            expected_archives = sorted(archive_ids[-10:])
            self.assertEqual(removed, 4)
            self.assertEqual(remaining, sorted([current_id] + expected_archives))
            newest_archive = root / expected_archives[-1]
            self.assertIn("normal event", (newest_archive / "companion.log").read_text(encoding="utf-8"))
            self.assertIn("helper ERROR", (newest_archive / "helper-12345.log").read_text(encoding="utf-8"))
            self.assertIn("ACTIVE SESSION", (current / "companion.log").read_text(encoding="utf-8"))

    def test_log_cleanup_does_not_remove_another_active_session(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            current_id = "20261127-180000-ffffffff"
            current = root / current_id
            current.mkdir()
            active_id = "20261001-120000-00000001"
            active = root / active_id
            active.mkdir()
            active_lock = (active / app._LOG_SESSION_LOCK_NAME).open("a+b")
            app._lock_log_session(active_lock)

            archive_ids = [f"202611{i:02d}-120000-{i:08x}" for i in range(1, 13)]
            for session_id in archive_ids:
                (root / session_id).mkdir()

            try:
                removed = app.prune_archived_log_sessions(current_session_id=current_id, root=root)
            finally:
                app._unlock_log_session(active_lock)
                active_lock.close()

            self.assertEqual(removed, 2)
            self.assertTrue(active.is_dir())
            self.assertTrue(current.is_dir())

    def test_log_writer_does_not_truncate_large_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                with patch.object(app, "_LOG_SESSION_ID", "20261127-180000-abcdef12"):
                    message = "X" * (5 * 1024 * 1024 + 1)
                    app.write_launch_log(message)
                    content = app.launch_log_path().read_text(encoding="utf-8")
        self.assertTrue(content.endswith(message + "\n"))
        self.assertGreater(len(content), 5 * 1024 * 1024)

    def test_log_page_ignores_old_programdata_logs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            current_main = root / "companion.log"
            current_helper = root / "helper-54321.log"
            current_fallback = root / "launch-status.trace"
            stale_helper = root / "old-programdata" / "launch-helper-12345.log"
            stale_helper.parent.mkdir()
            current_main.write_text("CURRENT SESSION EVENT", encoding="utf-8")
            current_helper.write_text("CURRENT HELPER ERROR", encoding="utf-8")
            current_fallback.write_text("CURRENT FALLBACK TRACE", encoding="utf-8")
            stale_helper.write_text("YESTERDAY STALE ERROR", encoding="utf-8")

            widget = FakeText()
            fake = SimpleNamespace(
                log_text_widget=widget,
                session_helper_diagnostics=[(current_helper, current_fallback)],
                current_page="home",
                closing=False,
            )
            with patch.object(app, "launch_log_path", return_value=current_main):
                app.CompanionApp._refresh_log_page(fake)

            self.assertIn("CURRENT SESSION EVENT", widget.value)
            self.assertIn("CURRENT HELPER ERROR", widget.value)
            self.assertIn("CURRENT FALLBACK TRACE", widget.value)
            self.assertNotIn("YESTERDAY STALE ERROR", widget.value)


    def test_log_refresh_preserves_reader_position_when_not_at_bottom(self):
        widget = FakeText()
        widget.top_index = "27.4"
        widget.view = (0.21, 0.63)
        with tempfile.TemporaryDirectory() as temp:
            current_main = Path(temp) / "companion.log"
            current_main.write_text("UPDATED LOG CONTENT", encoding="utf-8")
            fake = SimpleNamespace(
                log_text_widget=widget,
                session_helper_diagnostics=[],
                current_page="home",
                closing=False,
            )
            with patch.object(app, "launch_log_path", return_value=current_main):
                app.CompanionApp._refresh_log_page(fake)
        self.assertEqual(widget.restored_index, "27.4")
        self.assertIsNone(widget.seen)

    def test_log_refresh_stays_at_bottom_when_reader_was_following_latest_entries(self):
        widget = FakeText()
        widget.top_index = "80.0"
        widget.view = (0.75, 1.0)
        with tempfile.TemporaryDirectory() as temp:
            current_main = Path(temp) / "companion.log"
            current_main.write_text("NEWEST LOG ENTRY", encoding="utf-8")
            fake = SimpleNamespace(
                log_text_widget=widget,
                session_helper_diagnostics=[],
                current_page="home",
                closing=False,
            )
            with patch.object(app, "launch_log_path", return_value=current_main):
                app.CompanionApp._refresh_log_page(fake)
        self.assertEqual(widget.seen, "end")
        self.assertIsNone(widget.restored_index)

    def test_log_page_tolerates_widget_destroyed_during_theme_rebuild(self):
        class DestroyedWidget:
            def winfo_exists(self):
                raise app.tk.TclError("widget was destroyed")

        fake = SimpleNamespace(log_text_widget=DestroyedWidget())
        app.CompanionApp._refresh_log_page(fake)

    def test_open_logs_page_auto_refreshes_after_1500ms(self):
        widget = FakeText()
        root = FakeRoot()
        with tempfile.TemporaryDirectory() as temp:
            current_main = Path(temp) / "companion.log"
            current_main.write_text("session", encoding="utf-8")
            fake = SimpleNamespace(
                log_text_widget=widget,
                session_helper_diagnostics=[],
                current_page="logs",
                closing=False,
                root=root,
                _log_refresh_after_id=None,
            )
            fake._refresh_log_page = lambda: None
            with patch.object(app, "launch_log_path", return_value=current_main):
                app.CompanionApp._refresh_log_page(fake)
        self.assertEqual(root.scheduled[0][1], 1500)
        self.assertEqual(fake._log_refresh_after_id, "after-1")


if __name__ == "__main__":
    unittest.main()
