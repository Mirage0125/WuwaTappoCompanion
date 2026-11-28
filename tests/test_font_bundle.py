from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "fonts"


class FontBundleTests(unittest.TestCase):
    def test_all_19_project_font_files_are_present(self):
        font_files = {path.name for path in FONTS.iterdir()
                      if path.is_file() and path.suffix.lower() in {".ttf", ".otf", ".ttc"}}
        lagu_fonts = {name for name in font_files if name.startswith("Lagu Sans ")}
        self.assertIn("ofont.ru_Faberge.ttf", font_files)
        self.assertIn("Lagu Sans Regular.otf", font_files)
        self.assertEqual(len(lagu_fonts), 18)
        self.assertEqual(len(font_files), 19)

    def test_exe_build_bundles_fonts_and_requires_primary_faces(self):
        build_script = (ROOT / "Build_EXE.bat").read_text(encoding="utf-8-sig")
        self.assertIn('"fonts;fonts"', build_script)
        self.assertIn('fonts\\ofont.ru_Faberge.ttf', build_script)
        self.assertIn('fonts\\Lagu Sans Regular.otf', build_script)
        self.assertIn(":missing_fonts", build_script)

    def test_release_packager_includes_fonts_in_both_archives(self):
        script = (ROOT / "scripts" / "package_release.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("'assets', 'fonts'", script)
        self.assertGreaterEqual(script.count("'fonts'"), 2)
        self.assertIn("'localization.py'", script)


if __name__ == "__main__":
    unittest.main()
