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

    # --- save-folder profiles (a per-profile base dir) ---

    def test_base_subfolders_by_label(self):
        self.assertEqual(cat.dir_for(cat.MUSIC, base="/p"), "/p/Music")
        self.assertEqual(cat.dir_for(cat.VIDEO, base="/p"), "/p/Video")
        self.assertEqual(cat.dir_for(cat.DOCUMENTS, base="/p"),
                         "/p/Documents")
        self.assertEqual(cat.dir_for(cat.PICTURES, base="/p"), "/p/Pictures")

    def test_other_is_the_base_itself(self):
        self.assertEqual(cat.dir_for(cat.OTHER, base="/p"), "/p")

    def test_base_beats_overrides(self):
        # when a profile base is set, per-category overrides are ignored
        self.assertEqual(cat.dir_for(cat.MUSIC, {cat.MUSIC: "/x"}, base="/p"),
                         "/p/Music")

    def test_destination_for_with_base(self):
        self.assertEqual(cat.destination_for("song.mp3", base="/p"), "/p/Music")
        self.assertEqual(cat.destination_for("notes.txt", base="/p"),
                         "/p/Documents")
        # an unrecognised extension -> OTHER -> the profile base dir
        self.assertEqual(cat.destination_for("weird.xyz", base="/p"), "/p")


if __name__ == "__main__":
    unittest.main()
