import os
import unittest

import support

from resources.lib import cache
from resources.lib.api import ApiError, RommClient


class ShortRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = support.Server()
        cls.client = RommClient(base_url=cls.server.url, token='t', timeout=1)

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def test_short_read_raises_and_keeps_part(self):
        self.server.reply = support.short(1000, 100)
        dest = os.path.join(support.scratch('short'), 'game.zip')
        with self.assertRaises(ApiError):
            self.client.download(self.server.url + '/x', dest, 1000)
        self.assertFalse(os.path.exists(dest))
        self.assertEqual(os.path.getsize(dest + '.part'), 100)   # kept for resume

    def test_body_timeout_raises_api_error(self):
        self.server.reply = support.stall(1000)
        dest = os.path.join(support.scratch('stall'), 'game.zip')
        with self.assertRaises(ApiError):
            self.client.download(self.server.url + '/x', dest, 1000)
        self.assertFalse(os.path.exists(dest))

    def test_full_read_completes(self):
        self.server.reply = support.ok(b'x' * 1000)
        dest = os.path.join(support.scratch('full'), 'game.zip')
        self.client.download(self.server.url + '/x', dest, 1000)
        self.assertEqual(os.path.getsize(dest), 1000)
        self.assertFalse(os.path.exists(dest + '.part'))

    def test_folder_with_one_top_level_file_fetches_each_file(self):
        urls = []

        class Client:
            def rom_file_url(self, f):
                return 'file/%d' % f['id']

            def rom_content_url(self, rom):
                return 'content'

            def download(self, url, dest, size, progress=None):
                urls.append(url)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, 'wb') as f:
                    f.write(b'x')

        base = 'ps3/roms/NBA Jam (USA)'
        rom = {'id': 8, 'fs_name': 'NBA Jam (USA)', 'full_path': base,
               'has_multiple_files': False, 'has_nested_single_file': True,
               'files': [{'id': 1, 'file_name': 'PS3_DISC.SFB', 'full_path': base + '/PS3_DISC.SFB'},
                         {'id': 2, 'file_name': 'EBOOT.BIN', 'full_path': base + '/PS3_GAME/USRDIR/EBOOT.BIN'}]}
        _dir, files = cache.ensure_rom(rom, Client())
        self.assertEqual(urls, ['file/1', 'file/2'])
        self.assertTrue(files[1].endswith(os.path.join('NBA Jam (USA)', 'PS3_GAME', 'USRDIR', 'EBOOT.BIN')))

    def test_ensure_rom_records_no_truncated_rom(self):
        self.server.reply = support.short(1000, 100)
        rom = {'id': 7, 'fs_name': 'g.zip', 'fs_size_bytes': 1000, 'files': [{'id': 1, 'file_name': 'g.zip'}]}
        with self.assertRaises(ApiError):
            cache.ensure_rom(rom, self.client)
        self.assertFalse(cache.is_cached(7))


if __name__ == '__main__':
    unittest.main()
