import inspect
import re
import unittest
from pathlib import Path

import wuwa_tappo_companion as app


class RoundedSurfaceTests(unittest.TestCase):
    def test_all_custom_rounded_controls_use_two_point_five_pixel_contours(self):
        self.assertEqual(app.UI_OUTLINE_WIDTH, 2.5)
        self.assertEqual(
            inspect.signature(app.RoundedFrame).parameters["border_width"].default,
            2.5,
        )
        self.assertEqual(app.RoundedButton.OUTLINE_WIDTH, 2.5)

    def test_frame_contour_compensates_for_canvas_overdraw_padding(self):
        # bordermode="outside" lets the Canvas extend through Frame padx/pady.
        # Coordinates compensate for that offset so the visible line sits just
        # inside the actual outer edge, not over the child content.
        for frame_width, frame_height, padx, pady in (
            (800, 560, 13, 9),
            (680, 480, 11, 7),
            (996, 632, 16, 20),
        ):
            canvas_width = frame_width + 2 * padx
            canvas_height = frame_height + 2 * pady
            left, top, right, bottom = app.rounded_frame_outline_bounds(
                canvas_width, canvas_height, padx, pady, 2.5
            )
            expected_gutter = 2.5 / 2 + 0.5
            self.assertAlmostEqual(left - padx, expected_gutter)
            self.assertAlmostEqual(top - pady, expected_gutter)
            self.assertAlmostEqual(frame_width - (right - padx), expected_gutter)
            self.assertAlmostEqual(frame_height - (bottom - pady), expected_gutter)
            self.assertGreaterEqual((left - padx) - 1.25, 0.5)
            self.assertGreaterEqual((top - pady) - 1.25, 0.5)

    def test_outline_alignment_is_stable_across_auto_ui_scales(self):
        for scale in (0.85, 1.0, 1.25):
            padx = int(13 * scale)
            pady = int(9 * scale)
            frame_width = int(700 * scale)
            frame_height = int(500 * scale)
            bounds = app.rounded_frame_outline_bounds(
                frame_width + 2 * padx,
                frame_height + 2 * pady,
                padx,
                pady,
                app.UI_OUTLINE_WIDTH,
            )
            left, top, right, bottom = bounds
            gutter = app.UI_OUTLINE_WIDTH / 2 + 0.5
            self.assertAlmostEqual(left - padx, gutter)
            self.assertAlmostEqual(top - pady, gutter)
            self.assertAlmostEqual(frame_width - (right - padx), gutter)
            self.assertAlmostEqual(frame_height - (bottom - pady), gutter)

    def test_frame_canvas_uses_outside_bordermode_to_draw_through_padding(self):
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('bordermode="outside"', source)
        self.assertIn('x=-self._round_padx, y=-self._round_pady', source)
        self.assertIn('width=2 * self._round_padx, height=2 * self._round_pady', source)

    def test_no_old_one_or_two_pixel_overrides_remain(self):
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIsNone(
            re.search(r"border_width\s*=\s*(?:1(?:\.0)?|1\.5|2(?:\.0)?)\b", source)
        )
        self.assertIn('width=self.OUTLINE_WIDTH', source)
        switch = source.split('    def _make_switch(', 1)[1].split('    def _build_settings_page', 1)[0]
        self.assertGreaterEqual(switch.count('width=UI_OUTLINE_WIDTH'), 5)
        self.assertIn('inset = UI_OUTLINE_WIDTH / 2 + 0.5', switch)
        self.assertIn('joinstyle="round"', source)


if __name__ == "__main__":
    unittest.main()
