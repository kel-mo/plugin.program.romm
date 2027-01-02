import unittest
from unittest import mock

import support

from resources.lib import cache, kodi, launch

GAME = {'id': 7, 'name': 'Game', 'platform_slug': 'dc', 'platform_id': 1, 'fs_name': 'Game.7z', 'fs_size_bytes': 9}


class Needed(unittest.TestCase):
    def setUp(self):
        support.scratch('cache')

    def test_only_for_a_7z_the_cores_cannot_read(self):
        self.assertTrue(cache.needs_archive_addon(GAME, {'chd', 'cue'}))
        self.assertFalse(cache.needs_archive_addon(GAME, {'7z', 'zip'}))
        for name in ('Game.zip', 'Game.chd', None):
            self.assertFalse(cache.needs_archive_addon(dict(GAME, fs_name=name), {'chd'}))

    def test_a_folder_counts_by_its_only_file(self):
        folder = dict(GAME, fs_name='Game', has_nested_single_file=True, files=[{'file_name': 'Game.7z'}])
        self.assertTrue(cache.needs_archive_addon(folder, {'chd'}))
        folder['files'].append({'file_name': 'Disc 2.7z'})
        self.assertFalse(cache.needs_archive_addon(folder, {'chd'}))

    def test_not_once_unpacked_unless_the_game_changed(self):
        kodi.ensure_dir(cache.rom_dir(7))
        kodi.write_json(cache.marker_path(7), {'rom_id': 7, 'fs_name': 'Game.7z', 'size': 9, 'files': ['/x/Game/Game.cue']})
        self.assertFalse(cache.needs_archive_addon(GAME, {'cue'}))
        self.assertTrue(cache.needs_archive_addon(dict(GAME, fs_size_bytes=10), {'cue'}))


class Offered(unittest.TestCase):
    def setUp(self):
        support.scratch('cache')
        self.enabled = None                              # not installed
        self.accept = True
        self.builtins = []
        self.told = []
        self.prepare = mock.Mock(return_value=(None, None))
        client = mock.Mock()
        client.rom.return_value = GAME
        for target, name, fake in ((launch.kodi, 'jsonrpc', self.rpc), (launch.xbmc, 'executebuiltin', self.builtin),
                                   (launch.xbmcgui.Dialog, 'ok', lambda _self, h, m: self.told.append(h)),
                                   (launch, 'prepare', self.prepare), (launch, 'RommClient', lambda: client),
                                   (launch, 'ask_sync', lambda: None),
                                   (launch.auth, 'check_paired_server', lambda c: None),
                                   (launch.cores, 'candidates', lambda *a: ['game.libretro.flycast'])):
            patcher = mock.patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def rpc(self, method, **params):
        return None if self.enabled is None else {'addon': {'enabled': self.enabled}}

    def builtin(self, command, wait=False):
        self.builtins.append(command)
        if self.accept:
            self.enabled = True

    def test_installed_first_then_downloaded(self):
        for start in (launch.download_only, lambda rom_id: launch.resolve(1, rom_id)):
            self.enabled, self.builtins[:] = None, []
            self.prepare.reset_mock()
            start(7)
            self.assertEqual(self.builtins, ['InstallAddon(vfs.libarchive)'])
            self.assertTrue(self.prepare.called)
        self.assertEqual(self.told, [])

    def test_enabled_when_it_is_only_disabled(self):
        self.enabled = False
        launch.download_only(7)
        self.assertEqual(self.builtins, ['EnableAddon(vfs.libarchive)'])
        self.assertTrue(self.prepare.called)

    def test_no_means_no_download_and_a_reason(self):
        self.accept = False
        for start in (launch.download_only, lambda rom_id: launch.resolve(1, rom_id)):
            start(7)
        self.assertFalse(self.prepare.called)
        self.assertEqual(self.told, ['Game', 'Game'])

    def test_nothing_asked_when_it_is_there(self):
        self.enabled = True
        launch.download_only(7)
        self.assertEqual(self.builtins, [])
        self.assertTrue(self.prepare.called)


if __name__ == '__main__':
    unittest.main()
