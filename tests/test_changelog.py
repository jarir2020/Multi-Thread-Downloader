"""Changelog dialog data: structure, ordering, i18n button, app wiring."""
import unittest

import mt
from mt import changelog, i18n


class TestChangelog(unittest.TestCase):
    def test_entries_non_empty(self):
        assert changelog.ENTRIES
        for v, items in changelog.ENTRIES:
            assert isinstance(v, str) and v
            self.assertTrue(items, f"version {v} has no items")
            for it in items:
                assert isinstance(it, str) and it.strip()

    def test_newest_first_and_unique(self):
        self.assertTrue(changelog.is_sorted_newest_first())
        vs = changelog.versions()
        self.assertEqual(len(vs), len(set(vs)))

    def test_latest_entry_matches_package_version(self):
        self.assertEqual(changelog.ENTRIES[0][0], mt.__version__)

    def test_first_release_present(self):
        self.assertIn("0.1.0", changelog.versions())

    def test_format_text_contains_every_version(self):
        text = changelog.format_text()
        assert text
        for v in changelog.versions():
            self.assertIn(f"=== {v} ===", text)

    def test_button_label_translatable(self):
        self.assertEqual(i18n.tr("Changelog"), "Changelog")
        for code in ("es", "fr", "de", "ar"):
            i18n.set_language(code, persist=False)
            translated = i18n.tr("Changelog")
            self.assertTrue(translated, code)
            self.assertNotEqual(translated, "Changelog", code)
        i18n.set_language("en", persist=False)

    def test_app_exposes_changelog_button(self):
        import mt.ui.app as app
        self.assertTrue(hasattr(app.App, "_changelog_window"))


if __name__ == "__main__":
    unittest.main()
