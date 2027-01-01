import json
import unittest
from unittest import mock

import support
import xbmcaddon
import xbmcplugin

from resources.lib import auth, kodi, plugin
from resources.lib.api import ApiError, RommClient


def heartbeat(version):
    return support.ok(json.dumps({'SYSTEM': {'VERSION': version}}).encode())


class PairedServer(unittest.TestCase):
    def setUp(self):
        self.server = support.Server()
        self.addCleanup(self.server.close)
        patcher = mock.patch.dict(xbmcaddon.SETTINGS, {'server_url': self.server.url, 'token': 't'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self):
        auth.check_paired_server(RommClient(timeout=1))

    def test_too_old_says_the_minimum_and_is_asked_again(self):
        self.server.reply = heartbeat('5.5.1')
        for _ in range(2):
            with self.assertRaises(ApiError) as e:
                self.check()
            self.assertEqual(str(e.exception), kodi.L(30621, '5.5.1', '5.5.2'))
        self.assertEqual(len(self.server.hits), 2)

    def test_asked_once(self):
        self.server.reply = heartbeat('5.5.2')
        self.check()
        self.check()
        self.assertEqual(self.server.hits, ['/api/heartbeat'])

    def test_asked_again_when_the_minimum_goes_up(self):
        xbmcaddon.SETTINGS['server_checked'] = '5.5.2'
        self.server.reply = heartbeat('5.5.2')
        with mock.patch.object(auth, 'MIN_SERVER', (5, 6, 0)), self.assertRaises(ApiError):
            self.check()

    def test_too_old_server_is_asked_nothing_else(self):
        self.server.reply = heartbeat('5.4.1')
        for action, ended, played in (('platforms', False, None), ('play', None, False), ('download', None, None)):
            with self.subTest(action):
                self.server.hits.clear()
                xbmcplugin.META.clear()
                plugin.run(['plugin://plugin.program.romm/', '1', '?action={}&rom_id=1'.format(action)])
                self.assertEqual(self.server.hits, ['/api/heartbeat'])
                resolved = xbmcplugin.META.get('resolved')
                self.assertEqual((xbmcplugin.META.get('end'), resolved and resolved[0]), (ended, played))


if __name__ == '__main__':
    unittest.main()
