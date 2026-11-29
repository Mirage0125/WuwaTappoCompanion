import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import wuwa_tappo_companion as app


class UiPolishTests(unittest.TestCase):
    def test_selected_accent_items_use_dark_outline_colour(self):
        palette = app.CompanionApp.THEMES["Основная белая тема"]
        self.assertEqual(palette["accent"], "#FED291")
        self.assertEqual(palette["selection_outline"], "#8E5E43")

    def test_interval_and_scrollbars_use_explicit_companion_ttk_styles(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('style.configure(\n            "Companion.Vertical.TScrollbar"', source)
        self.assertIn('style.configure(\n            "Companion.TEntry"', source)
        self.assertIn('content_scrollbar = ttk.Scrollbar(', source)
        self.assertIn('log_scroll = ttk.Scrollbar(', source)
        self.assertIn('self.interval_entry = ttk.Entry(', source)
        self.assertNotIn('ttk.Spinbox(', source)
        self.assertNotIn('interval_spin', source)
        self.assertNotIn('content_scrollbar = tk.Scrollbar(', source)
        self.assertNotIn('log_scroll = tk.Scrollbar(', source)
        self.assertIn('disabledbackground=p["panel_alt"]', source)
        self.assertIn('disabledforeground=p["muted"]', source)
        for marker in ('content_scrollbar = ttk.Scrollbar(', 'log_scroll = ttk.Scrollbar('):
            segment = source.split(marker, 1)[1].split(')', 1)[0]
            self.assertNotIn('width=', segment)
        scrollbar_style = source.split('"Companion.Vertical.TScrollbar",', 1)[1].split(')', 1)[0]
        self.assertIn('width=max(', scrollbar_style)

    def test_selected_mode_description_uses_the_same_accent_surface(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('detail_fill = p["accent"] if selected_mode else p["panel_alt"]', source)
        self.assertIn('detail_fill = self.palette["accent"] if selected else self.palette["panel_alt"]', source)

    def test_inactive_and_disabled_buttons_use_the_light_outline(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('outline = self._disabled_outline if self._state == "disabled" else self._outline', source)
        self.assertIn('disabledoutline=p["outline"]', source)
        self.assertIn('outline=p["outline"], radius=12', source)
        self.assertNotIn(
            'bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["body"],\n                  outline=p["selection_outline"]',
            source,
        )

    def test_navigation_uses_rounded_buttons_instead_of_square_tk_buttons(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('self.nav_buttons: dict[str, RoundedButton] = {}', source)
        self.assertIn('btn = RoundedButton(', source)
        self.assertIn('image=self._nav_icon(page, False), compound="left"', source)
        self.assertIn('self.create_image(', source)
        self.assertNotIn('highlightthickness=2 if selected else 0', source)

    def test_companion_count_label_uses_the_regular_ui_font(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('use_numeric_font = bool(options.pop("numeric_font", True))', source)
        self.assertIn('if not use_numeric_font:', source)
        self.assertIn('font=self._ui_font(9), numeric_font=False', source)
        # Preserve the pre-existing number-font behavior for balance counters.
        ui_font = ("Faberge", 9, "normal")
        self.assertEqual(
            app.font_for_label_text(ui_font, "Lagu Sans", "Баланс: 12345"),
            ("Lagu Sans", 9, "normal"),
        )

    def test_mode_descriptions_wrap_to_the_actual_card_width(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn(
            'self._bind_responsive_wrap(\n                description_label, max_width=195, horizontal_inset=24)',
            source,
        )
        self.assertIn(
            'self._bind_responsive_wrap(\n                detail_hint, max_width=195, horizontal_inset=24)',
            source,
        )
        self.assertNotIn('wraplength=int(195 * scale), justify="center").pack(', source)

    def test_switches_follow_the_inactive_and_active_palette_with_shared_contours(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        switch = source.split('    def _make_switch(', 1)[1].split('    def _build_settings_page', 1)[0]
        self.assertIn('track_fill = p["accent"] if enabled else p["panel_alt"]', switch)
        self.assertIn('track_outline = p["selection_outline"] if enabled else p["outline"]', switch)
        self.assertGreaterEqual(switch.count('width=UI_OUTLINE_WIDTH'), 5)
        self.assertNotIn('1.3 * scale', switch)
        self.assertNotIn('1.0 * scale', switch)

    def test_target_status_is_wrapped_inside_its_own_frame(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('self.target_display_label = self._smart_label(', source)
        self.assertIn('wraplength=max(120, event.width - int(24 * scale))', source)
        self.assertNotIn('target_entry = tk.Entry(', source)

    def test_mode_detail_uses_readable_selected_foreground_and_dark_outline(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('outline=selection_outline if selected_mode else p["outline"]', source)
        self.assertIn('outline=selection_outline if selected else self.palette["outline"]', source)
        self.assertIn('child.configure(fg=self.palette["text"] if selected else original_fg)', source)
        self.assertIn('detail_fill = self.palette["accent"] if selected else self.palette["panel_alt"]', source)

    def test_smart_labels_offer_ctrl_c_and_context_menu_copy(self):
        from pathlib import Path
        source = Path(app.__file__).resolve().read_text(encoding="utf-8-sig")
        self.assertIn('label.bind("<Control-c>"', source)
        self.assertIn('label.bind("<Button-3>"', source)
        self.assertIn('self.root.bind_all("<Control-c>", self._copy_focused_text, add="+")', source)
        self.assertIn('label._companion_text_getter', source)

    def test_copy_label_uses_live_textvariable_value(self):
        class FakeApp:
            def __init__(self):
                self.root = SimpleNamespace(
                    clipboard_clear=Mock(),
                    clipboard_append=Mock(),
                    update_idletasks=Mock(),
                )
                self.dialogs = SimpleNamespace(showerror=Mock())

            def _copy_content_to_clipboard(self, content, *, error_title="Не удалось скопировать текст"):
                return app.CompanionApp._copy_content_to_clipboard(
                    self, content, error_title=error_title
                )

        class FakeVariable:
            def get(self):
                return "Точка и интервал не используются · курсор свободен"

        variable = FakeVariable()
        label = SimpleNamespace(
            _companion_text_getter=lambda: variable.get(),
            cget=lambda _key: "",
        )
        fake = FakeApp()
        result = app.CompanionApp._copy_label_widget(fake, label)
        self.assertEqual(result, "break")
        fake.root.clipboard_clear.assert_called_once_with()
        fake.root.clipboard_append.assert_called_once_with(
            "Точка и интервал не используются · курсор свободен"
        )
        fake.root.update_idletasks.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
