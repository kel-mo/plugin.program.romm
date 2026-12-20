import os
import time
import unittest
from unittest import mock

import support
import xbmcaddon
import xbmcgui

from resources.lib import kodi, service
from resources.lib.api import ApiError


class Tracker:
    rom_id = None

    def __init__(self):
        self.flushed = 0

    def flush(self):
        self.flushed += 1


class RetrySaves(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: os.path.exists(service.PENDING_FILE) and os.remove(service.PENDING_FILE))
        del xbmcgui.LOG[:]
        patcher = mock.patch.dict(xbmcaddon.SETTINGS, {'sync_asked': 'true', 'sync_saves': 'true'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def sync(self, result):
        def with_device(client, fn):
            if isinstance(result, Exception):
                raise result
            return result
        client = mock.Mock()
        client.return_value.rom.return_value = {'id': 5}
        return mock.patch.multiple(service, RommClient=client), mock.patch.object(service.device, 'with_device',
                                                                                 with_device)

    def push(self, result, **kw):
        a, b = self.sync(result)
        with a, b:
            return service.push_saves(5, **kw)

    def pending(self):
        return kodi.read_json(service.PENDING_FILE) or {}

    def test_romm_not_answering_is_retried_quietly(self):
        self.assertFalse(self.push(ApiError('Server unreachable: The read operation timed out')))
        self.assertEqual(self.pending()['5']['tries'], 1)
        self.assertEqual(xbmcgui.LOG, [])

    def test_a_refused_request_says_so_at_once(self):
        self.assertFalse(self.push(ApiError('HTTP 404 for /api/roms/5', 404)))
        self.assertIn(('notify', kodi.L(30722)), xbmcgui.LOG)
        self.assertFalse(os.path.exists(service.PENDING_FILE))

    def test_a_retry_that_gets_through_clears_and_sends_the_sessions(self):
        kodi.write_json(service.PENDING_FILE, {'5': {'since': time.time(), 'tries': 1, 'next': 0}})
        tracker = Tracker()
        a, b = self.sync((1, 0))
        with a, b:
            service.retry_saves(tracker)
        self.assertFalse(os.path.exists(service.PENDING_FILE))
        self.assertEqual(tracker.flushed, 1)
        self.assertIn(('notify', kodi.L(30721, 1, 0)), xbmcgui.LOG)

    def test_not_yet_due_is_left_alone(self):
        kodi.write_json(service.PENDING_FILE, {'5': {'since': time.time(), 'tries': 1, 'next': time.time() + 60}})
        tracker = Tracker()
        service.retry_saves(tracker)
        self.assertEqual(tracker.flushed, 0)
        self.assertIn('5', self.pending())

    def test_given_up_after_half_an_hour(self):
        since = time.time() - service.GIVE_UP - 1
        kodi.write_json(service.PENDING_FILE, {'5': {'since': since, 'tries': 6, 'next': 0}})
        service.retry_saves(Tracker())
        self.assertIn(('notify', kodi.L(30722)), xbmcgui.LOG)
        self.assertFalse(os.path.exists(service.PENDING_FILE))

    def test_held_while_sync_is_off(self):
        xbmcaddon.SETTINGS['sync_saves'] = 'false'
        since = time.time() - service.GIVE_UP - 1
        kodi.write_json(service.PENDING_FILE, {'5': {'since': since, 'tries': 6, 'next': 0}})
        service.retry_saves(Tracker())
        self.assertEqual(xbmcgui.LOG, [])
        self.assertIn('5', self.pending())


if __name__ == '__main__':
    unittest.main()
