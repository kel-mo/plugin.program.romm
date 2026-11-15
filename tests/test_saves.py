import os
import unittest

import support

from resources.lib import saves
from resources.lib.api import RommClient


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


class Negotiate(unittest.TestCase):
    def test_lost_saves_are_offered_back(self):
        client = RommClient(base_url='http://127.0.0.1:9', token='t', timeout=1)
        sent = []
        client.post = lambda path, body=None, **kw: sent.append((path, body)) or {}
        client.negotiate_sync('dev', [], [7])
        self.assertEqual(sent[0][0], '/api/sync/negotiate')
        self.assertIs(sent[0][1]['restore_unlisted'], True)


if __name__ == '__main__':
    unittest.main()
