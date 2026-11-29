import os
import shutil
import unittest
import zipfile
from unittest import mock

import support

from resources.lib import cache, kodi, saves
from resources.lib.api import RommClient, md5_file


class KodiSave(unittest.TestCase):
    def setUp(self):
        self.games = support.scratch('games')
        self.addCleanup(setattr, saves, 'GAMES_DIR', saves.GAMES_DIR)
        saves.GAMES_DIR = self.games

    def folder(self, launch_path):
        path = saves.kodi_save(launch_path)
        self.assertEqual(os.path.dirname(os.path.dirname(path)), self.games)
        self.assertEqual(os.path.basename(path), 'savedata.srm')
        return os.path.basename(os.path.dirname(path))

    def test_folders_kodi_made(self):
        # names from a Kodi 22.0rc2 profile; only the last three path parts count
        cue = 'Daytona USA - Championship Circuit Edition (USA)'
        self.assertEqual(self.folder('/any/where/cache/469/{0}/{0}.cue'.format(cue)), cue + '.cue_af47fe0e')
        iso = 'Simpsons, The - Hit & Run (Europe, Australia) (En,Fr,De,Es).iso'
        self.assertEqual(self.folder('/elsewhere/cache/467/' + iso), iso + '_397eec39')

    def test_kodi_crc(self):
        self.assertEqual(saves._crc32(b'123456789'), 0x0376E6E7)          # CRC-32/MPEG-2 check value
        self.assertEqual(self.folder('/games/gb/Frogger (USA).gb'), 'Frogger (USA).gb_b28ca3f0')   # Kodi's test

    def test_long_name_cut_on_a_character(self):
        name = 'a' + 'é' * 150 + '.iso'                                   # byte 200 is inside an é
        folder = self.folder('/c/1/' + name)
        prefix = folder.rsplit('_', 1)[0].encode('utf-8')
        self.assertEqual(len(prefix), 199)
        self.assertEqual(prefix.decode('utf-8'), 'a' + 'é' * 99)

    def test_windows_root_not_keyed(self):
        # cases from Kodi's TestGameUtils.cpp
        worms = 'PS1/Worms (USA)/Worms (USA).cue'
        self.assertEqual(self.folder('D:\\Games\\' + worms.replace('/', '\\')), self.folder('/media/disk1/Games/' + worms))
        self.assertEqual(self.folder('D:\\Roms\\Sonic.md'), self.folder('\\\\nas\\Roms\\Sonic.md'))
        self.assertEqual(self.folder('D:\\Roms\\Sonic.md'), self.folder('/Roms/Sonic.md'))
        self.assertNotEqual(self.folder('/D:/Roms/Sonic.md'), self.folder('/Roms/Sonic.md'))

    def test_question_mark_kept_in_the_key(self):
        self.assertEqual(self.folder('/c/1/Who?.cue')[:9], 'Who_.cue_')
        self.assertNotEqual(self.folder('/c/1/Who?.cue'), self.folder('/c/1/Who_.cue'))

    def test_found_and_targeted(self):
        launch = '/c/7/Game (USA).cue'
        self.assertEqual(saves.local_files(launch, ['game.libretro.beetle-psx']), [])
        dest = saves.target(launch, ['game.libretro.beetle-psx'])
        self.assertEqual(dest, saves.kodi_save(launch))
        os.makedirs(os.path.dirname(dest))
        with open(dest, 'wb') as f:
            f.write(b's')
        self.assertEqual(saves.local_files(launch, ['game.libretro.beetle-psx']), [(dest, 'Game (USA).srm')])


class CarryRc1(unittest.TestCase):
    LAUNCH = '/c/7/Game (USA).cue'

    def setUp(self):
        self.addCleanup(setattr, saves, 'GAMES_DIR', saves.GAMES_DIR)
        self.addCleanup(setattr, saves, 'RC1_SAVESTATES', saves.RC1_SAVESTATES)
        saves.GAMES_DIR = support.scratch('games-rc1')
        self.profile = support.scratch('profile-savestates')
        self.master = support.scratch('master-savestates')
        saves.RC1_SAVESTATES = (self.profile + '/', self.master + '/')

    def old(self, base, data=b'rc1', mtime=1000000000):
        path = os.path.join(base, 'InGameSaves', 'Game (USA).cue.sav')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        os.utime(path, (mtime, mtime))
        return path

    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def test_carried_with_its_time(self):
        old = self.old(self.profile)
        new = saves.carry_rc1_save(self.LAUNCH)
        self.assertEqual(new, saves.kodi_save(self.LAUNCH))
        self.assertEqual(self.read(new), b'rc1')
        self.assertEqual(os.path.getmtime(new), 1000000000)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(old + '.carried'))

    def test_carried_once(self):
        self.old(self.profile)
        os.remove(saves.carry_rc1_save(self.LAUNCH))
        self.assertIsNone(saves.carry_rc1_save(self.LAUNCH))   # a later loss is RomM's to restore

    def test_clock_carried_too(self):
        rtc = self.old(self.profile)[:-4] + '.rtc'
        with open(rtc, 'wb') as f:
            f.write(b'clock')
        os.utime(rtc, (1000000500, 1000000500))
        new = saves.carry_rc1_save(self.LAUNCH)
        clock = os.path.join(os.path.dirname(new), 'savedata.rtc')
        self.assertEqual(self.read(clock), b'clock')
        self.assertEqual(os.path.getmtime(clock), 1000000500)

    def test_failed_copy_leaves_both_alone(self):
        old = self.old(self.profile)
        with mock.patch('shutil.copy2', side_effect=OSError('disk full')):
            self.assertIsNone(saves.carry_rc1_save(self.LAUNCH))
        self.assertFalse(os.path.exists(saves.kodi_save(self.LAUNCH)))
        self.assertTrue(os.path.exists(old))

    def test_new_save_wins(self):
        self.old(self.profile)
        new = saves.kodi_save(self.LAUNCH)
        os.makedirs(os.path.dirname(new))
        with open(new, 'wb') as f:
            f.write(b'rc2')
        self.assertIsNone(saves.carry_rc1_save(self.LAUNCH))
        self.assertEqual(self.read(new), b'rc2')

    def test_master_only_without_a_profile_folder(self):
        os.rmdir(self.profile)
        self.old(self.master)
        self.assertEqual(self.read(saves.carry_rc1_save(self.LAUNCH)), b'rc1')

    def test_profile_folder_without_the_save_ignores_master(self):
        self.old(self.master)
        self.assertIsNone(saves.carry_rc1_save(self.LAUNCH))
        self.assertFalse(os.path.exists(saves.kodi_save(self.LAUNCH)))

    def test_empty_save_not_carried(self):
        self.old(self.profile, data=b'')
        self.assertIsNone(saves.carry_rc1_save(self.LAUNCH))


class Negotiate(unittest.TestCase):
    def test_lost_saves_are_offered_back(self):
        client = RommClient(base_url='http://127.0.0.1:9', token='t', timeout=1)
        sent = []
        client.post = lambda path, body=None, **kw: sent.append((path, body)) or {}
        client.negotiate_sync('dev', [], [7])
        self.assertEqual(sent[0][0], '/api/sync/negotiate')
        self.assertIs(sent[0][1]['restore_unlisted'], True)


class ScummvmBundle(unittest.TestCase):
    CORE = 'game.libretro.scummvm'
    LAUNCH = '/c/9/Beneath a Steel Sky/sky.dsk'

    def setUp(self):
        self.saves = saves.core_dir(self.CORE)
        profile = os.path.dirname(os.path.normpath(self.saves))
        shutil.rmtree(profile, ignore_errors=True)
        self.addCleanup(shutil.rmtree, profile, True)
        system = os.path.join(profile, 'resources', 'system')
        for d in (self.saves, system):
            os.makedirs(d)
        with open(os.path.join(system, 'scummvm.ini'), 'w') as f:
            f.write('[scummvm]\nlastselectedgame=sky\nversioninfo=2026.4.1git\n')
        for name, data in (('SKY-VM.000', b'a'), ('SKY-VM.001', b'b'), ('queen.s01', b'q')):
            with open(os.path.join(self.saves, name), 'wb') as f:
                f.write(data)
        shutil.rmtree(os.path.dirname(saves.bundle_path(self.LAUNCH)), ignore_errors=True)

    def test_one_games_saves_go_up_as_one_bundle(self):
        self.assertEqual(saves.game_id(self.CORE), 'sky')
        found = saves.local_files(self.LAUNCH, [self.CORE], 'sky')
        self.assertEqual([n for _p, n in found], ['sky.scummvm.zip'])
        with zipfile.ZipFile(found[0][0]) as z:
            self.assertEqual(sorted(z.namelist()), ['SKY-VM.000', 'SKY-VM.001'])      # not another game's
        again = saves.local_files(self.LAUNCH, [self.CORE], 'sky')[0][0]
        self.assertEqual(md5_file(again), md5_file(found[0][0]))                     # same saves, same bytes

    def test_without_the_game_id_nothing_goes_up(self):
        self.assertEqual(saves.local_files(self.LAUNCH, [self.CORE]), [])

    def test_a_downloaded_bundle_lands_in_the_save_folder(self):
        bundle = saves.local_files(self.LAUNCH, [self.CORE], 'sky')[0][0]
        for name in ('SKY-VM.000', 'SKY-VM.001'):
            os.remove(os.path.join(self.saves, name))
        self.assertEqual(saves.target(self.LAUNCH, [self.CORE]), bundle)
        saves._unbundle(bundle, self.CORE)
        with open(os.path.join(self.saves, 'SKY-VM.001'), 'rb') as f:
            self.assertEqual(f.read(), b'b')

    def test_the_game_played_is_remembered(self):
        kodi.write_json(cache.marker_path(31), {'rom_id': 31, 'files': [self.LAUNCH], 'core': self.CORE})
        self.addCleanup(cache.remove, 31)
        saves.note_game_id(31)
        self.assertEqual(cache.marker(31)['scummvm_id'], 'sky')


if __name__ == '__main__':
    unittest.main()
