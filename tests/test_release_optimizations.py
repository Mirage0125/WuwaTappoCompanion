import inspect
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import wuwa_tappo_companion as app


def encode_click(data: dict) -> bytes:
    raw = json.dumps(data).encode("utf-8")
    return bytes(
        byte ^ app.CLICK_XOR_KEY[index % len(app.CLICK_XOR_KEY)]
        for index, byte in enumerate(raw)
    )


class ClickFileCacheTests(unittest.TestCase):
    def write_click(self, path: Path, count: int, environment: str = "global") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode_click({"count": count, "environment": environment}))

    def test_unchanged_active_file_is_not_read_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "com.kuro.wuwatappo.global" / "cumulative_click_global.dat"
            self.write_click(path, 10)
            cache = app.ClickFileCache(discovery_interval=10.0)
            with mock.patch.object(app, "read_click_file", wraps=app.read_click_file) as reader:
                first = cache.get_snapshot(root, now=0.0)
                second = cache.get_snapshot(root, now=1.0)
            self.assertEqual(first.count, 10)
            self.assertEqual(second.count, 10)
            self.assertEqual(reader.call_count, 1)

    def test_changed_active_file_is_reread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "com.kuro.wuwatappo.global" / "cumulative_click_global.dat"
            self.write_click(path, 10)
            os.utime(path, ns=(100_000_000_000, 100_000_000_000))
            cache = app.ClickFileCache(discovery_interval=10.0)
            first = cache.get_snapshot(root, now=0.0)
            self.write_click(path, 25)
            os.utime(path, ns=(200_000_000_000, 200_000_000_000))
            second = cache.get_snapshot(root, now=1.0)
            self.assertEqual(first.count, 10)
            self.assertEqual(second.count, 25)

    def test_new_profile_is_discovered_on_periodic_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "com.kuro.wuwatappo.global" / "cumulative_click_global.dat"
            new = root / "com.kuro.wuwatappo.kr" / "cumulative_click_kr.dat"
            self.write_click(old, 10, "global")
            os.utime(old, ns=(100_000_000_000, 100_000_000_000))
            cache = app.ClickFileCache(discovery_interval=10.0)
            initial = cache.get_snapshot(root, now=0.0)
            self.write_click(new, 20, "kr")
            os.utime(new, ns=(200_000_000_000, 200_000_000_000))
            before = cache.get_snapshot(root, now=9.9)
            after = cache.get_snapshot(root, now=10.1)
            self.assertEqual(initial.environment, "global")
            self.assertEqual(before.environment, "global")
            self.assertEqual(after.environment, "kr")
            self.assertEqual(after.count, 20)

    def test_deleted_active_file_triggers_immediate_rediscovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "com.kuro.wuwatappo.global" / "cumulative_click_global.dat"
            new = root / "com.kuro.wuwatappo.kr" / "cumulative_click_kr.dat"
            self.write_click(old, 10, "global")
            self.write_click(new, 20, "kr")
            os.utime(old, ns=(100_000_000_000, 100_000_000_000))
            os.utime(new, ns=(200_000_000_000, 200_000_000_000))
            cache = app.ClickFileCache(discovery_interval=10.0)
            first = cache.get_snapshot(root, now=0.0)
            new.unlink()
            fallback = cache.get_snapshot(root, now=1.0)
            self.assertEqual(first.environment, "kr")
            self.assertEqual(fallback.environment, "global")

    def test_empty_cache_retries_more_often_than_profile_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "com.kuro.wuwatappo.global" / "cumulative_click_global.dat"
            cache = app.ClickFileCache(discovery_interval=10.0, empty_retry_interval=2.0)
            self.assertIsNone(cache.get_snapshot(root, now=0.0))
            self.write_click(path, 10)
            self.assertIsNone(cache.get_snapshot(root, now=1.0))
            self.assertEqual(cache.get_snapshot(root, now=2.1).count, 10)


class FakeKernel:
    def __init__(self):
        self.alive = {}
        self.open_calls = []
        self.wait_calls = []
        self.closed = []
        self.fail_open = set()

    def OpenProcess(self, access, inherit, pid):
        self.open_calls.append((access, inherit, pid))
        if pid in self.fail_open:
            return None
        handle = f"process-handle-{pid}"
        self.alive.setdefault(handle, True)
        return handle

    def WaitForSingleObject(self, handle, timeout):
        self.wait_calls.append((handle, timeout))
        return app.WAIT_TIMEOUT if self.alive.get(handle, False) else app.WAIT_OBJECT_0

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return True


class ProcessWatcherTests(unittest.TestCase):
    def make_watcher(self, pids=(1234,)):
        kernel = FakeKernel()
        watcher = app.TappoProcessWatcher()
        patches = [
            mock.patch.object(app, "IS_WINDOWS", True),
            mock.patch.object(app, "kernel32", kernel),
            mock.patch.object(app, "get_tappo_process_ids", return_value=list(pids)),
        ]
        for patcher in patches[:-1]:
            patcher.start()
            self.addCleanup(patcher.stop)
        pid_mock = patches[-1].start()
        self.addCleanup(patches[-1].stop)
        self.addCleanup(watcher.close)
        return watcher, kernel, pid_mock

    def test_repeated_liveness_checks_do_not_rescan_all_processes(self):
        watcher, kernel, pid_mock = self.make_watcher()
        self.assertTrue(watcher.refresh())
        for _ in range(25):
            self.assertTrue(watcher.is_running())
        self.assertEqual(pid_mock.call_count, 1)
        self.assertEqual(len(kernel.open_calls), 1)
        self.assertEqual(len(kernel.wait_calls), 26)

    def test_cached_handle_detects_process_exit(self):
        watcher, kernel, pid_mock = self.make_watcher()
        self.assertTrue(watcher.refresh())
        kernel.alive["process-handle-1234"] = False
        self.assertFalse(watcher.is_running())
        self.assertEqual(pid_mock.call_count, 1)
        self.assertIn("process-handle-1234", kernel.closed)

    def test_handle_permission_failure_uses_last_pid_snapshot_until_refresh(self):
        watcher, kernel, pid_mock = self.make_watcher()
        kernel.fail_open.add(1234)
        self.assertTrue(watcher.refresh())
        self.assertTrue(watcher.is_running())
        self.assertEqual(pid_mock.call_count, 1)
        pid_mock.return_value = []
        self.assertFalse(watcher.refresh())
        self.assertEqual(pid_mock.call_count, 2)

    def test_click_worker_uses_cached_handle_checks(self):
        source = inspect.getsource(app.CompanionApp._click_worker)
        self.assertIn("process_watcher.refresh()", source)
        self.assertIn("process_watcher.is_running()", source)
        self.assertNotIn("is_tappo_running()", source)

    def test_main_monitor_uses_cached_process_watcher(self):
        source = inspect.getsource(app.CompanionApp._monitor_tick)
        self.assertIn("self._tappo_process_watcher.refresh()", source)
        self.assertIn("self._tappo_process_watcher.is_running()", source)
        self.assertNotIn("is_tappo_running()", source)


class SessionCountThrottleTests(unittest.TestCase):
    def make_app(self):
        instance = app.CompanionApp.__new__(app.CompanionApp)
        instance.closing = False
        instance._session_count_lock = threading.Lock()
        instance._session_count_pending = None
        instance._session_count_callback_pending = False
        instance._session_count_last_rendered_at = 0.0
        instance._session_count_generation = 7
        instance.root = mock.Mock()
        instance._update_session_count = mock.Mock()
        return instance

    def test_multiple_clicks_are_coalesced_into_one_ui_callback(self):
        instance = self.make_app()
        with mock.patch.object(app.time, "perf_counter", return_value=1.0):
            instance._queue_session_count_update(1)
            instance._queue_session_count_update(2)
            instance._queue_session_count_update(3)
        instance.root.after.assert_called_once()
        instance._flush_session_count_update(7)
        instance._update_session_count.assert_called_once_with(3)

    def test_stale_session_callback_cannot_overwrite_new_session(self):
        instance = self.make_app()
        with mock.patch.object(app.time, "perf_counter", return_value=1.0):
            instance._queue_session_count_update(99)
        instance._session_count_generation += 1
        instance._session_count_pending = None
        instance._session_count_callback_pending = False
        instance._flush_session_count_update(7)
        instance._update_session_count.assert_not_called()

    def test_close_race_does_not_leave_pending_callback_flag(self):
        instance = self.make_app()
        instance.root.after.side_effect = app.tk.TclError("window destroyed")
        with mock.patch.object(app.time, "perf_counter", return_value=1.0):
            instance._queue_session_count_update(4)
        self.assertFalse(instance._session_count_callback_pending)
        self.assertIsNone(instance._session_count_pending)


class CanvasReuseTests(unittest.TestCase):
    def test_frame_updates_existing_polygon(self):
        source = inspect.getsource(app.RoundedFrame._redraw_round_surface)
        self.assertIn("canvas.coords(self._round_surface_item", source)
        self.assertIn("canvas.itemconfigure(", source)
        self.assertNotIn('canvas.delete("round-surface")', source)

    def test_button_reuses_shape_and_text_items(self):
        source = inspect.getsource(app.RoundedButton._redraw)
        self.assertIn("self._shape_item", source)
        self.assertIn("self._text_item", source)
        self.assertIn("self.itemconfigure(", source)
        self.assertNotIn('self.delete("all")', source)


if __name__ == "__main__":
    unittest.main()
