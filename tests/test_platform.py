import unittest

import support

from resources.lib import cores


class PlatformKey(unittest.TestCase):
    def test_naomi_folder_filed_as_arcade(self):
        self.assertEqual(cores.platform_key('arcade', 'naomi'), 'naomi')
        self.assertEqual(cores.mapped_cores(cores.platform_key('arcade', 'atomiswave')), ['game.libretro.flycast'])
        self.assertTrue(cores.keeps_archives(cores.platform_key('arcade', 'naomi2')))
        self.assertEqual(cores.platform_key('arcade', 'naomigd'), 'naomi')

    def test_arcade_falls_back_to_mame(self):
        self.assertEqual(cores.mapped_cores('arcade'), ['game.libretro.fbneo', 'game.libretro.mame2003_plus',
                                                        'game.libretro.mame2010', 'game.libretro.mame2000'])
        self.assertEqual(cores.platform_key('arcade', 'mame'), 'arcade')

    def test_3ds_maps_to_azahar(self):
        for slug in ('3ds', 'n3ds', 'new-nintendo-3ds'):
            self.assertEqual(cores.mapped_cores(slug), ['game.libretro.azahar'])
        self.assertIn('cci', cores.extensions('3ds'))

    def test_model3_folder_filed_as_arcade(self):
        for slug in ('arcade', 'model3'):
            self.assertEqual(cores.mapped_cores(cores.platform_key(slug, 'model3')), ['game.libretro.supermodel'])
        self.assertEqual(cores.extensions('model3'), {'zip'})

    def test_xbox_maps_to_xemu(self):
        self.assertEqual(cores.mapped_cores('xbox'), ['game.libretro.xemu'])
        self.assertIn('iso', cores.extensions('xbox'))

    def test_vita_maps_to_vita3k(self):
        for slug in ('psvita', 'ps-vita'):
            self.assertEqual(cores.mapped_cores(slug), ['game.libretro.vita3k'])
        self.assertEqual(cores.extensions('psvita'), {'bin', 'pkg', 'vpk', 'zip'})

    def test_eduke32_maps_to_eduke32(self):
        for slug in ('dos', 'eduke32'):
            self.assertEqual(cores.mapped_cores(cores.platform_key(slug, 'eduke32')), ['game.libretro.eduke32'])
        self.assertIn('grp', cores.extensions('eduke32'))

    def test_folder_alias(self):
        self.assertEqual(cores.platform_key('dc', 'dreamcast'), 'dc')

    def test_unknown_folder_keeps_the_slug(self):
        self.assertEqual(cores.platform_key('arcade', 'my-arcade'), 'arcade')
        self.assertEqual(cores.platform_key('psx', None), 'psx')

    def test_rom(self):
        rom = {'platform_slug': 'arcade', 'platform_fs_slug': 'naomi'}
        self.assertEqual(cores.rom_platform(rom), 'naomi')
        self.assertEqual(cores.rom_platform({'platform_slug': 'psx'}), 'psx')


if __name__ == '__main__':
    unittest.main()
