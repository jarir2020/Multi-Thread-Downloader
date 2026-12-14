"""i18n: identity for English, translation lookup, and persistence."""
import os
import tempfile
import unittest
from unittest import mock

from mt import i18n
from mt.engine import settings


class TestI18n(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self._p = mock.patch.dict(os.environ, {"MTD_DATA_DIR": self.d})
        self._p.start()

    def tearDown(self):
        i18n.set_language("en", persist=False)
        self._p.stop()

    def test_english_is_identity(self):
        i18n.set_language("en", persist=False)
        self.assertEqual(i18n.tr("Pause All"), "Pause All")
        self.assertEqual(i18n.tr("unknown string"), "unknown string")

    def test_translation_lookup(self):
        i18n.set_language("es", persist=False)
        self.assertEqual(i18n.tr("Pause All"), "Pausar todo")
        i18n.set_language("fr", persist=False)
        self.assertEqual(i18n.tr("Settings"), "Réglages")
        i18n.set_language("ar", persist=False)
        self.assertEqual(i18n.tr("Delete"), "حذف")

    def test_bangla_translation(self):
        i18n.set_language("bn", persist=False)
        self.assertEqual(i18n.current(), "bn")
        self.assertEqual(i18n.tr("Add URLs"), "ইউআরএল যোগ করুন")
        self.assertEqual(i18n.tr("Grab site"), "সাইট গ্র্যাব করুন")
        self.assertEqual(i18n.tr("Grab media stream"),
                         "মিডিয়া স্ট্রিম গ্র্যাব করুন")
        # an untranslated key still falls back to its source under bn
        self.assertEqual(i18n.tr("This key is not translated"),
                         "This key is not translated")

    def test_unknown_key_falls_back_to_source(self):
        i18n.set_language("de", persist=False)
        self.assertEqual(i18n.tr("This key is not translated"),
                         "This key is not translated")

    def test_language_persists(self):
        i18n.set_language("fr", persist=True)
        self.assertEqual(settings.get("language"), "fr")
        self.assertEqual(i18n.current(), "fr")

    def test_bad_code_falls_back_to_auto(self):
        self.assertEqual(i18n.set_language("xx", persist=False), "auto")

    def test_languages_lists_auto_then_english(self):
        self.assertEqual(i18n.languages()[:2], ["auto", "en"])
        self.assertGreater(len(i18n.languages()), 2)

    # --- locale auto-detect ---

    def test_auto_detects_from_lang(self):
        i18n.set_language("auto", persist=False)
        with mock.patch.dict(os.environ, {"LANG": "fr_FR.UTF-8"}):
            self.assertEqual(i18n._detect(), "fr")
            self.assertEqual(i18n.current(), "fr")
            self.assertEqual(i18n.tr("Settings"), "Réglages")

    def test_lc_all_takes_precedence(self):
        with mock.patch.dict(os.environ, {"LC_ALL": "de", "LANG": "fr_FR.UTF-8"}):
            self.assertEqual(i18n._detect(), "de")

    def test_unsupported_locale_falls_back_to_english(self):
        with mock.patch.dict(os.environ, {"LANG": "pt_BR.UTF-8"}):
            self.assertEqual(i18n._detect(), "en")

    def test_explicit_language_wins_over_locale(self):
        with mock.patch.dict(os.environ, {"LANG": "fr_FR.UTF-8"}):
            i18n.set_language("de", persist=False)
            self.assertEqual(i18n.current(), "de")
            i18n.set_language("auto", persist=False)
            self.assertEqual(i18n.current(), "fr")

    def test_language_list_contains_auto(self):
        self.assertIn("auto", i18n.languages())

    def test_bangla_is_offerered(self):
        self.assertIn("bn", i18n.languages())
        self.assertEqual(i18n.native_names().get("bn"), "বাংলা")


if __name__ == "__main__":
    unittest.main()
