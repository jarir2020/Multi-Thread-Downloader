import unittest

from mt.engine import categories as cat


class TestCategorize(unittest.TestCase):
    def test_ext_map(self):
        self.assertEqual(cat.category_of("a.pdf"), cat.DOCUMENTS)
        self.assertEqual(cat.category_of("song.MP3"), cat.MUSIC)
        self.assertEqual(cat.category_of("movie.mkv"), cat.VIDEO)
        self.assertEqual(cat.category_of("photo.JPG"), cat.PICTURES)
        self.assertEqual(cat.category_of("archive.zip"), cat.DOCUMENTS)
        self.assertEqual(cat.category_of("noext"), cat.OTHER)

    def test_default_dirs_are_folders(self):
        for c in cat.CATEGORIES:
            self.assertIn(c, cat.default_dirs())

    def test_override_wins(self):
        d = cat.dir_for(cat.MUSIC, {cat.MUSIC: "/custom/music"})
        self.assertEqual(d, "/custom/music")

    def test_destination_for(self):
        self.assertEqual(
            cat.destination_for("x.mp4", {cat.VIDEO: "/vids"}), "/vids")
        # no override -> OS default for that category
        self.assertEqual(
            cat.destination_for("x.mp4"),
            cat.default_dirs()[cat.VIDEO])


if __name__ == "__main__":
    unittest.main()
