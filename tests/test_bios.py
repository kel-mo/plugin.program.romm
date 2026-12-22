import os
import unittest

import support
import xbmcaddon

from resources.lib import bios
from resources.lib.api import RommClient


class Client(RommClient):
    def __init__(self, server, firmware):
        super().__init__(base_url=server.url, token='t', timeout=1)
        self.fw = firmware

    def firmware(self, platform_id):
        return self.fw


class UnknownSize(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = support.Server()
        cls.system_dir = bios.system_dir
        cls.root = support.scratch('system')
        bios.system_dir = lambda core_id: os.path.join(cls.root, core_id)

    @classmethod
    def tearDownClass(cls):
        bios.system_dir = cls.system_dir
        cls.server.close()

    def test_download_without_size_or_part(self):
        self.server.reply = support.ok(b'B' * 50)
        dest = os.path.join(support.scratch('nosize'), 'bios.bin')
        Client(self.server, []).download(self.server.url + '/fw', dest, -1)
        self.assertEqual(os.path.getsize(dest), 50)

    def test_mirror_firmware_without_size(self):
        self.server.reply = support.ok(b'B' * 50)
        self.server.hits.clear()
        client = Client(self.server, [{'id': 1, 'file_name': 'bios.bin'}])
        self.assertEqual(bios.mirror(client, {'id': 3, 'slug': 'nosize'}, ['core.a']), 1)
        self.assertEqual(os.path.getsize(os.path.join(self.root, 'core.a', 'bios.bin')), 50)
        self.assertEqual(bios.mirror(client, {'id': 3, 'slug': 'nosize'}, ['core.a']), 0)
        self.assertEqual(len(self.server.hits), 1)                # staged copy reused



class XboxHardDisk(unittest.TestCase):
    def test_only_the_bios_is_replaced(self):
        for disk in ('xbox_hdd.qcow2', 'XBOX_HDD.QCOW2'):
            with self.subTest(disk):
                self.replace(disk)

    def replace(self, disk):
        root = support.scratch(disk)
        self.addCleanup(setattr, bios, 'system_dir', bios.system_dir)
        bios.system_dir = lambda core_id: root
        server = support.Server()
        self.addCleanup(server.close)
        server.reply = support.ok(b'N' * 20)
        client = Client(server, [{'id': i, 'file_name': n, 'file_size_bytes': 20}
                                 for i, n in enumerate(('mcpx_1.0.bin', disk))])
        platform = {'id': 10, 'slug': disk}
        self.assertEqual(bios.mirror(client, platform, ['game.libretro.xemu']), 2)
        for name in ('mcpx_1.0.bin', 'xbox_hdd.qcow2'):
            with open(os.path.join(root, 'xemu', name), 'wb') as f:
                f.write(b'S' * 30)
        self.assertEqual(bios.mirror(client, platform, ['game.libretro.xemu']), 1)
        self.assertEqual(os.path.getsize(os.path.join(root, 'xemu', 'xbox_hdd.qcow2')), 30)


class VitaFirmware(unittest.TestCase):
    def test_every_part_lands_in_the_cores_folder(self):
        for name in ('psp2updat.pup', 'preinst.pup', 'PSP2UPDAT_FONT.PUP'):
            target = bios.target_name('game.libretro.vita3k', name)
            self.assertEqual((os.path.dirname(target), target.lower()), ('vita3k', 'vita3k/' + name.lower()))


class SharedFolder(unittest.TestCase):
    def setUp(self):
        self.shared = support.scratch('shared-system')
        xbmcaddon.OTHERS['game.libretro'] = {'sharesystemdirectory': 'true', 'sharedsystemdirectory': self.shared}

    def tearDown(self):
        xbmcaddon.OTHERS.pop('game.libretro', None)

    def test_off_or_missing(self):
        xbmcaddon.OTHERS['game.libretro']['sharesystemdirectory'] = 'false'
        self.assertIsNone(bios.shared_dir())
        xbmcaddon.OTHERS.pop('game.libretro')
        self.assertIsNone(bios.shared_dir())

    def test_every_core_gets_the_shared_folder(self):
        self.assertEqual(bios.system_dir('game.libretro.flycast'), self.shared)
        self.assertEqual(bios.system_dir('game.libretro.beetle-psx'), self.shared)

    def test_mirror_keeps_each_cores_layout(self):
        server = support.Server()
        self.addCleanup(server.close)
        server.reply = support.ok(b'N' * 20)
        client = Client(server, [{'id': 1, 'file_name': 'naomi.zip', 'file_size_bytes': 20}])
        cores = ['game.libretro.flycast', 'game.libretro.fbneo']
        self.assertEqual(bios.mirror(client, {'id': 4, 'slug': 'shared'}, cores), 2)
        self.assertTrue(os.path.isfile(os.path.join(self.shared, 'dc', 'naomi.zip')))
        self.assertTrue(os.path.isfile(os.path.join(self.shared, 'fbneo', 'naomi.zip')))
        self.assertEqual(bios.mirror(client, {'id': 4, 'slug': 'shared'}, cores), 0)


if __name__ == '__main__':
    unittest.main()
