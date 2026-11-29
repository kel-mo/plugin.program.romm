import os
import unittest
from unittest import mock

import support
import xbmcaddon

from resources.lib import cache, cores, kodi, launch, saves
from resources.lib.api import ApiError

EXTS = {'cap32': {'dsk', 'sna', 'tap'}, 'crocods': {'dsk', 'kcr', 'sna'},
        'beetle-saturn': {'chd', 'cue', 'm3u'}, 'yabasanshiro': {'chd', 'cue', 'iso'}}


class Choose(unittest.TestCase):
    def setUp(self):
        self.dir = support.scratch('choose')
        for target, value in ((cores, 'core_extensions'), (cores, 'core_label')):
            patcher = mock.patch.object(target, value, side_effect=EXTS.get if value == 'core_extensions' else str)
            patcher.start()
            self.addCleanup(patcher.stop)

    def files(self, *names):
        out = []
        for name in names:
            path = os.path.join(self.dir, name)
            with open(path, 'wb') as f:
                f.write(b'x')
            out.append(path)
        return out

    def test_first_core_that_cannot_open_the_file_is_passed_over(self):
        files = self.files('Game.kcr')
        core, path = launch.choose(files, ['cap32', 'crocods'], {'dsk', 'kcr', 'sna', 'tap'}, True)
        self.assertEqual((core, os.path.basename(path)), ('crocods', 'Game.kcr'))

    def test_users_choice_is_kept_when_it_can_open_the_file(self):
        files = self.files('Game.dsk')
        core, _path = launch.choose(files, ['crocods', 'cap32'], {'dsk', 'kcr'}, True, choice='crocods')
        self.assertEqual(core, 'crocods')

    def test_users_choice_that_cannot_open_the_file_says_so(self):
        files = self.files('Game.kcr')
        with self.assertRaises(ApiError) as e:
            launch.choose(files, ['cap32', 'crocods'], {'dsk', 'kcr'}, True, choice='cap32')
        self.assertEqual(str(e.exception), kodi.L(30640, 'cap32', 'KCR'))

    def test_playlist_only_for_a_core_that_reads_one(self):
        discs = self.files('Game (Disc 1).cue', 'Game (Disc 2).cue')
        core, path = launch.choose(discs, ['yabasanshiro', 'beetle-saturn'], {'chd', 'cue', 'iso', 'm3u'}, True)
        self.assertEqual((core, os.path.basename(path)), ('yabasanshiro', 'Game (Disc 1).cue'))
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'Game.m3u')))
        core, path = launch.choose(discs, ['beetle-saturn', 'yabasanshiro'], {'chd', 'cue', 'iso', 'm3u'}, True)
        self.assertEqual((core, os.path.basename(path)), ('beetle-saturn', 'Game.m3u'))

    def test_unpinned_keeps_the_platform_rules(self):
        files = self.files('Game.kcr')
        self.assertEqual(launch.choose(files, ['cap32', 'crocods'], {'dsk', 'kcr'}, False)[0], None)

    def test_unreadable_core_falls_back_to_the_platform(self):
        files = self.files('Game.dsk')
        with mock.patch.object(cores, 'core_extensions', return_value=None):
            self.assertEqual(launch.choose(files, ['cap32'], {'dsk'}, True)[0], 'cap32')

    def test_naomi_gdrom_set_starts_its_zip_with_flycasts_own_list(self):
        os.makedirs(os.path.join(self.dir, 'ikaruga', 'ikaruga'), exist_ok=True)
        files = self.files('ikaruga/ikaruga.zip', 'ikaruga/ikaruga/gdl-0010.chd')
        flycast = {'chd', 'cdi', 'elf', 'cue', 'gdi', 'lst', 'bin', 'dat', 'zip', '7z', 'm3u'}
        with mock.patch.object(cores, 'core_extensions', return_value=flycast):
            core, path = launch.choose(files, ['flycast'], {'7z', 'bin', 'dat', 'lst', 'zip'}, True)
        self.assertEqual((core, os.path.basename(path)), ('flycast', 'ikaruga.zip'))

    def test_mame_chd_game_starts_its_zip(self):
        os.makedirs(os.path.join(self.dir, 'kinst', 'kinst'), exist_ok=True)
        files = self.files('kinst/kinst.zip', 'kinst/kinst/kinst.chd')
        with mock.patch.object(cores, 'core_extensions', return_value={'zip', 'chd', '7z'}):
            core, path = launch.choose(files, ['mame2010'], cores.extensions('arcade'), True)
        self.assertEqual((core, os.path.basename(path)), ('mame2010', 'kinst.zip'))

    def test_scummvm_game_without_a_hook_pins_the_core_on_its_data(self):
        files = self.files('readme.txt', 'sky.dnr', 'sky.dsk')
        with open(files[2], 'wb') as f:
            f.write(b'x' * 64)
        core, path = launch.choose(files, ['scummvm'], {'scummvm'}, False, autodetect=True)
        self.assertEqual((core, os.path.basename(path)), ('scummvm', 'sky.dsk'))

    def test_scummvm_hook_is_preferred(self):
        files = self.files('sky.dsk', 'sky.scummvm')
        core, path = launch.choose(files, ['scummvm'], {'scummvm'}, False, autodetect=True)
        self.assertEqual((core, os.path.basename(path)), ('scummvm', 'sky.scummvm'))

    def test_core_sharing_no_type_with_the_platform_is_passed_over(self):
        files = self.files('Game.dsk')
        with mock.patch.object(cores, 'core_extensions', side_effect={'a': {'xyz'}, 'b': {'dsk'}}.get):
            self.assertEqual(launch.choose(files, ['a', 'b'], {'dsk'}, True)[0], 'b')

    def test_pin_rule(self):
        xbmcaddon.SETTINGS['pin_core'] = 'false'
        self.addCleanup(xbmcaddon.SETTINGS.pop, 'pin_core', None)
        self.assertFalse(launch.pin_wanted(True, ['a', 'b'], None))
        self.assertTrue(launch.pin_wanted(True, ['a', 'b'], 'a'))      # the user's own choice pins
        self.assertFalse(launch.pin_wanted(False, ['a', 'b'], 'a'))    # download only
        xbmcaddon.SETTINGS['pin_core'] = 'true'
        self.assertTrue(launch.pin_wanted(True, ['a'], None))
        self.assertFalse(launch.pin_wanted(True, [], None))


class CoreExtensions(unittest.TestCase):
    def test_read_from_the_installed_addon_xml(self):
        path = support.scratch('core-addon')
        with open(os.path.join(path, 'addon.xml'), 'w') as f:
            f.write('<addon id="game.libretro.x"><extension point="kodi.gameclient" library_linux="x.so">'
                    '<extensions>KCR|dsk|/|sna</extensions></extension></addon>')
        cores._core_exts.pop('game.libretro.x', None)
        with mock.patch.object(kodi, 'jsonrpc', return_value={'addon': {'path': path}}):
            self.assertEqual(cores.core_extensions('game.libretro.x'), {'kcr', 'dsk', 'sna'})
        cores._core_exts.pop('game.libretro.y', None)
        with mock.patch.object(kodi, 'jsonrpc', return_value=None):
            self.assertIsNone(cores.core_extensions('game.libretro.y'))

    def test_wildcard_means_any(self):
        path = support.scratch('core-addon-any')
        with open(os.path.join(path, 'addon.xml'), 'w') as f:
            f.write('<addon id="game.libretro.z"><extension point="kodi.gameclient">'
                    '<extensions>*</extensions></extension></addon>')
        cores._core_exts.pop('game.libretro.z', None)
        with mock.patch.object(kodi, 'jsonrpc', return_value={'addon': {'path': path}}):
            self.assertIsNone(cores.core_extensions('game.libretro.z'))


class RememberedLaunch(unittest.TestCase):
    def test_save_sync_uses_the_launched_file(self):
        rid = 424242
        directory = cache.rom_dir(rid)
        os.makedirs(directory, exist_ok=True)
        discs = []
        for name in ('Game (Disc 1).cue', 'Game (Disc 2).cue'):
            discs.append(os.path.join(directory, name))
            with open(discs[-1], 'wb') as f:
                f.write(b'x')
        kodi.write_json(cache.marker_path(rid), {'rom_id': rid, 'files': discs, 'platform_slug': 'saturn'})
        cache.remember_launch(rid, discs[0], core='game.libretro.yabause')
        self.assertEqual(saves.launch_file({'id': rid, 'platform_slug': 'saturn'}), discs[0])
        self.assertEqual(saves.launched_first(rid, ['game.libretro.beetle-saturn', 'game.libretro.yabause']),
                         ['game.libretro.yabause', 'game.libretro.beetle-saturn'])
        self.assertEqual(saves.launched_first(rid, ['game.libretro.beetle-saturn']), ['game.libretro.beetle-saturn'])
        self.addCleanup(cache.remove, rid)


if __name__ == '__main__':
    unittest.main()
