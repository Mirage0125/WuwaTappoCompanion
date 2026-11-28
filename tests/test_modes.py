import unittest

import wuwa_tappo_companion as app


class ModeRoutingTests(unittest.TestCase):
    def test_combined_mode_runs_both_tasks(self):
        self.assertEqual(app.mode_features(app.MODE_BOTH), (True, True))
        self.assertTrue(app.mode_requires_cdp(app.MODE_BOTH))

    def test_farm_only_does_not_run_clicker(self):
        self.assertEqual(app.mode_features(app.MODE_FARM_ONLY), (False, True))
        self.assertTrue(app.mode_requires_cdp(app.MODE_FARM_ONLY))

    def test_clicker_only_does_not_run_chest_collector(self):
        self.assertEqual(app.mode_features(app.MODE_CLICKER_ONLY), (True, False))
        self.assertFalse(app.mode_requires_cdp(app.MODE_CLICKER_ONLY))

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            app.mode_features("something-else")


if __name__ == "__main__":
    unittest.main()
