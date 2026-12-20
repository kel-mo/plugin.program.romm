import unittest
from unittest import mock

import support  # noqa: F401
import xbmcaddon
import xbmcgui

from resources.lib import kodi, launch, service


class AskSync(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(xbmcaddon.SETTINGS, {'sync_bios': 'true', 'sync_saves': 'true'})
        patcher.start()
        self.addCleanup(patcher.stop)
        xbmcgui.LOG.clear()
        xbmcgui.ANSWERS['yesno'][:] = []

    def asked(self):
        return [e for e in xbmcgui.LOG if e[0] == 'yesno']

    def test_yes_keeps_both_on_and_asks_once(self):
        xbmcgui.ANSWERS['yesno'][:] = [True]
        launch.ask_sync()
        launch.ask_sync()
        self.assertEqual(len(self.asked()), 1)
        self.assertEqual((xbmcaddon.SETTINGS['sync_bios'], xbmcaddon.SETTINGS['sync_saves']), ('true', 'true'))

    def test_no_turns_both_off(self):
        launch.ask_sync()
        self.assertEqual((xbmcaddon.SETTINGS['sync_bios'], xbmcaddon.SETTINGS['sync_saves']), ('false', 'false'))
        self.assertEqual(xbmcaddon.SETTINGS['sync_asked'], 'true')

    def test_both_off_asks_nothing(self):
        xbmcaddon.SETTINGS.update({'sync_bios': 'false', 'sync_saves': 'false'})
        launch.ask_sync()
        self.assertEqual(self.asked(), [])
        self.assertEqual(xbmcaddon.SETTINGS['sync_asked'], 'true')

    def test_service_syncs_nothing_before_the_answer(self):
        self.assertFalse(service.syncs_saves())
        xbmcgui.ANSWERS['yesno'][:] = [True]
        launch.ask_sync()
        self.assertTrue(service.syncs_saves())

    def test_service_stops_once_turned_off(self):
        launch.ask_sync()
        self.assertFalse(service.syncs_saves())

    def test_service_takes_a_new_copy_on_change(self):
        self.addCleanup(setattr, kodi, 'ADDON', kodi.ADDON)
        old = kodi.ADDON
        service.Monitor().onSettingsChanged()
        self.assertIsNot(kodi.ADDON, old)


if __name__ == '__main__':
    unittest.main()
