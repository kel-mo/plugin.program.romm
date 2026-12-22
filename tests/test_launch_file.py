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

    def test_naomi_gdrom_set_launches_its_zip(self):
        files = self.files('ikaruga/ikaruga.zip', 'ikaruga/ikaruga/gdl-0010.chd')
        path = cache.pick_launch_file(files, {'7z', 'bin', 'dat', 'lst', 'zip'})
        self.assertEqual(os.path.basename(path), 'ikaruga.zip')

    def test_naomi_lst_set_launches_its_lst(self):
        files = self.files('game/game.lst', 'game/ic1.bin', 'game/ic2.bin')
        path = cache.pick_launch_file(files, {'7z', 'bin', 'dat', 'lst', 'zip'})
        self.assertEqual(os.path.basename(path), 'game.lst')

    def test_vita_game_folder_launches_its_eboot(self):
        files = self.files('Game/data/a.bin', 'Game/eboot.bin', 'Game/sce_sys/package/work.bin', 'Game/update.pkg')
        path = cache.pick_launch_file(files, {'bin', 'pkg', 'vpk', 'zip'})
        self.assertEqual(os.path.basename(path), 'eboot.bin')

    def test_vita_package_launches_before_its_license_and_dlc(self):
        for name, size in (('work.bin', 512), ('work.bin', 1024), ('6488b73b912a753a492e2714e9b38bc7.bin', 512)):
            with self.subTest(name, size=size):
                files = self.files('game/dlc/a.pkg', 'game/game.pkg', 'game/' + name)
                with open(files[2], 'wb') as f:
                    f.write(b'x' * size)
                path = cache.pick_launch_file(files, {'bin', 'pkg', 'vpk', 'zip'})
                self.assertEqual(os.path.basename(path), 'game.pkg')

    def test_ps3_disc_folder_launches_its_eboot(self):
        files = self.files('PS3_DISC.SFB', 'PS3_GAME/PKGDIR/a.pkg', 'PS3_GAME/USRDIR/DATA/a.bin',
                           'PS3_GAME/USRDIR/EBOOT.BIN')
        path = cache.pick_launch_file(files, {'bin', 'elf', 'iso', 'pkg', 'self', 'sfb', 'sfo'})
        self.assertEqual(os.path.basename(path), 'EBOOT.BIN')


if __name__ == '__main__':
    unittest.main()
