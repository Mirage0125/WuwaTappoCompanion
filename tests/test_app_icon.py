from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import wuwa_tappo_companion as app


ROOT = Path(__file__).resolve().parents[1]


class AppIconTests(unittest.TestCase):
    def test_icon_artwork_files_are_present_and_have_valid_headers(self):
        png = (ROOT / "icon.png").read_bytes()
        ico = (ROOT / "icon.ico").read_bytes()

        self.assertTrue(png.startswith(bytes.fromhex("89504e470d0a1a0a")))
        self.assertTrue(ico.startswith(bytes.fromhex("00000100")))

    def test_window_icon_uses_the_bundled_ico(self):
        with tempfile.TemporaryDirectory() as folder:
            icon_path = Path(folder) / "icon.ico"
            icon_path.write_bytes(b"test-icon")
            fake_root = Mock()

            with patch.object(app, "app_resource_path", return_value=icon_path):
                self.assertTrue(app.configure_app_window_icon(fake_root))

            fake_root.iconbitmap.assert_called_once_with(default=str(icon_path))

    def test_missing_or_unreadable_icon_does_not_block_startup(self):
        with tempfile.TemporaryDirectory() as folder:
            missing_path = Path(folder) / "missing.ico"
            fake_root = Mock()
            with patch.object(app, "app_resource_path", return_value=missing_path):
                self.assertFalse(app.configure_app_window_icon(fake_root))
            fake_root.iconbitmap.assert_not_called()

            icon_path = Path(folder) / "broken.ico"
            icon_path.write_bytes(b"broken")
            fake_root.iconbitmap.side_effect = app.tk.TclError("unsupported icon")
            with patch.object(app, "app_resource_path", return_value=icon_path):
                self.assertFalse(app.configure_app_window_icon(fake_root))

    def test_exe_builds_embed_and_load_the_custom_icon(self):
        build_script = (ROOT / "Build_EXE.bat").read_text(encoding="utf-8-sig")
        release_workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

        for source in (build_script, release_workflow):
            with self.subTest(source=source[:30]):
                self.assertIn("--icon=icon.ico", source)
                self.assertIn('--add-data "icon.ico;."', source)

        self.assertIn('if not exist "icon.ico" goto missing_icon', build_script)
        self.assertIn(
            "configure_app_window_icon(root)",
            (ROOT / "wuwa_tappo_companion.py").read_text(encoding="utf-8-sig"),
        )

    def test_release_archives_keep_icon_needed_by_runtime(self):
        packager = (ROOT / "scripts" / "package_release.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("'icon.png', 'icon.ico'", packager)
        self.assertIn("'assets', 'fonts', 'icon.png', 'icon.ico'", packager)
        self.assertIn("'tests/test_app_icon.py'", packager)
        self.assertIn("icon.png and icon.ico are required", packager)


if __name__ == "__main__":
    unittest.main()
