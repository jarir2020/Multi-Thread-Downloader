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

    def test_unknown_key_falls_back_to_source(self):
        i18n.set_language("de", persist=False)
        self.assertEqual(i18n.tr("This key is not translated"),
                         "This key is not translated")

    def test_language_persists(self):
        i18n.set_language("fr", persist=True)
        self.assertEqual(settings.get("language"), "fr")
        self.assertEqual(i18n.current(), "fr")

    def test_bad_code_falls_back_to_english(self):
        self.assertEqual(i18n.set_language("xx", persist=False), "en")

    def test_languages_lists_english_first(self):
        self.assertEqual(i18n.languages()[0], "en")
        self.assertGreater(len(i18n.languages()), 1)


if __name__ == "__main__":
    unittest.main()
