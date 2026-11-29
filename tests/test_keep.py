import os
import time
import unittest
from unittest import mock

import support
import xbmcaddon
import xbmcgui

from resources.lib import cache, kodi, plugin
from resources.lib.api import ApiError


class Kept(unittest.TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def rom(self, rid, keep=False, size=1000):
        directory = cache.rom_dir(rid)
        os.makedirs(directory, exist_ok=True)
        game = os.path.join(directory, 'game.d88')
        with open(game, 'wb') as f:
            f.write(b'x' * size)
        kodi.write_json(cache.marker_path(rid), {'rom_id': rid, 'files': [game]})
        cache.remember_launch(rid, game, keep)
        return directory

    def test_eviction_leaves_games_that_keep_progress_in_their_files(self):
        kept, plain = self.rom(1, keep=True), self.rom(2)
        xbmcaddon.SETTINGS['cache_limit_pct'] = '1'
        self.addCleanup(xbmcaddon.SETTINGS.pop, 'cache_limit_pct', None)
        with mock.patch('shutil.disk_usage', return_value=mock.Mock(free=0)):
            cache.evict()
        self.assertTrue(os.path.exists(kept))
        self.assertFalse(os.path.exists(plain))

    def test_keep_sticks(self):
        self.rom(3, keep=True)
        cache.remember_launch(3, os.path.join(cache.rom_dir(3), 'other.d88'))
        self.assertTrue(cache.is_kept(3))

    def test_clear_cache_asks_before_deleting_kept_games(self):
        kept, plain = self.rom(4, keep=True), self.rom(5)
        xbmcgui.ANSWERS['yesno'][:] = [True, False]       # clear: yes; kept games too: no
        plugin.run(['plugin://plugin.program.romm/', '1', '?action=clear_cache'])
        self.assertTrue(os.path.exists(kept))
        self.assertFalse(os.path.exists(plain))
        self.assertIn(('yesno', kodi.L(30642, 1)), xbmcgui.LOG)
        self.assertIn(('notify', kodi.L(30644)), xbmcgui.LOG)
        xbmcgui.ANSWERS['yesno'][:] = [True, True]
        plugin.run(['plugin://plugin.program.romm/', '1', '?action=clear_cache'])
        self.assertFalse(os.path.exists(kept))

    def test_remove_from_cache_asks_for_kept_games(self):
        kept = self.rom(6, keep=True)
        xbmcgui.ANSWERS['yesno'][:] = [False]
        plugin.run(['plugin://plugin.program.romm/', '1', '?action=remove_cache&rom_id=6'])
        self.assertTrue(os.path.exists(kept))
        xbmcgui.ANSWERS['yesno'][:] = [True]
        plugin.run(['plugin://plugin.program.romm/', '1', '?action=remove_cache&rom_id=6'])
        self.assertFalse(os.path.exists(kept))

    def test_plain_game_removed_without_asking(self):
        plain = self.rom(7)
        xbmcgui.ANSWERS['yesno'][:] = []
        plugin.run(['plugin://plugin.program.romm/', '1', '?action=remove_cache&rom_id=7'])
        self.assertFalse(os.path.exists(plain))



class KeepsProgress(unittest.TestCase):
    def test_disk_image_kept_archive_and_cd_not(self):
        self.assertTrue(cache.keeps_progress('/c/1/Game.adf', ['game.libretro.uae']))
        self.assertTrue(cache.keeps_progress('/c/1/Game.m3u', ['game.libretro.uae']))
        self.assertFalse(cache.keeps_progress('/c/1/Game.zip', ['game.libretro.uae']))
        self.assertFalse(cache.keeps_progress('/c/1/Game.cue', ['game.libretro.uae']))
        self.assertFalse(cache.keeps_progress('/c/1/Game.sfc', ['game.libretro.mesen-s']))
        self.assertTrue(cache.keeps_progress('/c/1/Game.d88', ['game.libretro.mesen-s', 'game.libretro.px68k']))

    def test_launch_records_keep_for_the_pinned_core_only(self):
        from resources.lib import launch
        directory = cache.rom_dir(41)
        os.makedirs(directory, exist_ok=True)
        game = os.path.join(directory, 'Game.a52')
        open(game, 'wb').close()
        kodi.write_json(cache.marker_path(41), {'rom_id': 41, 'files': [game]})
        self.addCleanup(cache.remove, 41)
        launch.remember(41, game, 'game.libretro.a5200', ['game.libretro.a5200', 'game.libretro.atari800'])
        self.assertFalse(cache.is_kept(41))
        launch.remember(41, game, None, ['game.libretro.a5200', 'game.libretro.atari800'])
        self.assertTrue(cache.is_kept(41))
        self.assertEqual(cache.marker(41)['launch'], game)


class NeverLaunched(unittest.TestCase):
    def marker(self, rid, slug, name):
        directory = cache.rom_dir(rid)
        os.makedirs(directory, exist_ok=True)
        game = os.path.join(directory, name)
        open(game, 'wb').close()
        kodi.write_json(cache.marker_path(rid), {'rom_id': rid, 'files': [game], 'platform_slug': slug})
        self.addCleanup(cache.remove, rid)

    def test_judged_by_the_platforms_cores(self):
        self.marker(51, 'amiga', 'Game.adf')
        self.marker(52, 'amiga', 'Game.zip')
        self.marker(53, 'snes', 'Game.sfc')
        self.assertEqual([cache.is_kept(r) for r in (51, 52, 53)], [True, False, False])


class Redownload(unittest.TestCase):
    class Client:
        def __init__(self):
            self.fetched = []

        def rom_file_url(self, f):
            return f['file_name']

        def download(self, url, dest, size=None, progress=None):
            self.fetched.append(url)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as f:
                f.write(b'S' * (size or 1))

    def test_kept_game_keeps_its_files_and_marks(self):
        rid = 61
        self.addCleanup(cache.remove, rid)
        rom = {'id': rid, 'fs_name': 'game', 'fs_name_no_ext': 'game', 'has_multiple_files': True,
               'full_path': 'r/game', 'platform_slug': 'amiga',
               'files': [{'file_name': 'a.adf', 'full_path': 'r/game/a.adf', 'file_size_bytes': 10},
                         {'file_name': 'b.adf', 'full_path': 'r/game/b.adf', 'file_size_bytes': 10}]}
        client = self.Client()
        cache.ensure_rom(rom, client)
        a = os.path.join(cache.rom_dir(rid), 'game', 'a.adf')
        cache.remember_launch(rid, a, True, 'game.libretro.uae')
        with open(a, 'wb') as f:
            f.write(b'PROGRESS-LEVEL-9')                 # the core wrote into its disk
        os.remove(os.path.join(cache.rom_dir(rid), 'game', 'b.adf'))
        client.fetched.clear()
        cache.ensure_rom(rom, client)
        self.assertEqual(client.fetched, ['b.adf'])
        with open(a, 'rb') as f:
            self.assertEqual(f.read(), b'PROGRESS-LEVEL-9')
        m = cache.marker(rid)
        self.assertEqual((m['keep'], m['launch'], m['core']), (True, a, 'game.libretro.uae'))


class OverLimit(unittest.TestCase):
    def test_says_so_when_kept_games_hold_the_cache_over(self):
        directory = cache.rom_dir(71)
        os.makedirs(directory, exist_ok=True)
        game = os.path.join(directory, 'Game.adf')
        with open(game, 'wb') as f:
            f.write(b'x' * 1000)
        kodi.write_json(cache.marker_path(71), {'rom_id': 71, 'files': [game]})
        cache.remember_launch(71, game, True)
        self.addCleanup(cache.remove, 71)
        xbmcaddon.SETTINGS['cache_limit_pct'] = '1'
        self.addCleanup(xbmcaddon.SETTINGS.pop, 'cache_limit_pct', None)
        del xbmcgui.LOG[:]
        with mock.patch('shutil.disk_usage', return_value=mock.Mock(free=0)):
            cache.evict()
        self.assertTrue(os.path.exists(game))
        self.assertIn(('notify', kodi.L(30643)), xbmcgui.LOG)


class Room(unittest.TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        xbmcaddon.SETTINGS['cache_limit_pct'] = '50'
        self.addCleanup(xbmcaddon.SETTINGS.pop, 'cache_limit_pct', None)

    def game(self, rid, age):
        directory = cache.rom_dir(rid)
        os.makedirs(directory, exist_ok=True)
        game = os.path.join(directory, 'game.sfc')
        with open(game, 'wb') as f:
            f.write(b'x' * 1000)
        kodi.write_json(cache.marker_path(rid), {'rom_id': rid, 'files': [game]})
        os.utime(cache.marker_path(rid), (age, age))
        return directory

    def test_room_made_for_the_next_download(self):
        old, recent = self.game(1, 100), self.game(2, 200)
        with mock.patch('shutil.disk_usage', return_value=mock.Mock(free=2000)):
            cache.make_room(3, 1000)                    # limit 2000: the oldest goes
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(recent))

    def test_download_that_cannot_fit_is_refused(self):
        with mock.patch('shutil.disk_usage', return_value=mock.Mock(free=10)):
            with self.assertRaises(ApiError) as e:
                cache.make_room(3, 1 << 30, 'Big Game')
        self.assertIn('Big Game', str(e.exception))

    def test_abandoned_download_goes_after_a_day(self):
        stale, fresh = cache.rom_dir(8), cache.rom_dir(9)
        for directory in (stale, fresh):
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, 'game.iso.part'), 'wb') as f:
                f.write(b'x')
        day_ago = time.time() - cache.ABANDONED_AFTER - 60
        for path in (stale, os.path.join(stale, 'game.iso.part')):
            os.utime(path, (day_ago, day_ago))
        cache.drop_abandoned()
        self.assertFalse(os.path.exists(stale))
        self.assertTrue(os.path.exists(fresh))      # may still be downloading


if __name__ == '__main__':
    unittest.main()
