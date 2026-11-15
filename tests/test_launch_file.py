import os
import unittest

import support

from resources.lib import cache


class LaunchFile(unittest.TestCase):
    def setUp(self):
        self.dir = support.scratch('launch')

    def files(self, *names):
        out = []
        for name in names:
            path = os.path.join(self.dir, *name.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(b'x')
            out.append(path)
        return out

    def test_discs_get_a_playlist(self):
        files = self.files('Game (Disc 1).chd', 'Game (Disc 2).chd')
        path = cache.pick_launch_file(files, {'chd', 'cue', 'm3u'})
        self.assertEqual(os.path.basename(path), 'Game.m3u')
        with open(path) as f:
            self.assertEqual(f.read(), 'Game (Disc 1).chd\nGame (Disc 2).chd\n')

    def test_no_playlist_for_cores_without_one(self):
        files = self.files('Game (Disc 1).chd', 'Game (Disc 2).chd')
        path = cache.pick_launch_file(files, {'chd', 'cso', 'iso', 'pbp'})
        self.assertEqual(os.path.basename(path), 'Game (Disc 1).chd')
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'Game.m3u')))

    def test_shipped_playlist_skipped_for_cores_without_one(self):
        files = self.files('Game.m3u', 'Game.cue', 'Game.bin')
        self.assertEqual(os.path.basename(cache.pick_launch_file(files, {'bin', 'cue'})), 'Game.cue')


if __name__ == '__main__':
    unittest.main()
