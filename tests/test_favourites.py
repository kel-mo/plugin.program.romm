import os
import unittest
from unittest import mock

import support
import xbmcaddon
import xbmcgui

from resources.lib import cache, favourites, kodi, launch, plugin
from resources.lib.api import ApiError, AuthError

CORES = {'game.libretro.snes9x'}


def game(rid, size=1000, platform='snes', ext='sfc'):
    return {'id': rid, 'name': 'Game {}'.format(rid), 'platform_slug': platform, 'platform_id': 1,
            'fs_name': '{}.{}'.format(rid, ext), 'fs_size_bytes': size}


def store(rom, keep=False, size=None):
    path = os.path.join(kodi.ensure_dir(cache.rom_dir(rom['id'])), rom['fs_name'])
    with open(path, 'wb') as f:
        f.write(b'x' * (size or rom['fs_size_bytes']))
    kodi.write_json(cache.marker_path(rom['id']), {'rom_id': rom['id'], 'fs_name': rom['fs_name'],
                                                   'size': rom['fs_size_bytes'], 'files': [path]})
    cache.remember_launch(rom['id'], path, keep)


class Case(unittest.TestCase):
    def setUp(self):
        cache.clear()
        cache.remember_favourites([])
        self.addCleanup(cache.remember_favourites, [])
        self.addCleanup(cache.clear)
        self.addCleanup(xbmcaddon.SETTINGS.pop, 'cache_limit_pct', None)
        xbmcgui.LOG.clear()

    def patch(self, target, name, fake):
        patcher = mock.patch.object(target, name, fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def disk(self, free, pct=100):
        xbmcaddon.SETTINGS['cache_limit_pct'] = str(pct)
        self.patch(cache.shutil, 'disk_usage', lambda _path: mock.Mock(free=free))


class Room(Case):
    def test_favourites_are_removed_last(self):
        for rid in (1, 2, 3):
            store(game(rid))
            os.utime(cache.marker_path(rid), (rid, rid))
        cache.remember_favourites([1])
        total = cache.dir_size(cache.root())
        self.disk(0)
        cache.evict(need=1)
        self.assertEqual(cache.cached_ids(), {1, 3})
        cache.evict(need=total)
        self.assertEqual(cache.cached_ids(), set())

    def test_spare_counts_what_may_be_removed(self):
        store(game(1))
        store(game(2), keep=True)
        store(game(3))
        cache.remember_favourites([1])
        self.disk(500)
        self.assertEqual(cache.spare(), 500 + cache.dir_size(cache.rom_dir(3)))
        xbmcaddon.SETTINGS['cache_limit_pct'] = '0'      # no limit: nothing is removed
        self.assertEqual(cache.spare(), 450)

    def test_current_until_the_server_copy_changes(self):
        rom = game(1)
        self.assertFalse(cache.is_current(rom))
        store(rom)
        self.assertTrue(cache.is_current(rom))
        self.assertFalse(cache.is_current(dict(rom, fs_size_bytes=5)))
        os.remove(os.path.join(cache.rom_dir(1), '1.sfc'))
        self.assertFalse(cache.is_current(rom))


class Download(Case):
    def setUp(self):
        super().setUp()
        self.disk(1 << 30)
        self.roms = [game(1, 3000), game(2, 1000), game(3, 2000)]
        self.client = mock.Mock()
        self.client.roms.side_effect = lambda offset, limit, favorite: (self.roms[offset:offset + 2], len(self.roms))
        self.client.favourites.side_effect = lambda: {'rom_ids': [r['id'] for r in self.roms]}
        self.client.rom.side_effect = lambda rid: next(r for r in self.roms if r['id'] == rid)
        self.broken = {}
        self.order = []
        self.told = []
        self.patch(launch, 'prepare', self.prepare)
        self.patch(launch, 'ask_sync', lambda: None)
        self.patch(favourites.cores, 'installed_clients', lambda: CORES)
        self.patch(favourites.cores, 'available_clients', dict)
        self.patch(xbmcgui.Dialog, 'ok', lambda _self, h, m: self.told.append(m))
        xbmcgui.ANSWERS['yesno'][:] = [True]
        self.addCleanup(xbmcgui.ANSWERS['yesno'].clear)
        self.addCleanup(xbmcgui.Window.PROPS.clear)

    def prepare(self, rom, client, progress, want_play=True):
        self.assertFalse(want_play)
        self.order.append(rom['id'])
        if rom['id'] in self.broken:
            raise self.broken[rom['id']]
        store(rom)

    def asked(self):
        return [m for kind, m, *_ in xbmcgui.LOG if kind == 'yesno']

    def failed(self, done, count, names):
        return '{}. {}'.format(kodi.L(30652, names), kodi.L(30651, done, count))

    def notified(self):
        return [m for kind, m, *_ in xbmcgui.LOG if kind == 'notify']

    def test_downloads_what_is_missing_smallest_first(self):
        store(self.roms[1])
        favourites.download(self.client)
        self.assertEqual(self.asked(), [kodi.L(30648, 2, '4.9 KB')])
        self.assertEqual(self.order, [3, 1])
        self.assertEqual(self.notified(), [kodi.L(30651, 2, 2)])
        self.assertEqual(cache.favourites(), {1, 2, 3})
        favourites.download(self.client)
        self.assertEqual(self.notified()[-1], kodi.L(30647))
        self.assertEqual(len(self.asked()), 1)

    def test_a_second_press_before_the_question_starts_nothing(self):
        xbmcgui.ANSWERS['yesno'][:] = [False, True]
        listing = self.client.roms.side_effect

        def roms(**params):
            if not self.asked():
                favourites.download(self.client)         # pressed again while the list loads
            return listing(**params)
        self.client.roms.side_effect = roms
        favourites.download(self.client)
        self.assertEqual(self.asked()[0], kodi.L(30655))
        self.assertEqual(self.order, [2, 3, 1])

    def test_stopped_before_the_question_asks_nothing_more(self):
        listing = self.client.roms.side_effect

        def roms(**params):
            kodi.set_state(favourites.RUNNING)           # the second press said Yes to stop
            return listing(**params)
        self.client.roms.side_effect = roms
        favourites.download(self.client)
        self.assertEqual((self.asked(), self.order), ([], []))

    def test_an_old_run_leaves_a_newer_one_alone(self):
        self.patch(favourites, '_run', lambda client, token: kodi.set_state(favourites.RUNNING, 'newer'))
        favourites.download(self.client)
        self.assertEqual(kodi.state(favourites.RUNNING), 'newer')

    def test_no_means_no(self):
        xbmcgui.ANSWERS['yesno'][:] = [False]
        favourites.download(self.client)
        self.assertEqual(self.order, [])
        self.assertFalse(kodi.state(favourites.RUNNING))

    def test_only_those_that_fit(self):
        self.disk(3500)
        favourites.download(self.client)
        self.assertEqual(self.asked(), [kodi.L(30649, 3, '5.9 KB', 2)])
        self.assertEqual(self.order, [2, 3])

    def test_no_room_at_all(self):
        self.disk(10)
        favourites.download(self.client)
        self.assertEqual((self.asked(), self.order), ([], []))
        self.assertEqual(self.told, [kodi.L(30650, 3, '5.9 KB', '10 B')])

    def test_stops_when_unpacked_games_took_the_room(self):
        spare = iter([1 << 20, 1 << 20, 0, 0])
        self.patch(cache, 'spare', lambda: next(spare))
        favourites.download(self.client)
        self.assertEqual(self.order, [2])
        self.assertEqual(self.notified(), [self.failed(1, 3, 'Game 3, Game 1')])

    def test_one_failure_does_not_stop_the_rest(self):
        self.broken[3] = ApiError('broken')
        favourites.download(self.client)
        self.assertEqual(self.order, [2, 3, 1])
        self.assertEqual(self.notified(), [self.failed(2, 3, 'Game 3')])
        self.assertFalse(kodi.state(favourites.RUNNING) or kodi.state(launch.FETCHING))

    def test_stop_ends_it(self):
        self.broken[3] = ApiError('cancelled')
        self.patch(favourites, '_wait', lambda progress: self.order != [2, 3])
        favourites.download(self.client)
        self.assertEqual(self.order, [2, 3])
        self.assertEqual(self.notified(), [kodi.L(30651, 1, 3)])

    def test_goes_on_with_the_same_game_after_a_pause(self):
        self.broken[3] = ApiError('cancelled')
        self.patch(favourites, '_wait', lambda progress: self.order != [2, 3] or self.broken.clear() is None)
        favourites.download(self.client)
        self.assertEqual(self.order, [2, 3, 3, 1])
        self.assertEqual(self.notified(), [kodi.L(30651, 3, 3)])

    def test_a_refused_login_stops(self):
        self.broken[2] = AuthError('pair again')
        self.assertRaises(AuthError, favourites.download, self.client)
        self.assertEqual(self.order, [2])

    def test_leaves_out_games_without_an_emulator(self):
        self.roms = [game(1), game(2, platform='nothing-plays-this')]
        favourites.download(self.client)
        self.assertEqual(self.order, [1])
        self.assertEqual(self.asked(), [kodi.L(30648, 1, '1000 B') + '[CR]' + kodi.L(30653, 'Game 2')])
        favourites.download(self.client)
        self.assertEqual(self.told, [kodi.L(30647) + '[CR]' + kodi.L(30653, 'Game 2')])

    def test_archive_support_is_asked_for_once(self):
        self.roms = [game(1, ext='7z'), game(2), game(3, ext='7z')]
        asked = []
        self.patch(cache, 'needs_archive_addon', lambda rom, exts: rom['fs_name'].endswith('7z'))
        self.patch(launch, 'can_unpack', lambda rom: asked.append(rom['id']))
        favourites.download(self.client)
        self.assertEqual((asked, self.order), ([1], [2]))
        self.assertEqual(self.notified(), [kodi.L(30651, 1, 3)])

    def test_a_game_left_packed_is_tried_again(self):
        self.roms = [game(1, ext='7z'), game(2)]
        self.patch(launch, 'can_unpack', lambda rom: True)
        store(self.roms[0])                              # downloaded, then it couldn't be unpacked
        store(self.roms[1])
        self.broken[1] = ApiError('broken archive')
        favourites.download(self.client)
        self.assertEqual(self.order, [1])
        self.assertEqual(self.notified(), [self.failed(0, 1, 'Game 1')])

    def test_a_favourite_pushed_out_by_an_unpacked_one_is_not_counted(self):
        self.roms = [game(1, 1000), game(2, 1200)]
        self.patch(cache.shutil, 'disk_usage', lambda _path: mock.Mock(free=6000 - cache.dir_size(cache.root())))
        xbmcaddon.SETTINGS['cache_limit_pct'] = '50'

        def prepare(rom, client, progress, want_play=True):
            store(rom, size=rom['fs_size_bytes'] * (2 if rom['id'] == 2 else 1))
            os.utime(cache.marker_path(rom['id']), (rom['id'], rom['id']))
            cache.evict(keep_rom_id=rom['id'])
        self.patch(launch, 'prepare', prepare)
        favourites.download(self.client)
        self.assertEqual(cache.cached_ids(), {2})
        self.assertEqual(self.notified(), [kodi.L(30651, 1, 2)])


class Turns(Case):
    """Fetching a game to play goes before the favourites."""

    def setUp(self):
        super().setUp()
        xbmcgui.Window.PROPS.clear()
        self.addCleanup(xbmcgui.Window.PROPS.clear)
        self.shown = []
        self.slept = []
        self.patch(xbmcgui.DialogProgressBG, 'update', lambda _self, *a: self.shown.append(a))
        self.patch(favourites.xbmc.Monitor, 'waitForAbort', self.sleep)
        kodi.set_state(favourites.RUNNING, 'first')
        self.bar = favourites.Progress(400, 'first')
        self.bar.game(1, 2, 'One', 100)

    def sleep(self, _monitor=None, seconds=0):
        self.slept.append(seconds)

    def test_one_bar_over_all_games_never_goes_back(self):
        self.bar.files(50, 100, 1, 1, 'one.7z')
        self.bar.files(100, 100, 1, 1, 'one.7z')
        self.bar.files(0, 10, 1, 2, 'one.bin')           # unpacking
        self.bar.game(2, 2, 'Two', 300)
        self.bar.files(100, 200, 2, 2, 'two.bin')
        self.assertEqual([pct for pct, *_ in self.shown], [0, 12, 25, 25, 25, 81])
        self.assertEqual(self.shown[-1][1:], (kodi.L(30038) + ' 2/2', 'Two'))

    def test_lets_go_for_a_game_and_waits_it_out(self):
        self.assertTrue(favourites._wait(self.bar))
        self.assertEqual((self.slept, kodi.state(launch.FETCHING)), ([], '1'))
        kodi.set_state(launch.FETCHING)
        kodi.set_state(launch.STARTING, '1')
        self.assertIs(self.bar.files(1, 2, 1, 1, 'one'), False)

        def ends(_monitor, seconds):
            self.assertFalse(kodi.state(launch.FETCHING))
            self.slept.append(seconds)
            if len(self.slept) == 3:
                kodi.set_state(launch.STARTING)
        self.patch(favourites.xbmc.Monitor, 'waitForAbort', ends)
        self.assertTrue(favourites._wait(self.bar))
        self.assertEqual(len(self.slept), 3 + favourites.QUIET - 1)
        self.assertEqual(self.shown[-1][2], kodi.L(30654))

    def test_waits_while_a_game_runs(self):
        running = iter([True, True])
        self.patch(favourites.xbmc, 'getCondVisibility', lambda what: next(running, False))
        self.assertTrue(favourites._wait(self.bar))
        self.assertEqual(len(self.slept), 2 + favourites.QUIET - 1)

    def test_a_launch_waits_for_the_file_to_be_let_go(self):
        kodi.set_state(launch.FETCHING, '1')

        def lets_go(_monitor, seconds):
            self.slept.append(seconds)
            if len(self.slept) == 2:
                kodi.set_state(launch.FETCHING)
        self.patch(launch.xbmc.Monitor, 'waitForAbort', lets_go)
        with launch.going_first():
            self.assertEqual(len(self.slept), 2)
            self.assertTrue(kodi.state(launch.STARTING))
        self.assertFalse(kodi.state(launch.STARTING))

    def test_a_dead_script_holds_a_launch_up_once(self):
        kodi.set_state(launch.FETCHING, '1')
        clock = iter(range(0, 10000, 50))
        self.patch(launch.time, 'time', lambda: next(clock))
        with launch.going_first():
            pass
        self.assertFalse(kodi.state(launch.FETCHING))

    def test_stopped_by_a_second_press(self):
        xbmcgui.ANSWERS['yesno'][:] = [False, True]
        favourites.download(mock.Mock())
        self.assertFalse(self.bar.stopped())
        favourites.download(mock.Mock())
        self.assertTrue(self.bar.stopped())
        self.assertIs(self.bar.files(1, 2, 1, 1, 'one'), False)
        self.assertFalse(favourites._wait(self.bar))


class Listing(Case):
    def setUp(self):
        super().setUp()
        self.items = []
        client = mock.Mock()
        client.roms.return_value = ([game(1)], 300)
        client.asset_url.return_value = ''
        client.favourites.return_value = {'rom_ids': [1]}
        self.ran = mock.Mock()
        self.patch(plugin, 'RommClient', lambda: client)
        self.patch(plugin.auth, 'check_paired_server', lambda c: None)
        self.patch(plugin.auth, 'is_paired', lambda: True)
        self.patch(plugin.fanart, 'queue', lambda *a: None)
        self.patch(plugin.fanart, 'art', lambda *a: '')
        self.patch(plugin.cores, 'installed_clients', set)
        self.patch(plugin.cores, 'available_clients', dict)
        self.patch(plugin.favourites, 'download', self.ran)
        self.patch(plugin.xbmcplugin, 'addDirectoryItem',
                   lambda handle, url, li, isFolder=False: self.items.append((url, li.label, li.props, isFolder)))

    def open(self, query):
        self.items.clear()
        plugin.run(['plugin://plugin.program.romm/', '1', query])
        return [url for url, *_ in self.items if 'download_favourites' in url]

    def test_on_top_of_the_favourites_only(self):
        self.assertTrue(self.open('?action=roms&favorite=true&order_by=created_at'))
        self.assertEqual(self.items[0][1:], (kodi.L(30038), {'SpecialSort': 'top'}, False))
        self.assertFalse(self.open('?action=roms&favorite=true&offset=100'))
        self.assertFalse(self.open('?action=roms&platform_id=1'))

    def test_runs(self):
        builtins = []
        self.patch(plugin.xbmc, 'executebuiltin', builtins.append)
        plugin.run(['plugin://plugin.program.romm/', '-1', '?action=download_favourites'])
        self.assertFalse(self.ran.called)                # Kodi would wait for it
        path, query = builtins[0][len('RunPlugin('):-1].split('?')
        plugin.run([path, '-1', '?' + query])
        self.assertTrue(self.ran.called)
        self.assertIn('download_favourites', plugin.RUN_ACTIONS)


if __name__ == '__main__':
    unittest.main()
