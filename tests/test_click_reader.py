import json
import os
import tempfile
import unittest
from pathlib import Path

import wuwa_tappo_companion as app


def encode(data: dict) -> bytes:
    raw = json.dumps(data).encode("utf-8")
    return bytes(byte ^ app.CLICK_XOR_KEY[i % len(app.CLICK_XOR_KEY)] for i, byte in enumerate(raw))


class ClickReaderTests(unittest.TestCase):
    def test_decode_valid_payload(self):
        payload = {"count": 12345, "cuid": "not-displayed", "environment": "global-global-prod"}
        self.assertEqual(app.decode_click_bytes(encode(payload)), payload)

    def test_read_valid_click_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cumulative_click_global-global-prod.dat"
            path.write_bytes(encode({"count": 42, "environment": "global-global-prod"}))
            snapshot = app.read_click_file(path)
            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot.count, 42)
            self.assertEqual(snapshot.environment, "global-global-prod")

    def test_reject_environment_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cumulative_click_global-global-prod.dat"
            path.write_bytes(encode({"count": 42, "environment": "other"}))
            self.assertIsNone(app.read_click_file(path))

    def test_reject_negative_or_bool_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            for count in (-1, True, "42"):
                path = Path(tmp) / "cumulative_click_global-global-prod.dat"
                path.write_bytes(encode({"count": count, "environment": "global-global-prod"}))
                self.assertIsNone(app.read_click_file(path))

    def test_finds_newest_valid_profile_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "com.kuro.wuwatappo.global"
            folder.mkdir()
            path = folder / "cumulative_click_global-global-prod.dat"
            path.write_bytes(encode({"count": 987, "environment": "global-global-prod"}))
            found = app.find_click_file(root)
            self.assertIsNotNone(found)
            self.assertEqual(found.count, 987)


    def test_afk_chest_names_map_to_original_tappo_slots(self):
        self.assertEqual(app.CHEST_DOM_SIDE["lower"], "left")
        self.assertEqual(app.CHEST_DOM_SIDE["upper"], "right")

    def test_automatic_cdp_fallback_waits_for_physical_verification_window(self):
        self.assertFalse(app.should_fallback_to_cdp(True, 5, 100, 100, 2.0))

    def test_automatic_cdp_fallback_when_physical_clicks_are_not_counted(self):
        self.assertTrue(app.should_fallback_to_cdp(True, 5, 100, 100, 4.5))

    def test_automatic_cdp_fallback_waits_when_counter_cannot_be_read(self):
        self.assertFalse(app.should_fallback_to_cdp(True, 5, 100, None, 4.5))

    def test_automatic_cdp_fallback_stays_off_when_physical_clicks_are_counted(self):
        self.assertFalse(app.should_fallback_to_cdp(True, 5, 100, 105, 4.5))

    def test_automatic_cdp_fallback_does_not_require_screen_point(self):
        self.assertFalse(app.should_fallback_to_cdp(False, 20, 100, 100, 8.0))

if __name__ == "__main__":
    unittest.main()
